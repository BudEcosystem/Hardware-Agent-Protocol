#include "hardware/adc.h"
#include "hardware/i2c.h"
#include "hardware/watchdog.h"
#include "pico/stdlib.h"
#include "policy.h"
#include "profile.h"
#include <stdio.h>
/* GP0..9 one-hot LED; GP10..13 MUX; GP14..17 four outputs;
 * GP18 watchdog trigger, GP19 valid nCLR, GP20/21 I2C0 SDA/SCL. */
static unsigned analog(unsigned input) {
  adc_select_input(input);
  (void)adc_read();
  return adc_read();
}
static unsigned detector(unsigned ch) {
  gpio_put_masked(15u << 10, ch << 10);
  busy_wait_us_32(8);
  return analog(0);
}
static uint8_t command;
static void sample(cw_sample *s) {
  uint64_t start = time_us_64();
  gpio_clr_mask(0x3ffu);
  busy_wait_us_32(100);
  s->idle_shunt = (uint16_t)analog(1);
  for (unsigned j = 0; j < NOPT; j++)
    s->dark[j] = (uint16_t)detector(j);
  for (unsigned i = 0; i < NOPT; i++) {
    gpio_put(i, 1);
    busy_wait_us_32(100);
    s->shunt[i] = (uint16_t)analog(1);
    for (unsigned j = 0; j < NOPT; j++)
      s->active[i][j] = (uint16_t)detector(j);
    gpio_put(i, 0);
    busy_wait_us_32(100);
  }
  s->previous_command = command;
  s->carrier = (uint16_t)detector(14);
  for (unsigned i = 0; i < 4; i++)
    s->readback[i] = (uint16_t)detector(i + 10);
  uint8_t raw[2] = {0};
  s->force_ack = i2c_read_timeout_us(i2c0, 0x28, raw, 2, false, 1200) == 2;
  s->force_word = (uint16_t)(raw[0] << 8 | raw[1]);
  uint64_t dt = time_us_64() - start;
  s->elapsed_us = (uint16_t)(dt > 65535 ? 65535 : dt);
}
int main(void) {
  stdio_init_all(); /* Read-only USB service telemetry; no command handler. */
  for (unsigned i = 0; i <= 19; i++) {
    gpio_init(i);
    gpio_put(i, 0);
    gpio_set_dir(i, GPIO_OUT);
  }
  for (unsigned i = 0; i < NOPT; i++)
    gpio_set_drive_strength(i, GPIO_DRIVE_STRENGTH_12MA);
  adc_init();
  adc_gpio_init(26);
  adc_gpio_init(27);
  i2c_init(i2c0, 100000);
  gpio_set_function(20, GPIO_FUNC_I2C);
  gpio_set_function(21, GPIO_FUNC_I2C);
  watchdog_enable(15, true);
  cw_filter filter = {0};
  for (;;) {
    cw_sample s;
    sample(&s);
    cw_result r = cw_publish(&filter, cw_evaluate(&s, &fitted_profile));
    if (!r.valid)
      gpio_put(19, 0);
    command = r.bits;
    gpio_put_masked(15u << 14, (uint32_t)command << 14);
    if (r.valid) {
      gpio_put(19, 1);
      gpio_put(18, 1);
      busy_wait_us_32(1);
      gpio_put(18, 0);
    }
    watchdog_update();
    static uint64_t last;
    if (time_us_64() - last > 250000) {
      last = time_us_64();
      printf("CW1 %u %u %u %u", s.force_ack, s.force_word, s.elapsed_us,
             s.idle_shunt);
      for (unsigned i = 0; i < NOPT; i++)
        printf(" %u,%u,%u", s.dark[i], s.active[i][i], s.shunt[i]);
      printf("\n");
    }
  }
}
