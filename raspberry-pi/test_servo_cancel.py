import os
import time
import pigpio

gpio = 17
host = os.environ.get("PIGPIO_ADDR", "127.0.0.1")
port = int(os.environ.get("PIGPIO_PORT", 8888))
pi = pigpio.pi(host, port)
if not pi.connected:
    raise RuntimeError(
        f"Cannot connect to pigpiod at {host}:{port}. "
        f"Start it with: sudo pigpiod -n 127.0.0.1"
    )

try:
    pi.set_mode(gpio, pigpio.OUTPUT)
    pi.write(gpio, 0)

    pi.set_servo_pulsewidth(gpio, 1500)
    time.sleep(0.1)

    print("Before cancellation:",
          pi.get_servo_pulsewidth(gpio))

    pi.set_servo_pulsewidth(gpio, 0)
    time.sleep(0.05)

    try:
        pulse = pi.get_servo_pulsewidth(gpio)
    except pigpio.error as error:
        if "not in use for servo" in str(error).lower():
            pulse = 0
        else:
            raise

    print("After cancellation:", pulse)

    if pulse != 0:
        raise RuntimeError("Cancellation failed")

    pi.write(gpio, 0)
    pi.set_mode(gpio, pigpio.INPUT)

    print("Cancellation API test passed")

finally:
    pi.stop()
