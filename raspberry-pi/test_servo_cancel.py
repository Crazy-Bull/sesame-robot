import lgpio
import time

gpio = 17
handle = lgpio.gpiochip_open(0)

try:
    lgpio.gpio_claim_output(handle, gpio, 0)

    lgpio.tx_servo(handle, gpio, 1500, 50, 0, 25)
    time.sleep(0.1)

    print("Before cancellation:",
          lgpio.tx_busy(handle, gpio, lgpio.TX_PWM))

    lgpio.tx_servo(handle, gpio, 0, 50)
    time.sleep(0.05)

    busy = lgpio.tx_busy(handle, gpio, lgpio.TX_PWM)

    print("After cancellation:", busy)

    if busy != 0:
        raise RuntimeError("Cancellation failed")

    print("Cancellation API test passed")

finally:
    lgpio.gpiochip_close(handle)
