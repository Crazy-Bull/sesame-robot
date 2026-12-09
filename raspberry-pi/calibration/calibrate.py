import json
from pathlib import Path

CONFIG_FILE = Path(__file__).parent / "servo_config.json"

with open(CONFIG_FILE) as f:
    config = json.load(f)

servos = config["servos"]


def save():
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=4)
    print("Configuration saved.")


def status():
    print("\nServo Calibration Status")
    print("-" * 65)

    for name, servo in servos.items():
        print(
            f"{name}: "
            f"GPIO={servo['gpio']}, "
            f"Neutral={servo['neutral_pulse_us']}, "
            f"Offset={servo['offset']}, "
            f"Reverse={servo['reverse']}, "
            f"Calibrated={servo['calibrated']}"
        )


selected = None

print("Sesame Calibration Recorder")
print("Reference angle: 90 degrees")
print("Type help for commands.")

while True:
    try:
        args = input(f"[{selected or 'NONE'}]> ").split()

        if not args:
            continue

        cmd = args[0].lower()

        if cmd == "help":
            print("select R1       Select servo")
            print("neutral 1500    Record neutral pulse")
            print("offset 0        Record offset in degrees")
            print("reverse true    Record rotation direction")
            print("reverse false   Record rotation direction")
            print("status          Show all servo values")
            print("save            Save configuration")
            print("quit            Exit")

        elif cmd == "select":
            name = args[1].upper()

            if name in servos:
                selected = name
                print(f"Selected {selected}")
            else:
                print("Invalid servo")

        elif cmd == "status":
            status()

        elif cmd == "save":
            save()

        elif cmd == "quit":
            save()
            break

        elif selected is None:
            print("Select a servo first.")

        elif cmd == "neutral":
            servos[selected]["neutral_pulse_us"] = int(args[1])
            servos[selected]["calibrated"] = False

        elif cmd == "offset":
            servos[selected]["offset"] = float(args[1])
            servos[selected]["calibrated"] = False

        elif cmd == "reverse":
            value = args[1].lower()

            if value not in ("true", "false"):
                print("Enter true or false.")
                continue

            servos[selected]["reverse"] = value == "true"
            servos[selected]["calibrated"] = False

        else:
            print("Unknown command.")

    except (ValueError, IndexError):
        print("Invalid command or value.")

    except KeyboardInterrupt:
        print("\nExiting.")
        break
