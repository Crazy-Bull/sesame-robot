
"""
Original Sesame movement definitions.

Angles use the original firmware's coordinate
system and have not been mechanically validated
on the Raspberry Pi version.
"""

SERVO_ORDER = (
    "R1", "R2", "L1", "L2",
    "R4", "R3", "L3", "L4"
)


REST = {
    "R1": 90,
    "R2": 90,
    "L1": 90,
    "L2": 90,
    "R4": 90,
    "R3": 90,
    "L3": 90,
    "L4": 90
}


STAND = {
    "R1": 135,
    "R2": 45,
    "L1": 45,
    "L2": 135,
    "R4": 0,
    "R3": 180,
    "L3": 0,
    "L4": 180
}


POSES = {
    "rest": REST,
    "stand": STAND
}


def get_pose(name):

    name = name.lower()

    if name not in POSES:
        raise ValueError(f"Unknown pose: {name}")

    return POSES[name].copy()


def list_poses():

    return list(POSES.keys())


if __name__ == "__main__":

    for name, pose in POSES.items():

        print(f"\n{name.upper()}")

        for servo, angle in pose.items():

            print(f"{servo}: {angle} degrees")

