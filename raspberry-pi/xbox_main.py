import argparse
import io
from contextlib import redirect_stdout
import json
import math
import os
import select
import signal
import threading
import time
from pathlib import Path

from controller import XboxController
from command_mapper import CommandMapper
from servo import ServoController, SERVO_IDS
from gait_engine import GaitEngine
from standing_controller import StandingController
from movement_sequences import REST

ROOT = Path(__file__).parent
CONFIG = ROOT / "calibration" / "standing_config.json"
MOTIONS = ROOT / "assets" / "motions.json"


def on_signal(*_):
    raise KeyboardInterrupt


def check_motions(motions, controller):
    """Dry-run every servo event against the joint limits."""
    all_ok = True

    print(f"{'motion':14s} {'result':7s} max single-servo step")
    print("-" * 60)

    for command, motion in motions.items():
        if not isinstance(motion, dict):
            continue

        problems = []
        last = {}
        max_step = 0.0

        for section in ("intro", "loop"):
            for event in motion.get(section, []):
                if not event or event[0] != "servo":
                    continue
                try:
                    index, angle = event[1:]
                    name = SERVO_IDS[index]
                    controller.angle_to_pulse(name, angle)
                    if name in last:
                        max_step = max(max_step, abs(angle - last[name]))
                    last[name] = angle
                except Exception as error:
                    problems.append(f"{section} {event}: {error}")

        status = "OK" if not problems else "FAIL"
        all_ok = all_ok and not problems
        print(f"{command:14s} {status:7s} {max_step:.0f} deg")

        for line in problems[:3]:
            print(f"    {line}")
        if len(problems) > 3:
            print(f"    ... {len(problems) - 3} more")

    print("-" * 60)
    print("Steps are not interpolated: each servo jumps straight to its next angle.")
    return all_ok


def poll(xbox, timeout=0.1):
    """Return pending controller events. Raises OSError if the device is gone."""
    ready, _, _ = select.select([xbox.device.fd], [], [], timeout)
    events = []

    if ready:
        try:
            for raw in xbox.device.read():
                result = xbox.process_event(raw)
                if result is not None:
                    events.append(result)
        except BlockingIOError:
            pass

    return events


def link_ok(xbox):
    return os.path.exists(xbox.device.path)


class Robot:

    def __init__(self, servo, standing, gait, stand_ms, rest_ms):
        self.servo = servo
        self.standing = standing
        self.gait = gait
        self.stand_ms = stand_ms
        self.rest_ms = rest_ms
        self.pose = "OFF"          # OFF, BUSY, STANDING, REST
        self.worker = None
        self.failed = False

    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def run(self, action, label):
        if self.busy():
            print(f"Ignored {label}: another motion is running")
            return

        self.worker = threading.Thread(
            target=self._guard, args=(action, label), daemon=True
        )
        self.worker.start()

    def _guard(self, action, label):
        try:
            action()
        except Exception as error:
            print(f"{label} failed: {error}")
            self.failed = True
            self.pose = "OFF"
            try:
                self.servo.disable_all()
            except Exception as shutdown_error:
                print(f"Shutdown error: {shutdown_error}")

    def stand(self):
        if self.pose not in ("OFF", "REST"):
            print("Stand ignored: already standing or moving")
            return

        self.pose = "BUSY"
        print("Standing up...")
        self.standing.stand(duration_ms=self.stand_ms)
        self.pose = "STANDING"
        print("STANDING")

    def rest(self):
        if self.pose != "STANDING":
            print("Rest ignored: not standing")
            return

        current = {name: self.servo.angles[name] for name in SERVO_IDS}

        if any(angle is None for angle in current.values()):
            raise RuntimeError("Joint positions unknown")

        self.pose = "BUSY"
        self.standing.engine.current_pose = current

        if not self.standing.engine.move_to(REST, duration_ms=self.rest_ms):
            raise RuntimeError("Rest interrupted")

        self.pose = "REST"
        print("At REST")

    def start_gait(self, command):
        if self.pose != "STANDING" or self.busy():
            print(f"{command} ignored: stand first")
            return
        self.gait.start(command)

    def check_outputs(self):
        if (self.pose in ("STANDING", "REST")
                and not any(self.servo.backend.outputs.values())):
            print("All outputs are off unexpectedly")
            self.failed = True

    def shutdown(self):
        for step in (self.gait.stop, self.standing.stop):
            try:
                step()
            except Exception as error:
                print(f"Shutdown step error: {error}")

        if self.worker is not None:
            self.worker.join(timeout=3)

        try:
            self.servo.close()
        except Exception as error:
            print(f"Servo close error: {error}")


