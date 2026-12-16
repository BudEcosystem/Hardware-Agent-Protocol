/* BHMS Hard Real-Time Inner Control Loop & Deadman Failsafe Engine (C11).
 *
 * Zero heap allocation, zero locks, zero garbage collection in the periodic loop.
 */
#define _POSIX_C_SOURCE 200809L

#include "bhms_rt.h"

#include <errno.h>
#include <math.h>
#include <sched.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>

static void write_failsafe(bhms_rt_loop_t *loop, bhms_rt_state_t new_state, const char *reason, uint64_t now_ns) {
    bhms_rt_shm_header_t *hdr = loop->hdr;
    uint32_t n = hdr->n_axes;
    for (uint32_t i = 0; i < n; ++i) {
        loop->current_output[i] = hdr->failsafe_values[i];
        hdr->last_output[i] = hdr->failsafe_values[i];
    }
    bhms_rt_state_t prev = (bhms_rt_state_t)atomic_load_explicit(&hdr->rt_state, memory_order_relaxed);
    atomic_store_explicit(&hdr->rt_state, (uint32_t)new_state, memory_order_release);
    if (prev != new_state) {
        atomic_fetch_add_explicit(&hdr->failsafe_trips, 1u, memory_order_relaxed);
        atomic_store_explicit(&hdr->last_failsafe_ns, now_ns, memory_order_relaxed);
        if (loop->on_failsafe) {
            loop->on_failsafe(loop->current_output, n, new_state, reason, now_ns, loop->user);
        }
    }
}

static void record_jitter(bhms_rt_loop_t *loop, uint64_t jitter_ns) {
    bhms_rt_shm_header_t *hdr = loop->hdr;
    loop->jitter_ring[loop->jitter_pos] = jitter_ns;
    loop->jitter_pos = (loop->jitter_pos + 1u) & 255u;
    if (loop->jitter_count < 256u) {
        loop->jitter_count++;
    }
    if (jitter_ns > loop->jitter_max) {
        loop->jitter_max = jitter_ns;
        atomic_store_explicit(&hdr->jitter_max_ns, jitter_ns, memory_order_relaxed);
    }
    if (jitter_ns > hdr->period_ns) {
        atomic_fetch_add_explicit(&hdr->deadline_misses, 1u, memory_order_relaxed);
    }
    /* Refresh p50 / p99 periodically using stack-only insertion sort (<= 256 elements, no heap). */
    if ((loop->jitter_pos & 31u) == 0u || loop->jitter_count < 16u) {
        uint64_t sorted[256];
        uint32_t n = loop->jitter_count;
        for (uint32_t i = 0; i < n; ++i) {
            uint64_t key = loop->jitter_ring[i];
            uint32_t j = i;
            while (j > 0 && sorted[j - 1] > key) {
                sorted[j] = sorted[j - 1];
                --j;
            }
            sorted[j] = key;
        }
        if (n > 0u) {
            uint32_t p50_i = n / 2u;
            uint32_t p99_i = (n * 99u) / 100u;
            if (p99_i >= n) p99_i = n - 1u;
            atomic_store_explicit(&hdr->jitter_p50_ns, sorted[p50_i], memory_order_relaxed);
            atomic_store_explicit(&hdr->jitter_p99_ns, sorted[p99_i], memory_order_relaxed);
        }
    }
}

