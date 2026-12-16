#include "loader.h"
#include "../firmware/pod.h"
#include <string.h>

static uint16_t u16(const uint8_t *p) {
  return (uint16_t)((unsigned)p[0] | (unsigned)p[1] << 8);
}
static uint32_t u32(const uint8_t *p) {
  return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 |
         (uint32_t)p[3] << 24;
}
static void put16(uint8_t *p, unsigned x) {
  p[0] = (uint8_t)x;
  p[1] = (uint8_t)(x >> 8);
}
static void put32(uint8_t *p, uint32_t x) {
  for (unsigned i = 0; i < 4; i++)
    p[i] = (uint8_t)(x >> (8 * i));
}
uint16_t loader_crc(const uint8_t *p, unsigned n) {
  uint16_t c = 0xffff;
  while (n--) {
    c ^= (uint16_t)((unsigned)*p++ << 8);
    for (unsigned i = 0; i < 8; i++)
      c = (uint16_t)((c & 0x8000u) ? (unsigned)c << 1 ^ 0x1021u
                                   : (unsigned)c << 1);
  }
  return c;
}
static bool expired(uint32_t now, uint32_t deadline) {
  return (int32_t)(now - deadline) >= 0;
}
static bool bits(uint32_t sample, uint32_t required) {
  return (sample & required) == required;
}
static unsigned index_of(uint32_t s) { return (s >> S_INDEX_1) & 7u; }
/* Desktop fixtures may present either board. Stock firmware reads the
 * original shared rail even if a future GPIO is left unconnected. */
