"""Shared motion catalog used by robot execution, controller validation, and UI."""
import json
from pathlib import Path

MOTIONS = json.loads((Path(__file__).parent / "assets/motions.json").read_text())
CONTINUOUS = frozenset(name for name, motion in MOTIONS.items() if motion["loop"])
POSES = frozenset(MOTIONS) - CONTINUOUS
