import json
import os
import time
from pathlib import Path
import pigpio

CONFIG_FILE = Path(__file__).parent / "servo_config.json"

with open(CONFIG_FILE) as f:
    config = json.load(f)

servos = config["servos"]
frequency = config["frequency"]

print("Available servo channels:")

for name, servo in servos.items():
    print(f"{name}: GPIO {servo['gpio']}")

name = input("Select servo channel: ").strip().upper()

if name not in servos:
    raise ValueError("Invalid servo name")

pin = servos[name]["gpio"]
pulse_us = 1500
duty_cycle = pulse_us * frequency / 10000

host = config.get("pigpio_host", os.environ.get("PIGPIO_ADDR", "127.0.0.1"))
port = int(config.get("pigpio_port", os.environ.get("PIGPIO_PORT", 8888)))
pi = pigpio.pi(host, port)
if not pi.connected:
    raise RuntimeError(
        f"Cannot connect to pigpiod at {host}:{port}. "
        f"Start it with: sudo pigpiod -n 127.0.0.1"
    )

claimed = False

try:
    pi.set_mode(pin, pigpio.OUTPUT)
    pi.write(pin, 0)
    claimed = True

    print(f"Testing {name} on GPIO {pin}")
    print(f"Frequency: {frequency} Hz (pigpio DMA)")
    print(f"Pulse width: {pulse_us} us")
    print(f"Duty cycle: {duty_cycle}%")

    pi.set_servo_pulsewidth(pin, pulse_us)
    time.sleep(0.5)

except KeyboardInterrupt:
    print("\nTest stopped.")

finally:
    try:
        if claimed:
            try:
                pi.set_servo_pulsewidth(pin, 0)
                pi.write(pin, 0)
            finally:
                pi.set_mode(pin, pigpio.INPUT)
    finally:
        pi.stop()

    print("GPIO released.")
