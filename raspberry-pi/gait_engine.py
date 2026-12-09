import json
import threading
from pathlib import Path

from servo import SERVO_IDS


class GaitEngine:

    CONTINUOUS = {
        "forward", "backward", "left", "right"
    }

    def __init__(self, controller):
        self.controller = controller

        path = Path(__file__).parent / "assets/motions.json"
        self.motions = json.loads(path.read_text())

        self.cancel = threading.Event()
        self.worker = None
        self.frame_delay = 0.1
        self.motor_delay = 0.02

    def play_events(self, events):
        for event in events:

            if self.cancel.is_set():
                return False

            kind = event[0]

            if kind == "servo":
                index, angle = event[1:]
                name = SERVO_IDS[index]

                self.controller.set_angle(name, angle)

                if self.cancel.wait(self.motor_delay):
                    return False

            elif kind == "wait":
                if self.cancel.wait(event[1] / 1000):
                    return False

            elif kind == "frame":
                if self.cancel.wait(self.frame_delay):
                    return False

            elif kind == "face":
                continue

        return True

    def execute(self, command):
        try:
            motion = self.motions[command]

            completed = self.play_events(motion["intro"])

            if command in self.CONTINUOUS:
                while completed and not self.cancel.is_set():
                    completed = self.play_events(motion["loop"])

        except Exception as error:
            print(f"Movement error: {error}")
            self.cancel.set()
            self.controller.disable_all()

        finally:
            print(f"Movement finished: {command}")

    def start(self, command):
        if command not in self.motions:
            raise ValueError(f"Unknown movement: {command}")

        self.stop()

        self.cancel.clear()

        self.worker = threading.Thread(
            target=self.execute,
            args=(command,),
            daemon=True
        )

        self.worker.start()

    def stop(self):
        self.cancel.set()

        if self.worker is not None:
            self.worker.join()
            self.worker = None

    def close(self):
        self.stop()
        self.controller.disable_all()
