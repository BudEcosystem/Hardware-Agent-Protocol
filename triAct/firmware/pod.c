#include "pod.h"
#include <limits.h>

/* Millisecond deadlines are always less than half of the unsigned clock range away. */
static bool due(uint32_t now, uint32_t deadline) { return now - deadline < 0x80000000u; }
static bool valid_lease(int32_t ms) { return ms >= 50 && ms <= 3000; }
static bool leased(const pod_state *p) { return p->mode >= POD_CLAIMED && p->mode <= POD_HOLD; }
static bool probe_time_fits(const pod_state *p, uint32_t now, uint32_t remaining_ms) {
    return p->probe_claim_fresh && !due(now + remaining_ms, p->probe_enable_deadline_ms);
}
static bool same(const pod_request *x, const pod_request *y) {
    return x->op == y->op && x->boot == y->boot && x->owner == y->owner &&
           x->sequence == y->sequence && x->a == y->a && x->b == y->b && x->c == y->c;
}

void pod_init(pod_state *p, uint32_t verified_boot) {
    *p = (pod_state){.boot = verified_boot, .mode = POD_IDLE};
    if (verified_boot == 0 || verified_boot == UINT32_MAX)
        pod_trip(p, POD_STORAGE);
}

void pod_trip(pod_state *p, enum pod_fault why) {
    if (p->fault == POD_HEALTHY)
        p->fault = why;
    p->bridge_enabled = p->permit = false;
    p->phase_known = false;
    p->mode = POD_TRIPPED;
}

static void supervise(pod_state *p, uint32_t now, pod_inputs in) {
    /* Latch expiry even across a full clock revolution of renewed ownership. */
    if (p->probe_claim_fresh && due(now, p->probe_enable_deadline_ms))
        p->probe_claim_fresh = false;
    if (!p->permit && !p->bridge_enabled && in.vm_mv < 1000u)
        p->probe_spent = false;
    if (p->clutch_monitored) {
        enum pod_clutch state = (p->fault != POD_HARDWARE &&
            in.clutch >= POD_CL_ENGAGED && in.clutch <= POD_CL_INVALID)
            ? in.clutch : POD_CL_INVALID;
        bool resting = p->mode != POD_MOVING && p->mode != POD_SETTLING;
        bool lost = p->clutch_initialized &&
            ((p->clutch_state == POD_CL_ENGAGED && state != POD_CL_ENGAGED) ||
             (resting && (in.encoder_activity != p->previous_activity || in.encoder != p->previous_encoder)) ||
             in.invalid_edges != p->previous_invalid);
        p->clutch_state = state;
        p->previous_activity = in.encoder_activity;
        p->previous_encoder = in.encoder;
        p->previous_invalid = in.invalid_edges;
        p->clutch_initialized = true;
        if (lost) {
            if (p->clutch_epoch < INT32_MAX) ++p->clutch_epoch;
            if (p->clutch_epoch == INT32_MAX) {
                p->fault = POD_STORAGE; /* permanent even if another fault was already latched */
                pod_trip(p, POD_STORAGE);
            }
            p->phase_known = false;
        }
        if (leased(p) && (lost || state != POD_CL_ENGAGED)) pod_trip(p, POD_MANUAL);
    }
    /* Logic and the encoder remain live with the motor off. Once a change was
     * seen, returning by hand to the old count cannot restore the phase witness. */
    if ((p->mode == POD_IDLE || p->mode == POD_CLAIMED) && p->phase_known &&
        (in.encoder != p->resting_encoder || in.invalid_edges != p->error_origin))
        p->phase_known = false;
    if (!leased(p))
        return;
    if (due(now, p->deadline_ms)) {
        pod_trip(p, POD_LEASE);
        return;
    }
    if (p->mode == POD_CLAIMED)
        return;
    if (p->probe && p->mode == POD_WAKING && !p->probe_claim_fresh) {
        pod_trip(p, POD_CLOCK);
        return;
    }
    if (in.vm_mv < POD_MIN_VM_MV) {
        pod_trip(p, POD_RAIL);
        return;
    }
    if (in.invalid_edges != p->error_origin) {
        pod_trip(p, POD_ENCODER);
        return;
    }
    if (p->bridge_enabled && (p->mode != POD_WAKING || due(now, p->next_ms)) && in.driver_fault) {
        pod_trip(p, POD_DRIVER);
        return;
    }
    if ((p->mode == POD_READY || p->mode == POD_WAKING || p->mode == POD_HOLD) && in.encoder != p->resting_encoder) {
        pod_trip(p, POD_MANUAL);
        return;
    }
    /* 96 edges/output turn, 17:45 tooth pair and 160 microsteps/motor turn.
     * Compare to spindle-side displacement after take-up. The same three-edge
     * fault window applies to legacy zero-play and characterized axes.
     * The widened subtraction avoids overflow if a counter is disconnected or corrupt. */
    int64_t observed = ((int64_t)in.encoder - p->encoder_origin) * p->encoder_sign;
    if (p->probe) {
        int64_t delta = ((int64_t)in.encoder - p->probe_last_encoder) * p->encoder_sign;
        int32_t low = p->probe_lower * 17, high = p->probe_upper * 17;
        /* Outside the known signed train, a reverse edge is immediately inconsistent.
         * At settlement allow only rounding to the two possible integer edge counts.
         * Mid-train the existing three-edge transient allowance still applies. */
        int slack = (p->mode == POD_HOLD || (p->mode == POD_SETTLING && due(now, p->next_ms))) ? 74 : 225;
        if ((p->positive ? delta < 0 : delta > 0) ||
            observed * 75 < low - slack || observed * 75 > high + slack)
            pod_trip(p, POD_FOLLOWING);
        p->probe_last_encoder = in.encoder;
        return;
    }
    int64_t error = observed * 75 - (int64_t)p->modeled_spindle * 17;
    if (error < -225 || error > 225)
        pod_trip(p, POD_FOLLOWING);
}

