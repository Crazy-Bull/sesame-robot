#!/usr/bin/env python3
"""Jog one joint to find its safe range. Robot lifted, supervisor present."""
import json, math, select, shutil, sys, time
from pathlib import Path

from servo import ServoController, SERVO_IDS
from movement_sequences import STAND

ROOT = Path(__file__).parent
FILES = [ROOT / "calibration" / "standing_config.json",
         ROOT / "calibration" / "servo_config.json"]
CONFIG = FILES[0]

HELP = """Commands:
  -  /  +        step down / up by the current step (default 5 deg)
  step N         set step size (max 10)
  g N            go to angle N (max 10 deg from here)
  home           back to 90
  lo / hi        record the current angle as the lowest / highest safe angle
  q              finish (offers to save if both lo and hi are set)"""


def ask(c, prompt):
    print(prompt, end="", flush=True)
    while True:
        c.feed()
        if c.backend.tripped:
            raise RuntimeError("Watchdog tripped")
        ready, _, _ = select.select([sys.stdin], [], [], 0.2)
        if ready:
            return sys.stdin.readline().strip()


def ramp(c, name, a0, a1, deg_per_s=15):
    steps = max(1, int(abs(a1 - a0) / 0.5))
    dt = abs(a1 - a0) / deg_per_s / steps
    for i in range(1, steps + 1):
        c.set_angle(name, a0 + (a1 - a0) * i / steps)
        c.feed()
        time.sleep(dt)


def save(name, lo, hi):
    bk = ROOT / "backups" / f"pre_jog_{name}_{time.strftime('%Y%m%d_%H%M%S')}"
    bk.mkdir(parents=True)
    for p in FILES:
        if not p.exists():
            continue
        shutil.copy2(p, bk / p.name)
        cfg = json.loads(p.read_text())
        s = cfg["servos"][name]
        s["min_angle"], s["max_angle"] = lo, hi
        s["limits_verified"] = True
        p.write_text(json.dumps(cfg, indent=4) + "\n")
        print("updated", p)
    print("backup:", bk)


def main():
    if len(sys.argv) != 2 or sys.argv[1].upper() not in SERVO_IDS:
        sys.exit("usage: python3 jog.py R4    (one of: " + " ".join(SERVO_IDS) + ")")
    name = sys.argv[1].upper()

    print(f"Jogging {name}. Checklist:")
    print(" - robot lifted, feet off the ground")
    print(f" - {name} hand-posed to 90 deg (neutral)")
    print(" - servo supply on, supervisor's hand on its disconnect")
    print(" - stop at the first buzz, contact, or strain, and step back")
    if input("Type YES to energize: ").strip() != "YES":
        print("Aborted.")
        return

    c = ServoController(config_file=CONFIG, live=True, coordinated=True)
    c.servos[name]["min_angle"] = 0       # in memory only, for exploring
    c.servos[name]["max_angle"] = 180

    pos, step, lo, hi = 90.0, 5.0, None, None

    try:
        c.set_angle(name, pos)
        print(HELP)

        while True:
            parts = ask(c, f"{name} at {pos:g} deg > ").lower().split()
            if not parts:
                continue
            k = parts[0]

            try:
                if k in ("q", "quit"):
                    break
                elif k == "-":
                    target = pos - step
                elif k == "+":
                    target = pos + step
                elif k == "home":
                    target = 90.0
                elif k == "g" and len(parts) == 2:
                    target = float(parts[1])
                    if abs(target - pos) > 10:
                        print("Max 10 deg per move; go in steps.")
                        continue
                elif k == "step" and len(parts) == 2:
                    n = float(parts[1])
                    if math.isfinite(n) and 0 < n <= 10:
                        step = n
                    else:
                        print("Step must be between 0 and 10.")
                    continue
                elif k == "lo":
                    lo = pos
                    print(f"lo = {lo:g}")
                    continue
                elif k == "hi":
                    hi = pos
                    print(f"hi = {hi:g}")
                    continue
                else:
                    print(HELP)
                    continue
            except ValueError:
                print("Not a number.")
                continue

            if not math.isfinite(target) or not 0 <= target <= 180:
                print("Target must be between 0 and 180.")
                continue

            ramp(c, name, pos, target)
            pos = target

        if lo is not None and hi is not None and lo < hi:
            print(f"\n{name}: safe range {lo:g} to {hi:g} deg")
            if not lo <= STAND[name] <= hi:
                print(f"WARNING: STAND uses {STAND[name]} deg for {name}, "
                      f"outside this range; stand.py will reject it until "
                      f"the pose or the range is changed.")
            if ask(c, "Type SAVE to write these limits and mark verified: ") == "SAVE":
                save(name, lo, hi)
        else:
            print("No complete lo/hi recorded; config unchanged.")

    finally:
        c.close()


if __name__ == "__main__":
    main()
