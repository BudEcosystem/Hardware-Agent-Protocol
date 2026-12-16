#ifndef DS1_POLICY_H
#define DS1_POLICY_H
#include <stdbool.h>
#include <stdint.h>
enum input {
  SEATED,
  CLEAR,
  RETRACT,
  AWAY,
  READER_OK,
  X_OFF,
  Y_OFF,
  EXT_OFF,
  CND_OFF,
  XA_RETURN,
  XB_RETURN,
  EA_RETURN,
  EB_RETURN,
  XA_PICK,
  XB_PICK,
  EA_PICK,
  EB_PICK,
  X_CLEAR,
  X_STAGE,
  X_CASS,
  CLIP_C,
  CLIP_O,
  GATE_C,
  GATE_O,
  Z_LOCK,
  Z_FREE,
  FOCUS_PARK,
  CHAIN,
  LOADER_OK
};
enum output { XA, XB, EA, EB, RUN, SEAT, HOME, MS, MH, HEALTH };
enum mode { OFF, XY, EXT, LOCATE, WITHDRAW };
enum condition {
  REGISTERED = 1,
  EXCLUSIVE = 2,
  CUSTODY = 4,
  APPROACH = 8,
  SEAT_IMAGE = 16,
  POST_IMAGE = 32
};
enum phase { DISARMED, NEUTRAL, STAGE, LOADER, PREPIN, PIN, SPENT, TRIPPED };
enum fault {
  NONE,
  BOOT,
  EXPIRED,
  PREREQUISITE,
  DIRECT_SWAP,
  INTERLOCK,
  MIRROR,
  TIMEOUT,
  UNEXPECTED,
  USER_KEY
};
#define B(x) (UINT32_C(1) << (x))
struct ds {
  enum phase phase;
  enum mode req, travel;
  enum fault fault;
  uint32_t mask, outputs, last_cmd, phase_at, off_at, quiet_at, last_tick,
      last_xy_on;
  bool valid_cmd, quiet, arm_low, prev_arm, departed;
};
void ds_init(struct ds *, uint32_t);
void ds_request(struct ds *, enum mode, unsigned, uint32_t);
uint32_t ds_tick(struct ds *, uint32_t, bool key, bool button, bool power,
                 uint32_t);
#endif
