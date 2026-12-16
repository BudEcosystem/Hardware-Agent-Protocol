/* Run the controller's sensor acquisition with an explicitly discontinuous
 * clock and a jammed gate. Physical time is unsigned, as on the RP2040. */
#include "loader.h"
#define TRIACT_RETAINED_PWM_PROFILE "retained-bench-pulses.h"
#include "rp2040/retained_pwm.h"
#include <assert.h>
#include <stdio.h>

static void drive(void *context, enum action action, unsigned slot) {
  (void)context; (void)action; (void)slot;
}
static void index_pins(void *context, uint8_t mask) {
  (void)context; (void)mask;
}
static void docked_pickup(loader *l) {
  loader_init(l, (loader_io){0, 0, drive, index_pins}, 1);
  l->mode = LD_LOAD_STAGE;
  l->phase = 4;  /* Grip confirmed, open the source gate. */
  l->slot = 1;
  l->owner = 2;
  l->deadline = 12000;
}
int main(void) {
  assert(retained_pulse_us(ACT_JAW_OPEN) - retained_pulse_us(ACT_JAW_GRIP) == 236);
  assert(retained_pulse_us(ACT_GATE_OPEN) - retained_pulse_us(ACT_GATE_CLOSE) == 324);
  assert(retained_pulse_us(ACT_CLIP_OPEN) - retained_pulse_us(ACT_CLIP_CLOSE) == 960);
  assert(retained_pulse_us(ACT_OFF) == 0 && retained_pulse_us(ACT_HOLD) == 0);
  loader l;
  uint32_t ready = BIT(S_MOTION) | BIT(S_CHAIN) | BIT(S_RACK) |
                   BIT(S_IO_HEALTHY) | BIT(S_STAGE_SAFE) | BIT(S_INDEX_VALID) |
                   BIT(S_INDEX_BRAKED) | BIT(S_Y_SLOT) | BIT(S_X_SLOT) |
                   BIT(S_JAW_GRIP) | BIT(S_GLASS_GRIP) | BIT(S_SINGLE) |
                   BIT(S_SLOT_GLASS) | BIT(S_STAGE_EMPTY) | BIT(S_CLIP_CLOSED);
  docked_pickup(&l);
  loader_tick(&l, 10, ready | BIT(S_GATE_CLOSED));
  loader_tick(&l, 160, ready | BIT(S_GATE_OPEN));
  assert(l.phase == 4); /* First high after a long pause. */
  loader_tick(&l, 170, ready | BIT(S_GATE_OPEN));
  loader_tick(&l, 206, ready | BIT(S_GATE_OPEN));
  assert(l.phase == 4); /* A gap breaks a partially paid dwell. */
  loader_tick(&l, 216, ready | BIT(S_GATE_OPEN));
  loader_tick(&l, 225, ready | BIT(S_GATE_OPEN));
  assert(l.phase == 4);
  loader_tick(&l, 226, ready | BIT(S_GATE_OPEN));
  assert(l.phase == 5 && l.owner == 2);
  /* The second physical position belongs to a different shelf. */
  loader_tick(&l, 228, ready | BIT(S_GATE_OPEN) | BIT(S_INDEX_1));
  assert(l.owner == 0 && l.fault == LF_SENSOR && l.action == ACT_OFF);
  docked_pickup(&l);
  for (uint32_t t = 0; t < 8000; t += 10)
    loader_tick(&l, t, ready | (t % 20 ? BIT(S_GATE_OPEN) : 0));
  assert(l.phase == 4 && l.owner);
  loader_tick(&l, 8000, ready | BIT(S_GATE_OPEN));
  assert(!l.owner && l.fault == LF_TIMEOUT && !l.landed && l.action == ACT_OFF);
  puts("Endpoint sampling gaps, exclusive shelf and absolute timeout verified.");
}
