import json
from pathlib import Path
from servo import ServoController, SERVO_IDS

ROOT = Path(__file__).parent

motions = json.loads(
    (ROOT / "assets/motions.json").read_text()
)

standing = json.loads(
    (ROOT / "calibration/standing_config.json").read_text()
)["servos"]

controller = ServoController(live=False)

stats = {name: [] for name in SERVO_IDS}
errors = []
warnings = []

print("SESAME MOVEMENT VALIDATION")
print("Software only - no physical outputs")
print("=" * 65)

try:
    for movement, sections in motions.items():
        count = 0
        failures = 0

        for section in ("intro", "loop"):
            for event in sections.get(section, []):
                if event[0] != "servo":
                    continue

                count += 1

                try:
                    index, angle = event[1:]

                    if not isinstance(index, int):
                        raise ValueError("Invalid servo index")

                    if not 0 <= index < len(SERVO_IDS):
                        raise ValueError("Invalid servo index")

                    name = SERVO_IDS[index]

                    pulse = controller.angle_to_pulse(
                        name, angle
                    )

                    stats[name].append((angle, pulse))

                    low = standing[name]["min_angle"]
                    high = standing[name]["max_angle"]

                    if not low <= angle <= high:
                        warnings.append(
                            f"{movement}/{section}: "
                            f"{name} angle {angle} outside "
                            f"proposed range {low}..{high}"
                        )

                except Exception as error:
                    failures += 1
                    errors.append(
                        f"{movement}/{section}: "
                        f"{event}: {error}"
                    )

        print(
            f"{movement:12s} "
            f"Commands={count:3d} "
            f"Errors={failures}"
        )

    print("\nSERVO RANGE SUMMARY")
    print("=" * 65)

    for name, values in stats.items():
        if not values:
            continue

        angles = [v[0] for v in values]
        pulses = [v[1] for v in values]

        print(
            f"{name}: "
            f"Angle={min(angles)}..{max(angles)} deg, "
            f"Pulse={min(pulses)}..{max(pulses)} us, "
            f"Verified={standing[name]['limits_verified']}"
        )

    print("\nVALIDATION ERRORS:", len(errors))

    for error in errors:
        print(error)

    print("\nPROPOSED LIMIT WARNINGS:", len(warnings))

    for warning in warnings[:20]:
        print(warning)

    if len(warnings) > 20:
        print("Additional warnings omitted.")

    print("\nSoftware validation complete.")
    print("Physical joint limits remain unverified.")

finally:
    controller.close()
