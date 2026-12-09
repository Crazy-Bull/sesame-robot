import lgpio
import time

PINS = [17, 18, 27, 22, 23, 24, 16, 26]

handle = lgpio.gpiochip_open(0)
claimed = []
errors = []

try:
    for gpio in PINS:
        lgpio.gpio_claim_output(handle, gpio, 0)
        claimed.append(gpio)

    for gpio in claimed:
        lgpio.tx_servo(handle, gpio, 1500, 50, 0, 25)

    time.sleep(0.1)

    for gpio in claimed:
        print(f"GPIO {gpio}: Busy="
              f"{lgpio.tx_busy(handle, gpio, lgpio.TX_PWM)}")

finally:
    try:
        for gpio in claimed:
            try:
                lgpio.tx_servo(handle, gpio, 0, 50)
            except Exception as error:
                errors.append((gpio, str(error)))

        time.sleep(0.05)

        for gpio in claimed:
            try:
                busy = lgpio.tx_busy(handle, gpio, lgpio.TX_PWM)
                print(f"GPIO {gpio}: Final Busy={busy}")

                if busy != 0:
                    raise RuntimeError("Cancellation failed")

                lgpio.gpio_write(handle, gpio, 0)
                lgpio.gpio_free(handle, gpio)

            except Exception as error:
                errors.append((gpio, str(error)))

    finally:
        lgpio.gpiochip_close(handle)

if errors:
    raise RuntimeError(errors)

print("All eight cancellation checks passed.")