static bhms_rt_reject_t apply_barrier(const bhms_rt_shm_header_t *hdr, const bhms_rt_slot_t *slot,
                                      double *out_vals, bool *was_clamped) {
    uint32_t n = hdr->n_axes;
    if (slot->n_vals != n) {
        return BHMS_RT_REJ_BAD_AXES;
    }
    *was_clamped = false;
    for (uint32_t i = 0; i < n; ++i) {
        double v = slot->values[i];
        if (!isfinite(v)) {
            return BHMS_RT_REJ_NON_FINITE;
        }
        double lo = hdr->min_bounds[i];
        double hi = hdr->max_bounds[i];
        if (isfinite(lo) && v < lo) {
            if (hdr->barrier_mode == BHMS_RT_BARRIER_REJECT) {
                return BHMS_RT_REJ_OUT_OF_RANGE;
            }
            v = lo;
            *was_clamped = true;
        }
        if (isfinite(hi) && v > hi) {
            if (hdr->barrier_mode == BHMS_RT_BARRIER_REJECT) {
                return BHMS_RT_REJ_OUT_OF_RANGE;
            }
            v = hi;
            *was_clamped = true;
        }
        out_vals[i] = v;
    }
    /* Optional L2 vector norm barrier over selected axes bitmask */
    if (hdr->norm_axes_mask != 0u && isfinite(hdr->max_l2_norm) && hdr->max_l2_norm > 0.0) {
        double sum_sq = 0.0;
        for (uint32_t i = 0; i < n; ++i) {
            if ((hdr->norm_axes_mask & (1u << i)) != 0u) {
                sum_sq += out_vals[i] * out_vals[i];
            }
        }
        double norm = sqrt(sum_sq);
        if (norm > hdr->max_l2_norm && norm > 0.0) {
            if (hdr->barrier_mode == BHMS_RT_BARRIER_REJECT) {
                return BHMS_RT_REJ_OUT_OF_RANGE;
            }
            double scale = hdr->max_l2_norm / norm;
            for (uint32_t i = 0; i < n; ++i) {
                if ((hdr->norm_axes_mask & (1u << i)) != 0u) {
                    out_vals[i] *= scale;
                }
            }
            *was_clamped = true;
        }
    }
    return BHMS_RT_OK;
}

void bhms_rt_loop_init(bhms_rt_loop_t *loop, bhms_rt_shm_header_t *hdr, bhms_rt_slot_t *slots,
                       bhms_rt_apply_fn on_apply, bhms_rt_failsafe_fn on_failsafe, void *user) {
    memset(loop, 0, sizeof(*loop));
    loop->hdr = hdr;
    loop->slots = slots;
    loop->on_apply = on_apply;
    loop->on_failsafe = on_failsafe;
    loop->user = user;
    loop->last_rearm_seen = atomic_load_explicit(&hdr->rearm_seq, memory_order_acquire);
    for (uint32_t i = 0; i < hdr->n_axes && i < BHMS_RT_MAX_AXES; ++i) {
        loop->current_output[i] = hdr->failsafe_values[i];
    }
}

