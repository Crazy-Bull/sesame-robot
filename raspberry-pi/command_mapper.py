from evdev import ecodes


class CommandMapper:
    SHIFT_CODE = ecodes.BTN_Z  # RB

    NORMAL_BUTTONS = {
        ecodes.BTN_SOUTH: "stand",    # A
        ecodes.BTN_EAST: "rest",      # B
        ecodes.BTN_C: "dance",        # X
        ecodes.BTN_NORTH: "wave",     # Y
        ecodes.BTN_WEST: "high_five", # LB
        ecodes.BTN_TR: "stop",        # Start
        ecodes.BTN_START: "stop",
        ecodes.BTN_TR2: "dead",       # R3
        ecodes.BTN_THUMBR: "dead",
    }

    SHIFT_BUTTONS = {
        ecodes.BTN_SOUTH: "stand",
        ecodes.BTN_EAST: "rest",
        ecodes.BTN_C: "crab",
        ecodes.BTN_NORTH: "shake",
        ecodes.BTN_WEST: "swim",
        ecodes.BTN_TR: "stop",
        ecodes.BTN_START: "stop",
        ecodes.BTN_TR2: "worm",
        ecodes.BTN_THUMBR: "worm",
    }

    NORMAL_DPAD = {
        "up": "stretch",
        "down": "sit",
        "left": "bow",
        "right": "pushup",
    }

    SHIFT_DPAD = {
        "up": "shrug",
        "down": "crouch",
        "left": "cute",
        "right": "point",
    }

    def __init__(self):
        self.speed = 0.0
        self.x = 0.0
        self.y = 0.0
        self.hat_x = 0
        self.hat_y = 0
        self.shift = False

        self.direction = "idle"

        self.enter_threshold = 0.50
        self.exit_threshold = 0.30

    def get_direction(self):
        magnitude = max(abs(self.x), abs(self.y))

        threshold = (
            self.enter_threshold
            if self.direction == "idle"
            else self.exit_threshold
        )

        if magnitude < threshold:
            direction = "idle"
        elif abs(self.y) >= abs(self.x):
            direction = "forward" if self.y < 0 else "backward"
        else:
            direction = "left" if self.x < 0 else "right"

        if direction == self.direction:
            return None

        self.direction = direction
        return direction

    def _dpad_command(self, name):
        table = self.SHIFT_DPAD if self.shift else self.NORMAL_DPAD
        return table.get(name)

    def translate(self, event_type, code, value):

        if event_type == "button":
            if code == self.SHIFT_CODE:
                self.shift = value != 0
                return None

            if value != 1:
                return None

            table = self.SHIFT_BUTTONS if self.shift else self.NORMAL_BUTTONS
            return table.get(code)

        if event_type == "axis":
            if code == ecodes.ABS_BRAKE:
                if value > 0.2:
                    return "stop"

            elif code == ecodes.ABS_GAS:
                self.speed = max(0.0, min(1.0, float(value)))
                return f"speed:{self.speed:.2f}"

            elif code == ecodes.ABS_X:
                self.x = value
                return self.get_direction()

            elif code == ecodes.ABS_Y:
                self.y = value
                return self.get_direction()

            elif code == ecodes.ABS_HAT0X:
                new_x = -1 if value < -0.5 else (1 if value > 0.5 else 0)
                prev_x, self.hat_x = self.hat_x, new_x
                if prev_x == 0 and new_x != 0:
                    return self._dpad_command("left" if new_x < 0 else "right")

            elif code == ecodes.ABS_HAT0Y:
                new_y = -1 if value < -0.5 else (1 if value > 0.5 else 0)
                prev_y, self.hat_y = self.hat_y, new_y
                if prev_y == 0 and new_y != 0:
                    return self._dpad_command("up" if new_y < 0 else "down")

        return None
