"""Configurable gamepad mapping, control logic, and a Linux evdev backend."""
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import threading

from .config import number

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class GamepadConfig:
    axis_x: str = "ABS_X"
    axis_y: str = "ABS_Y"
    hat_x: str = "ABS_HAT0X"
    hat_y: str = "ABS_HAT0Y"
    invert_x: bool = False
    invert_y: bool = False
    deadzone: float = 0.25
    deadman: str = "BTN_TL"
    arm: str = "BTN_START"
    stop: str = "BTN_EAST"
    estop: str = "BTN_SELECT"
    poses: dict = field(default_factory=lambda: {
        "BTN_A": "stand", "BTN_Y": "wave", "BTN_X": "rest",
    })

    def __post_init__(self):
        number(self.deadzone, "gamepad deadzone", 0.05, 0.8)
        for name in ("axis_x", "axis_y", "hat_x", "hat_y"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.startswith("ABS_"):
                raise ValueError(name + " must be an evdev ABS_ name")
        buttons = [self.deadman, self.arm, self.stop, self.estop]
        if not isinstance(self.poses, dict):
            raise ValueError("gamepad poses must be an object mapping buttons to commands")
        buttons += list(self.poses)
        if any(not isinstance(value, str) or not value.startswith("BTN_") for value in buttons):
            raise ValueError("gamepad buttons must be evdev BTN_ names")
        if len(buttons) != len(set(buttons)):
            raise ValueError("gamepad buttons cannot have conflicting assignments")
        for value in self.poses.values():
            if not isinstance(value, str) or value not in {
                "rest", "stand", "wave", "dance", "swim", "point", "pushup", "bow",
                "cute", "freaky", "worm", "shake", "shrug", "dead", "crab",
            }:
                raise ValueError("gamepad poses must name supported one-shot movements")
        if type(self.invert_x) is not bool or type(self.invert_y) is not bool:
            raise ValueError("gamepad axis inversion settings must be booleans")
        if self.axis_x == self.axis_y or self.hat_x == self.hat_y:
            raise ValueError("gamepad X and Y axes must be different")

    @classmethod
    def load(cls, path=None):
        if path is None:
            return cls()
        data = json.loads(Path(path).read_text())
        if not isinstance(data, dict):
            raise ValueError("Gamepad configuration must be a JSON object")
        try:
            return cls(**data)
        except TypeError as exc:
            raise ValueError("Invalid gamepad configuration: " + str(exc)) from exc


@dataclass(frozen=True)
class InputState:
    """Backend-independent normalized axes and symbolic pressed buttons."""
    x: float = 0
    y: float = 0
    buttons: frozenset = frozenset()

    def __post_init__(self):
        number(self.x, "gamepad X", -1, 1)
        number(self.y, "gamepad Y", -1, 1)
        if (not isinstance(self.buttons, frozenset) or
                any(not isinstance(button, str) or not button.startswith("BTN_") for button in self.buttons)):
            raise ValueError("gamepad buttons must be a frozenset of BTN_ names")


class GamepadControl:
    """A new backend only needs to supply InputState snapshots."""
    def __init__(self, robot, config):
        self.robot, self.config = robot, config
        self.token = None
        self.direction = None
        self.previous = None
        self.ready = False
        self.deadman_held = False
        self.error = None

    def direction_for(self, state):
        x = -state.x if self.config.invert_x else state.x
        y = -state.y if self.config.invert_y else state.y
        if max(abs(x), abs(y)) <= self.config.deadzone:
            return None
        if abs(x) > abs(y):
            return "right" if x > 0 else "left"
        return "backward" if y > 0 else "forward"

    def disconnect(self):
        if self.token is not None:
            self.robot.stop_source("gamepad", self.token, reason="gamepad-disconnected")
        self.token = self.direction = self.previous = None
        self.ready = self.deadman_held = False

    def step(self, state):
        pressed = state.buttons - (self.previous if self.previous is not None else state.buttons)
        self.previous = state.buttons
        self.deadman_held = self.config.deadman in state.buttons
        direction = self.direction_for(state)

        if self.config.estop in state.buttons or self.config.stop in state.buttons:
            # Safety buttons work regardless of who currently owns movement.
            if self.config.estop in state.buttons:
                if not self.robot.status()["emergencyStopped"]:
                    self.robot.command("estop", source="gamepad")
            elif self.config.stop in pressed or self.robot.status()["currentCommand"]:
                self.robot.command("stop", source="gamepad")
            self.ready = False
            self.token = self.direction = None
            return

        if self.token is not None and not self.robot.owns_control("gamepad", self.token):
            # A web stop, disarm, timeout, or takeover revokes this hold. Require
            # a real neutral/release before accepting another gamepad movement.
            self.ready = False
            self.token = self.direction = None

        if not self.deadman_held:
            if self.token is not None:
                self.robot.stop_source("gamepad", self.token)
            self.token = self.direction = None
            self.ready = direction is None
            if self.config.arm in pressed and self.ready:
                try:
                    self.robot.command("arm", source="gamepad")
                    self.error = None
                except RuntimeError as exc:
                    self.error = str(exc)
            return

        if not self.ready:
            return
        try:
            pose = next((value for button, value in self.config.poses.items() if button in pressed), None)
            if pose is not None and direction is None:
                self.token = self.robot.command(pose, source="gamepad")
                self.direction = None
            elif direction is not None:
                if direction != self.direction or self.token is None:
                    self.token = self.robot.command(direction, source="gamepad")
                    self.direction = direction
                elif not self.robot.heartbeat(source="gamepad", token=self.token):
                    self.ready = False
                    self.token = self.direction = None
            elif self.direction is not None:
                self.robot.stop_source("gamepad", self.token)
                self.token = self.direction = None
            self.error = None
        except RuntimeError as exc:
            self.error = str(exc)
            self.ready = False
            self.token = self.direction = None


def normalize_axis(info):
    if info.max <= info.min:
        return 0
    center = (info.min + info.max) / 2
    value = (info.value - center) / ((info.max - info.min) / 2)
    return max(-1, min(1, value))


class EvdevBackend:
    """Linux input API supports Bluetooth and USB gamepads without pairing code."""
    def __init__(self, config, path=None, name=None):
        self.config, self.path_filter, self.name_filter = config, path, name
        self.device = None
        self.codes = None
        self.axis_codes = set()

    def open(self):
        try:
            import evdev
        except ImportError as exc:
            raise RuntimeError("Install the gamepad extra or python3-evdev to use a controller") from exc
        symbols = {self.config.axis_x, self.config.axis_y, self.config.hat_x, self.config.hat_y,
                   self.config.deadman, self.config.arm, self.config.stop, self.config.estop,
                   *self.config.poses}
        try:
            self.codes = {symbol: getattr(evdev.ecodes, symbol) for symbol in symbols}
        except AttributeError as exc:
            raise ValueError("Unknown evdev name in gamepad configuration") from exc
        buttons = [self.config.deadman, self.config.arm, self.config.stop, self.config.estop, *self.config.poses]
        if len({self.codes[button] for button in buttons}) != len(buttons):
            raise ValueError("Gamepad button aliases resolve to conflicting assignments")
        paths = [self.path_filter] if self.path_filter else sorted(evdev.list_devices())
        permission_error = False
        for path in paths:
            device = None
            try:
                device = evdev.InputDevice(path)
                if self.name_filter and self.name_filter.casefold() not in device.name.casefold():
                    continue
                caps = device.capabilities(absinfo=False)
                keys = set(caps.get(evdev.ecodes.EV_KEY, []))
                axes = set(caps.get(evdev.ecodes.EV_ABS, []))
                required = {self.codes[button] for button in
                            (self.config.deadman, self.config.arm, self.config.stop, self.config.estop)}
                stick = {self.codes[self.config.axis_x], self.codes[self.config.axis_y]}
                hat = {self.codes[self.config.hat_x], self.codes[self.config.hat_y]}
                if required <= keys and (stick <= axes or hat <= axes):
                    self.device, self.axis_codes = device, axes
                    device = None
                    return
            except PermissionError:
                permission_error = True
            except (FileNotFoundError, OSError):
                continue
            finally:
                if device is not None:
                    device.close()
        if permission_error:
            raise RuntimeError("Controller access denied; add your Pi user to the input group and log in again")
        raise RuntimeError("No compatible controller connected; pair your gamepad or check its button mapping")

    @property
    def name(self):
        return self.device.name

    @property
    def path(self):
        return self.device.path

    def snapshot(self):
        # Queries read current kernel state, including after SYN_DROPPED. Reading
        # the event queue also detects a removed Bluetooth device promptly.
        import evdev

        try:
            list(self.device.read())
        except BlockingIOError:
            pass
        active = set(self.device.active_keys())
        buttons = frozenset(symbol for symbol, code in self.codes.items()
                            if symbol.startswith("BTN_") and code in active)

        def axis(symbol):
            code = self.codes[symbol]
            return normalize_axis(self.device.absinfo(code)) if code in self.axis_codes else 0

        stick_x, stick_y = axis(self.config.axis_x), axis(self.config.axis_y)
        hat_x, hat_y = axis(self.config.hat_x), axis(self.config.hat_y)
        return InputState(hat_x if abs(hat_x) > self.config.deadzone else stick_x,
                          hat_y if abs(hat_y) > self.config.deadzone else stick_y, buttons)

    def close(self):
        if self.device is not None:
            self.device.close()
            self.device = None


class Gamepad:
    def __init__(self, robot, config=None, enabled=False, backend=None, path=None, name=None):
        self.enabled = enabled
        self.control = GamepadControl(robot, config or GamepadConfig())
        self.backend = backend or EvdevBackend(self.control.config, path, name)
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.connected = False
        self.name = self.path = None
        self.error = None

    def start(self):
        if self.enabled:
            self.thread = threading.Thread(target=self._run, name="sesame-gamepad", daemon=True)
            self.thread.start()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.backend.open()
                with self.lock:
                    self.connected = True
                    self.name, self.path = self.backend.name, self.backend.path
                    self.error = None
                while not self.stop_event.is_set():
                    state = self.backend.snapshot()
                    with self.lock:
                        self.control.step(state)
                    self.stop_event.wait(0.05)
            except Exception as exc:
                with self.lock:
                    if self.error != str(exc):
                        log.warning("Gamepad: %s", exc)
                    self.error = str(exc)
            finally:
                with self.lock:
                    self.control.disconnect()
                    self.connected = False
                try:
                    self.backend.close()
                except Exception:
                    log.exception("Could not close gamepad input device")
            self.stop_event.wait(1)

    def status(self):
        with self.lock:
            return {"enabled": self.enabled, "connected": self.connected,
                    "name": self.name, "device": self.path,
                    "ready": self.control.ready and self.connected,
                    "deadmanHeld": self.control.deadman_held and self.connected,
                    "mapping": {"deadman": self.control.config.deadman, "arm": self.control.config.arm,
                                "stop": self.control.config.stop, "estop": self.control.config.estop,
                                "poses": dict(self.control.config.poses)},
                    "error": self.error or self.control.error}

    def close(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)


def list_gamepads():
    """Read-only discovery for choosing a stable device path or name filter."""
    import evdev

    result = []
    for path in sorted(evdev.list_devices()):
        device = None
        try:
            device = evdev.InputDevice(path)
            keys = device.capabilities(absinfo=False).get(evdev.ecodes.EV_KEY, [])
            if evdev.ecodes.BTN_GAMEPAD in keys:
                result.append({"path": path, "name": device.name,
                               "buttons": [evdev.ecodes.BTN.get(key, key) for key in keys],
                               "axes": [evdev.ecodes.ABS.get(axis, axis) for axis in
                                        device.capabilities(absinfo=False).get(evdev.ecodes.EV_ABS, [])]})
        except PermissionError:
            result.append({"path": path, "error": "Permission denied; input group membership is required"})
        except OSError:
            continue
        finally:
            if device is not None:
                device.close()
    return result
