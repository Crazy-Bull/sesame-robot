import json
import lgpio
import time
from pathlib import Path

with open(Path(__file__).parent / "servo_config.json") as f:
    config = json.load(f)

servos = config["servos"]
frequency = config["frequency"]
chip = lgpio.gpiochip_open(config["gpiochip"])
pin = None
selected = None

def off():
    global pin
    if pin is not None:
        lgpio.tx_pwm(chip, pin, 0, 0)
        lgpio.gpio_write(chip, pin, 0)
        lgpio.gpio_free(chip, pin)
        pin = None

try:
    while True:
        args = input(f"[{selected or 'NONE'}]> ").split()
        if not args:
            continue
        cmd = args[0].lower()

        if cmd == "quit":
            break
        elif cmd == "off":
            off()
            selected = None
        elif cmd == "select":
            name = args[1].upper() if len(args) > 1 else ""
            if name not in servos:
                print("Invalid servo")
                continue
            off()
            selected = name
            new_pin = servos[name]["gpio"]
            lgpio.gpio_claim_output(chip, new_pin, 0)
            pin = new_pin
            print(f"Selected {name}: GPIO {pin}")
        elif cmd in ("pulse", "center"):
            if pin is None:
                print("Select a servo first")
                continue
            try:
                pulse = 1500 if cmd == "center" else int(args[1])
            except (ValueError, IndexError):
                print("Invalid pulse")
                continue
            if not 1250 <= pulse <= 1750:
                print("Outside initial bench-test range")
                continue
            duty = pulse * frequency / 10000
            try:
                lgpio.tx_pwm(chip, pin, frequency, duty)
                print(f"{selected}: {pulse} us")
                time.sleep(1)
            finally:
                lgpio.tx_pwm(chip, pin, 0, 0)
                lgpio.gpio_write(chip, pin, 0)
        else:
            print("Commands: select, pulse, center, off, quit")
except KeyboardInterrupt:
    pass
finally:
    off()
    lgpio.gpiochip_close(chip)
