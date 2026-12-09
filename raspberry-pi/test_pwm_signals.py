import lgpio
import time

GPIO_PINS = [17, 18, 27, 22, 23, 24, 16, 26]
FREQUENCY = 50

handle = lgpio.gpiochip_open(0)
claimed = []

try:
    for gpio in GPIO_PINS:
        lgpio.gpio_claim_output(handle, gpio, 0)
        claimed.append(gpio)

    for gpio in claimed:
        result = lgpio.tx_pwm(
            handle, gpio, FREQUENCY, 7.5, 0, 50
        )

        if result < 0:
            raise RuntimeError(f"PWM error: GPIO {gpio}")

        print(f"GPIO {gpio}: PWM started")

    time.sleep(0.2)

    for gpio in claimed:
        print(
            f"GPIO {gpio}: "
            f"Busy={lgpio.tx_busy(handle, gpio, lgpio.TX_PWM)}"
        )

    time.sleep(1)

finally:
    for gpio in claimed:
        try:
            lgpio.tx_pwm(handle, gpio, 0, 0)
            lgpio.gpio_write(handle, gpio, 0)
            lgpio.gpio_free(handle, gpio)
            print(f"GPIO {gpio}: Released")
        except Exception as error:
            print(f"Cleanup error: {error}")

    lgpio.gpiochip_close(handle)
