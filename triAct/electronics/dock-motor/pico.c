#include "hardware/watchdog.h"
#include "pico/stdlib.h"
#include "stroke.h"

int main(void) {
  const uint32_t outputs = BIT(ACTIVE) | BIT(FIRE_SEAT) | BIT(FIRE_HOME);
  for (int pin = RUN_OK; pin <= Q_HOME; ++pin) {
    gpio_init(pin);
    gpio_disable_pulls(pin);
    gpio_put(pin, 0);
    gpio_set_dir(pin, (outputs & BIT(pin)) != 0);
  }
  struct stroke s;
  stroke_init(&s, to_ms_since_boot(get_absolute_time()));
  watchdog_enable(50, false);
  while (true) {
    uint32_t pins = gpio_get_all();
    uint32_t demand =
        stroke_tick(&s, to_ms_since_boot(get_absolute_time()), pins);
    gpio_put_masked(outputs, demand);
    watchdog_update();
    sleep_ms(1);
  }
}
