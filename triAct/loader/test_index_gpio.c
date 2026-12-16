/* Probe the exact production pin writes and timer interrupt using a simulated
 * GPIO bank. */
#include "loader.h"
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
typedef unsigned uint;
typedef int repeating_timer_t;
enum { RUN_REQUEST = 19, BRAKE_RELEASE = 20, AUX_REQUEST = 27 };
static const uint step[] = {10, 11, 12}, wake[] = {21, 22, 26},
                  period_us[] = {2000, 500, 1666};
static volatile int step_axis = -1;
static volatile uint32_t refreshed_us;
static uint32_t next_step, low_at, tick;
static bool pulse_hi, irq_inhibit, permit = true, pins[32];
static unsigned writes, step_low, release_low, wake_low, wake_high,
    release_high;
static uint32_t time_us_32(void) { return tick; }
static uint32_t save_and_disable_interrupts(void) { return 0; }
static void restore_interrupts(uint32_t irq) { (void)irq; }
static bool physical_permit(void) { return permit; }
#ifdef TRIACT_SPLIT_SUPPLY
static bool aux_voltage;
static bool physical_aux_permit(void) { return aux_voltage && !permit; }
#endif
static bool gpio_get(unsigned pin) { return pins[pin]; }
static void gpio_put(unsigned pin, bool value) {
  ++writes;
  pins[pin] = value;
  if (pin == 12 && !value)
    step_low = writes;
  if (pin == 20) {
    if (value)
      release_high = writes;
    else
      release_low = writes;
  }
  if (pin == 26) {
    if (value)
      wake_high = writes;
    else
      wake_low = writes;
  }
}
#include "rp2040/motion_io.h"
static void fixture_drive(void *not_used, enum action action, unsigned slot) {
  (void)not_used;
  (void)slot;
  gpio_put(RUN_REQUEST, action != ACT_OFF);
}
static void sample_trace(loader *m, uint32_t now, uint32_t sensors,
                         uint8_t phase, uint8_t outputs, bool first) {
  tick = now * 1000u;
  refreshed_us = tick;
  loader_tick(m, now, sensors);
  unsigned actual =
      (pins[26] ? 1u : 0u) | (pins[20] ? 2u : 0u) | (step_axis == 2 ? 4u : 0u);
  assert(m->index_phase == phase && m->index_outputs == outputs &&
         actual == outputs);
  printf("%s{\"ms\":%u,\"phase\":%u,\"z_wake\":%u,\"release\":%u,\"step_gate\":"
         "%u,\"locked\":%u,\"free\":%u,\"target\":%u}",
         first ? "" : ",", now, (unsigned)phase, (unsigned)pins[26],
         (unsigned)pins[20], (unsigned)(step_axis == 2),
         (unsigned)!!(sensors & BIT(S_INDEX_BRAKED)),
         (unsigned)!!(sensors & BIT(S_BRAKE_FREE)),
         (unsigned)!!(sensors & BIT(S_INDEX_1)));
}
int main(void) {
  pins[RUN_REQUEST] = true;
  index_pins(NULL, IZ_WAKE);
  assert(pins[26] && !pins[20] && step_axis < 0);
  tick = 3000;
  index_pins(NULL, IZ_WAKE | IZ_RELEASE);
  assert(pins[26] && pins[20] && wake_high < release_high && step_axis < 0);
  index_pins(NULL, IZ_WAKE | IZ_RELEASE | IZ_STEP);
  tick += 100;
  pulse_tick(NULL);
  assert(pins[12] && step_axis == 2);
  index_pins(NULL, IZ_WAKE);
  assert(step_axis < 0 && !pins[12] && !pins[20] && pins[26] &&
         step_low < release_low);
  tick += 2500;
  pulse_tick(NULL);
  assert(!pins[12] && pins[26]);
  index_pins(NULL, 0);
  assert(!pins[26] && release_low < wake_low);
  // A hard loss just after a normal sample fences a short pulse, and also
  // cuts stationary torque in the apply dwell when no pulse axis exists.
  for (unsigned mode = 0; mode < 2; mode++) {
    permit = true;
    irq_inhibit = false;
    gpio_put(RUN_REQUEST, 1);
    index_pins(NULL, mode ? IZ_WAKE : IZ_WAKE | IZ_RELEASE | IZ_STEP);
    permit = false;
    pulse_tick(NULL);
    assert(irq_inhibit && !pins[12] && !pins[20] && !pins[26] &&
           !pins[RUN_REQUEST] && step_axis < 0);
    permit = true;
    index_pins(NULL, 7);
    assert(!pins[26] && !pins[20] && step_axis < 0);
  }
  irq_inhibit = false;
  gpio_put(RUN_REQUEST, 1);
  index_pins(NULL, IZ_WAKE);
  tick = 20001;
  pulse_tick(NULL);
  assert(irq_inhibit && !pins[RUN_REQUEST] && !pins[26]);
  irq_inhibit = false;
  permit = true;
#ifdef TRIACT_SPLIT_SUPPLY
  permit = false;
  aux_voltage = true;
  tick = refreshed_us = 22000;
  gpio_put(AUX_REQUEST, 1);
  pulse_tick(NULL);
  assert(!irq_inhibit && pins[AUX_REQUEST]);
  permit = true;
  pulse_tick(NULL);
  assert(irq_inhibit && !pins[AUX_REQUEST]);
  permit = false;
  aux_voltage = false;
  irq_inhibit = false;
  gpio_put(AUX_REQUEST, 1);
  pulse_tick(NULL);
  assert(irq_inhibit && !pins[AUX_REQUEST]);
  irq_inhibit = false;
  permit = true;
#endif
  loader m;
  loader_init(&m, (loader_io){NULL, NULL, fixture_drive, index_pins}, 1);
  m.owner = 2;
  m.deadline = 1900;
  m.mode = LD_LOAD_STAGE;
  m.phase = 1;
  m.slot = 2;
  uint32_t common = BIT(S_MOTION) | BIT(S_CHAIN) | BIT(S_RACK) |
                    BIT(S_X_CLEAR) | BIT(S_Y_SLOT) | BIT(S_IO_HEALTHY) |
                    BIT(S_STAGE_SAFE) | BIT(S_GATE_CLOSED);
  uint32_t home = common | BIT(S_INDEX_VALID), target = home | BIT(S_INDEX_1);
  uint32_t lock = BIT(S_INDEX_BRAKED), free = BIT(S_BRAKE_FREE);
  printf("[");
  sample_trace(&m, 100, home | lock, IZ_PREHOLD, 1, true);
  sample_trace(&m, 102, home | lock, IZ_PREHOLD, 1, false);
  sample_trace(&m, 104, home | lock, IZ_RELEASING, 3, false);
  sample_trace(&m, 106, home, IZ_RELEASING, 3, false);
  sample_trace(&m, 108, home | free, IZ_STEPPING, 7, false);
  sample_trace(&m, 110, common | free, IZ_STEPPING, 7, false);
  sample_trace(&m, 112, target | free, IZ_APPLYING, 1, false);
  sample_trace(&m, 114, target, IZ_APPLYING, 1, false);
  sample_trace(&m, 116, target | lock, IZ_APPLYING, 1, false);
  sample_trace(&m, 126, target | lock, IZ_APPLYING, 1, false);
  sample_trace(&m, 136, target | lock, IZ_LOCKED, 0, false);
  assert(m.phase == 2 && m.action == ACT_HOLD && !m.landed);
  puts("]");
}
