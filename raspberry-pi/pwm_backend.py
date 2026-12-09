import os
import threading
import time


def connect_pigpio(config=None):
    """Connect to the local pigpiod daemon over IPv4 loopback."""
    import pigpio

    cfg = config or {}
    host = cfg.get("pigpio_host", os.environ.get("PIGPIO_ADDR", "127.0.0.1"))
    port = int(cfg.get("pigpio_port", os.environ.get("PIGPIO_PORT", 8888)))

    pi = pigpio.pi(host, port)
    if not pi.connected:
        try:
            pi.stop()
        except Exception:
            pass
        raise RuntimeError(
            f"Cannot connect to pigpiod at {host}:{port}. "
            f"Start it on the Pi with: sudo pigpiod -n 127.0.0.1"
        )

    return pigpio, pi


class PWMBackend:

    def __init__(self, config):
        self.config = config

    def set_pulse(self, gpio, pulse_us):
        raise NotImplementedError

    def disable(self, gpio):
        raise NotImplementedError

    def disable_all(self):
        errors = []

        for gpio in list(getattr(self, "outputs", {})):
            try:
                self.disable(gpio)
            except Exception as error:
                errors.append((gpio, str(error)))

        if errors:
            raise RuntimeError(f"GPIO shutdown failures: {errors}")

    def close(self):
        raise NotImplementedError


class DryRunBackend(PWMBackend):

    def __init__(self, config):
        super().__init__(config)

        self.outputs = {
            servo["gpio"]: 0
            for servo in config["servos"].values()
        }

    def set_pulse(self, gpio, pulse_us):
        if gpio not in self.outputs:
            raise ValueError("Unknown GPIO")

        self.outputs[gpio] = pulse_us

    def disable(self, gpio):
        self.outputs[gpio] = 0

    def close(self):
        for gpio in self.outputs:
            self.outputs[gpio] = 0


class PigpioBackend(PWMBackend):
    """Single-channel finite-duration bench test output via pigpio DMA."""

    def __init__(self, config):
        super().__init__(config)

        self.pigpio, self.pi = connect_pigpio(config)
        self.frequency = config["frequency"]

        self.outputs = {
            servo["gpio"]: 0
            for servo in config["servos"].values()
        }

        self.claimed = set()

    def set_pulse(self, gpio, pulse_us):

        if self.pi is None or not self.pi.connected:
            raise RuntimeError("Backend closed or disconnected from pigpiod")

        if gpio not in self.outputs:
            raise ValueError("Unknown GPIO")

        if pulse_us == 0:
            self.disable(gpio)
            return

        # Previously tested bench positions only.
        if not 1500 <= pulse_us <= 1700:
            raise ValueError(
                "Outside verified bench-test range"
            )

        if self.claimed:
            raise RuntimeError(
                "Another channel is active"
            )

        self.pi.set_mode(gpio, self.pigpio.OUTPUT)
        self.pi.write(gpio, 0)
        self.claimed.add(gpio)

        try:
            self.pi.set_servo_pulsewidth(gpio, int(pulse_us))
            self.outputs[gpio] = int(pulse_us)
            time.sleep(0.5)
        finally:
            self.disable(gpio)

    def disable(self, gpio):

        if gpio in self.claimed:
            try:
                if self.pi is not None and self.pi.connected:
                    self.pi.set_servo_pulsewidth(gpio, 0)
                    self.pi.write(gpio, 0)
                    self.pi.set_mode(gpio, self.pigpio.INPUT)
            finally:
                self.claimed.discard(gpio)

        self.outputs[gpio] = 0

    def close(self):

        if self.pi is None:
            return

        try:
            for gpio in list(self.claimed):
                self.disable(gpio)
        finally:
            try:
                self.pi.stop()
            finally:
                self.pi = None


