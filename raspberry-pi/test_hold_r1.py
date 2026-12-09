import time
from pathlib import Path
from servo import ServoController


def hold(c, seconds):
    """Wait while feeding the watchdog (it trips after 1 s without updates)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        c.feed()
        time.sleep(0.1)


c = ServoController(
    config_file=Path(__file__).parent / "calibration" / "standing_config.json",
    live=True, coordinated=True
)
try:
    input("Robot lifted, R1 hand-posed at 90 deg. Enter to energize...")
    c.set_angle("R1", 90);  hold(c, 2)
    c.set_angle("R1", 105); hold(c, 3)    # R1 range is 90-135
    c.set_angle("R1", 90);  hold(c, 2)
    c.status()
finally:
    c.close()
