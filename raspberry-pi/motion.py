
import math
import time
import threading

DEFAULT_FRAME_MS = 20


def interpolate_pose(start, target, progress):

    if not math.isfinite(progress):
        raise ValueError("Invalid progress")

    if not 0 <= progress <= 1:
        raise ValueError(
            "Progress must be between 0 and 1"
        )

    if start.keys() != target.keys():
        raise ValueError(
            "Pose servo names do not match"
        )

    return {
        name: start[name] + (
            target[name] - start[name]
        ) * progress

        for name in start
    }


def generate_frames(
    start,
    target,
    duration_ms,
    frame_ms=DEFAULT_FRAME_MS
):

    if duration_ms <= 0 or frame_ms <= 0:

        raise ValueError(
            "Timing must be positive"
        )

    steps = max(
        1,
        math.ceil(duration_ms / frame_ms)
    )

    for step in range(steps + 1):

        progress = step / steps

        yield interpolate_pose(
            start,
            target,
            progress
        )


def preview_motion(
    start,
    target,
    duration_ms,
    frame_ms=DEFAULT_FRAME_MS
):

    frames = list(
        generate_frames(
            start,
            target,
            duration_ms,
            frame_ms
        )
    )

    print("Motion Preview")
    print("-" * 60)

    print(f"Duration: {duration_ms} ms")
    print(f"Total frames: {len(frames)}")

    print("\nStarting pose:")
    print(frames[0])

    print("\nMiddle pose:")
    print(frames[len(frames) // 2])

    print("\nFinal pose:")
    print(frames[-1])

    return frames


if __name__ == "__main__":

    from movement_sequences import REST, STAND

    preview_motion(
        REST,
        STAND,
        duration_ms=1000
    )

class MotionEngine:

    def __init__(self, controller):

        self.controller = controller
        self.stop_event = threading.Event()
        self.current_pose = None
        self.lock = threading.RLock()

    def stop(self):

        self.stop_event.set()

        with self.lock:
            self.current_pose = None
            self.controller.disable_all()

    def reset_stop(self):

        with self.lock:
            self.stop_event.clear()

    def set_pose(self, pose):

        with self.lock:

            if self.stop_event.is_set():
                return False

            try:
                self.controller.set_angles(
                    list(pose.items())
                )

                self.current_pose = pose.copy()

                return True

            except Exception:
                self.stop()
                raise

    def move_to(
        self,
        target,
        duration_ms=1000,
        frame_ms=20
    ):

        if self.stop_event.is_set():
            return False

        if self.current_pose is None:
            raise RuntimeError(
                "Starting pose has not been established"
            )

        frames = list(
            generate_frames(
                self.current_pose,
                target,
                duration_ms,
                frame_ms
            )
        )

        interval = (
            duration_ms / 1000
        ) / (len(frames) - 1)

        start_time = time.monotonic()

        for index, frame in enumerate(frames):

            deadline = start_time + index * interval

            remaining = max(
                0, deadline - time.monotonic()
            )

            if self.stop_event.wait(remaining):
                return False

            if not self.set_pose(frame):
                return False

        return True

