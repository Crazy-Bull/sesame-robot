import json
import math
from pathlib import Path
from pwm_backend import (
    DryRunBackend,
    PigpioBackend,
    CoordinatedPWMBackend
)


SERVO_IDS = [
    "R1", "R2", "L1", "L2",
    "R4", "R3", "L3", "L4"
]

CONFIG_FILE = (
    Path(__file__).parent
    / "calibration"
    / "servo_config.json"
)


class ServoController:

    def __init__(self, config_file=CONFIG_FILE,
                 live=False, coordinated=False):

        if coordinated and not live:
            raise ValueError(
                "Coordinated mode requires explicit live selection"
            )

        with open(config_file) as f:
            self.config = json.load(f)

        self.servos = self.config["servos"]
        self.frequency = self.config["frequency"]
        self.reference = self.config["reference_angle"]

        self.angles = {
            name: None for name in self.servos
        }

        self.pulses = {
            name: 0 for name in self.servos
        }

        self.live = live
        self.coordinated = coordinated

        if live and coordinated:
            self.mode = "COORDINATED"
            self.backend = CoordinatedPWMBackend(self.config)
        elif live:
            self.mode = "LIVE BENCH"
            self.backend = PigpioBackend(self.config)
        else:
            self.mode = "DRY RUN"
            self.backend = DryRunBackend(self.config)

    def resolve_name(self, name):

        name = str(name).upper()

        if name in self.servos:
            return name

        if name in [f"{i:02d}" for i in range(8)]:
            return SERVO_IDS[int(name)]

        raise ValueError(f"Unknown servo: {name}")

    def angle_to_pulse(self, name, angle):

        name = self.resolve_name(name)
        servo = self.servos[name]

        angle = float(angle)

        if not math.isfinite(angle):
            raise ValueError("Invalid angle")

        if not 0 <= angle <= 180:
            raise ValueError("Angle must be 0..180")

        if not servo["calibrated"]:
            raise ValueError(f"{name} is not calibrated")

        if servo["reverse"] is None:
            raise ValueError(f"{name} direction unknown")

        min_angle = servo.get("min_angle")
        max_angle = servo.get("max_angle")

        if min_angle is not None and angle < min_angle:
            raise ValueError(f"{name}: Below minimum angle")

        if max_angle is not None and angle > max_angle:
            raise ValueError(f"{name}: Above maximum angle")

        offset = servo.get("offset", 0)
        neutral = servo["neutral_pulse_us"]

        delta = angle + offset - self.reference

        if servo["reverse"]:
            delta = -delta

        pulse = round(
            neutral + delta * 2000 / 180
        )

        min_pulse = servo.get("min_pulse", servo.get("min_pulse_us", 500))
        max_pulse = servo.get("max_pulse", servo.get("max_pulse_us", 2500))

        if not min_pulse <= pulse <= max_pulse:
            raise ValueError(
                f"{name}: Pulse outside configured limits"
            )

        return pulse

    def pulse_to_duty(self, pulse):

        return pulse * self.frequency / 10000

    def set_angle(self, name, angle):

        self.set_angles([(name, angle)])

    def set_angles(self, commands):

        commands = list(commands)

        if self.live and not self.coordinated and len(commands) != 1:
            raise ValueError(
                "Live bench mode supports one servo at a time"
            )

        validated = {}

        for name, angle in commands:

            name = self.resolve_name(name)

            if name in validated:
                raise ValueError(
                    f"Duplicate servo: {name}"
                )

            pulse = self.angle_to_pulse(name, angle)

            validated[name] = (
                float(angle),
                pulse
            )

        try:
            for name, (angle, pulse) in validated.items():

                gpio = self.servos[name]["gpio"]

                self.backend.set_pulse(gpio, pulse)

                self.angles[name] = angle
                self.pulses[name] = pulse

                if not self.coordinated:
                    self.report(name)

        except BaseException:
            try:
                self.disable_all()
            except Exception as error:
                print(f"Emergency shutdown error: {error}")
            raise

    def set_pulse(self, name, pulse):

        self.set_pulses([(name, pulse)])

    def set_pulses(self, commands):

        commands = list(commands)

        if self.live and not self.coordinated and len(commands) != 1:
            raise ValueError(
                "Live bench mode supports one servo at a time"
            )

        validated = {}

        for name, pulse in commands:

            name = self.resolve_name(name)
            pulse = int(pulse)

            if name in validated:
                raise ValueError(
                    f"Duplicate servo: {name}"
                )

            servo = self.servos[name]

            if not (
                servo.get("min_pulse", servo.get("min_pulse_us", 500))
                <= pulse
                <= servo.get("max_pulse", servo.get("max_pulse_us", 2500))
            ):
                raise ValueError(
                    f"{name}: Pulse outside limits"
                )

            validated[name] = pulse

        try:
            for name, pulse in validated.items():

                gpio = self.servos[name]["gpio"]

                self.backend.set_pulse(gpio, pulse)

                self.angles[name] = None
                self.pulses[name] = pulse

                if not self.coordinated:
                    self.report(name)

        except BaseException:
            try:
                self.disable_all()
            except Exception as error:
                print(f"Emergency shutdown error: {error}")
            raise

    def get_angle(self, name):

        name = self.resolve_name(name)

        return self.angles[name]

    def feed(self):
        """Watchdog keep-alive. No-op for backends without a watchdog."""
        feed = getattr(self.backend, "feed", None)
        if feed:
            feed()

    def report(self, name):

        servo = self.servos[name]
        pulse = self.pulses[name]
        duty = self.pulse_to_duty(pulse)

        print(
            f"{name} GPIO {servo['gpio']}: "
            f"angle={self.angles[name]}, "
            f"pulse={pulse} us, "
            f"duty={duty:.2f}% "
            f"[{self.mode}]"
        )

    def center(self):

        self.set_angles([
            (name, self.reference)
            for name in SERVO_IDS
        ])

    def disable(self, name):

        name = self.resolve_name(name)
        gpio = self.servos[name]["gpio"]

        self.backend.disable(gpio)

        self.angles[name] = None
        self.pulses[name] = 0

        print(f"{name}: OFF")

    def disable_all(self):

        failure = None

        try:
            self.backend.disable_all()
        except Exception as error:
            failure = error
            print(f"SHUTDOWN FAILED: {error}")

        for name, servo in self.servos.items():
            active = self.backend.outputs.get(servo["gpio"], 0)

            if active == 0:
                self.angles[name] = None
                self.pulses[name] = 0
            else:
                print(f"{name}: STILL ACTIVE at {active} us")

        if failure is not None:
            raise RuntimeError(f"Servo shutdown failures: {failure}")

        if self.live:
            print("All PWM outputs stopped. "
                  "The 5 V servo supply remains energized.")
        else:
            print("Dry run: simulated outputs cleared.")

    def status(self):

        print("\nServo Status")
        print("Mode:", self.mode)
        print("-" * 85)

        for index, name in enumerate(SERVO_IDS):

            servo = self.servos[name]

            print(
                f"{index:02d} {name} "
                f"GPIO={servo['gpio']:2d} "
                f"Angle={str(self.angles[name]):>6} "
                f"LastPulse={self.pulses[name]:4d} us "
                f"ActivePulse={self.backend.outputs[servo['gpio']]:4d} us "
                f"Reverse={servo['reverse']} "
                f"Calibrated={servo['calibrated']} "
                f"Limits={servo.get('limits_verified', False)}"
            )

    def close(self):

        try:
            self.disable_all()

        finally:
            self.backend.close()