bhms_rt_state_t bhms_rt_loop_tick(bhms_rt_loop_t *loop, uint64_t now_ns, uint64_t wakeup_jitter_ns) {
    bhms_rt_shm_header_t *hdr = loop->hdr;
    atomic_fetch_add_explicit(&hdr->ticks_total, 1u, memory_order_relaxed);
    atomic_store_explicit(&hdr->last_tick_ns, now_ns, memory_order_relaxed);
    record_jitter(loop, wakeup_jitter_ns);

    /* 1. Highest priority: check atomic stop_latched first! */
    uint32_t stop_flag = atomic_load_explicit(&hdr->stop_latched, memory_order_acquire);
    bhms_rt_state_t state = (bhms_rt_state_t)atomic_load_explicit(&hdr->rt_state, memory_order_relaxed);

    if (stop_flag != 0u) {
        /* Drain pending slots so stale pre-stop commands can never survive re-arm. */
        bhms_rt_slot_t dropped;
        while (bhms_rt_ring_pop(hdr, loop->slots, &dropped)) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_STOP_LATCHED, memory_order_relaxed);
        }
        loop->pre_arm_frames = 0u;
        loop->pre_arm_start_ns = 0u;
        write_failsafe(loop, BHMS_RT_STATE_STOP_LATCHED, "stop_latched", now_ns);
        if (loop->on_apply) {
            loop->on_apply(loop->current_output, hdr->n_axes, BHMS_RT_STATE_STOP_LATCHED, now_ns, loop->user);
        }
        return BHMS_RT_STATE_STOP_LATCHED;
    }

    /* 2. Check explicit re-arm transition out of STOP_LATCHED or FAILSAFE */
    uint32_t cur_rearm = atomic_load_explicit(&hdr->rearm_seq, memory_order_acquire);
    if (cur_rearm != loop->last_rearm_seen) {
        loop->last_rearm_seen = cur_rearm;
        atomic_store_explicit(&hdr->last_rearm_seq_seen, cur_rearm, memory_order_relaxed);
        loop->pre_arm_frames = 0u;
        loop->pre_arm_start_ns = 0u;
        loop->last_valid_cmd_ns = 0u;
        loop->last_seq = 0u;
        state = BHMS_RT_STATE_PRE_ARM;
        atomic_store_explicit(&hdr->rt_state, (uint32_t)state, memory_order_release);
    }

    if (state == BHMS_RT_STATE_STOP_LATCHED) {
        /* Still latched until explicit rearm_seq increment! */
        bhms_rt_slot_t dropped;
        while (bhms_rt_ring_pop(hdr, loop->slots, &dropped)) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_STOP_LATCHED, memory_order_relaxed);
        }
        if (loop->on_apply) {
            loop->on_apply(loop->current_output, hdr->n_axes, state, now_ns, loop->user);
        }
        return state;
    }

    /* 3. Verify expected_fence (0 means lease revoked / inactive) */
    uint64_t expected_fence = atomic_load_explicit(&hdr->expected_fence, memory_order_acquire);
    if (expected_fence == 0u) {
        bhms_rt_slot_t dropped;
        while (bhms_rt_ring_pop(hdr, loop->slots, &dropped)) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_STALE_FENCE, memory_order_relaxed);
        }
        if (state == BHMS_RT_STATE_ARMED) {
            write_failsafe(loop, BHMS_RT_STATE_FAILSAFE, "lease_fence_revoked", now_ns);
            state = BHMS_RT_STATE_FAILSAFE;
        }
        if (loop->on_apply) {
            loop->on_apply(loop->current_output, hdr->n_axes, state, now_ns, loop->user);
        }
        return state;
    }

    /* 4. Drain available slots (latest valid command wins — deterministic fresh-command semantics) */
    bhms_rt_slot_t slot;
    bool got_valid = false;
    double candidate[BHMS_RT_MAX_AXES];

    while (bhms_rt_ring_pop(hdr, loop->slots, &slot)) {
        if (bhms_rt_slot_crc(&slot) != slot.crc32c) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_BAD_CRC, memory_order_relaxed);
            continue;
        }
        if (slot.fence != expected_fence) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_STALE_FENCE, memory_order_relaxed);
            continue;
        }
        if (slot.seq <= loop->last_seq) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_BAD_SEQ, memory_order_relaxed);
            continue;
        }
        if (hdr->max_cmd_age_ns > 0u && slot.sent_mono_ns > 0u && now_ns > slot.sent_mono_ns &&
            (now_ns - slot.sent_mono_ns) > hdr->max_cmd_age_ns) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_REJ_EXPIRED_AGE, memory_order_relaxed);
            continue;
        }
        bool clamped = false;
        bhms_rt_reject_t rej = apply_barrier(hdr, &slot, candidate, &clamped);
        if (rej != BHMS_RT_OK) {
            atomic_fetch_add_explicit(&hdr->rejected_count, 1u, memory_order_relaxed);
            atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)rej, memory_order_relaxed);
            continue;
        }
        loop->last_seq = slot.seq;
        loop->last_valid_cmd_ns = now_ns;
        atomic_store_explicit(&hdr->last_cmd_ns, now_ns, memory_order_relaxed);
        atomic_store_explicit(&hdr->last_applied_seq, slot.seq, memory_order_relaxed);
        atomic_store_explicit(&hdr->last_reject_reason, (uint32_t)BHMS_RT_OK, memory_order_relaxed);
        if (clamped) {
            atomic_fetch_add_explicit(&hdr->clamped_count, 1u, memory_order_relaxed);
        }
        got_valid = true;

        /* Pre-arm warmup state machine */
        if (state == BHMS_RT_STATE_IDLE || state == BHMS_RT_STATE_PRE_ARM) {
            if (loop->pre_arm_frames == 0u) {
                loop->pre_arm_start_ns = now_ns;
            }
            loop->pre_arm_frames++;
            uint64_t elapsed = now_ns >= loop->pre_arm_start_ns ? (now_ns - loop->pre_arm_start_ns) : 0u;
            if (loop->pre_arm_frames >= hdr->pre_arm_min_frames && elapsed >= hdr->pre_arm_duration_ns) {
                state = BHMS_RT_STATE_ARMED;
                atomic_store_explicit(&hdr->rt_state, (uint32_t)state, memory_order_release);
            } else {
                state = BHMS_RT_STATE_PRE_ARM;
                atomic_store_explicit(&hdr->rt_state, (uint32_t)state, memory_order_release);
            }
        }
    }

    /* 5. Apply command if ARMED, else enforce monotonic deadman watchdog */
    if (state == BHMS_RT_STATE_ARMED) {
        if (got_valid) {
            for (uint32_t i = 0; i < hdr->n_axes; ++i) {
                loop->current_output[i] = candidate[i];
                hdr->last_output[i] = candidate[i];
            }
            atomic_fetch_add_explicit(&hdr->applied_count, 1u, memory_order_relaxed);
        } else if (loop->last_valid_cmd_ns > 0u && now_ns > loop->last_valid_cmd_ns &&
                   (now_ns - loop->last_valid_cmd_ns) > hdr->deadman_ns) {
            write_failsafe(loop, BHMS_RT_STATE_FAILSAFE, "deadman_timeout", now_ns);
            state = BHMS_RT_STATE_FAILSAFE;
        }
    }

    if (loop->on_apply) {
        loop->on_apply(loop->current_output, hdr->n_axes, state, now_ns, loop->user);
    }
    return state;
}

