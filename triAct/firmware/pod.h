#ifndef TRIACT_POD_H
#define TRIACT_POD_H

#include <stdbool.h>
#include <stdint.h>

enum pod_opcode {
    POD_READ = 1,
    POD_CLAIM,
    POD_REFERENCE,
    POD_MOVE,
    POD_RENEW,
    POD_STOP,
    POD_CLEAR,
    POD_RELEASE,
    POD_PHASE_REFERENCE,
    POD_PROBE_REFERENCE,
    POD_RECOVER_MANUAL
};
enum pod_mode {
    POD_IDLE,
    POD_CLAIMED,
    POD_READY,
    POD_WAKING,
    POD_MOVING,
    POD_SETTLING,
    POD_HOLD,
    POD_TRIPPED
};
enum pod_fault {
    POD_HEALTHY,
    POD_RAIL,
    POD_DRIVER,
    POD_LEASE,
    POD_ENCODER,
    POD_FOLLOWING,
    POD_MANUAL,
    POD_CLOCK,
    POD_STORAGE,
    POD_HARDWARE
};
enum pod_status {
    POD_OK,
    POD_DUPLICATE,
    POD_BAD_ARGS,
    POD_OLD_BOOT,
    POD_OLD_OWNER,
    POD_SEQUENCE,
    POD_BUSY,
    POD_NO_REFERENCE,
    POD_TRIP,
    POD_RANGE,
    POD_BAD_OPCODE
};

typedef struct {
    uint8_t op;
    uint32_t boot, owner, sequence;
    int32_t a, b, c;
} pod_request;

enum pod_clutch { POD_CL_UNSUPPORTED, POD_CL_ENGAGED, POD_CL_RELEASED, POD_CL_TRANSITION, POD_CL_INVALID };
typedef struct {
    uint16_t vm_mv;
    bool driver_fault;
    uint32_t invalid_edges;
    int32_t encoder;
    uint32_t encoder_activity; /* all observed A/B edges, including out-and-back */
    enum pod_clutch clutch;
} pod_inputs;

typedef struct {
    enum pod_mode mode;
    enum pod_fault fault;
    uint32_t boot, owner, sequence, move_sequence;
    uint32_t deadline_ms, next_ms, interval_ms, error_origin;
    int32_t position, target, lower, upper, encoder_origin, resting_encoder;
    int32_t modeled_spindle; /* displacement since this reference, motor-equivalent pulses */
    int32_t probe_last_encoder;
    uint32_t claim_invalid, claim_epoch, probe_enable_deadline_ms;
    int8_t probe_lower, probe_upper; /* allowed spindle movement since the unknown-flank claim */
    bool probe, probe_spent, probe_claim_fresh;
    uint8_t play_width, play_flank;
    int8_t encoder_sign;
    uint8_t phase_index, preload_remaining;
    bool permit, bridge_enabled, phase_known, ever_referenced, positive, last_valid;
    bool clutch_monitored, clutch_initialized;
    enum pod_clutch clutch_state;
    uint32_t clutch_epoch, previous_activity, previous_invalid;
    int32_t previous_encoder;
    pod_request last;
} pod_state;

void pod_init(pod_state *p, uint32_t verified_boot);
enum pod_status pod_command(pod_state *p, const pod_request *req, uint32_t now_ms,
                            pod_inputs inputs);
enum pod_pulse { POD_NO_PULSE, POD_DRIVE_PULSE, POD_PRELOAD_PULSE };
/* A preload pulse always uses forward DIR with the bridge disabled. Write outputs before launching
 * a non-repeating hardware pulse. Call at least every ms and around command processing.
 * All calls to the core must be serialized, including updates from interrupt context. */
enum pod_pulse pod_tick(pod_state *p, uint32_t now_ms, pod_inputs inputs);
void pod_trip(pod_state *p, enum pod_fault why);

#define POD_MIN_VM_MV 9300u
#define POD_WAKE_MS 30u
#define POD_ENABLE_MS 2u
#define POD_READ_PHASE 80 /* opt-in electrical diagnostics on passive READ */
#define POD_READ_CLUTCH 82 /* passive clutch diagnostic, either firmware revision */
#define POD_CLUTCH_TAG 0x434c5400u
#define POD_READ_PLAY 81  /* readback of the commissioned spindle model */
#define POD_READ_PROBE 83 /* signed spindle interval for a one-train, unknown-flank probe */
#define POD_READ_STAGE_CAP 84
#define POD_STAGE_CAP_TAG 0x53525001u /* SRP, port-guarded recovery protocol revision 1 */
#define POD_PROBE_MAX 8
#define POD_PROBE_ENGAGE_MS 200u /* exclusive claim-to-first-powered-step deadline */
#define POD_PHASE_COUNT 32u
#define POD_REF_RETAINED (1u << 18)
#define POD_MAX_PLAY 64u   /* maximum characterized upstream reversal travel in motor pulses */
#define POD_REQUEST_BYTES 32u
#define POD_REPLY_BYTES 64u
typedef struct {
    uint8_t data[POD_REQUEST_BYTES];
    uint8_t used;
} pod_decoder;
/* Feed one byte. True returns one syntactically valid request after CRC verification. */
bool pod_receive(pod_decoder *decoder, uint8_t byte, pod_request *out);
void pod_reply(uint8_t out[POD_REPLY_BYTES], const pod_state *p, const pod_request *req,
               enum pod_status status, uint32_t now_ms, pod_inputs inputs, const uint32_t uid[3]);

#endif
