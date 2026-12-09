import json
import os
import time
from pathlib import Path
import pigpio

with open(Path(__file__).parent / "servo_config.json") as f:
    config = json.load(f)

servos = config["servos"]
host = config.get("pigpio_host", os.environ.get("PIGPIO_ADDR", "127.0.0.1"))
port = int(config.get("pigpio_port", os.environ.get("PIGPIO_PORT", 8888)))
pi = pigpio.pi(host, port)
if not pi.connected:
    raise RuntimeError(
        f"Cannot connect to pigpiod at {host}:{port}. "
        f"Start it with: sudo pigpiod -n 127.0.0.1"
    )

pin = None
selected = None


def off():
    global pin
    if pin is not None:
        pi.set_servo_pulsewidth(pin, 0)
        pi.write(pin, 0)
        pi.set_mode(pin, pigpio.INPUT)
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
            pi.set_mode(new_pin, pigpio.OUTPUT)
            pi.write(new_pin, 0)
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
            try:
                pi.set_servo_pulsewidth(pin, pulse)
                print(f"{selected}: {pulse} us")
                time.sleep(1)
            finally:
                pi.set_servo_pulsewidth(pin, 0)
                pi.write(pin, 0)
        else:
            print("Commands: select, pulse, center, off, quit")
except KeyboardInterrupt:
    pass
finally:
    off()
    pi.stop()
