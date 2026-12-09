
from evdev import ecodes


class CommandMapper:

    def __init__(self):

        self.speed = 0.5
        self.x = 0.0
        self.y = 0.0

        self.direction = "idle"

        self.enter_threshold = 0.50
        self.exit_threshold = 0.30

    def get_direction(self):

        magnitude = max(
            abs(self.x),
            abs(self.y)
        )

        threshold = (
            self.enter_threshold
            if self.direction == "idle"
            else self.exit_threshold
        )

        if magnitude < threshold:
            direction = "idle"

        elif abs(self.y) >= abs(self.x):

            direction = (
                "forward"
                if self.y < 0
                else "backward"
            )

        else:

            direction = (
                "left"
                if self.x < 0
                else "right"
            )

        if direction == self.direction:
            return None

        self.direction = direction

        return direction

    def translate(self, event_type, code, value):

        if event_type == "button":

            if value != 1:
                return None

            commands = {
                ecodes.BTN_SOUTH: "stand",
                ecodes.BTN_EAST: "rest",
                ecodes.BTN_NORTH: "wave",
                ecodes.BTN_WEST: "dance",
                ecodes.BTN_START: "stop"
            }

            return commands.get(code)

        if event_type == "axis":

            if code == ecodes.ABS_BRAKE:

                if value > 0.2:
                    return "stop"

            elif code == ecodes.ABS_GAS:

                self.speed = value

                return f"speed:{value:.2f}"

            elif code == ecodes.ABS_X:

                self.x = value

                return self.get_direction()

            elif code == ecodes.ABS_Y:

                self.y = value

                return self.get_direction()

        return None

