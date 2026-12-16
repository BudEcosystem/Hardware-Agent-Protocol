#include "hardware/watchdog.h"
#include "link.h"
#include "pico/rand.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"
#include <stdio.h>
enum { TICK = 10, KEY = 11, ARM = 12, LOAD = 13, CLK = 14, DATA = 15, PG = 16 };
static uint32_t sample(void) {
  gpio_put(CLK, 0);
  gpio_put(LOAD, 0);
  busy_wait_us_32(2);
  gpio_put(LOAD, 1);
  busy_wait_us_32(2);
  uint32_t r = 0;
  for (unsigned byte = 0; byte < 4; byte++) {
    unsigned v = 0;
    for (unsigned bit = 0; bit < 8; bit++) {
      v = (v << 1) | gpio_get(DATA);
      gpio_put(CLK, 1);
      busy_wait_us_32(1);
      gpio_put(CLK, 0);
      busy_wait_us_32(1);
    }
    r |= v << (8 * byte);
  }
  return (r & UINT32_C(0xe0000000)) == UINT32_C(0xa0000000)
             ? r & UINT32_C(0x1fffffff)
             : 0;
}
int main(void) {
  for (unsigned i = 0; i <= PG; i++) {
    gpio_init(i);
    gpio_put(i, 0);
    gpio_disable_pulls(i);
    gpio_set_dir(i, i <= TICK || i == CLK || i == LOAD);
  }
  stdio_init_all();
  pico_unique_board_id_t raw;
  pico_get_unique_board_id(&raw);
  uint64_t id = 0;
  for (unsigned i = 0; i < sizeof raw.id; i++)
    id = (id << 8) | raw.id[i];
  struct link l = {.uid = id, .boot = get_rand_64()};
  struct ds s;
  ds_init(&s, to_ms_since_boot(get_absolute_time()));
  char line[96], out[150];
  unsigned n = 0;
  bool discard = false;
  watchdog_enable(40, false);
  for (;;) {
    uint32_t now = to_ms_since_boot(get_absolute_time()), x = sample();
    gpio_put(TICK, false);
    for (int left = 96, ch; left > 0 && (ch = getchar_timeout_us(0)) >= 0;
         --left) {
      if (ch == '\n') {
        bool accepted = false;
        if (discard) {
          s.valid_cmd = false;
          l.pending = false;
          snprintf(out, sizeof out, "DS1 REFUSED");
        } else {
          line[n] = 0;
          accepted =
              ds_frame(&l, &s, line, out, sizeof out, now, x, get_rand_64());
        }
        gpio_put_masked(0x3ff, ds_tick(&s, x, gpio_get(KEY), gpio_get(ARM),
                                       gpio_get(PG), now));
        if (accepted) {
          gpio_put(TICK, true);
          busy_wait_us_32(3);
          gpio_put(TICK, false);
        }
        puts(out);
        n = 0;
        discard = false;
      } else if (ch < 32 || ch > 126 || n >= sizeof line - 1)
        discard = true;
      else if (!discard)
        line[n++] = (char)ch;
    }
    gpio_put_masked(
        0x3ff, ds_tick(&s, x, gpio_get(KEY), gpio_get(ARM), gpio_get(PG), now));
    watchdog_update();
    sleep_ms(1);
  }
}