enum pod_pulse pod_tick(pod_state *p, uint32_t now, pod_inputs in) {
    supervise(p, now, in);
    if (p->mode == POD_SETTLING && due(now, p->next_ms)) {
        p->resting_encoder = in.encoder;
        p->mode = POD_HOLD;
        return POD_NO_PULSE;
    }
    if (p->mode != POD_WAKING && p->mode != POD_MOVING)
        return POD_NO_PULSE;
    if (!due(now, p->next_ms))
        return POD_NO_PULSE;
    if (now - p->next_ms > 2u) {
        pod_trip(p, POD_CLOCK);
        return POD_NO_PULSE;
    }
    if (p->mode == POD_WAKING && !p->bridge_enabled) {
        /* Dry STEP requests are one ms apart. Re-budget before every preload
         * and at the actual winding-enable tick, including phase zero. */
        if (p->probe && !probe_time_fits(p, now, p->preload_remaining + POD_ENABLE_MS)) {
            pod_trip(p, POD_CLOCK);
            return POD_NO_PULSE;
        }
        /* EN/nFAULT must actually be low while the awake indexer is dry-clocked. */
        if (!in.driver_fault) {
            pod_trip(p, POD_DRIVER);
            return POD_NO_PULSE;
        }
        if (p->preload_remaining) {
            --p->preload_remaining;
            p->next_ms = now + 1u; /* hardware one-shot is finished well before the next edge */
            return POD_PRELOAD_PULSE;
        }
        p->bridge_enabled = true;
        p->next_ms = now + POD_ENABLE_MS;
        return POD_NO_PULSE;
    }
    p->mode = POD_MOVING;
    p->phase_index = (uint8_t)((p->phase_index + (p->positive ? 1u : 31u)) % POD_PHASE_COUNT);
    p->position += p->positive ? 1 : -1;
    if (p->probe) {
        /* The two limiting starts are opposite flanks. Motion is one-way,
         * so propagating those endpoints encloses every starting contact. */
        int32_t far = p->position, near = far + (p->positive ? -(int)p->play_width : (int)p->play_width);
        p->probe_lower = (int8_t)(p->positive ? (near > 0 ? near : 0) : far);
        p->probe_upper = (int8_t)(p->positive ? far : (near < 0 ? near : 0));
    } else if (p->positive && p->play_flank < p->play_width)
        ++p->play_flank;
    else if (!p->positive && p->play_flank > 0)
        --p->play_flank;
    else
        p->modeled_spindle += p->positive ? 1 : -1;
    if (p->position == p->target) {
        p->mode = POD_SETTLING;
        p->next_ms = now + 12u;
    } else {
        p->next_ms = now + p->interval_ms;
    }
    return POD_DRIVE_PULSE;
}

static void start_train(pod_state *p, const pod_request *r, uint32_t now) {
    p->positive = r->a > 0;
    p->target = p->position + r->a;
    p->interval_ms = (uint32_t)r->b;
    p->move_sequence = r->sequence;
    p->mode = POD_WAKING;
    p->preload_remaining = p->permit ? 0 : p->phase_index;
    p->next_ms = now + (p->permit ? 1u : POD_WAKE_MS);
    p->permit = true;
}

