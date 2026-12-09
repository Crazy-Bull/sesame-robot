
import sys
from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1])
)

from servo import ServoController


controller = ServoController()

print("Servo Conversion Test")
print("-" * 70)

try:

    for name, servo in controller.servos.items():

        print(
            f"\n{name} | GPIO {servo['gpio']} "
            f"| Reverse: {servo['reverse']}"
        )

        for angle in [0, 45, 80, 90, 100, 135, 180]:

            pulse = controller.angle_to_pulse(
                name,
                angle
            )

            print(
                f"  {angle:3d} deg -> {pulse:4d} us"
            )

        assert controller.angle_to_pulse(
            name, 90
        ) == 1500

        if servo["reverse"]:

            assert controller.angle_to_pulse(
                name, 100
            ) < 1500

        else:

            assert controller.angle_to_pulse(
                name, 100
            ) > 1500

    print("\nAll servo conversion tests passed.")

    print("\nTesting backend communication...")

    controller.set_angle("R1", 90)

    assert controller.backend.outputs[17] == 1500

    controller.set_angle("R3", 100)

    assert controller.backend.outputs[24] == 1389

    controller.disable_all()

    assert all(
        pulse == 0
        for pulse in controller.backend.outputs.values()
    )

    print("Backend communication tests passed.")

finally:

    controller.close()

