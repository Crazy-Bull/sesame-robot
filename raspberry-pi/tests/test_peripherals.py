from io import BytesIO
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image
from sesame_pi.camera import Camera, CameraBusy, CameraUnavailable, LatestFrame, Picamera2Backend
from sesame_pi.config import Config
from sesame_pi.drivers import SimulatedServos
from sesame_pi.faces import Faces
from sesame_pi.gamepad import Gamepad, GamepadConfig, GamepadControl, InputState, EvdevBackend, normalize_axis
from sesame_pi.robot import Robot
from sesame_pi.web import create_app


def wait_until(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("Timed out waiting for peripheral state")


def jpeg(color="red"):
    output = BytesIO()
    Image.new("RGB", (160, 120), color).save(output, format="JPEG")
    return output.getvalue()


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.robot = Robot(Config.load(), SimulatedServos(), Faces())
        self.addCleanup(self.robot.close)

    def camera(self, **kwargs):
        camera = Camera(**kwargs)
        camera.start()
        self.addCleanup(camera.close)
        return camera

    def test_real_test_pattern_snapshot_and_multipart_frames(self):
        camera = self.camera(enabled=True, simulation=True, width=320, height=240, fps=20)
        client = create_app(self.robot, camera).test_client()
        snapshot = client.get("/api/camera/snapshot")
        self.assertEqual(snapshot.status_code, 200)
        self.assertEqual(Image.open(BytesIO(snapshot.data)).size, (320, 240))
        self.assertIn("no-store", snapshot.headers["Cache-Control"])
        stream = client.get("/api/camera/stream", buffered=False)
        try:
            chunk = next(iter(stream.response))
            self.assertTrue(chunk.startswith(b"--frame\r\nContent-Type: image/jpeg"))
            self.assertIn(b"\xff\xd8", chunk)
            self.assertEqual(client.get("/api/status").get_json()["camera"]["viewers"], 1)
        finally:
            stream.close()
        self.assertEqual(camera.status()["viewers"], 0)

    def test_two_viewer_limit_does_not_prevent_control_and_slots_are_reused(self):
        camera = self.camera(enabled=True, simulation=True)
        client = create_app(self.robot, camera).test_client()
        first, second = client.get("/api/camera/stream", buffered=False), client.get("/api/camera/stream", buffered=False)
        try:
            self.assertEqual(client.get("/api/camera/stream").status_code, 429)
            self.robot.command("forward")
            self.assertEqual(client.post("/api/command", json={"command": "stop"}).status_code, 200)
            self.assertEqual(self.robot.status()["stopReason"], "stop")
        finally:
            first.close()
            second.close()
        replacement = camera.open_stream()
        replacement.close()  # close before the first iteration
        replacement.close()  # response close callbacks must be idempotent
        self.assertEqual(camera.status()["viewers"], 0)

    def test_disabled_camera_and_missing_sdk_do_not_break_robot_controls(self):
        disabled = self.camera()
        client = create_app(self.robot, disabled).test_client()
        self.assertEqual(client.get("/api/camera/stream").status_code, 503)
        self.assertEqual(disabled.status()["viewers"], 0)
        self.assertEqual(client.post("/api/command", json={"command": "rest"}).status_code, 200)
        with self.assertLogs("sesame_pi.camera", level="ERROR"), patch.dict(sys.modules, {"picamera2": None}):
            missing = self.camera(enabled=True)
        self.assertIn("system-site-packages", missing.status()["error"])
        self.assertEqual(create_app(self.robot, missing).test_client().get("/api/camera/snapshot").status_code, 503)

    def test_latest_frame_skips_backlog_and_refuses_stale_or_partial_jpegs(self):
        output = LatestFrame()
        first, last = jpeg("red"), jpeg("blue")
        output.write(first)
        output.write(last)
        output.write(b"incomplete frame")
        self.assertEqual(output.wait(after=0), (2, last))
        output.updated = time.monotonic() - 4
        with self.assertRaises(CameraUnavailable):
            output.wait()
        output.finish()
        with self.assertRaises(CameraUnavailable):
            output.wait()

    def test_shutdown_ends_stream_and_releases_camera_device(self):
        backend = Mock()
        camera = self.camera(enabled=True, backend=backend)
        camera.output.write(jpeg())
        stream = camera.open_stream()
        next(stream)
        camera.close()
        with self.assertRaises(StopIteration):
            next(stream)
        self.assertEqual(camera.status()["viewers"], 0)
        backend.close.assert_called_once()

    def test_picamera_adapter_configures_recording_and_cleans_up(self):
        device = Mock()
        factory, encoder = Mock(return_value=device), Mock(return_value="encoder")
        output = LatestFrame()
        modules = {"picamera2": SimpleNamespace(Picamera2=factory),
                   "picamera2.encoders": SimpleNamespace(JpegEncoder=encoder),
                   "picamera2.outputs": SimpleNamespace(FileOutput=lambda out: out)}
        with patch.dict(sys.modules, modules):
            backend = Picamera2Backend()
            backend.start(output, 640, 480, 15, 0)
            factory.assert_called_once_with(0)
            device.create_video_configuration.assert_called_once_with(
                main={"size": (640,480), "format": "RGB888"}, controls={"FrameRate":15}, buffer_count=4)
            device.start_recording.assert_called_once_with("encoder", output)
            backend.close()
            device.stop_recording.assert_called_once()
            device.close.assert_called_once()

    def test_invalid_camera_parameters(self):
        for kwargs in ({"width": True}, {"width": 641}, {"height": 0}, {"fps": 0}, {"index": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Camera(**kwargs)


class GamepadTests(unittest.TestCase):
    def setUp(self):
        config = Config(Config.load().servos, frame_delay_ms=10, motor_delay_ms=0, command_timeout_s=0.2)
        self.robot = Robot(config, SimulatedServos(), Faces())
        self.addCleanup(self.robot.close)
        self.config = GamepadConfig()
        self.control = GamepadControl(self.robot, self.config)
        self.control.step(InputState())

    def state(self, x=0, y=0, buttons=()):
        return InputState(x, y, frozenset(buttons))

    def drive(self, x=0, y=-1):
        self.control.step(self.state(x, y, ("BTN_TL",)))

    def test_stick_and_dpad_normalization_deadzone_and_inversion(self):
        self.assertEqual(self.control.direction_for(self.state(0.1,-0.1)), None)
        self.assertEqual(self.control.direction_for(self.state(0,-1)), "forward")
        self.assertEqual(self.control.direction_for(self.state(0,1)), "backward")
        self.assertEqual(self.control.direction_for(self.state(1,0)), "right")
        self.assertEqual(self.control.direction_for(self.state(-1,0)), "left")
        inverted = GamepadControl(self.robot, GamepadConfig(invert_y=True))
        self.assertEqual(inverted.direction_for(self.state(0,-1)), "backward")
        self.assertEqual(normalize_axis(SimpleNamespace(min=0, max=255, value=255)), 1)
        self.assertEqual(normalize_axis(SimpleNamespace(min=-1, max=1, value=0)), 0)

    def test_invalid_backend_axes_are_rejected_before_they_can_become_directions(self):
        for value in (float("nan"), float("inf"), True, -2, 2, "0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                InputState(x=value)

    def test_movement_requires_deadman_and_neutral_release_after_connect(self):
        control = GamepadControl(self.robot, self.config)
        control.step(self.state(y=-1, buttons=("BTN_TL",)))
        self.assertEqual(self.robot.status()["currentCommand"], "")
        control.step(InputState())
        control.step(self.state(y=-1))
        self.assertEqual(self.robot.status()["currentCommand"], "")
        control.step(self.state(y=-1, buttons=("BTN_TL",)))
        self.assertEqual(self.robot.status()["currentCommand"], "")  # stick was not centered on release
        control.step(InputState())
        control.step(self.state(y=-1, buttons=("BTN_TL",)))
        self.assertEqual(self.robot.status()["currentCommand"], "forward")

    def test_release_and_disconnect_stop_only_gamepad_owned_motion(self):
        self.drive()
        self.control.step(InputState())
        self.assertEqual(self.robot.status()["currentCommand"], "")
        self.drive()
        self.control.disconnect()
        self.assertEqual(self.robot.status()["stopReason"], "gamepad-disconnected")
        self.robot.command("backward")
        self.control.disconnect()
        self.assertEqual(self.robot.status()["currentCommand"], "backward")

    def test_centering_stick_stops_and_can_change_direction_without_new_deadman_press(self):
        self.drive()
        self.control.step(self.state(buttons=("BTN_TL",)))
        self.assertEqual(self.robot.status()["currentCommand"], "")
        self.drive(x=1, y=0)
        self.assertEqual(self.robot.status()["currentCommand"], "right")

    def test_web_stop_cannot_be_undone_by_held_gamepad_stick(self):
        self.drive()
        self.robot.command("stop")
        for _ in range(4):
            self.drive()
        self.assertEqual(self.robot.status()["currentCommand"], "")
        self.assertFalse(self.control.ready)
        self.control.step(InputState())
        self.drive()
        self.assertEqual(self.robot.status()["currentCommand"], "forward")

    def test_web_takeover_revokes_gamepad_and_late_gamepad_release_does_not_cancel_web(self):
        self.drive()
        self.robot.command("left")
        self.control.step(InputState())
        self.assertEqual(self.robot.status()["currentCommand"], "left")
        self.drive()
        self.assertIn("Web control", self.control.error)
        self.assertEqual(self.robot.status()["controlSource"], "web")

    def test_web_heartbeats_cannot_keep_lost_gamepad_input_alive(self):
        self.drive()
        self.assertFalse(self.robot.heartbeat())
        wait_until(lambda: self.robot.status()["stopReason"] == "heartbeat-timeout")
        self.drive()
        self.assertEqual(self.robot.status()["currentCommand"], "")

    def test_gamepad_renews_its_own_gait_and_stop_button_requires_release(self):
        for _ in range(6):
            self.drive()
            time.sleep(0.05)
        self.assertEqual(self.robot.status()["currentCommand"], "forward")
        self.control.step(self.state(y=-1, buttons=("BTN_TL", "BTN_EAST")))
        self.drive()
        self.assertEqual(self.robot.status()["currentCommand"], "")

    def test_arm_requires_neutral_and_released_deadman_and_estop_disarms(self):
        self.robot.command("disarm")
        self.control.step(self.state(y=-1, buttons=("BTN_START",)))
        self.assertFalse(self.robot.status()["armed"])
        self.control.step(InputState())
        self.control.step(self.state(buttons=("BTN_START",)))
        self.assertTrue(self.robot.status()["armed"])
        self.control.step(self.state(buttons=("BTN_SELECT",)))
        self.assertTrue(self.robot.status()["emergencyStopped"])
        self.assertFalse(self.robot.status()["armed"])

    def test_held_emergency_button_prevents_a_web_rearm_from_remaining_armed(self):
        held = self.state(buttons=("BTN_SELECT",))
        self.control.step(held)
        self.assertTrue(self.robot.status()["emergencyStopped"])
        self.robot.command("arm")
        self.control.step(held)
        self.assertFalse(self.robot.status()["armed"])

    def test_pose_buttons_require_deadman_and_release_interrupts_pose(self):
        self.control.step(self.state(buttons=("BTN_Y",)))
        self.assertEqual(self.robot.status()["currentCommand"], "")
        self.control.step(InputState())
        self.control.step(self.state(buttons=("BTN_TL", "BTN_Y")))
        self.assertEqual(self.robot.status()["currentCommand"], "wave")
        self.control.step(InputState())
        self.assertEqual(self.robot.status()["currentCommand"], "")

    def test_stale_web_heartbeat_and_release_cannot_affect_new_motion(self):
        client = create_app(self.robot).test_client()
        old = client.post("/api/command", json={"command":"forward"}).get_json()["controlToken"]
        self.robot.command("stop")
        self.drive()
        self.assertFalse(client.post("/api/heartbeat", json={"token":old}).get_json()["active"])
        self.assertEqual(client.post("/api/release", json={"token":old}).status_code, 200)
        self.assertEqual(self.robot.status()["controlSource"], "gamepad")
        for token in (None, True, -1, "1"):
            self.assertEqual(client.post("/api/heartbeat", json={"token":token}).status_code, 400)
            self.assertEqual(client.post("/api/release", json={"token":token}).status_code, 400)

    def test_configurable_mapping_and_validation(self):
        config = GamepadConfig(deadman="BTN_TR", poses={"BTN_SOUTH":"bow"})
        control = GamepadControl(self.robot, config)
        control.step(InputState())
        control.step(self.state(buttons=("BTN_TR","BTN_SOUTH")))
        self.assertEqual(self.robot.status()["currentCommand"], "bow")
        for data in ({"deadman":"BTN_START"}, {"deadzone":float("nan")},
                     {"poses":{"BTN_SOUTH":"arm"}}, {"poses":{"BTN_SOUTH":"forward"}},
                     {"invert_x":"false"}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                GamepadConfig(**data)

    def test_service_disconnect_and_reconnect_require_new_neutral_release(self):
        class Backend:
            name, path = "Fake Xbox", "/fake/gamepad"
            opens, reads = 0, 0
            def open(self):
                self.opens += 1
            def snapshot(self):
                self.reads += 1
                if self.reads == 1:
                    return InputState()
                if self.reads == 3:
                    raise OSError("Bluetooth device disconnected")
                return InputState(0,-1,frozenset(("BTN_TL",)))
            def close(self):
                pass

        backend = Backend()
        pad = Gamepad(self.robot, enabled=True, backend=backend)
        pad.start()
        self.addCleanup(pad.close)
        wait_until(lambda: self.robot.status()["stopReason"] == "gamepad-disconnected")
        wait_until(lambda: backend.opens >= 2)
        self.assertEqual(self.robot.status()["currentCommand"], "")
        self.assertFalse(pad.status()["ready"])

    def test_evdev_backend_selects_gamepad_and_reads_current_state(self):
        symbols = {"ABS_X":0, "ABS_Y":1, "ABS_HAT0X":16, "ABS_HAT0Y":17,
                   "BTN_TL":310, "BTN_START":315, "BTN_EAST":305, "BTN_SELECT":314,
                   "BTN_A":304, "BTN_X":307, "BTN_Y":308,
                   "EV_KEY":1, "EV_ABS":3}
        keyboard, xbox = Mock(name="keyboard"), Mock(name="xbox")
        keyboard.name, xbox.name, xbox.path = "Keyboard", "Xbox Wireless Controller", "/dev/input/event2"
        keyboard.capabilities.return_value = {1:[30]}
        xbox.capabilities.return_value = {1:[310,315,305,314,304,307,308],3:[0,1,16,17]}
        xbox.read.side_effect = BlockingIOError()
        xbox.active_keys.return_value = [310]
        xbox.absinfo.side_effect = lambda code: SimpleNamespace(min=-1,max=1,value=-1 if code == 17 else 0)
        fake = SimpleNamespace(ecodes=SimpleNamespace(**symbols), list_devices=lambda:["/dev/input/event1","/dev/input/event2"],
                               InputDevice=Mock(side_effect=[keyboard,xbox]))
        with patch.dict(sys.modules, {"evdev":fake}):
            backend = EvdevBackend(self.config)
            backend.open()
            keyboard.close.assert_called_once()
            state = backend.snapshot()
            self.assertEqual(state.y, -1)
            self.assertIn("BTN_TL", state.buttons)
            xbox.read.side_effect = OSError("removed")
            with self.assertRaises(OSError):
                backend.snapshot()
            backend.close()
            xbox.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