def configure_servo_realtime(rt_prio=0):
    """Pin servo control to the dedicated last CPU core so camera/system
    activity stays off the control loop; optional SCHED_FIFO if requested."""
    count = os.cpu_count() or 1
    if count >= 2 and hasattr(os, "sched_setaffinity"):
        servo_cpu = count - 1
        try:
            os.sched_setaffinity(0, {servo_cpu})
            print(f"Servo controller pinned to dedicated CPU {servo_cpu}")
        except OSError as error:
            print(f"CPU pinning skipped: {error}")

    if rt_prio > 0 and hasattr(os, "sched_setscheduler") and hasattr(os, "SCHED_FIFO"):
        try:
            os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(rt_prio))
            print(f"Real-time control priority enabled (SCHED_FIFO {rt_prio})")
        except PermissionError:
            print("Real-time SCHED_FIFO skipped (no rtprio permission; "
                  "pigpio DMA and CPU isolation still active).")
        except OSError as error:
            print(f"Real-time SCHED_FIFO skipped: {error}")


def wait_for_xbox(poll_s=1.0):
    announced = False
    while True:
        try:
            return XboxController()
        except RuntimeError:
            if not announced:
                print("Waiting for Xbox controller via Bluetooth...", flush=True)
                announced = True
            time.sleep(poll_s)