class CoordinatedPWMBackend(PWMBackend):
    """Continuous multi-channel hardware-DMA servo output via pigpio, with a
    software watchdog that stops all PWM if no valid update/feed arrives."""

    HARD_MIN_US = 500     # pigpio.set_servo_pulsewidth valid range
    HARD_MAX_US = 2500

    def __init__(self, config, watchdog_s=1.0):
        super().__init__(config)

        self.pigpio, self.pi = connect_pigpio(config)
        self.frequency = config["frequency"]

        self.outputs = {
            servo["gpio"]: 0
            for servo in config["servos"].values()
        }

        self.limits = {
            servo["gpio"]: (
                max(self.HARD_MIN_US,
                    servo.get("min_pulse", servo.get("min_pulse_us", 500))),
                min(self.HARD_MAX_US,
                    servo.get("max_pulse", servo.get("max_pulse_us", 2500))),
            )
            for servo in config["servos"].values()
        }

        self.claimed = set()

        self.watchdog_s = watchdog_s
        self.auto_feed = True   # False: only explicit feed() keeps the watchdog alive
        self.tripped = False
        self._lock = threading.RLock()
        self._last_feed = time.monotonic()
        self._closing = threading.Event()

        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    # ---------- watchdog ----------

    def feed(self):
        """Call only when updates/controller input are valid."""
        self._last_feed = time.monotonic()

    def rearm(self):
        with self._lock:
            if self.claimed:
                raise RuntimeError("Cannot rearm: channels still active")
            self.tripped = False
            self._last_feed = time.monotonic()

    def _watch(self):
        last_report = 0.0

        while not self._closing.wait(0.1):
            with self._lock:

                if self.pi is None:
                    return

                stale = time.monotonic() - self._last_feed > self.watchdog_s

                if self.claimed and (stale or self.tripped):

                    if not self.tripped:
                        print("WATCHDOG: no valid heartbeat, stopping PWM")

                    self.tripped = True

                    try:
                        self.disable_all()
                    except Exception as error:
                        now = time.monotonic()
                        if now - last_report > 1.0:
                            print(f"WATCHDOG shutdown error (retrying): {error}")
                            last_report = now

    # ---------- output ----------

    def validate_pulse(self, gpio, pulse_us):

        if gpio not in self.outputs:
            raise ValueError(f"Unknown GPIO {gpio}")

        if pulse_us == 0:
            return

        low, high = self.limits[gpio]

        if not low <= pulse_us <= high:
            raise ValueError(
                f"GPIO {gpio}: {pulse_us} us outside {low}-{high}"
            )

    def _ensure_connected(self):
        if self.pi is None or not self.pi.connected:
            raise RuntimeError("Backend closed or disconnected from pigpiod")

    def set_pulse(self, gpio, pulse_us):

        with self._lock:

            self._ensure_connected()
            self.validate_pulse(gpio, pulse_us)

            if pulse_us == 0:
                self.disable(gpio)
                return

            if self.tripped:
                raise RuntimeError("Watchdog tripped: call rearm()")

            if gpio not in self.claimed:
                self.pi.set_mode(gpio, self.pigpio.OUTPUT)
                self.pi.write(gpio, 0)
                self.claimed.add(gpio)

            self.pi.set_servo_pulsewidth(gpio, int(pulse_us))
            self.outputs[gpio] = int(pulse_us)

            if self.auto_feed:
                self.feed()

    # ---------- shutdown ----------

    def _cancel(self, gpio):
        self._ensure_connected()
        self.pi.set_servo_pulsewidth(gpio, 0)

    def _release(self, gpio):
        # outputs[] is zeroed only after pigpiod confirms pulsewidth is 0
        # (pigpio raises "GPIO is not in use for servo pulses" once stopped)
        self._ensure_connected()
        try:
            pulse = self.pi.get_servo_pulsewidth(gpio)
        except self.pigpio.error as error:
            if "not in use for servo" in str(error).lower():
                pulse = 0
            else:
                raise

        if pulse != 0:
            raise RuntimeError(
                f"GPIO {gpio}: cancellation not confirmed ({pulse} us)"
            )

        self.outputs[gpio] = 0

        try:
            self.pi.write(gpio, 0)
        finally:
            self.pi.set_mode(gpio, self.pigpio.INPUT)
            self.claimed.discard(gpio)

    def disable(self, gpio):

        with self._lock:

            if gpio not in self.claimed:
                self.outputs[gpio] = 0
                return

            self._cancel(gpio)
            time.sleep(0.05)
            self._release(gpio)

    def disable_all(self):
        """Cancel every channel, wait once, then confirm each one."""

        with self._lock:

            errors = []

            for gpio in list(self.claimed):
                try:
                    self._cancel(gpio)
                except Exception as error:
                    errors.append((gpio, f"cancel: {error}"))

            time.sleep(0.05)

            for gpio in list(self.claimed):
                try:
                    self._release(gpio)
                except Exception as error:
                    errors.append((gpio, f"release: {error}"))

            if errors:
                raise RuntimeError(f"GPIO shutdown failures: {errors}")

    def close(self):

        # Stop the watchdog first so it can't race the GPIO release.
        self._closing.set()

        if (self._thread.is_alive()
                and threading.current_thread() is not self._thread):
            self._thread.join(timeout=2.0)
            if self._thread.is_alive():
                print("WARNING: watchdog thread did not exit")

        with self._lock:

            if self.pi is None:
                return

            try:
                self.disable_all()
            finally:
                try:
                    self.pi.stop()
                finally:
                    self.pi = None
