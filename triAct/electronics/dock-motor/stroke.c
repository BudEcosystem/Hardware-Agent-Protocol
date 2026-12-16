#include "stroke.h"

void stroke_init(struct stroke *s, uint32_t now) {
  *s = (struct stroke){.state = COOL, .off_at = now};
}

static uint32_t stop(struct stroke *s, uint32_t now, bool fault) {
  s->state = fault ? LOCKED : COOL;
  s->off_at = now;
  s->neutral = false;
  s->origin = 0;
  return 0;
}

uint32_t stroke_tick(struct stroke *s, uint32_t now, uint32_t p) {
  bool seat = (p & BIT(SEAT_REQ)) != 0, home = (p & BIT(HOME_REQ)) != 0;
  bool supplied =
      (p & (BIT(VM_OK) | BIT(DRV_OK))) == (BIT(VM_OK) | BIT(DRV_OK));
  bool base = supplied && (p & BIT(RUN_OK));
  uint32_t feedback = p & (BIT(Q_HOME) | BIT(Q_SEAT));
  if (s->state == LOCKED)
    return 0;
  if (s->state == COOL) {
    bool neutral =
        supplied && !home && !seat && !(p & BIT(WINDOW)) && !feedback;
    if (neutral && !s->neutral)
      s->neutral_since = now;
    s->neutral = neutral;
    if (neutral && now - s->neutral_since >= 100 && now - s->off_at >= 30000)
      s->state = READY;
    return 0;
  }
  if (s->state == READY) {
    if (!supplied || feedback)
      return stop(s, now, true);
    if (!home && !seat) {
      unsigned origin = 0;
      if (base && !(p & BIT(WINDOW))) {
        bool can_seat = (p & BIT(MORE_SEAT)) != 0,
             can_home = (p & BIT(MORE_HOME)) != 0;
        if (can_seat != can_home)
          origin = can_seat ? 1u : 2u;
      }
      if (s->origin != origin)
        s->origin_since = now;
      s->origin = origin;
      return 0;
    }
    // A bare request consumes this opportunity even when invalid.
    if (home == seat || !base || !(p & BIT(WINDOW)) ||
        s->origin != (home ? 2u : 1u) || now - s->origin_since < 20)
      return stop(s, now, false);
    s->home = home;
    s->request_at = now;
    s->departed = false;
    s->state = QUALIFY;
  }
  bool more = (p & BIT(s->home ? MORE_HOME : MORE_SEAT)) != 0;
  bool away_from_start = (p & BIT(s->home ? MORE_SEAT : MORE_HOME)) != 0;
  bool requested = s->home ? (home && !seat) : (seat && !home);
  uint32_t this_q = BIT(s->home ? Q_HOME : Q_SEAT);
  // A qualified-looking destination extinguishes the stroke even if the
  // supervisor simultaneously removes RUN or the request. It grants no other
  // mechanism power.
  if (s->state == RUNNING && s->departed && supplied && !more &&
      away_from_start && !feedback && !(home && seat) &&
      now - s->request_at < 9500)
    return stop(s, now, false);
  if (!base || !requested || !(p & BIT(WINDOW)) || now - s->request_at >= 9500)
    return stop(s, now, s->state != QUALIFY);
  if (s->state == QUALIFY || s->state == SETUP) {
    // Only a move from one uniquely identified end is accepted.
    if (!more || away_from_start || feedback)
      return stop(s, now, false);
    if (now - s->request_at < 5)
      return 0;
    if (s->state == QUALIFY) {
      s->state = SETUP;
      s->since = now;
      return BIT(ACTIVE);
    }
    // Allow the combinational asynchronous clear to release before clocking.
    if (now == s->since)
      return BIT(ACTIVE);
    s->state = FIRE;
    return BIT(ACTIVE) | BIT(s->home ? FIRE_HOME : FIRE_SEAT);
  }
  if (!more) {
    // Physical CLR already removed torque. This says nothing about valid
    // seating.
    return stop(s, now, !s->departed || !away_from_start);
  }
  if (feedback != this_q || (s->departed && !away_from_start))
    return stop(s, now, true);
  s->state = RUNNING;
  s->departed |= away_from_start;
  if (!s->departed && now - s->request_at >= 1500)
    return stop(s, now, true);
  return BIT(ACTIVE);
}