def wait_for_servo(config_file, poll_s=1.0):
    announced = False
    while True:
        try:
            return ServoController(
                config_file=config_file, live=True, coordinated=True
            )
        except RuntimeError as error:
            if not announced:
                print(f"Waiting for pigpiod: {error}", flush=True)
                announced = True
            time.sleep(poll_s)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=float, default=4.0,
                        help="seconds for the stand and rest ramps")
    parser.add_argument("--check-motions", action="store_true",
                        help="dry-run every motion against the limits, then exit")
    parser.add_argument("--auto", action="store_true",
                        help="unattended boot mode: skip YES prompt and wait for controller/pigpiod")
    parser.add_argument("--camera", action="store_true",
                        help="stream the Pi camera as MJPEG over HTTP")
    parser.add_argument("--camera-port", type=int, default=8080)
    parser.add_argument("--camera-host", default="0.0.0.0",
                        help="bind address (127.0.0.1 with an SSH tunnel)")
    parser.add_argument("--camera-size", default="640x480",
                        help="WIDTHxHEIGHT")
    parser.add_argument("--camera-fps", type=int, default=15)
    parser.add_argument("--camera-flip", action="store_true",
                        help="rotate the image 180 degrees")
    parser.add_argument("--rt-prio", type=int, default=0,
                        help="optional SCHED_FIFO priority (0 = disabled; pigpio uses hardware DMA)")
    args = parser.parse_args()

    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("Duration must be finite and positive")

    motions = json.loads(MOTIONS.read_text())

    report = io.StringIO()

    with redirect_stdout(report):
        validator = ServoController(config_file=CONFIG)
        try:
            ok = check_motions(motions, validator)
        finally:
            validator.close()

    if args.check_motions or not ok:
        print(report.getvalue(), end="")

    if not ok:
        raise SystemExit("Motion validation failed.")

    if args.check_motions:
        return

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)

    print("\nSesame Xbox controller (coordinated live mode)")
    print("Checklist:")
    print(" - robot lifted, feet off the ground")
    print(" - every joint hand-posed to REST (90 deg); first pulse snaps there")
    print(" - servo supply on, supervisor's hand on its disconnect")
    print("Controls:")
    print("  A=stand  B=rest  Y=wave  X=dance  LB=high_five  R3=dead")
    print("  D-Pad: Up=stretch  Down=sit  Left=bow  Right=pushup")
    print("  Hold RB + Y=shake  X=crab  LB=swim  R3=worm")
    print("  Hold RB + D-Pad: Up=shrug  Down=crouch  Left=cute  Right=point")
    print("  Left Stick=walk  RT=walk speed boost  Start/LT=STOP PWM and exit")

    if args.auto:
        print("Auto mode: servos stay OFF (0 us) until A (stand) is pressed.",
              flush=True)
    elif input("Type YES to connect and energize: ").strip() != "YES":
        print("Aborted.")
        return

    xbox = None
    servo = None
    robot = None
    camera = None

    try:
        if args.camera:
            try:
                import camera_stream
                width, height = (int(v) for v in
                                 args.camera_size.lower().split("x"))
                camera = camera_stream.CameraProcess(
                    width, height, args.camera_fps,
                    args.camera_port, args.camera_host, args.camera_flip)
                camera.start()
            except Exception as error:
                print(f"Camera unavailable, continuing without video: {error}")
                camera = None

        xbox = wait_for_xbox() if args.auto else XboxController()

        configure_servo_realtime(rt_prio=args.rt_prio)

        servo = (
            wait_for_servo(CONFIG)
            if args.auto
            else ServoController(config_file=CONFIG, live=True, coordinated=True)
        )
        servo.backend.auto_feed = False   # only valid controller link keeps it alive

        gait = GaitEngine(servo)
        standing = StandingController(servo)
        robot = Robot(servo, standing, gait,
                      int(args.duration * 1000), int(args.duration * 1000))
        mapper = CommandMapper()

        stopping = False

        while not stopping:

            try:
                events = poll(xbox, 0.1)
            except OSError as error:
                print(f"Controller lost: {error}")
                break

            if not link_ok(xbox):
                print("Controller device is gone")
                break

            servo.feed()          # reached only while the link looks good

            if servo.backend.tripped:
                print("Watchdog tripped")
                break

            robot.check_outputs()

            if robot.failed:
                break

            for event in events:
                command = mapper.translate(*event)

                if command is None:
                    if event[0] == "button" and event[2] == 1:
                        from evdev import ecodes
                        code = event[1]
                        if code != mapper.SHIFT_CODE:
                            name = ecodes.KEY.get(code, str(code))
                            print(f"Unmapped button: {name} ({code})")
                    continue

                if command == "stop":
                    print("STOP requested")
                    stopping = True
                    break

                elif command == "stand":
                    robot.run(robot.stand, "stand")

                elif command == "rest":
                    gait.stop()
                    robot.run(robot.rest, "rest")

                elif command == "idle":
                    gait.stop()

                elif command.startswith("speed:"):
                    gait.set_speed(float(command.split(":", 1)[1]))

                elif command in gait.motions:
                    print(f"Executing: {command}")
                    robot.start_gait(command)

                else:
                    print(f"Ignored: {command}")

    except KeyboardInterrupt:
        print("\nStopping Sesame")

    except Exception as error:
        print(f"Error: {error}")

    finally:
        if robot is not None:
            robot.shutdown()
        elif servo is not None:
            try:
                servo.close()
            except Exception as error:
                print(f"Servo close error: {error}")

        if camera is not None:
            try:
                camera.stop()
            except Exception as error:
                print(f"Camera stop error: {error}")

        if xbox is not None:
            try:
                xbox.close()
            except Exception:
                pass

        print("Sesame controller closed. The 5 V servo supply is still on.")


if __name__ == "__main__":
    main()
