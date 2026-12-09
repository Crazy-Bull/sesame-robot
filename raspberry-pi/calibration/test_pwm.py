
import lgpio
import json
import time
from pathlib import Path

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

chip = lgpio.gpiochip_open(config["gpiochip"])
claimed = False

try:
    lgpio.gpio_claim_output(chip, pin, 0)
    claimed = True

    print(f"Testing {name} on GPIO {pin}")
    print(f"Frequency: {frequency} Hz")
    print(f"Pulse width: {pulse_us} us")
    print(f"Duty cycle: {duty_cycle}%")

    # Original PWM method, limited to 25 cycles.
    lgpio.tx_pwm(
        chip,
        pin,
        frequency,
        duty_cycle,
        0,
        25
    )

    time.sleep(0.6)

except KeyboardInterrupt:
    print("\nTest stopped.")

finally:
    try:
        if claimed:
            try:
                lgpio.gpio_write(chip, pin, 0)
            finally:
                lgpio.gpio_free(chip, pin)
    finally:
        lgpio.gpiochip_close(chip)

    print("GPIO released.")