enum pod_status pod_command(pod_state *p, const pod_request *r, uint32_t now, pod_inputs in) {
    supervise(p, now, in);
    if (r->op == POD_READ)
        return POD_OK;
    if (r->op == POD_STOP) {
        if (p->permit && p->mode != POD_HOLD) p->phase_known = false;
        p->bridge_enabled = p->permit = false;
        if (p->mode != POD_TRIPPED)
            p->mode = POD_IDLE;
        return POD_OK;
    }
    if (r->boot != p->boot)
        return POD_OLD_BOOT;
    if (p->last_valid && same(r, &p->last) && !(p->clutch_monitored && p->mode == POD_TRIPPED))
        return POD_DUPLICATE;
    if (r->owner != p->owner)
        return POD_OLD_OWNER;
    if (p->fault == POD_STORAGE || p->fault == POD_HARDWARE)
        return POD_TRIP;
    if (r->op == POD_CLAIM) {
        if (p->mode != POD_IDLE)
            return p->mode == POD_TRIPPED ? POD_TRIP : POD_BUSY;
        if (p->clutch_monitored &&
            (p->clutch_state != POD_CL_ENGAGED || r->b >= 0 ||
             (uint32_t)(-(int64_t)r->b - 1) != p->clutch_epoch || r->c != in.encoder))
            return POD_NO_REFERENCE;
        if (!valid_lease(r->a) || (!p->clutch_monitored && (r->b || r->c)) || !r->sequence)
            return POD_BAD_ARGS;
        if (p->owner == UINT32_MAX) {
            pod_trip(p, POD_STORAGE);
            return POD_TRIP;
        }
        ++p->owner;
        p->sequence = 0;
        p->move_sequence = 0;
        p->position = p->target = 0;
        p->claim_invalid = in.invalid_edges;
        p->claim_epoch = p->clutch_epoch;
        p->probe_enable_deadline_ms = now + POD_PROBE_ENGAGE_MS;
        p->probe_claim_fresh = true;
        p->probe = false;
        p->mode = POD_CLAIMED;
        p->deadline_ms = now + (uint32_t)r->a;
    } else {
        if (!r->sequence || r->sequence != p->sequence + 1u)
            return POD_SEQUENCE;
        if (r->op == POD_RECOVER_MANUAL) {
            if (!p->clutch_monitored || p->mode != POD_TRIPPED || p->fault != POD_MANUAL ||
                p->permit || p->bridge_enabled || p->clutch_state != POD_CL_ENGAGED ||
                p->claim_epoch >= p->clutch_epoch || r->b >= 0 ||
                (uint32_t)(-(int64_t)r->b - 1) != p->clutch_epoch || r->c != in.encoder ||
                (uint32_t)r->a != in.invalid_edges || in.invalid_edges != p->claim_invalid ||
                in.invalid_edges == UINT32_MAX ||
                in.vm_mv < POD_MIN_VM_MV)
                return POD_TRIP;
            p->mode = POD_IDLE;
            p->fault = POD_HEALTHY;
            p->phase_known = false;
        } else if (r->op == POD_CLEAR) {
            if (r->a || r->b || r->c)
                return POD_BAD_ARGS;
            if (p->mode != POD_TRIPPED || in.vm_mv < POD_MIN_VM_MV ||
                (p->clutch_monitored && p->clutch_state != POD_CL_ENGAGED))
                return POD_TRIP;
            p->mode = POD_IDLE;
            p->fault = POD_HEALTHY;
        } else {
            if (!leased(p))
                return p->mode == POD_TRIPPED ? POD_TRIP : POD_NO_REFERENCE;
            switch (r->op) {
            case POD_REFERENCE:
            case POD_PHASE_REFERENCE: {
                if (p->mode != POD_CLAIMED)
                    return POD_BUSY;
                if (r->a < -100000 || r->a > 0 || r->b < 0 || r->b > 100000 || r->b <= r->a ||
                    (!r->c || r->c == INT32_MIN) ||
                    (r->op == POD_REFERENCE && r->c != 1 && r->c != -1))
                    return POD_BAD_ARGS;
                if (in.vm_mv < POD_MIN_VM_MV)
                    return POD_TRIP;
                if (r->op == POD_PHASE_REFERENCE) {
                    /* Signed 1 + phase + 32 * (flank + 65 * width). Width 0
                     * keeps the released protocol. Both contact coordinates must
                     * agree on a retained reference before any winding is enabled. */
                    unsigned code = (unsigned)((r->c > 0 ? r->c : -r->c) - 1);
                    bool retained = (code & POD_REF_RETAINED) != 0;
                    code &= ~POD_REF_RETAINED;
                    uint8_t phase = (uint8_t)(code % POD_PHASE_COUNT);
                    unsigned play = code / POD_PHASE_COUNT;
                    unsigned width = play / (POD_MAX_PLAY + 1u);
                    unsigned flank = play % (POD_MAX_PLAY + 1u);
                    if (width > POD_MAX_PLAY || flank > width)
                        return POD_BAD_ARGS;
                    if (retained && !p->phase_known)
                        return POD_NO_REFERENCE;
                    if (p->phase_known && (p->phase_index != phase ||
                        p->play_width != width || p->play_flank != flank))
                        return POD_NO_REFERENCE;
                    p->phase_index = phase;
                    p->play_width = (uint8_t)width;
                    p->play_flank = (uint8_t)flank;
                } else if (p->play_width) {
                    return POD_NO_REFERENCE;
                } else if (!p->phase_known) {
                    if (p->ever_referenced) return POD_NO_REFERENCE;
                    /* A first legacy reference declares a shaft already at the home vector. */
                    p->phase_index = 0;
                }
                p->modeled_spindle = 0;
                p->lower = r->a;
                p->upper = r->b;
                p->phase_known = p->ever_referenced = true;
                p->encoder_sign = r->c > 0 ? 1 : -1;
                p->encoder_origin = p->resting_encoder = in.encoder;
                p->error_origin = in.invalid_edges;
                p->mode = POD_READY;
                break;
            }
            case POD_PROBE_REFERENCE: {
                if (!p->clutch_monitored || p->clutch_state != POD_CL_ENGAGED ||
                    p->clutch_epoch != p->claim_epoch || in.invalid_edges != p->claim_invalid)
                    return POD_NO_REFERENCE;
                if (p->mode != POD_CLAIMED || p->probe || p->probe_spent || p->permit || p->bridge_enabled)
                    return POD_BUSY;
                if (!r->a || r->a < -POD_PROBE_MAX || r->a > POD_PROBE_MAX ||
                    r->b < 2 || r->b > 100 || !r->c || r->c == INT32_MIN)
                    return POD_BAD_ARGS;
                unsigned code = (unsigned)((r->c > 0 ? r->c : -r->c) - 1);
                unsigned width = code / POD_PHASE_COUNT;
                uint8_t phase = (uint8_t)(code % POD_PHASE_COUNT);
                if (width > POD_MAX_PLAY) return POD_BAD_ARGS;
                if (!probe_time_fits(p, now, POD_WAKE_MS + phase + POD_ENABLE_MS))
                    return POD_NO_REFERENCE;
                if (p->phase_known && (p->phase_index != phase || p->play_width != width))
                    return POD_NO_REFERENCE;
                if (in.vm_mv < POD_MIN_VM_MV) return POD_TRIP;
                p->probe = p->probe_spent = true;
                p->phase_known = false;
                p->ever_referenced = true;
                p->play_width = (uint8_t)width;
                p->play_flank = UINT8_MAX; /* no ordinary retained backlash registration */
                p->phase_index = phase;
                p->probe_lower = p->probe_upper = 0;
                p->modeled_spindle = 0;
                p->encoder_sign = r->c > 0 ? 1 : -1;
                p->probe_last_encoder = p->encoder_origin = p->resting_encoder = in.encoder;
                p->error_origin = in.invalid_edges;
                p->lower = r->a < 0 ? r->a : 0;
                p->upper = r->a > 0 ? r->a : 0;
                start_train(p, r, now);
                break;
            }
            case POD_MOVE:
                if (p->mode == POD_CLAIMED)
                    return POD_NO_REFERENCE;
                if (p->probe) return POD_NO_REFERENCE;
                if (p->mode != POD_READY && p->mode != POD_HOLD)
                    return POD_BUSY;
                if (!r->a || r->a < -1500 || r->a > 1500 || r->b < 2 || r->b > 100 || r->c)
                    return POD_BAD_ARGS;
                if (p->position + r->a < p->lower || p->position + r->a > p->upper)
                    return POD_RANGE;
                start_train(p, r, now);
                break;
            case POD_RENEW:
                if (!valid_lease(r->a) || r->b || r->c)
                    return POD_BAD_ARGS;
                p->deadline_ms = now + (uint32_t)r->a;
                break;
            case POD_RELEASE:
                if (r->a || r->b || r->c)
                    return POD_BAD_ARGS;
                if (p->mode != POD_HOLD || !p->permit || p->position != p->target)
                    return POD_BUSY;
                p->bridge_enabled = p->permit = false;
                p->mode = POD_IDLE;
                break;
            default:
                return POD_BAD_OPCODE;
            }
        }
        p->sequence = r->sequence;
    }
    p->last_valid = true;
    p->last = *r;
    return POD_OK;
}
