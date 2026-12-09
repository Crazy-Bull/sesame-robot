from motion import MotionEngine
from movement_sequences import REST, STAND


class StandingController:

    def __init__(self, controller):
        self.controller = controller
        self.engine = MotionEngine(controller)
        self.state = "IDLE"

    def validate(self):
        for pose in (REST, STAND):
            for name, angle in pose.items():
                self.controller.angle_to_pulse(
                    name, angle
                )

    def stand(self, duration_ms=1000):
        self.validate()

        try:
            self.state = "TRANSITION"

            if not self.engine.set_pose(REST):
                raise RuntimeError("REST rejected")

            if not self.engine.move_to(
                STAND,
                duration_ms=duration_ms
            ):
                raise RuntimeError("Standing interrupted")

            self.state = "STANDING"

        except Exception:
            self.stop()
            raise

    def stop(self):
        self.state = "STOPPED"
        self.engine.stop()

    def close(self):
        try:
            self.stop()
        finally:
            self.controller.close()
