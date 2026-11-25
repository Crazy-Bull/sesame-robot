"""Command line entry point. Simulation is the default; hardware is explicit."""
import argparse
import json
import logging
import signal
import sys
import time

from .config import Config, SERVO_NAMES, number
from .drivers import PigpioServos, SimulatedServos
from .faces import Faces
from .robot import Robot


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="Sesame Robot for Raspberry Pi 4")
    parser.add_argument("--config", help="Path to servo calibration JSON")
    parser.add_argument("--hardware", action="store_true", help="Use local pigpiod instead of simulation")
    parser.add_argument("--verbose", action="store_true")
    sub = parser.add_subparsers(dest="action", required=True)
    serve = sub.add_parser("serve", help="Start browser controls and JSON API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--camera", action="store_true", help="Enable Pi Camera (test pattern in simulation)")
    serve.add_argument("--camera-width", type=int, default=640)
    serve.add_argument("--camera-height", type=int, default=480)
    serve.add_argument("--camera-fps", type=int, default=15)
    serve.add_argument("--camera-index", type=int, default=0)
    serve.add_argument("--gamepad", action="store_true", help="Enable a gamepad paired with this Pi")
    serve.add_argument("--gamepad-device", help="Linux input device path; default auto-detect")
    serve.add_argument("--gamepad-name", help="Match a substring of the gamepad's Linux name")
    serve.add_argument("--gamepad-config", help="Custom gamepad button/axis mapping JSON")
    sub.add_parser("gamepads", help="List gamepad devices without touching servos")
    calibrate = sub.add_parser("calibrate", help="Move only one servo, then release it")
    calibrate.add_argument("servo", choices=SERVO_NAMES)
    calibrate.add_argument("angle", type=float, help="Logical angle, 0 to 180")
    calibrate.add_argument("--seconds", type=float, default=2)
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    driver = None
    robot = None
    server = None
    camera = None
    gamepad = None
    try:
        if args.action == "gamepads":
            from .gamepad import list_gamepads

            print(json.dumps(list_gamepads(), indent=2))
            return 0
        config = Config.load(args.config)
        if args.action == "calibrate":
            servo = config.servos[SERVO_NAMES.index(args.servo)]
            angle, pulse, limited = servo.target(args.angle)
            number(args.seconds, "seconds", 0.1, 5)
            driver = PigpioServos([servo.gpio]) if args.hardware else SimulatedServos()
            print(f"{'HARDWARE' if args.hardware else 'SIMULATION'}: {args.servo}, "
                  f"BCM GPIO {servo.gpio}, physical angle {angle:g}, {pulse} us"
                  + (" (limited by calibration)" if limited else ""), flush=True)
            try:
                driver.write(servo.gpio, pulse)
                time.sleep(args.seconds)
            finally:
                driver.release([servo.gpio])
            return
        if not 1 <= args.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        from .camera import Camera
        from .gamepad import Gamepad, GamepadConfig

        # Validate optional settings before initializing GPIO.
        camera = Camera(args.camera, not args.hardware, args.camera_width, args.camera_height,
                        args.camera_fps, args.camera_index)
        gamepad_config = GamepadConfig.load(args.gamepad_config)
        driver = PigpioServos([s.gpio for s in config.servos]) if args.hardware else SimulatedServos()
        robot = Robot(config, driver, Faces(), simulation=not args.hardware)
        gamepad = Gamepad(robot, gamepad_config, args.gamepad, path=args.gamepad_device, name=args.gamepad_name)
        camera.start()
        gamepad.start()
        from waitress import create_server
        from .web import create_app

        server = create_server(create_app(robot, camera, gamepad), host=args.host, port=args.port, threads=8,
                               outbuf_high_watermark=256 * 1024, outbuf_overflow=1024 * 1024)
        logging.info("%s at http://%s:%s; outputs %s",
                     "Hardware" if args.hardware else "Simulation", args.host, args.port,
                     "disarmed" if args.hardware else "simulated")
        server.run()
    except KeyboardInterrupt:
        pass
    except (ValueError, RuntimeError, ImportError, OSError) as exc:
        print("Error: " + str(exc), file=sys.stderr)
        return 1
    finally:
        # Stop inputs before shutting down the robot. Continue cleanup even when
        # an optional peripheral fails so GPIO outputs are always released.
        for resource in (gamepad, robot if robot is not None else driver, camera, server):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    logging.exception("Error closing %s", type(resource).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
