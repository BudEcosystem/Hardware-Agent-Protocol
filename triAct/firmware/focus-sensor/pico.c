#include "hardware/adc.h"
#include "hardware/watchdog.h"
#include "pico/rand.h"
#include "pico/stdio_usb.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"
#include "wire.h"
#include <string.h>

#define GP_EMITTER 2u
#define GP_PARK_COM 3u
#define GP_PARK_NC 4u
#define GP_PARK_NO 5u
#define GP_COLLECTOR_ADC 26u
#define GP_SHUNT_ADC 27u
#define GP_ANODE_ADC 28u
#define GP_VSYS_ADC 29u

static void acquire(uint16_t values[FOCUS_CHANNELS]) {
  for (unsigned channel = 0; channel < FOCUS_CHANNELS; ++channel) {
    adc_select_input(channel);
    (void)adc_read();
    sleep_us(8);
    uint32_t sum = 0;
    for (unsigned i = 0; i < 16; ++i)
      sum += adc_read();
    values[channel] = (uint16_t)((sum + 8u) / 16u);
  }
}

static uint8_t read_contacts(void) {
  const uint32_t mask = (1u << GP_PARK_NC) | (1u << GP_PARK_NO);
  uint32_t first = gpio_get_all() & mask;
  for (unsigned i = 0; i < 8; ++i) {
    sleep_us(100);
    if ((gpio_get_all() & mask) != first)
      return UINT8_MAX;
  }
  return (uint8_t)(first >> GP_PARK_NC);
}

int main(void) {
  gpio_init(GP_EMITTER);
  gpio_put(GP_EMITTER, false);
  gpio_set_dir(GP_EMITTER, GPIO_OUT);
  gpio_init(GP_PARK_COM);
  gpio_put(GP_PARK_COM, false);
  gpio_set_dir(GP_PARK_COM, GPIO_OUT);
  gpio_init(GP_PARK_NC);
  gpio_init(GP_PARK_NO);
  adc_init();
  adc_gpio_init(GP_COLLECTOR_ADC);
  adc_gpio_init(GP_SHUNT_ADC);
  adc_gpio_init(GP_ANODE_ADC);
  adc_gpio_init(GP_VSYS_ADC);
  stdio_init_all();
  watchdog_enable(100u, false);
  focus_decoder d = {0};
  focus_measurement m = {0};
  uint8_t nonce[16], out[PARK_REPLY];
  pico_unique_board_id_t id;
  pico_get_unique_board_id(&id);
  memcpy(m.uid, id.id, 8);
  do {
    m.boot = get_rand_64();
  } while (m.boot == 0);
  for (;;) {
    watchdog_update();
    int ch = getchar_timeout_us(0);
    if (ch < 0) {
      tight_loop_contents();
      continue;
    }
    enum focus_kind kind = focus_request_byte(&d, (uint8_t)ch, nonce);
    if (kind == FOCUS_INCOMPLETE)
      continue;
    if (m.sequence == UINT32_MAX) {
      watchdog_reboot(0, 0, 0);
      for (;;)
        tight_loop_contents();
    }
    // Even a saturated USB client cannot hold the LED continuously on.
    while (time_us_64() - m.end_us < 20000u) {
      sleep_us(100);
      watchdog_update();
    }
    ++m.sequence;
    m.start_us = time_us_64();
    uint8_t contacts[3] = {0};
    for (unsigned phase = 0; phase < FOCUS_PHASES; ++phase) {
      bool on = phase == 1;
      gpio_put(GP_EMITTER, on);
      gpio_put(GP_PARK_COM, kind == FOCUS_WITH_PARK && on);
      sleep_us(500);
      acquire(m.adc[phase]);
      if (kind == FOCUS_WITH_PARK)
        contacts[phase] = read_contacts();
    }
    m.end_us = time_us_64();
    if (kind == FOCUS_WITH_PARK) {
      focus_park_reply(out, nonce, &m, contacts);
      stdio_put_string((const char *)out, PARK_REPLY, false, false);
    } else {
      focus_reply(out, nonce, &m);
      stdio_put_string((const char *)out, FOCUS_REPLY, false, false);
    }
  }
}