unsigned bhms_rt_harden_process(int sched_priority) {
    unsigned flags = 0u;
    if (mlockall(MCL_CURRENT | MCL_FUTURE) == 0) {
        flags |= 1u;
    }
    if (sched_priority > 0) {
        struct sched_param sp;
        memset(&sp, 0, sizeof(sp));
        sp.sched_priority = sched_priority;
        if (sched_setscheduler(0, SCHED_FIFO, &sp) == 0) {
            flags |= 2u;
        }
    }
    return flags;
}

static struct timespec ns_to_timespec(uint64_t ns) {
    struct timespec ts;
    ts.tv_sec = (time_t)(ns / 1000000000ull);
    ts.tv_nsec = (long)(ns % 1000000000ull);
    return ts;
}

int bhms_rt_loop_run(bhms_rt_loop_t *loop, uint64_t max_ticks) {
    if (!loop || !loop->hdr || loop->hdr->period_ns == 0u) {
        return -EINVAL;
    }
    bhms_rt_shm_header_t *hdr = loop->hdr;
    uint64_t period = hdr->period_ns;
    uint64_t next_ns = bhms_rt_monotonic_ns();
    uint64_t ticks = 0u;

    while (atomic_load_explicit(&hdr->shutdown_req, memory_order_acquire) == 0u) {
        next_ns += period;
        struct timespec target = ns_to_timespec(next_ns);
        int rc;
        do {
            rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &target, NULL);
        } while (rc == EINTR && atomic_load_explicit(&hdr->shutdown_req, memory_order_acquire) == 0u);

        uint64_t actual_ns = bhms_rt_monotonic_ns();
        uint64_t jitter = (actual_ns > next_ns) ? (actual_ns - next_ns) : 0u;
        /* If heavily delayed (> 5 periods), re-anchor so we don't burst-spin catching up */
        if (actual_ns > next_ns + 5u * period) {
            next_ns = actual_ns;
        }

        bhms_rt_loop_tick(loop, actual_ns, jitter);
        ticks++;
        if (max_ticks > 0u && ticks >= max_ticks) {
            break;
        }
    }
    return 0;
}
