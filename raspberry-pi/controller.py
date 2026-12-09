
import evdev
from evdev import ecodes


XBOX_VENDOR = 0x045E
XBOX_PRODUCT = 0x02FD


class XboxController:

    def __init__(self):

        self.device = self.find_controller()

        self.axes = {}
        self.buttons = {}

        print(f"Controller: {self.device.name}")
        print(f"Device: {self.device.path}")

    def find_controller(self):

        for path in evdev.list_devices():

            device = evdev.InputDevice(path)

            if (
                device.info.vendor == XBOX_VENDOR
                and device.info.product == XBOX_PRODUCT
            ):
                return device

            device.close()

        raise RuntimeError(
            "Xbox controller not found"
        )

    def normalize_axis(self, code, value):

        info = self.device.absinfo(code)

        if info is None:
            return 0.0

        minimum = info.min
        maximum = info.max

        if maximum == minimum:
            return 0.0

        normalized = (
            2.0 * (value - minimum)
            / (maximum - minimum)
        ) - 1.0

        return max(-1.0, min(1.0, normalized))

    def normalize_trigger(self, code, value):

        info = self.device.absinfo(code)

        if info is None or info.max == info.min:
            return 0.0

        normalized = (
            (value - info.min)
            / (info.max - info.min)
        )

        return max(0.0, min(1.0, normalized))

    def apply_deadzone(self, value, deadzone=0.15):

        if abs(value) < deadzone:
            return 0.0

        return value

    def process_event(self, event):

        if event.type == ecodes.EV_ABS:

            if event.code in (
                ecodes.ABS_BRAKE,
                ecodes.ABS_GAS
            ):

                value = self.normalize_trigger(
                    event.code,
                    event.value
                )

            else:

                value = self.normalize_axis(
                    event.code,
                    event.value
                )

                value = self.apply_deadzone(value)

            self.axes[event.code] = value

            return (
                "axis",
                event.code,
                value
            )

        elif event.type == ecodes.EV_KEY:

            self.buttons[event.code] = (
                event.value != 0
            )

            return (
                "button",
                event.code,
                event.value
            )

        return None

    def read_events(self):

        for event in self.device.read_loop():

            result = self.process_event(event)

            if result is not None:
                yield result

    def close(self):

        self.axes.clear()
        self.buttons.clear()
        self.device.close()


if __name__ == "__main__":

    controller = XboxController()

    print("Xbox input monitor")
    print("Press Ctrl+C to exit.")

    try:

        for event_type, code, value in (
            controller.read_events()
        ):

            if event_type == "axis":

                name = ecodes.ABS.get(
                    code, str(code)
                )

                print(f"{name}: {value:.3f}")

            elif event_type == "button":

                name = ecodes.KEY.get(
                    code, str(code)
                )

                print(f"{name}: {value}")

    except KeyboardInterrupt:

        print("\nStopping controller")

    except OSError as error:

        print(f"\nController disconnected: {error}")

    finally:

        controller.close()