#if defined(TRIACT_SPLIT_SUPPLY) || !defined(PICO_ON_DEVICE)
#define SEPARATE_RAIL_INPUTS
#endif
static bool glass_power(uint32_t s) {
#ifdef SEPARATE_RAIL_INPUTS
  if ((s & BIT(S_SPLIT_SUPPLY)) && (s & BIT(S_AUX_SUPPLY)))
    return false;
#endif
  return bits(s, BIT(S_MOTION) | BIT(S_CHAIN));
}
#ifdef SEPARATE_RAIL_INPUTS
static bool condenser_voltage(uint32_t s) {
  if (s & BIT(S_SPLIT_SUPPLY))
    return (s & BIT(S_AUX_SUPPLY)) != 0;
  return (s & BIT(S_MOTION)) != 0;
}
#else
#define condenser_voltage(s) ((s) & BIT(S_MOTION))
#endif
#ifdef SEPARATE_RAIL_INPUTS
static bool condenser_power(uint32_t s) {
  if (s & BIT(S_SPLIT_SUPPLY))
    return bits(s, BIT(S_AUX_SUPPLY) | BIT(S_CHAIN)) && !(s & BIT(S_MOTION));
  return glass_power(s);
}
#else
#define condenser_power glass_power
#endif
bool loader_aux_permitted(const loader *l, uint32_t sensors) {
  return condenser_power(sensors) && l->aux_owner && !l->owner && !l->index_outputs &&
         !l->aux_fenced;
}
static void revoke_aux(loader *l) {
  l->aux_owner = 0;
  l->aux_fenced = true;
}
static bool safe(uint32_t s) {
  return glass_power(s) &&
         bits(s, BIT(S_RACK) | BIT(S_IO_HEALTHY) | BIT(S_STAGE_SAFE));
}
static bool contradictory(uint32_t s) {
  unsigned xs = (s >> S_X_CLEAR) & 7u;
  return (xs && (xs & (xs - 1u))) || bits(s, BIT(S_Y_STAGE) | BIT(S_Y_SLOT)) ||
         bits(s, BIT(S_INDEX_BRAKED) | BIT(S_BRAKE_FREE)) ||
         bits(s, BIT(S_JAW_OPEN) | BIT(S_JAW_GRIP)) ||
         bits(s, BIT(S_CLIP_OPEN) | BIT(S_CLIP_CLOSED)) ||
         bits(s, BIT(S_GATE_OPEN) | BIT(S_GATE_CLOSED)) ||
         bits(s, BIT(S_STAGE_GLASS) | BIT(S_STAGE_EMPTY)) ||
         bits(s, BIT(S_SLOT_GLASS) | BIT(S_SLOT_EMPTY)) ||
         bits(s, BIT(S_GLASS_GRIP) | BIT(S_GRIP_EMPTY)) ||
         ((s & BIT(S_INDEX_VALID)) && index_of(s) >= 6);
}
static bool locked(uint32_t s) {
  return (s & (BIT(S_INDEX_BRAKED) | BIT(S_BRAKE_FREE))) == BIT(S_INDEX_BRAKED);
}
static bool free_only(uint32_t s) {
  return (s & (BIT(S_INDEX_BRAKED) | BIT(S_BRAKE_FREE))) == BIT(S_BRAKE_FREE);
}
static bool at_slot(unsigned slot, uint32_t s) {
  return (s & BIT(S_INDEX_VALID)) && index_of(s) + 1u == slot;
}
static void set_index(loader *l, enum index_phase phase, uint32_t now) {
  static const uint8_t pins[] = {
      0, IZ_WAKE, IZ_WAKE | IZ_RELEASE, IZ_WAKE | IZ_RELEASE | IZ_STEP, IZ_WAKE,
      0, IZ_WAKE};
  l->index_phase = (uint8_t)phase;
  l->index_at = now;
  l->lock_seen = false;
  l->index_outputs = pins[phase];
  l->io.index_pins(l->io.context, pins[phase]);
}
static void off(loader *l) {
  set_index(l, IZ_IDLE, 0);
  l->action = ACT_OFF;
  l->io.drive(l->io.context, ACT_OFF, l->slot);
}
static void invalidate(loader *l, enum loader_fault fault) {
  revoke_aux(l);
  l->fault = (uint8_t)fault;
  l->mode = 0;
  l->phase = 0;
  l->owner = 0;
  l->landed = false;
  l->reconciled = false;
  l->key_credit = false;
  l->key_seen_low = false;
  l->retained = false;
  l->monitor = false;
}
static void trip(loader *l, enum loader_fault fault) {
  off(l);
  invalidate(l, fault);
}
void loader_interrupt(loader *l) { trip(l, LF_POWER); }
static void index_fault(loader *l, enum loader_fault fault, uint32_t now) {
  /* Withdraw STEP and brake release immediately. A soft brake fault preserves
   * stationary Z torque only within the original live lease and physical
   * permit. The owner is revoked immediately and cannot extend that deadline.
   */
  if (!(l->index_outputs & IZ_WAKE)) {
    trip(l, fault);
    return;
  }
  set_index(l, IZ_FAULT_HOLD, now);
  l->action = ACT_HOLD;
  l->io.drive(l->io.context, ACT_HOLD, l->slot);
  invalidate(l, fault);
}
static bool stable_lock(loader *l, uint32_t now, bool valid) {
  if (!valid)
    l->lock_seen = false;
  else if (!l->lock_seen || now - l->lock_last > 15u) {
    l->lock_seen = true;
    l->lock_at = now;
  } else if (now - l->lock_at >= 20u)
    return true;
  l->lock_last = now;
  return false;
}
static bool index_tick(loader *l, uint32_t now, uint32_t s) {
  bool target = at_slot(l->slot, s);
  switch (l->index_phase) {
  case IZ_IDLE:
    if (!locked(s) || !(s & BIT(S_INDEX_VALID))) {
      trip(l, LF_SENSOR);
      return false;
    }
    l->index_origin = (uint8_t)(index_of(s) + 1u);
    set_index(l, target ? IZ_APPLYING : IZ_PREHOLD, now);
    break;
  case IZ_PREHOLD:
    if (!locked(s) || !at_slot(l->index_origin, s))
      index_fault(l, LF_SENSOR, now);
    else if (now - l->index_at >= 3u)
      set_index(l, IZ_RELEASING, now);
    break;
  case IZ_RELEASING:
    if (!at_slot(l->index_origin, s))
      index_fault(l, LF_SENSOR, now);
    else if (now - l->index_at >= 100u)
      index_fault(l, LF_TIMEOUT, now);
    else if (free_only(s))
      set_index(l, IZ_STEPPING, now);
    break;
  case IZ_STEPPING:
    if (!free_only(s))
      index_fault(l, LF_SENSOR, now);
    else if (target)
      set_index(l, IZ_APPLYING, now);
    break;
  case IZ_APPLYING:
    if (!target)
      index_fault(l, LF_SENSOR, now);
    else if (now - l->index_at >= 100u)
      index_fault(l, LF_TIMEOUT, now);
    else if (stable_lock(l, now, locked(s))) {
      set_index(l, IZ_LOCKED, now);
      return true;
    }
    break;
  default:
    break;
  }
  return false;
}
void loader_init(loader *l, loader_io io, uint64_t boot) {
  memset(l, 0, sizeof *l);
  l->io = io;
  l->boot = boot;
  off(l);
}
static uint32_t goal(enum action a) {
  switch (a) {
  case ACT_X_CLEAR:
    return BIT(S_X_CLEAR);
  case ACT_Y_STAGE:
    return BIT(S_Y_STAGE);
  case ACT_Y_SLOT:
    return BIT(S_Y_SLOT);
  case ACT_INDEX:
    return BIT(S_INDEX_VALID) | BIT(S_INDEX_BRAKED);
  case ACT_X_STAGE:
    return BIT(S_X_STAGE);
  case ACT_X_SLOT:
    return BIT(S_X_SLOT);
  case ACT_JAW_OPEN:
    return BIT(S_JAW_OPEN);
  case ACT_JAW_GRIP:
    return BIT(S_JAW_GRIP) | BIT(S_GLASS_GRIP) | BIT(S_SINGLE);
  case ACT_CLIP_OPEN:
    return BIT(S_CLIP_OPEN);
  case ACT_CLIP_CLOSE:
    return BIT(S_CLIP_CLOSED);
  case ACT_GATE_OPEN:
    return BIT(S_GATE_OPEN);
  case ACT_GATE_CLOSE:
    return BIT(S_GATE_CLOSED);
  default:
    return 0;
  }
}
#ifdef TRIACT_RETAINED_CASSETTE
#include "retained_sequence.h"
#else
static const enum action load[] = {
    ACT_Y_SLOT,     ACT_INDEX,      ACT_GATE_OPEN, ACT_X_SLOT,    ACT_JAW_GRIP,
    ACT_X_CLEAR,    ACT_GATE_CLOSE, ACT_Y_STAGE,   ACT_CLIP_OPEN, ACT_X_STAGE,
    ACT_CLIP_CLOSE, ACT_JAW_OPEN,   ACT_X_CLEAR,   ACT_OFF};
