/* Each mechanism has its own linkage, handedness, seating and available travel. */
#include TRIACT_RETAINED_PWM_PROFILE
#define CHECK_SERVO(open, closed)                                              \
  _Static_assert((open) >= 900 && (open) <= 2100 && (closed) >= 900 &&         \
                     (closed) <= 2100 && (open) != (closed),                   \
                 "Each servo needs distinct endpoints inside the pulse window")
CHECK_SERVO(JAW_OPEN_US, JAW_GRIP_US);
CHECK_SERVO(CLIP_OPEN_US, CLIP_CLOSE_US);
CHECK_SERVO(GATE_OPEN_US, GATE_CLOSE_US);
#undef CHECK_SERVO

static unsigned retained_pulse_us(enum action a) {
  switch (a) {
  case ACT_JAW_OPEN:   return JAW_OPEN_US;
  case ACT_JAW_GRIP:   return JAW_GRIP_US;
  case ACT_CLIP_OPEN:  return CLIP_OPEN_US;
  case ACT_CLIP_CLOSE: return CLIP_CLOSE_US;
  case ACT_GATE_OPEN:  return GATE_OPEN_US;
  case ACT_GATE_CLOSE: return GATE_CLOSE_US;
  default:             return 0;
  }
}
