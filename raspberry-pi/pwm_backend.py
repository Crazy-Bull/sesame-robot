import threading
import time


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


class LGPIOBackend(PWMBackend):

    def __init__(self, config):
        super().__init__(config)

        import lgpio

        self.lgpio = lgpio
        self.frequency = config["frequency"]

        self.outputs = {
            servo["gpio"]: 0
            for servo in config["servos"].values()
        }

        self.handle = lgpio.gpiochip_open(
            config["gpiochip"]
        )

        self.claimed = set()

    def set_pulse(self, gpio, pulse_us):

        if self.handle is None:
            raise RuntimeError("Backend closed")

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

        duty = pulse_us * self.frequency / 10000

        self.lgpio.gpio_claim_output(
            self.handle, gpio, 0
        )

        self.claimed.add(gpio)

        try:
            self.lgpio.tx_pwm(
                self.handle,
                gpio,
                self.frequency,
                duty,
                0,
                25
            )

            self.outputs[gpio] = pulse_us

            time.sleep(0.6)

        finally:
            self.disable(gpio)

    def disable(self, gpio):

        if gpio in self.claimed:

            try:
                self.lgpio.gpio_write(
                    self.handle, gpio, 0
                )

            finally:
                self.lgpio.gpio_free(
                    self.handle, gpio
                )

                self.claimed.discard(gpio)

        self.outputs[gpio] = 0

    def close(self):

        if self.handle is None:
            return

        try:
            for gpio in list(self.claimed):
                self.disable(gpio)

        finally:
            self.lgpio.gpiochip_close(self.handle)
            self.handle = None


class CoordinatedPWMBackend(PWMBackend):
    """Continuous multi-channel output via lgpio.tx_servo, with a
    software watchdog that stops all PWM if no valid update/feed arrives."""

    HARD_MIN_US = 500     # tx_servo's valid range
    HARD_MAX_US = 2500

    def __init__(self, config, watchdog_s=1.0):
        super().__init__(config)

        import lgpio

        self.lgpio = lgpio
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
        self.handle = None

        self.watchdog_s = watchdog_s
        self.auto_feed = True   # False: only explicit feed() keeps the watchdog alive
        self.tripped = False
        self._lock = threading.RLock()
        self._last_feed = time.monotonic()
        self._closing = threading.Event()

        handle = lgpio.gpiochip_open(config["gpiochip"])
        if not isinstance(handle, int) or handle < 0:
            raise RuntimeError(f"gpiochip_open failed: {handle}")
        self.handle = handle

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

                if self.handle is None:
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

    def check_result(self, result, operation):

        if result < 0:
            raise RuntimeError(f"{operation} failed: {result}")

        return result

    def set_pulse(self, gpio, pulse_us):

        with self._lock:

            if self.handle is None:
                raise RuntimeError("Backend closed")

            self.validate_pulse(gpio, pulse_us)

            if pulse_us == 0:
                self.disable(gpio)
                return

            if self.tripped:
                raise RuntimeError("Watchdog tripped: call rearm()")

            if gpio not in self.claimed:
                self.check_result(
                    self.lgpio.gpio_claim_output(self.handle, gpio, 0),
                    "Claim output"
                )
                self.claimed.add(gpio)

            self.check_result(
                self.lgpio.tx_servo(
                    self.handle, gpio, int(pulse_us),
                    self.frequency, 0, 0      # cycles=0: continuous
                ),
                "Transmit servo"
            )

            self.outputs[gpio] = int(pulse_us)

            if self.auto_feed:
                self.feed()

    # ---------- shutdown ----------

    def _cancel(self, gpio):
        self.check_result(
            self.lgpio.tx_servo(self.handle, gpio, 0, self.frequency),
            "Cancel servo"
        )

    def _release(self, gpio):
        # outputs[] is zeroed only after Busy confirms the PWM stopped
        busy = self.lgpio.tx_busy(
            self.handle, gpio, self.lgpio.TX_PWM
        )

        if busy != 0:
            raise RuntimeError(f"GPIO {gpio}: cancellation not confirmed")

        self.outputs[gpio] = 0

        try:
            self.check_result(
                self.lgpio.gpio_write(self.handle, gpio, 0), "GPIO write"
            )
        finally:
            self.check_result(
                self.lgpio.gpio_free(self.handle, gpio), "GPIO free"
            )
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

            if self.handle is None:
                return

            try:
                self.disable_all()
            finally:
                try:
                    self.lgpio.gpiochip_close(self.handle)
                finally:
                    self.handle = None