static const enum action unload[] = {
    ACT_Y_SLOT,    ACT_INDEX,    ACT_Y_STAGE,    ACT_X_STAGE,    ACT_JAW_GRIP,
    ACT_CLIP_OPEN, ACT_X_CLEAR,  ACT_CLIP_CLOSE, ACT_Y_SLOT,     ACT_GATE_OPEN,
    ACT_X_SLOT,    ACT_JAW_OPEN, ACT_X_CLEAR,    ACT_GATE_CLOSE, ACT_OFF};

static bool motion_constraints(const loader *l, enum action a, uint32_t s) {
  bool loading = l->mode == LD_LOAD_STAGE;
  if (a == ACT_INDEX || a == ACT_Y_STAGE || a == ACT_Y_SLOT)
    if (!(s & BIT(S_X_CLEAR)))
      return false;
  if (a == ACT_INDEX && !bits(s, BIT(S_GATE_CLOSED) | BIT(S_Y_SLOT)))
    return false;
  if (l->phase == 2 && !bits(s, BIT(S_INDEX_VALID) | BIT(S_INDEX_BRAKED) |
                                    BIT(loading ? S_SLOT_GLASS : S_SLOT_EMPTY)))
    return false;
  if (l->phase == 2 && index_of(s) + 1u != l->slot)
    return false;
  if (a == ACT_GATE_OPEN &&
      !bits(s, BIT(S_INDEX_VALID) | BIT(S_INDEX_BRAKED) | BIT(S_Y_SLOT) |
                   BIT(loading ? S_SLOT_GLASS : S_SLOT_EMPTY)))
    return false;
  if (a == ACT_CLIP_OPEN && loading && !(s & BIT(S_STAGE_EMPTY)))
    return false;
  if (a == ACT_X_STAGE &&
      !bits(s, BIT(S_Y_STAGE) | BIT(loading ? S_CLIP_OPEN : S_CLIP_CLOSED)))
    return false;
  if (a == ACT_X_SLOT &&
      (!bits(s, BIT(S_Y_SLOT) | BIT(S_GATE_OPEN) | BIT(S_INDEX_VALID) |
                    BIT(S_INDEX_BRAKED)) ||
       index_of(s) + 1 != l->slot))
    return false;
  /* The gripper must keep witnessing exactly one sheet through transit and
   * until the destination holds it. */
  unsigned pickup = 4u;
  unsigned release = 11u;
  if (l->phase > pickup && l->phase < release &&
      !bits(s, BIT(S_JAW_GRIP) | BIT(S_GLASS_GRIP) | BIT(S_SINGLE)))
    return false;
  if (l->phase == pickup && !(s & BIT(loading ? S_SLOT_GLASS : S_STAGE_GLASS)))
    return false;
  /* Source may lose its optical witness only once the withdrawn sheet clears
   * it. */
  if (l->phase > (loading ? 5u : 6u) &&
      !(s & BIT(loading ? S_SLOT_EMPTY : S_STAGE_EMPTY)))
    return false;
  if (l->phase >= release &&
      !bits(s, loading ? BIT(S_STAGE_GLASS) | BIT(S_CLIP_CLOSED)
                       : BIT(S_SLOT_GLASS) | BIT(S_INDEX_BRAKED)))
    return false;
  if (a == ACT_CLIP_CLOSE && loading && !(s & BIT(S_STAGE_GLASS)))
    return false;
  return true;
}
#endif
static void advance(loader *l, uint32_t now, uint32_t s) {
#ifdef TRIACT_RETAINED_CASSETTE
  const struct transfer_step *steps = l->mode == LD_LOAD_STAGE ? load : unload;
  struct transfer_step step = steps[l->phase];
  enum action a = step.output;
  /* The index step qualifies its own travel and locked dwell. Every subsequent
   * sample must still see the requested shelf, including at the other station. */
  if (!bits(s, step.contacts) || (l->phase > 1 && !at_slot(l->slot, s))) {
#else
  const enum action *steps = l->mode == LD_LOAD_STAGE ? load : unload;
  enum action a = steps[l->phase];
  if (!motion_constraints(l, a, s)) {
#endif
    index_fault(l, LF_SENSOR, now);
    return;
  }
  if (a != ACT_INDEX && !locked(s)) {
    trip(l, LF_SENSOR);
    return;
  }
  if (a == ACT_OFF) {
    bool loadop = l->mode == LD_LOAD_STAGE;
    if (!bits(s, BIT(S_X_CLEAR) | BIT(S_JAW_OPEN) | BIT(S_GATE_CLOSED) |
                     BIT(S_CLIP_CLOSED) |
                     BIT(loadop ? S_STAGE_GLASS : S_SLOT_GLASS)) ||
        (s & BIT(S_GLASS_GRIP))) {
      trip(l, LF_SENSOR);
      return;
    }
    off(l);
    l->mode = 0;
    l->landed = true;
    return;
  }
  if (l->action != a) {
    l->action = (uint8_t)a;
    l->phase_time = now;
    l->start_tick = now;
#ifdef TRIACT_RETAINED_CASSETTE
    l->endpoint_seen = false;
#endif
    l->io.drive(l->io.context, a, l->slot);
  }
  bool reached = bits(s, goal(a));
  if (a == ACT_INDEX) {
    if (now - l->phase_time >= 8000u) {
      index_fault(l, LF_TIMEOUT, now);
      return;
    }
    if (index_tick(l, now, s)) {
      l->action = ACT_HOLD;
      l->io.drive(l->io.context, ACT_HOLD, l->slot);
      ++l->phase;
    }
    return;
  }
  if (a == ACT_JAW_OPEN)
    reached = reached && (s & BIT(S_GRIP_EMPTY));
#ifdef TRIACT_RETAINED_CASSETTE
  /* At a handoff, a late first sample or an observation gap cannot pay the
   * endpoint dwell. The phase deadline applies even on a flickering signal. */
  if (now - l->phase_time >= 8000u) {
    trip(l, LF_TIMEOUT);
    return;
  }
  if (!reached || !l->endpoint_seen || now - l->last_endpoint_sample > 15u)
    l->start_tick = now;
  l->endpoint_seen = reached;
  l->last_endpoint_sample = now;
#endif
  if (reached) {
    /* Twenty consecutive milliseconds of sampled end state. No
     * elapsed-time-only success. */
    if (now - l->start_tick >= 20u) {
      l->action = ACT_HOLD;
      l->io.drive(l->io.context, ACT_HOLD, l->slot);
      l->phase++;
    }
  } else {
    l->start_tick = now;
    if (now - l->phase_time >= 8000u)
      trip(l, LF_TIMEOUT);
  }
}
/* Parked custody is held by housekeeping, independently of the switchable
 * motor rail and the optical head's working position. A change at any of
 * these contacts invalidates authorization even if the contacts recover. */
static uint32_t idle_pose(uint32_t s) {
#ifdef SEPARATE_RAIL_INPUTS
  s &= ~BIT(S_AUX_SUPPLY);
#endif
  return s & ~(BIT(S_MOTION) | BIT(S_STAGE_SAFE) | BIT(S_RECONCILE));
}
static bool witnessed_park(uint32_t s) {
  return !contradictory(s) &&
         bits(s, BIT(S_CHAIN) | BIT(S_RACK) | BIT(S_IO_HEALTHY) |
                     BIT(S_X_CLEAR) | BIT(S_JAW_OPEN) | BIT(S_GRIP_EMPTY) |
                     BIT(S_GATE_CLOSED) | BIT(S_CLIP_CLOSED) |
                     BIT(S_INDEX_BRAKED) | BIT(S_INDEX_VALID)) &&
         !(s & BIT(S_BRAKE_FREE)) &&
         ((s & BIT(S_STAGE_GLASS)) || (s & BIT(S_STAGE_EMPTY))) &&
         ((s & BIT(S_SLOT_GLASS)) || (s & BIT(S_SLOT_EMPTY)));
}
void loader_tick(loader *l, uint32_t now, uint32_t s) {
  /* A hub-selected EXT rail epoch serves one consumer. A local owner, stop or
   * local fault fences AX09 until the external motion rail is sampled off.
   * This never clears the loader fault or grants a cassette reconcile credit.
   */
  if (!condenser_voltage(s)) {
    revoke_aux(l);
    l->aux_saw_off = true;
    l->aux_active = false;
#ifdef SEPARATE_RAIL_INPUTS
    /* On the split carrier the glass supply can have a complete powered
     * transaction before the condenser is powered again. */
    if (s & BIT(S_SPLIT_SUPPLY))
      l->aux_selected = false;
#endif
  } else {
    if (l->aux_saw_off) {
      l->aux_saw_off = false;
      l->aux_fenced = false;
      l->aux_selected = false;
      if (!++l->aux_epoch)
        ++l->aux_epoch;
    }
#ifdef SEPARATE_RAIL_INPUTS
    if ((s & BIT(S_SPLIT_SUPPLY)) && (s & BIT(S_MOTION)))
      revoke_aux(l);
#endif
    if (!(s & BIT(S_CHAIN)) || (l->aux_owner && expired(now, l->aux_deadline)))
      revoke_aux(l);
  }
  if (l->index_phase == IZ_FAULT_HOLD) {
    if (!glass_power(s) || !(s & BIT(S_IO_HEALTHY)) ||
        expired(now, l->deadline) || stable_lock(l, now, locked(s)))
      off(l);
    l->last_sensor = s;
    return;
  }
  if (!l->owner && l->monitor &&
      (!witnessed_park(s) || l->retained_pose != idle_pose(s))) {
    ++l->custody_epoch;
    l->monitor = false;
    trip(l, LF_SENSOR);
  }
  if (!(s & BIT(S_RECONCILE)))
    l->key_seen_low = true;
  if (!l->owner && witnessed_park(s) && l->key_seen_low &&
      (s & BIT(S_RECONCILE)) && !(l->last_sensor & BIT(S_RECONCILE))) {
    l->key_credit = true;
    l->monitor = true;
    l->retained_pose = idle_pose(s);
    l->key_seen_low = false;
  }
  l->last_sensor = s;
  if (l->aux_active && expired(now, l->aux_until))
    l->aux_active = false;
  if (l->owner && expired(now, l->deadline)) {
    trip(l, LF_LEASE);
    return;
  }
  if (l->owner && (!safe(s) || contradictory(s))) {
    if (!glass_power(s) || !(s & BIT(S_IO_HEALTHY)))
      trip(l, glass_power(s) ? LF_SENSOR : LF_POWER);
    else
      index_fault(l, LF_SENSOR, now);
    return;
  }
  if (l->owner && !l->mode && !locked(s)) {
    trip(l, LF_SENSOR);
    return;
  }
  if (l->mode)
    advance(l, now, s);
}
static bool can_start(uint32_t s) {
  return safe(s) && !contradictory(s) &&
         bits(s, BIT(S_X_CLEAR) | BIT(S_JAW_OPEN) | BIT(S_GATE_CLOSED) |
                     BIT(S_CLIP_CLOSED) | BIT(S_INDEX_BRAKED) |
                     BIT(S_GRIP_EMPTY)) &&
         !(s & BIT(S_GLASS_GRIP));
}
static enum loader_status local(loader *l, const uint8_t *q, uint32_t now,
                                uint32_t s) {
  unsigned op = q[3];
  uint32_t epoch = u32(q + 4), hi = u32(q + 8), owner = u32(q + 12),
           seq = u32(q + 16), arg = u32(q + 20);
  if (op == LD_READ)
    return LD_OK;
  if (op == LD_STOP) {
    trip(l, LF_STOP);
    return LD_OK;
  }
  if (l->boot != ((uint64_t)hi << 32 | epoch))
    return LD_STALE;
  if (op == LD_AUX_ENABLE) {
    if (!condenser_power(s) || l->aux_fenced || !l->aux_epoch)
      return LD_INTERLOCK;
    if (l->owner || l->index_outputs || l->aux_selected)
      return LD_BUSY;
    if (!owner || seq != l->aux_epoch || arg < 200u || arg > 2000u)
      return LD_ARGS;
    l->aux_selected = true;
    l->aux_owner = owner;
    l->aux_lease = arg;
    l->aux_deadline = now + arg;
    return LD_OK;
  }
  if (!safe(s) || contradictory(s))
    return LD_INTERLOCK;
  if (op == LD_CLAIM) {
    if (l->owner || l->aux_active || l->aux_selected ||
        l->index_phase == IZ_FAULT_HOLD)
      return LD_BUSY;
    if (!owner || seq != 1 || arg < 200 || arg > 2000)
      return LD_ARGS;
    if (!can_start(s) || !(l->key_credit || l->retained))
      return LD_INTERLOCK;
    l->key_credit = false;
    l->retained = false;
    l->monitor = false;
    l->owner = owner;
    l->aux_fenced = true;
    l->seq = seq;
    l->deadline = now + arg;
    l->fault = LF_NONE;
    l->reconciled = true;
    l->landed = false;
    return LD_OK;
  }
  if (!l->owner || owner != l->owner)
    return LD_NOT_OWNER;
  if (seq != l->seq + 1u || !seq)
    return LD_SEQUENCE;
  if (op == LD_RENEW) {
    if (arg < 200 || arg > 2000)
      return LD_ARGS;
    l->deadline = now + arg;
  } else if (op == LD_RELEASE) {
    if (l->mode)
      return LD_BUSY;
    off(l);
    l->owner = 0;
    l->retained = l->landed && !l->fault && witnessed_park(s);
    l->monitor = l->retained;
    l->reconciled = l->retained;
    l->retained_pose = idle_pose(s);
  } else if (op == LD_LOAD_STAGE || op == LD_RETURN_SLOT) {
    if (l->mode || l->aux_active)
      return LD_BUSY;
    if (arg < 1 || arg > 6)
      return LD_ARGS;
    if (!l->reconciled || !can_start(s))
      return LD_INTERLOCK;
    if (!(s & BIT(op == LD_RETURN_SLOT ? S_STAGE_GLASS : S_STAGE_EMPTY)))
      return LD_INTERLOCK;
    l->mode = (uint8_t)op;
    l->phase = 0;
    l->slot = (uint8_t)arg;
    l->landed = false;
    l->cmd_seq = seq;
  } else
    return LD_ARGS;
  l->seq = seq;
  return LD_OK;
}
static void local_reply(const loader *l, const uint8_t *q, uint32_t s,
                        unsigned status, uint8_t *r) {
  memset(r, 0, 64);
  r[0] = 'T';
  r[1] = 'S';
  r[2] = 1;
  r[3] = q[3];
  r[4] = (uint8_t)status;
  r[5] = l->mode;
  r[6] = l->phase;
  r[7] = l->action;
  put32(r + 8, (uint32_t)l->boot);
  put32(r + 12, (uint32_t)(l->boot >> 32));
  put32(r + 16, l->owner);
  put32(r + 20, l->seq);
  put32(r + 24, s);
  put32(r + 28, l->cmd_seq);
  r[32] = l->fault;
  r[33] = l->slot;
  r[34] = (uint8_t)l->landed;
  r[35] = (uint8_t)l->reconciled;
  put32(r + 40, l->custody_epoch);
  r[44] = (uint8_t)(l->key_credit || l->retained);
  r[45] = l->index_phase;
  r[46] = l->index_outputs;
  r[47] = (uint8_t)loader_aux_permitted(l, s);
  put32(r + 48, l->aux_epoch);
  put32(r + 52, l->aux_owner);
#ifdef TRIACT_RETAINED_CASSETTE
  r[58] = 1; /* Grip-first sequence with positive mechanical handoffs. */
#endif
  put32(r + 36, u32(q + 16));
  put16(r + 60, u16(q + 30));
  put16(r + 62, loader_crc(r, 62));
}
static void align(loader *l) {
  unsigned i = 0;
  while (i < l->used &&
         (l->frame[i] != 'T' || (i + 1 < l->used && l->frame[i + 1] != 'P' &&
                                 l->frame[i + 1] != 'L')))
    i++;
  if (i) {
    memmove(l->frame, l->frame + i, l->used - i);
    l->used = (uint8_t)(l->used - i);
  }
}
bool loader_receive(loader *l, uint8_t byte, uint32_t now, uint32_t s,
                    uint8_t r[64]) {
  l->frame[l->used++] = byte;
  align(l);
  if (l->used < 32)
    return false;
  uint8_t q[32];
  memcpy(q, l->frame, 32);
  if (q[2] != 1 || q[28] || q[29] || u16(q + 30) != loader_crc(q, 30) ||
      (q[1] == 'L' && u32(q + 24))) {
    l->frame[0] = 0;
    align(l);
    return false;
  }
  l->used = 0;
  /* Only acquisitions in the I/O polling loop advance the two-contact dwell.
   * In particular a burst of READs must not turn a retained input into a second
   * sample. */
  if (l->owner && expired(now, l->deadline))
    trip(l, LF_LEASE);
  if (l->owner && !glass_power(s))
    trip(l, LF_POWER);
  if (q[1] == 'L') {
    local_reply(l, q, s, local(l, q, now, s), r);
    return true;
  }
  if (q[3] < POD_READ || q[3] > POD_PHASE_REFERENCE)
    return false;
  bool passive = q[3] == POD_READ || q[3] == POD_STOP;
  if (q[3] == POD_STOP && l->aux_owner)
    revoke_aux(l);
  if (l->aux_owner && expired(now, l->aux_deadline))
    revoke_aux(l);
  if (!passive && !loader_aux_permitted(l, s))
    return false;
  /* An attempted mutating exchange with lost response can have moved the pod.
   */
  if (!passive) {
    l->aux_active = true;
    l->aux_until = now + 3100;
  }
  if (!l->io.aux(l->io.context, q, r)) {
    if (l->aux_owner)
      revoke_aux(l);
    return false;
  }
  if (r[0] != 'T' || r[1] != 'R' || r[2] != 1 || r[3] != q[3] ||
      u32(r + 4) != u32(q + 12) || u16(r + 60) != u16(q + 30) ||
      u16(r + 62) != loader_crc(r, 62)) {
    if (l->aux_owner)
      revoke_aux(l);
    return false;
  }
  if (q[3] == POD_RELEASE) {
    bool released = r[8] == POD_OK && r[9] == POD_IDLE &&
                    r[10] == POD_HEALTHY && !(r[11] & 1u) &&
                    u32(r + 12) == u32(q + 4) && u32(r + 16) == u32(q + 8) &&
                    u32(r + 20) == u32(q + 12);
    revoke_aux(l);
    if (!released && r[8] == 0)
      return false; /* An apparent success without IDLE and inhibit is
                       ambiguous. */
    if (released)
      l->aux_active = false;
  } else if (!passive && r[8] == 0 && l->aux_owner)
    l->aux_deadline = now + l->aux_lease;
  if (q[3] == 6 && r[8] == 0 && !(r[11] & 1u))
    l->aux_active = false;
  return true;
}
