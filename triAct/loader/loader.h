#ifndef TRIACT_LOADER_H
#define TRIACT_LOADER_H
#include <stdbool.h>
#include <stdint.h>

enum loader_op {
  LD_READ = 1,
  LD_STOP,
  LD_CLAIM,
  LD_RENEW,
  LD_LOAD_STAGE,
  LD_RETURN_SLOT,
  LD_RELEASE,
  LD_AUX_ENABLE
};
enum loader_status {
  LD_OK,
  LD_STALE,
  LD_ARGS,
  LD_INTERLOCK,
  LD_BUSY,
  LD_NOT_OWNER,
  LD_SEQUENCE,
  LD_UNKNOWN
};
enum loader_fault {
  LF_NONE,
  LF_STOP,
  LF_POWER,
  LF_LEASE,
  LF_SENSOR,
  LF_TIMEOUT
};
enum sensor_bit {
  S_MOTION,
  S_CHAIN,
  S_RACK,
  S_X_CLEAR,
  S_X_STAGE,
  S_X_SLOT,
  S_Y_STAGE,
  S_Y_SLOT,
  S_INDEX_VALID,
  S_INDEX_1,
  S_INDEX_2,
  S_INDEX_4,
  S_JAW_OPEN,
  S_JAW_GRIP,
  S_GLASS_GRIP,
  S_STAGE_GLASS,
  S_SLOT_GLASS,
  S_CLIP_OPEN,
  S_CLIP_CLOSED,
  S_GATE_OPEN,
  S_GATE_CLOSED,
  S_INDEX_BRAKED,
  S_IO_HEALTHY,
  S_SINGLE,
  S_STAGE_SAFE,
  S_RECONCILE,
  S_STAGE_EMPTY,
  S_SLOT_EMPTY,
  S_GRIP_EMPTY,
  S_BRAKE_FREE,
  S_SPLIT_SUPPLY,
  S_AUX_SUPPLY
};
#define BIT(i) (UINT32_C(1) << (i))
enum action {
  ACT_OFF,
  ACT_X_CLEAR,
  ACT_Y_STAGE,
  ACT_Y_SLOT,
  ACT_INDEX,
  ACT_X_STAGE,
  ACT_X_SLOT,
  ACT_JAW_OPEN,
  ACT_JAW_GRIP,
  ACT_CLIP_OPEN,
  ACT_CLIP_CLOSE,
  ACT_GATE_OPEN,
  ACT_GATE_CLOSE,
  ACT_HOLD
};
enum index_phase {
  IZ_IDLE,
  IZ_PREHOLD,
  IZ_RELEASING,
  IZ_STEPPING,
  IZ_APPLYING,
  IZ_LOCKED,
  IZ_FAULT_HOLD
};
enum index_output { IZ_WAKE = 1, IZ_RELEASE = 2, IZ_STEP = 4 };
typedef struct {
  void *context;
  bool (*aux)(void *, const uint8_t[32],
              uint8_t[64]); /* one turnaround, bounded timeout */
  void (*drive)(void *, enum action, unsigned);
  void (*index_pins)(void *, uint8_t outputs);
} loader_io;
typedef struct {
  loader_io io;
  uint64_t boot;
  uint32_t owner, seq, deadline, phase_time, aux_until, last_sensor, start_tick,
      cmd_seq, retained_pose, custody_epoch, index_at, lock_at, lock_last;
  uint8_t mode, phase, action, fault, slot, used, frame[32];
  uint32_t aux_epoch, aux_owner, aux_deadline, aux_lease;
  uint8_t index_phase, index_outputs, index_origin;
  bool lock_seen;
#ifdef TRIACT_RETAINED_CASSETTE
  bool endpoint_seen;
  uint32_t last_endpoint_sample;
#endif
  bool aux_active, aux_fenced, aux_saw_off, aux_selected;
  bool reconciled, landed, key_seen_low, key_credit, retained, monitor;
} loader;
uint16_t loader_crc(const uint8_t *p, unsigned n);
void loader_init(loader *l, loader_io io, uint64_t boot);
void loader_tick(loader *l, uint32_t now, uint32_t sensors);
bool loader_aux_permitted(const loader *l, uint32_t sensors);
void loader_interrupt(loader *l);
bool loader_receive(loader *l, uint8_t byte, uint32_t now, uint32_t sensors,
                    uint8_t reply[64]);
#endif
