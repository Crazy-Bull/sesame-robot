
import sys
from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1])
)

from motion import generate_frames
from movement_sequences import REST, STAND


frames = list(
    generate_frames(
        REST,
        STAND,
        duration_ms=1000,
        frame_ms=20
    )
)

assert len(frames) == 51
assert frames[0] == REST
assert frames[-1] == STAND

assert frames[25]["R1"] == 112.5
assert frames[25]["R2"] == 67.5

print("Motion Interpolation Test")
print("-" * 60)

print("Total frames:", len(frames))

print("\nFirst frame:")
print(frames[0])

print("\nMiddle frame:")
print(frames[25])

print("\nFinal frame:")
print(frames[-1])

print("\nAll motion tests passed.")

