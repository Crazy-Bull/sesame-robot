import argparse
import json
import math
import select
import signal
import sys
from pathlib import Path

from servo import ServoController, SERVO_IDS
from standing_controller import StandingController
from movement_sequences import STAND

ROOT = Path(__file__).parent
MOTIONS_FILE = ROOT / "assets" / "motions.json"
CONFIG = ROOT / "calibration" / "standing_config.json"


def load_pose(name):
    motions = json.loads(MOTIONS_FILE.read_text())
    pose = {}

    for event in motions[name]["intro"]:
        if event[0] == "servo":
            index, angle = event[1:]
            pose[SERVO_IDS[index]] = angle

    if set(pose) != set(SERVO_IDS):
        raise ValueError("Incomplete pose")

    return pose


def preview(controller, pose):
    ready = True

    print("Sesame Standing Pose")
    print("-" * 75)

    for name in SERVO_IDS:
        angle = pose[name]
        servo = controller.servos[name]
        pulse = controller.angle_to_pulse(name, angle)
        verified = servo.get("limits_verified", False)
        ready = ready and verified

        print(
            f"{name:3s} GPIO={servo['gpio']:2d} "
            f"Angle={angle:3d} Pulse={pulse:4d} us "
            f"Limits verified={verified}"
        )

    print("-" * 75)
    print("Joint limit flags verified." if ready
          else "Standing blocked: joint limits unverified.")

    return ready


def on_signal(*_):
    # Raise in the main thread so the finally blocks stop motor output.
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true",
                        help="Request physical standing")
    parser.add_argument("--duration", type=float, default=3.0)
    args = parser.parse_args()

    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("Duration must be finite and positive")

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)

    pose = load_pose("stand")

    # Dry-run preview always runs first
    preview_controller = ServoController(config_file=CONFIG)
    try:
        ready = preview(preview_controller, pose)
    finally:
        preview_controller.close()

    if not args.live:
        print("No physical outputs activated.")
        return

    if not ready:
        raise SystemExit("Refusing live run: joint limits unverified.")

    if {k: float(v) for k, v in pose.items()} != \
       {k: float(v) for k, v in STAND.items()}:
        raise SystemExit(
            "motions.json stand pose differs from movement_sequences.STAND"
        )

    print("\nLIVE checklist:")
    print(" - robot lifted, feet off the ground")
    print(" - every joint hand-posed to REST (90 deg); first pulse snaps there")
    print(" - servo supply on, supervisor's hand on its disconnect "
          "(the only true power cut)")

    if input("Type YES to energize: ").strip() != "YES":
        print("Aborted.")
        return

    controller = ServoController(
        config_file=CONFIG, live=True, coordinated=True
    )
    standing = StandingController(controller)

    try:
        standing.stand(duration_ms=int(args.duration * 1000))
        controller.status()

        print("Holding STAND. Support the body, then press Enter to stop "
              "PWM (the 5 V supply stays on).")

        while True:
            controller.feed()

            if controller.backend.tripped:
                raise RuntimeError("Watchdog tripped during hold")

            ready_fds, _, _ = select.select([sys.stdin], [], [], 0.2)
            if ready_fds:
                sys.stdin.readline()
                break

    except KeyboardInterrupt:
        print("\nInterrupted: stopping PWM")

    finally:
        standing.close()


if __name__ == "__main__":
    main()
