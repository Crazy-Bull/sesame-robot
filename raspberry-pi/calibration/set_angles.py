import json
from pathlib import Path

CONFIG_FILE = Path(__file__).parent / "servo_config.json"

with open(CONFIG_FILE) as f:
    config = json.load(f)

servos = config["servos"]
frequency = config["frequency"]

angles = {name: None for name in servos}


def set_angle(name, angle):
    name = name.upper()

    if name not in servos:
        print("Invalid servo name.")
        return

    if not 0 <= angle <= 180:
        print("Angle must be between 0 and 180.")
        return

    angles[name] = angle

    print(f"{name}: GPIO {servos[name]['gpio']}")
    print(f"Requested angle: {angle} degrees")

    if angle == 90:
        print("Nominal neutral: 1500 us")

    print("Simulation only - no GPIO output.")


def status():
    for name, servo in servos.items():
        print(
            f"{name}: GPIO={servo['gpio']}, "
            f"Angle={angles[name]}, "
            f"Calibrated={servo['calibrated']}"
        )


print("Sesame Servo Angle Controller")
print("Simulation mode")
print("Type help for commands.")

while True:
    try:
        args = input("> ").strip().split()

        if not args:
            continue

        cmd = args[0].lower()

        if cmd == "help":
            print("R1 90     Set individual servo angle")
            print("all 90    Set all servo angles")
            print("center    Set all angles to 90")
            print("status    Show requested angles")
            print("off       Clear requested angles")
            print("quit      Exit")

        elif cmd == "quit":
            break

        elif cmd == "status":
            status()

        elif cmd == "center":
            for name in servos:
                set_angle(name, 90)

        elif cmd == "all":
            angle = float(args[1])

            for name in servos:
                set_angle(name, angle)

        elif cmd == "off":
            for name in servos:
                angles[name] = None

            print("All requested angles cleared.")

        elif cmd.upper() in servos:
            set_angle(cmd.upper(), float(args[1]))

        else:
            print("Unknown command.")

    except (ValueError, IndexError):
        print("Invalid command or angle.")

    except KeyboardInterrupt:
        break

print("Controller closed.")
