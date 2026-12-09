import time
from pathlib import Path
from servo import ServoController

c = ServoController(
    config_file=Path(__file__).parent / "calibration" / "standing_config.json",
    live=True, coordinated=True
)
try:
    input("Lifted, R1 hand-posed at 90 deg. Enter to energize...")
    c.set_angle("R1", 100)
    print("Holding, then deliberately NOT feeding the watchdog...")
    time.sleep(4)
    print("tripped =", c.backend.tripped, " outputs =", c.backend.outputs)
finally:
    try:
        c.close()
    except Exception as e:
        print("close:", e)
