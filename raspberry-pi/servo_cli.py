
import argparse
from servo import ServoController


def help_menu():

    print("""
Sesame Servo Commands

Live mode: individual finite-duration bench tests.
Multiple-servo commands and center are dry-run only.
---------------------

R1 90
    Set requested angle

00 90
    Use numerical servo ID

R1 90 L1 90
    Set multiple requested angles

us R1 1500
    Specify raw pulse width

us R1 1500 L1 1500
    Specify multiple pulse widths

center
    Set all requested angles to 90 degrees

off R1
    Disable one requested output

off
    Disable all requested outputs

status
    Display servo status

help
    Show this menu

quit
    Exit program
""")


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--live",
        action="store_true",
        help="Enable individual physical bench tests"
    )

    options = parser.parse_args()

    controller = ServoController(live=options.live)

    print("Sesame Raspberry Pi 4 Servo Controller")
    print(
        "Live bench mode"
        if options.live else "Dry-run mode"
    )
    print("Type help for commands.")

    try:

        while True:

            try:

                args = input("> ").strip().split()

                if not args:
                    continue

                cmd = args[0].lower()

                if cmd == "quit":

                    break

                elif cmd == "help":

                    help_menu()

                elif cmd == "status":

                    controller.status()

                elif cmd == "center":

                    controller.center()

                elif cmd == "off":

                    if len(args) == 1:

                        controller.disable_all()

                    elif len(args) == 2:

                        controller.disable(args[1])

                    else:

                        raise ValueError(
                            "Invalid off command"
                        )

                else:

                    raw = cmd == "us"

                    values = args[1:] if raw else args

                    if not values or len(values) % 2:

                        raise ValueError(
                            "Expected servo/value pairs"
                        )

                    commands = []

                    for i in range(0, len(values), 2):

                        name = values[i]

                        value = (
                            int(values[i + 1])
                            if raw
                            else float(values[i + 1])
                        )

                        commands.append((name, value))

                    if raw:

                        controller.set_pulses(commands)

                    else:

                        controller.set_angles(commands)

            except (ValueError, RuntimeError) as error:

                print(f"Error: {error}")

    except (KeyboardInterrupt, EOFError):

        print("\nStopping controller")

    finally:

        controller.close()

        print("Controller closed")


if __name__ == "__main__":
    main()


