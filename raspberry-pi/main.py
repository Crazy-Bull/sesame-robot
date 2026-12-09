
from servo import ServoController
from motion import MotionEngine
from movement_sequences import REST, STAND


def main():

    servo = ServoController()
    motion = MotionEngine(servo)

    print("Sesame Raspberry Pi 4")
    print("Software integration mode")
    print("Commands: rest, stand, stop, status, quit")

    try:

        motion.set_pose(REST)

        while True:

            command = input("> ").strip().lower()

            if command == "rest":

                motion.reset_stop()

                if motion.current_pose is None:
                    motion.set_pose(REST)
                else:
                    motion.move_to(REST, 1000)

            elif command == "stand":

                motion.move_to(STAND, 1000)

            elif command == "stop":

                motion.stop()

            elif command == "status":

                servo.status()

            elif command == "quit":

                break

            else:

                print("Unknown command")

    except (KeyboardInterrupt, EOFError):

        print("\nStopping Sesame")

    finally:

        motion.stop()
        servo.close()


if __name__ == "__main__":
    main()

