import os
import time
import pigpio

PINS = [17, 18, 27, 22, 23, 24, 16, 26]

host = os.environ.get("PIGPIO_ADDR", "127.0.0.1")
port = int(os.environ.get("PIGPIO_PORT", 8888))
pi = pigpio.pi(host, port)
if not pi.connected:
    raise RuntimeError(
        f"Cannot connect to pigpiod at {host}:{port}. "
        f"Start it with: sudo pigpiod -n 127.0.0.1"
    )

claimed = []
errors = []

try:
    for gpio in PINS:
        pi.set_mode(gpio, pigpio.OUTPUT)
        pi.write(gpio, 0)
        claimed.append(gpio)

    for gpio in claimed:
        pi.set_servo_pulsewidth(gpio, 1500)

    time.sleep(0.1)

    for gpio in claimed:
        print(f"GPIO {gpio}: Pulse="
              f"{pi.get_servo_pulsewidth(gpio)} us")

finally:
    try:
        for gpio in claimed:
            try:
                pi.set_servo_pulsewidth(gpio, 0)
            except Exception as error:
                errors.append((gpio, str(error)))

        time.sleep(0.05)

        for gpio in claimed:
            try:
                try:
                    pulse = pi.get_servo_pulsewidth(gpio)
                except pigpio.error as error:
                    if "not in use for servo" in str(error).lower():
                        pulse = 0
                    else:
                        raise
                print(f"GPIO {gpio}: Final Pulse={pulse} us")

                if pulse != 0:
                    raise RuntimeError("Cancellation failed")

                pi.write(gpio, 0)
                pi.set_mode(gpio, pigpio.INPUT)

            except Exception as error:
                errors.append((gpio, str(error)))

    finally:
        pi.stop()

if errors:
    raise RuntimeError(errors)

print("All eight cancellation checks passed.")
