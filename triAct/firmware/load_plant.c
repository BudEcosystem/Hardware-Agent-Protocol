#include "load_plant.h"
#include <math.h>
#include <stdlib.h>

/* Input is produced from a validated, private native-rack profile. Strictly
 * increasing positions are equivalent motor pulses measured at the actual knob.
 */
bool load_plant_read(load_plant *p, FILE *f) {
  if (fscanf(f, "%u%lf%lf%lf%lf%lf%lf%lf%lf%u%u%u", &p->period, &p->motor_start,
             &p->motor_run, &p->gear_efficiency, &p->ratio,
             &p->adapter_efficiency, &p->grip, &p->breakaway[1],
             &p->breakaway[0], &p->upstream_backlash, &p->downstream_backlash,
             &p->count) != 12 ||
      p->count == 0 || p->count > 100001 || p->period < 2 || p->period > 100)
    return false;
  double positive[] = {p->motor_start,        p->motor_run,
                       p->gear_efficiency,    p->ratio,
                       p->adapter_efficiency, p->grip};
  for (size_t i = 0; i < sizeof positive / sizeof positive[0]; ++i)
    if (!isfinite(positive[i]) || positive[i] <= 0)
      return false;
  if (p->gear_efficiency > 1 || p->adapter_efficiency > 1 ||
      p->upstream_backlash > 1500 ||
      p->downstream_backlash > 1500 - p->upstream_backlash)
    return false;
  for (size_t i = 0; i < 2; ++i)
    if (!isfinite(p->breakaway[i]) || p->breakaway[i] < 0)
      return false;
  p->knots = calloc(p->count, sizeof(*p->knots));
  if (!p->knots)
    return false;
  for (unsigned i = 0; i < p->count; ++i) {
    load_knot *k = &p->knots[i];
    if (fscanf(f, "%lf%lf%lf", &k->pos, &k->forward, &k->reverse) != 3 ||
        !isfinite(k->pos) || !isfinite(k->forward) || !isfinite(k->reverse) ||
        k->forward < 0 || k->reverse < 0 ||
        (i && k->pos <= p->knots[i - 1].pos)) {
      free(p->knots);
      return false;
    }
  }
  p->upstream_play = p->upstream_backlash / 2;
  p->downstream_play = p->downstream_backlash / 2;
  p->enabled = true;
  return true;
}

static double running_load(const load_plant *p, bool positive) {
  double x = (double)p->knob;
  unsigned lo = 0, hi = p->count - 1;
  while (hi - lo > 1) {
    unsigned mid = lo + (hi - lo) / 2;
    if (x < p->knots[mid].pos)
      hi = mid;
    else
      lo = mid;
  }
  const load_knot *a = &p->knots[lo], *b = &p->knots[hi];
  double first = positive ? a->forward : a->reverse;
  double last = positive ? b->forward : b->reverse;
  if (x <= a->pos || lo == hi)
    return first;
  if (x >= b->pos)
    return last;
  return first + (last - first) * (x - a->pos) / (b->pos - a->pos);
}

enum transmission { BLOCKED, UPSTREAM_GAP, DOWNSTREAM_GAP, CUP_SLIP, DRIVEN };

static bool has_play(unsigned position, unsigned span, bool positive) {
  return positive ? position < span : position > 0;
}

/* Try one physical motor microstep. Only an already-contacting transmission
 * reflects knob torque back to the motor. Both gaps retain their flank state
 * when the rails, controller, or commanded direction changes. */
static enum transmission advance(load_plant *p, bool positive, bool starting) {
  int dir = positive ? 1 : -1;
  if (!p->enabled) {
    p->rotor += dir;
    p->spindle += dir;
    p->knob += dir;
    return DRIVEN;
  }
  bool upstream = has_play(p->upstream_play, p->upstream_backlash, positive);
  bool downstream =
      has_play(p->downstream_play, p->downstream_backlash, positive);
  double demand = 0;
  if (!upstream && !downstream) {
    demand = running_load(p, positive);
    if (!p->knob_moving)
      demand += p->breakaway[positive ? 1 : 0];
  }
  double reflected = demand / (p->ratio * p->adapter_efficiency);
  double transmitted = reflected < p->grip ? reflected : p->grip;
  double motor = starting ? p->motor_start : p->motor_run;
  if (motor * (45.0 / 17.0) * p->gear_efficiency <= transmitted) {
    p->knob_moving = false;
    return BLOCKED;
  }
  p->rotor += dir;
  p->knob_moving = false;
  if (upstream) {
    p->upstream_play = positive ? p->upstream_play + 1 : p->upstream_play - 1;
    return UPSTREAM_GAP;
  }
  p->spindle += dir;
  if (downstream) {
    p->downstream_play =
        positive ? p->downstream_play + 1 : p->downstream_play - 1;
    return DOWNSTREAM_GAP;
  }
  if (reflected >= p->grip)
    return CUP_SLIP;
  p->knob += dir;
  p->knob_moving = true;
  return DRIVEN;
}

void load_plant_engage(load_plant *p, unsigned translator_index) {
  int physical_phase = (int)((p->rotor % 32 + 32) % 32);
  int gap = ((int)translator_index - physical_phase + 48) % 32 - 16;
  ++p->engagements;
  p->knob_moving = false;
  p->lost_sync = false;
  /* Nearest-equivalent rotor vector, one physical increment at a time, with
   * static available torque. No STEP was emitted for these increments. */
  for (int i = 0; i < abs(gap); ++i) {
    if (advance(p, gap > 0, true) == BLOCKED) {
      ++p->alignment_blocked;
      p->lost_sync = true;
      break;
    }
    ++p->alignment_steps;
  }
  p->knob_moving = false;
}

void load_plant_step(load_plant *p, bool positive, bool first,
                     unsigned interval_ms) {
  p->commanded += positive ? 1 : -1;
  ++p->emitted;
  if (first)
    p->knob_moving = false;
  enum transmission result = BLOCKED;
  if (!p->lost_sync && (!p->enabled || interval_ms == p->period))
    result = advance(p, positive, first);
  switch (result) {
  case BLOCKED:
    ++p->stalled;
    p->lost_sync = true;
    p->knob_moving = false;
    break;
  case UPSTREAM_GAP:
    ++p->upstream_takeup;
    ++p->takeup;
    break;
  case DOWNSTREAM_GAP:
    ++p->downstream_takeup;
    ++p->takeup;
    break;
  case CUP_SLIP:
    ++p->slipped;
    break;
  case DRIVEN:
    break;
  }
}
