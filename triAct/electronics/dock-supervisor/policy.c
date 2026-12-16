#include "policy.h"
static bool all(uint32_t x, uint32_t v) { return (x & v) == v; }
#define ORIGINAL (REGISTERED | EXCLUSIVE | CUSTODY)
#define DEAD (B(X_OFF) | B(Y_OFF) | B(EXT_OFF) | B(CND_OFF))
#define RETURNED (B(XA_RETURN) | B(XB_RETURN) | B(EA_RETURN) | B(EB_RETURN))
#define PICKED (B(XA_PICK) | B(XB_PICK) | B(EA_PICK) | B(EB_PICK))
static uint32_t trip(struct ds *s, enum fault f) {
  if (s->phase == PIN || s->phase == PREPIN)
    s->off_at = s->last_tick;
  s->phase = TRIPPED;
  s->fault = f;
  s->arm_low = false;
  s->quiet = false;
  return s->outputs = 0;
}
void ds_init(struct ds *s, uint32_t now) {
  *s = (struct ds){
      .phase = DISARMED, .fault = BOOT, .off_at = now, .phase_at = now};
}
void ds_request(struct ds *s, enum mode m, unsigned predicates, uint32_t now) {
  if (s->valid_cmd && s->phase != DISARMED && s->phase != TRIPPED &&
      now - s->last_cmd >= 80) {
    s->last_tick = now;
    trip(s, EXPIRED);
  }
  s->req = m;
  s->mask = predicates;
  s->last_cmd = now;
  s->valid_cmd = true;
}
static unsigned needed(enum mode m) {
  switch (m) {
  case XY:
    return ORIGINAL;
  case EXT:
    return ORIGINAL | SEAT_IMAGE;
  case LOCATE:
    return ORIGINAL | APPROACH;
  case WITHDRAW:
    return ORIGINAL | POST_IMAGE;
  default:
    return 0;
  }
}
static bool exactly(uint32_t x, unsigned hi, unsigned lo) {
  return (x & B(hi)) && !(x & B(lo));
}
static bool stowed(uint32_t x) {
  return all(x, B(X_CLEAR) | B(CLIP_C) | B(GATE_C) | B(Z_LOCK)) &&
         !(x & (B(X_STAGE) | B(X_CASS) | B(CLIP_O) | B(GATE_O) | B(Z_FREE)));
}
uint32_t ds_tick(struct ds *s, uint32_t x, bool key, bool arm, bool pg,
                 uint32_t now) {
  s->last_tick = now;
  bool edge = arm && !s->prev_arm && s->arm_low;
  s->prev_arm = arm;
  if (!arm)
    s->arm_low = true;
  bool home = exactly(x, CLEAR, SEATED) && exactly(x, RETRACT, AWAY);
  bool seat = exactly(x, SEATED, CLEAR) && exactly(x, AWAY, RETRACT);
  bool transit = exactly(x, CLEAR, SEATED) && exactly(x, AWAY, RETRACT);
  bool good = key && pg && all(x, B(READER_OK) | B(CHAIN) | B(LOADER_OK));
  bool neutral = all(x, DEAD | RETURNED) && !(x & PICKED);
  bool fresh = s->valid_cmd && now - s->last_cmd < 80;
  bool unarmed = s->phase == DISARMED || s->phase == TRIPPED;
  bool waiting = unarmed || s->phase == NEUTRAL;
  if (waiting && s->req == OFF && fresh && good && neutral && stowed(x) &&
      (home || seat)) {
    if (!s->quiet) {
      s->quiet = true;
      s->quiet_at = now;
    }
  } else if (!waiting || !good || !neutral || !stowed(x) || !(home || seat) ||
             !fresh) {
    s->quiet = false;
  }
  if (unarmed) {
    if (edge && s->req == OFF && s->quiet && now - s->quiet_at >= 350) {
      s->phase = NEUTRAL;
      s->fault = NONE;
      s->last_xy_on = now;
      s->phase_at = now;
    } else
      return s->outputs = 0;
  }
  if (!good || !fresh || (!home && !seat && !transit))
    return trip(s, !fresh ? EXPIRED : INTERLOCK);
  if ((s->mask & needed(s->req)) != needed(s->req))
    return trip(s, PREREQUISITE);
  if (s->phase == SPENT) {
    if (!neutral || !(s->travel == LOCATE ? seat : home))
      return trip(s, UNEXPECTED);
    if (now - s->off_at < 60 && (s->req == OFF || s->req == s->travel))
      return s->outputs = B(HEALTH) | (seat ? B(MH) : B(MS));
    if (s->req == s->travel)
      return s->outputs = B(HEALTH);
    if (s->req != OFF)
      return trip(s, DIRECT_SWAP);
  }
  if (s->req == OFF) {
    if (s->phase == PIN || s->phase == PREPIN)
      return trip(s, UNEXPECTED);
    if (s->phase != NEUTRAL) {
      s->phase = NEUTRAL;
      s->phase_at = now;
      s->quiet = false;
    }
    if (!neutral && now - s->phase_at >= 1250)
      return trip(s, MIRROR);
    return s->outputs = B(HEALTH);
  }
  if (s->phase == NEUTRAL) {
    // A command that arrives before the independently measured neutral interval
    // is never queued.
    if (!s->quiet || !neutral || now - s->quiet_at < 350)
      return trip(s, PREREQUISITE);
    s->quiet = false;
    s->phase_at = now;
    if (s->req == XY) {
      if (now - s->last_xy_on < 2100)
        return trip(s, PREREQUISITE);
      s->last_xy_on = now;
      s->phase = STAGE;
    } else if (s->req == EXT) {
      if (!stowed(x))
        return trip(s, PREREQUISITE);
      s->phase = LOADER;
    } else if (s->req == LOCATE || s->req == WITHDRAW) {
      if (now - s->off_at < 30500 || !(s->req == LOCATE ? home : seat))
        return trip(s, PREREQUISITE);
      s->travel = s->req;
      s->phase = PREPIN;
      s->departed = false;
    } else
      return trip(s, PREREQUISITE);
  }
  if (s->phase == STAGE || s->phase == LOADER) {
    bool xy = s->phase == STAGE;
    if (s->req != (xy ? XY : EXT))
      return trip(s, DIRECT_SWAP);
    uint32_t want_return =
        xy ? (B(EA_RETURN) | B(EB_RETURN)) : (B(XA_RETURN) | B(XB_RETURN));
    uint32_t want_pick =
        xy ? (B(XA_PICK) | B(XB_PICK)) : (B(EA_PICK) | B(EB_PICK));
    if (!all(x, want_return) || ((x & PICKED) & ~want_pick))
      return trip(s, MIRROR);
    if (xy ? (!home || !stowed(x) || !(x & B(EXT_OFF)))
           : (!seat ||
              !all(x, B(FOCUS_PARK) | B(X_OFF) | B(Y_OFF) | B(CND_OFF))))
      return trip(s, INTERLOCK);
    if (now - s->phase_at >= 120 &&
        (!all(x, want_pick) || (x & (RETURNED ^ want_return))))
      return trip(s, MIRROR);
    return s->outputs = B(HEALTH) | (xy ? B(XA) | B(XB) : B(EA) | B(EB));
  }
  if (s->req != s->travel || !neutral || !stowed(x) || !(x & B(FOCUS_PARK)))
    return trip(s, INTERLOCK);
  bool locate = s->travel == LOCATE;
  bool origin = locate ? home : seat;
  bool destination = locate ? seat : home;
  if (s->phase == PREPIN) {
    if (!origin)
      return trip(s, UNEXPECTED);
    if (now - s->phase_at >= 60) {
      s->phase = PIN;
      s->phase_at = now;
    }
  } else if (s->phase == PIN) {
    if (now - s->phase_at >= 9450 ||
        (!s->departed && now - s->phase_at >= 1470))
      return trip(s, TIMEOUT);
    if (destination) {
      if (!s->departed)
        return trip(s, UNEXPECTED);
      s->off_at = now;
      s->phase = SPENT;
      // Open direction and RUN immediately; leave the other valid end code
      // visible to DM1 for one bounded readback interval while the motor is
      // inhibited.
      return s->outputs = B(HEALTH) | (seat ? B(MH) : B(MS));
    }
    if (s->departed && origin)
      return trip(s, UNEXPECTED);
    s->departed |= transit;
  } else
    return trip(s, UNEXPECTED);
  uint32_t more = (home || transit ? B(MS) : 0) | (seat || transit ? B(MH) : 0);
  return s->outputs = B(HEALTH) | B(RUN) | more |
                      (s->phase == PIN ? B(locate ? SEAT : HOME) : 0);
}
