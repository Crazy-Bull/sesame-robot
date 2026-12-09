import os
import time
import pigpio

GPIO_PINS = [17, 18, 27, 22, 23, 24, 16, 26]

host = os.environ.get("PIGPIO_ADDR", "127.0.0.1")
port = int(os.environ.get("PIGPIO_PORT", 8888))
pi = pigpio.pi(host, port)
if not pi.connected:
    raise RuntimeError(
        f"Cannot connect to pigpiod at {host}:{port}. "
        f"Start it with: sudo pigpiod -n 127.0.0.1"
    )

claimed = []

try:
    for gpio in GPIO_PINS:
        pi.set_mode(gpio, pigpio.OUTPUT)
        pi.write(gpio, 0)
        claimed.append(gpio)

    for gpio in claimed:
        pi.set_servo_pulsewidth(gpio, 1500)
        print(f"GPIO {gpio}: PWM started (1500 us)")

    time.sleep(0.2)

    for gpio in claimed:
        print(
            f"GPIO {gpio}: "
            f"Pulse={pi.get_servo_pulsewidth(gpio)} us"
        )

    time.sleep(1)

finally:
    for gpio in claimed:
        try:
            pi.set_servo_pulsewidth(gpio, 0)
            pi.write(gpio, 0)
            pi.set_mode(gpio, pigpio.INPUT)
            print(f"GPIO {gpio}: Released")
        except Exception as error:
            print(f"Cleanup error: {error}")

    pi.stop()
