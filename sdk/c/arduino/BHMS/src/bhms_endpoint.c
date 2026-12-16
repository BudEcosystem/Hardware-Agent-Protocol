/* BHMS-Compact endpoint state machine (spec/bhms/11-compact-binding.md 11.5-11.9).
 *
 * Design notes:
 *  - Replies are written synchronously through the HAL; there is no TX queue.
 *  - Every reply frame carries the current boot epoch as its session, so the
 *    epoch an operation ran in is visible on every STATUS/RESULT (BHMS-CMP-034).
 *  - An INVOKE refused with an ERROR other than 8/9/14 consumes no handle and
 *    no ring slot (it provably did not start), so its retransmission is simply
 *    evaluated again.
 */
#include <string.h>

#include "bhms.h"

typedef char bhms_assert_ring[(BHMS_RING_SIZE >= 4u && BHMS_MAX_ACTIVE >= 1u &&
                               BHMS_MAX_ACTIVE <= BHMS_RING_SIZE) ? 1 : -1];
typedef char bhms_assert_args[(BHMS_MAX_ARGS <= 182u && BHMS_MAX_RESULT <= 186u) ? 1 : -1];
typedef char bhms_assert_res[(BHMS_MAX_RESOURCES >= 1u && BHMS_MAX_RESOURCES <= 8u) ? 1 : -1];

/* ---- Flash table access ----------------------------------------------------- */
static void pgm_copy(void *dst, const void *src, size_t n) {
#if defined(__AVR__)
#  if defined(RAMPZ) && defined(memcpy_PF)
    memcpy_PF(dst, pgm_get_far_address(src), n);
#  else
    memcpy_P(dst, src, n);
#  endif
#else
    memcpy(dst, src, n);
#endif
}

static void load_action(const bhms_device *d, uint8_t idx, bhms_action *a) {
    pgm_copy(a, &d->actions[idx], sizeof *a);
}

static void load_field(const bhms_field *base, uint8_t idx, bhms_field *f) {
    pgm_copy(f, &base[idx], sizeof *f);
}

static int is_valid_type(uint8_t type) {
    return bhms_type_width(type) != 0u || type == BHMS_BYTES;
}

static int has_var_fields(const bhms_field *fields, uint8_t n) {
    uint8_t i;
    for (i = 0; i < n; ++i) {
        bhms_field f;
        load_field(fields, i, &f);
        if (f.type == BHMS_BYTES) return 1;
    }
    return 0;
}

static uint16_t layout_bytes(const bhms_field *fields, uint8_t n) {
    uint8_t i;
    uint16_t total = 0;
    for (i = 0; i < n; ++i) {
        bhms_field f;
        load_field(fields, i, &f);
        total = (uint16_t)(total + (f.type == BHMS_BYTES ? 1u : (uint16_t)bhms_type_width(f.type)));
    }
    return total;
}

static uint8_t action_res_mask(const bhms_action *a) {
    uint8_t full = (uint8_t)((1u << BHMS_MAX_RESOURCES) - 1u);
    uint8_t m = (uint8_t)(a->resource_mask & full);
    return m == 0u ? 1u : m;
}

/* ---- Little helpers --------------------------------------------------------- */
static uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }

static uint32_t rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int is_active(const bhms_entry *e) {
    return e->stamp != 0 && (e->state == BHMS_ST_ACCEPTED || e->state == BHMS_ST_RUNNING);
}

static bhms_entry *find(bhms_endpoint *ep, uint16_t handle) {
    uint8_t i;
    for (i = 0; i < BHMS_RING_SIZE; ++i)
        if (ep->ring[i].stamp != 0 && ep->ring[i].handle == handle) return &ep->ring[i];
    return 0;
}

static uint8_t active_count(const bhms_endpoint *ep) {
    uint8_t i, n = 0;
    for (i = 0; i < BHMS_RING_SIZE; ++i)
        if (is_active(&ep->ring[i])) ++n;
    return n;
}

/* ---- Transmit --------------------------------------------------------------- */
static uint64_t frame_session(const bhms_endpoint *ep) {
    return ((uint64_t)ep->session_tag << 32) | ep->epoch;
}

static void send(bhms_endpoint *ep, uint8_t kind, const uint8_t *payload, size_t n) {
    uint8_t ch = ep->reply_channel != 0u ? ep->reply_channel
                 : (ep->multidrop != 0u ? BHMS_CHANNEL_MULTIDROP : BHMS_CHANNEL);
    if (ch == BHMS_CHANNEL_MULTIDROP && n + 1u <= HMS_FRAME_PAYLOAD) {
        uint8_t wrapped[HMS_FRAME_PAYLOAD];
        wrapped[0] = ep->node_id;
        if (n != 0u) memcpy(wrapped + 1, payload, n);
        bhms_frame_send(ep->hal, kind, ch, frame_session(ep), ep->tx_seq++, wrapped, n + 1u);
        return;
    }
    bhms_frame_send(ep->hal, kind, ch, frame_session(ep), ep->tx_seq++, payload, n);
}

static void send_error(bhms_endpoint *ep, uint8_t req_type, uint16_t id, uint8_t code,
                       uint8_t detail) {
    uint8_t b[BHMS_LEN_ERROR];
    send(ep, BHMS_KIND_STATUS, b, bhms_enc_error(b, req_type, id, code, detail));
}

static void send_entry(bhms_endpoint *ep, const bhms_entry *e, uint8_t kind) {
    uint8_t b[BHMS_TX_PAYLOAD_CAP];
    size_t n;
    if (e->state >= BHMS_ST_COMPLETED)
        n = bhms_enc_result(b, e->handle, e->state, e->evidence, e->fault, e->res, e->res_len);
    else
        n = bhms_enc_status(b, e->handle, e->state, e->cancel, e->progress);
    send(ep, kind, b, n);
}

/* ---- Epoch ------------------------------------------------------------------ */
static uint32_t next_epoch(uint32_t e) {
    e = e + 1u;
    return e == 0u ? 1u : e;
}

static void reset_session_state(bhms_endpoint *ep) {
    uint8_t i;
    for (i = 0; i < BHMS_RING_SIZE; ++i) ep->ring[i].stamp = 0;
    ep->last_handle = 0;
    ep->fence_floor = 0;
    for (i = 0; i < BHMS_MAX_RESOURCES; ++i) ep->fence_floors[i] = 0;
    ep->max_fence = 0;
    ep->tx_seq = 0;
    ep->stop_pending = 0;
    ep->stop_token = 0;
    ep->stamp_clock = 0;
}

/* Advance and (when the platform has a store) persist the epoch. */
/* `allow` is false when the stored counter could not be read (so the new value
 * may repeat an earlier one) or persistence was already lost: PERSISTENT_EPOCH
 * is then not claimed (BHMS-CMP-020) and no store is attempted. */
static void advance_epoch(bhms_endpoint *ep, uint32_t from, int allow) {
    ep->epoch = next_epoch(from);
    if (allow && ep->hal->epoch_load != 0 && ep->hal->epoch_store != 0)
        ep->persistent = ep->hal->epoch_store(ep->hal->ctx, ep->epoch) == 0 ? 1u : 0u;
    else
        ep->persistent = 0;
}

/* ep->dev stays NULL until everything succeeded; bhms_poll and the application
 * calls are no-ops on an endpoint whose dev is NULL. */
static bhms_err init_checked(bhms_endpoint *ep, const bhms_device *dev, const bhms_hal *hal) {
    uint8_t i, j;
    uint32_t stored = 0;
    int load_ok = 0;
    if (dev == 0 || hal == 0 || hal->uart_read == 0 || hal->uart_write == 0 ||
        hal->millis == 0)
        return BHMS_ERR_INVALID;
    if ((dev->n_actions != 0 && dev->actions == 0) ||
        (dev->n_properties != 0 && dev->properties == 0))
        return BHMS_ERR_INVALID;
    ep->hal = hal;
    for (i = 0; i < dev->n_actions; ++i) {
        bhms_action a;
        load_action(dev, i, &a);
        if (a.flags & BHMS_ACT_RUN_GUARD) {
            if (!(a.flags & BHMS_ACT_REQUIRES_LEASE) || !(dev->flags & BHMS_DEV_FENCING)) return BHMS_ERR_INVALID;
            ep->has_guard = 1u;
        }
        if ((a.resource_mask >> BHMS_MAX_RESOURCES) != 0u || a.run == 0 || a.n_args > BHMS_MAX_FIELDS || a.n_results > BHMS_MAX_FIELDS ||
            (a.n_args != 0 && a.args == 0) || (a.n_results != 0 && a.results == 0))
            return BHMS_ERR_INVALID;
        for (j = 0; j < a.n_args; ++j) {
            bhms_field f;
            load_field(a.args, j, &f);
            if (!is_valid_type(f.type)) return BHMS_ERR_INVALID;
        }
        for (j = 0; j < a.n_results; ++j) {
            bhms_field f;
            load_field(a.results, j, &f);
            if (!is_valid_type(f.type)) return BHMS_ERR_INVALID;
        }
        {
            uint16_t ab = layout_bytes(a.args, a.n_args);
            uint16_t rb = layout_bytes(a.results, a.n_results);
            if (ab > BHMS_MAX_ARGS || rb > BHMS_MAX_RESULT)
                return BHMS_ERR_INVALID;
            if (has_var_fields(a.args, a.n_args))
                ep->max_args = (uint8_t)BHMS_MAX_ARGS;
            else if ((uint8_t)ab > ep->max_args)
                ep->max_args = (uint8_t)ab;
        }
    }
    for (i = 0; i < dev->n_properties; ++i) {
        bhms_property p;
        pgm_copy(&p, &dev->properties[i], sizeof p);
        if (p.read == 0 || !is_valid_type(p.field.type) ||
            bhms_type_width(p.field.type) > BHMS_MAX_RESULT)
            return BHMS_ERR_INVALID;
    }
    /* Boot counter first: no operation can be accepted before the epoch exists. */
    if (hal->epoch_load != 0 && hal->epoch_store != 0) {
        load_ok = hal->epoch_load(hal->ctx, &stored) == 0;
        if (!load_ok || stored == 0xFFFFFFFFu) stored = 0; /* unreadable or erased cell */
    }
    advance_epoch(ep, stored, load_ok);
    reset_session_state(ep);
    ep->negotiated_version = BHMS_VERSION;
    ep->dev = dev;
    return BHMS_OK;
}

bhms_err bhms_init(bhms_endpoint *ep, const bhms_device *dev, const bhms_hal *hal) {
    bhms_err err;
    if (ep == 0) return BHMS_ERR_INVALID;
    memset(ep, 0, sizeof *ep);
    err = init_checked(ep, dev, hal);
    if (err != BHMS_OK) memset(ep, 0, sizeof *ep); /* leave an inert endpoint */
    return err;
}

/* ---- Argument decoding and local limits ------------------------------------- */
static int in_range(const bhms_field *f, bhms_value v) {
    switch (f->type) {
    case BHMS_F32:
        /* NaN and infinities are never valid, with or without limits. */
        if (!(v.f - v.f == 0.0f)) return 0;
        return !f->has_range || (v.f >= f->flo && v.f <= f->fhi);
    case BHMS_U8: case BHMS_U16: case BHMS_U32:
        return !f->has_range || (v.u >= (uint32_t)f->ilo && v.u <= (uint32_t)f->ihi);
    case BHMS_U64: case BHMS_I64:
    case BHMS_BOOL:
    case BHMS_BYTES:
        return 1;
    default: /* signed */
        return !f->has_range || (v.i >= f->ilo && v.i <= f->ihi);
    }
}

/* Returns 0, or -1 with code and detail set. */
static int decode_args(const bhms_action *a, const uint8_t *p, size_t n_args, bhms_value *vals,
                       uint8_t *code, uint8_t *detail) {
    uint8_t i;
    size_t pos = 0;
    for (i = 0; i < a->n_args; ++i) {
        bhms_field f;
        load_field(a->args, i, &f);
        if (f.type == BHMS_BYTES) {
            size_t used = 0;
            memset(&vals[i], 0, sizeof vals[i]);
            if (bhms_bytes_get(p + pos, n_args - pos, &vals[i].bytes.ptr, &vals[i].bytes.len, &used) != 0) {
                *code = BHMS_E_MALFORMED;
                *detail = i;
                return -1;
            }
            pos += used;
        } else {
            uint8_t w = bhms_type_width(f.type);
            if (n_args - pos < (size_t)w || bhms_value_get(f.type, p + pos, &vals[i]) != 0) {
                *code = BHMS_E_MALFORMED;
                *detail = i;
                return -1;
            }
            if (!in_range(&f, vals[i])) {
                *code = BHMS_E_OUT_OF_RANGE;
                *detail = i;
                return -1;
            }
            pos += w;
        }
    }
    if (pos != n_args) {
        *code = BHMS_E_MALFORMED;
        *detail = a->n_args;
        return -1;
    }
    return 0;
}

static size_t encode_results(const bhms_action *a, const bhms_value *vals, uint8_t *out, size_t cap) {
    uint8_t i;
    size_t n = 0;
    for (i = 0; i < a->n_results; ++i) {
        bhms_field f;
        load_field(a->results, i, &f);
        if (f.type == BHMS_BYTES) {
            uint8_t blen = vals[i].bytes.len;
            if (n + 1u + (size_t)blen > cap) {
                blen = n < cap ? (uint8_t)(cap - n - 1u) : 0u;
            }
            if (n + 1u <= cap) n += bhms_bytes_put(vals[i].bytes.ptr, blen, out + n);
        } else {
            uint8_t w = bhms_type_width(f.type);
            if (n + (size_t)w <= cap) {
                bhms_value_put(f.type, vals[i], out + n);
                n += w;
            }
        }
    }
    return n;
}

/* ---- Operation lifecycle ---------------------------------------------------- */
static bhms_entry *claim_slot(bhms_endpoint *ep) {
    uint8_t i;
    bhms_entry *victim = 0;
    for (i = 0; i < BHMS_RING_SIZE; ++i) {
        bhms_entry *e = &ep->ring[i];
        if (e->stamp == 0) return e;
        if (!is_active(e) && (victim == 0 || e->stamp < victim->stamp)) victim = e;
    }
    return victim; /* oldest terminal entry, or NULL when the ring is all active */
}

static void finish_entry(bhms_endpoint *ep, bhms_entry *e, uint8_t state, uint8_t evidence,
                         uint8_t fault, const bhms_value *results, uint8_t kind) {
    e->state = state;
    e->evidence = evidence;
    e->fault = (state == BHMS_ST_CANCELED && e->guard_tripped) ? BHMS_GUARD_EXPIRED : fault;
    e->progress = state == BHMS_ST_COMPLETED ? 100u : e->progress;
    if (state == BHMS_ST_CANCELED) e->cancel = BHMS_CANCEL_CONFIRMED;
    e->res_len = 0;
    if (state == BHMS_ST_COMPLETED && results != 0) {
        bhms_action a;
        load_action(ep->dev, e->inv[0], &a);
        e->res_len = (uint8_t)encode_results(&a, results, e->res, sizeof e->res);
    }
    send_entry(ep, e, kind);
}

static void commit_fence(bhms_endpoint *ep, const bhms_action *a, uint32_t fence) {
    uint8_t rmask = action_res_mask(a);
    uint8_t rbit;
    if (fence > ep->max_fence) ep->max_fence = fence;
    if ((ep->dev->flags & BHMS_DEV_FENCING) != 0 && fence != 0u) {
        for (rbit = 0; rbit < BHMS_MAX_RESOURCES; ++rbit) {
            if ((rmask & (uint8_t)(1u << rbit)) != 0u && fence > ep->fence_floors[rbit])
                ep->fence_floors[rbit] = fence;
        }
        ep->fence_floor = ep->fence_floors[0];
    }
}

static void run_entry(bhms_endpoint *ep, bhms_entry *e, const bhms_action *a, const bhms_value *args,
                      uint16_t prev_last) {
    bhms_call call;
    uint8_t ret;
    uint32_t fence = rd32(e->inv + 1);
    memset(&call, 0, sizeof call);
    call.handle = e->handle;
    call.evidence = BHMS_EV_REPORTED;
    call.error = BHMS_E_PRECONDITION;
    ret = a->run(ep->dev->user, args, &call);
    if (e->state >= BHMS_ST_COMPLETED) { /* the callback finished it itself */
        commit_fence(ep, a, fence);
        return;
    }
    switch (ret) {
    case BHMS_RUN_DONE:
        commit_fence(ep, a, fence);
        finish_entry(ep, e, BHMS_ST_COMPLETED, call.evidence, 0, call.results, BHMS_KIND_STATUS);
        break;
    case BHMS_RUN_STARTED:
        commit_fence(ep, a, fence);
        e->state = BHMS_ST_RUNNING;
        send_entry(ep, e, BHMS_KIND_STATUS);
        break;
    case BHMS_RUN_FAILED:
        commit_fence(ep, a, fence);
        finish_entry(ep, e, BHMS_ST_FAILED, call.evidence, call.fault, 0, BHMS_KIND_STATUS);
        break;
    default:
        if (ret != BHMS_RUN_REJECTED || call.error == BHMS_E_HANDLE_UNKNOWN ||
            call.error == BHMS_E_SESSION_MISMATCH || call.error == BHMS_E_HANDLE_CONFLICT ||
            call.error == 0)
            call.error = ret == BHMS_RUN_REJECTED ? BHMS_E_PRECONDITION : BHMS_E_INTERNAL;
        if (e->guard_round) { /* already accepted, keep a replayable refusal */
            finish_entry(ep, e, BHMS_ST_REJECTED, BHMS_EV_NONE, call.error, 0, BHMS_KIND_STATUS);
            break;
        }
        e->stamp = 0;
        ep->last_handle = prev_last;
        send_error(ep, BHMS_MSG_INVOKE, e->handle, call.error, call.detail);
        break;
    }
}

/* Execution windows are timed from the board's first challenge, never
 * from reply arrival. A repeated challenge cannot slide the deadline. */
static void send_challenge(bhms_endpoint *ep, bhms_entry *e, uint32_t now) {
    uint8_t b[BHMS_LEN_RUN_CHALLENGE];
    if (!e->guard_waiting) {
        ++e->guard_round;
        e->guard_issued = now;
        e->guard_waiting = 1u;
    }
    e->guard_sent = now;
    send(ep, BHMS_KIND_TELEMETRY, b,
         bhms_enc_run_challenge(b, e->handle, rd32(e->inv + 1), e->guard_round, BHMS_RUN_GUARD_MS));
}

static int guard_fenced(bhms_endpoint *ep, const bhms_entry *e, const bhms_action *a) {
    uint8_t i, mask = action_res_mask(a);
    uint32_t fence = rd32(e->inv + 1);
    for (i = 0; i < BHMS_MAX_RESOURCES; ++i)
        if ((mask & (1u << i)) && fence < ep->fence_floors[i]) return 1;
    return 0;
}

static void guard_expired(bhms_endpoint *ep, bhms_entry *e, uint8_t reason) {
    bhms_action a;
    uint8_t b[BHMS_LEN_GUARD_TRIP], held = BHMS_HOLD_UNCONFIRMED;
    uint32_t fence = rd32(e->inv + 1);
    e->guard_tripped = 1u; /* irrevocable for this handle, even on callback failure */
    if (e->state == BHMS_ST_ACCEPTED) {
        finish_entry(ep, e, BHMS_ST_REJECTED, BHMS_EV_NONE, reason, 0, BHMS_KIND_TELEMETRY);
        return;
    }
    load_action(ep->dev, e->inv[0], &a);
    if (ep->on_hold != 0 && ep->on_hold(ep->dev->user, action_res_mask(&a), fence) == BHMS_HOLD_REPORTED)
        held = BHMS_HOLD_REPORTED;
    else
        ep->inhibit = 1u; /* a failed procedure is never a confirmed cancellation */
    send(ep, BHMS_KIND_TELEMETRY, b, bhms_enc_guard_trip(b, e->handle, fence, held));
}

static void service_guards(bhms_endpoint *ep) {
    uint8_t i;
    if (!ep->has_guard) return;
    for (i = 0; i < BHMS_RING_SIZE; ++i) {
        bhms_entry *e = &ep->ring[i];
        uint32_t now, elapsed;
        if (!is_active(e) || !e->guard_round || e->guard_tripped) continue;
        now = ep->hal->millis(ep->hal->ctx);
        elapsed = now - e->guard_anchor;
        if (elapsed >= e->guard_limit || e->guard_round == 0xffffffffu) {
            guard_expired(ep, e, BHMS_E_EXPIRED);
        } else if (ep->session_tag && ((e->guard_waiting && now - e->guard_sent >= BHMS_RUN_GUARD_MS / 6u)
                   || (!e->guard_waiting && elapsed >= (e->guard_limit + 1u) / 2u))) {
            send_challenge(ep, e, now);
        }
    }
}

static void handle_permit(bhms_endpoint *ep, const uint8_t *p) {
    bhms_run_permit grant;
    bhms_action a;
    bhms_entry *e;
    uint32_t now;
    bhms_value args[BHMS_MAX_FIELDS];
    uint8_t code = 0, detail = 0;
    /* No reply to duplicate or stale grants. They can never stand in for
     * INVOKE refusal, success, or proof of a live operation. */
    if (!ep->session_tag || bhms_dec_run_permit(p, BHMS_LEN_RUN_PERMIT, &grant) != 0 ||
        grant.duration_ms > BHMS_RUN_GUARD_MS) return;
    e = find(ep, grant.handle);
    if (e == 0 || !is_active(e) || e->guard_tripped || !e->guard_waiting ||
        grant.round != e->guard_round || grant.fence != rd32(e->inv + 1)) return;
    now = ep->hal->millis(ep->hal->ctx);
    if (now - e->guard_anchor >= e->guard_limit) {
        guard_expired(ep, e, BHMS_E_EXPIRED);
        return;
    }
    if (now - e->guard_issued >= grant.duration_ms) return;
    load_action(ep->dev, e->inv[0], &a);
    if (guard_fenced(ep, e, &a) || ep->inhibit || ep->pin_asserted || !ep->on_hold) {
        guard_expired(ep, e, guard_fenced(ep, e, &a) ? BHMS_E_FENCED : BHMS_E_INHIBITED);
        return;
    }
    e->guard_waiting = 0u;
    e->guard_anchor = e->guard_issued;
    e->guard_limit = grant.duration_ms;
    if (e->state != BHMS_ST_ACCEPTED) return;
    if (decode_args(&a, e->inv + BHMS_INV_FIXED, e->inv_len - BHMS_INV_FIXED, args, &code, &detail) != 0) {
        guard_expired(ep, e, code);
        return;
    }
    run_entry(ep, e, &a, args, 0u);
}

static void handle_invoke(bhms_endpoint *ep, const uint8_t *p, size_t n, uint32_t rx_ms) {
    bhms_invoke inv;
    bhms_entry *e;
    bhms_action a;
    bhms_value args[BHMS_MAX_FIELDS];
    uint8_t code = 0, detail = 0;
    uint16_t prev_last;

    (void)bhms_dec_invoke(p, n, &inv); /* n >= 10 was checked by the caller */
    if (inv.handle == 0) {
        send_error(ep, p[0], 0, BHMS_E_MALFORMED, 0);
        return;
    }
    e = find(ep, inv.handle);
    if (e != 0) { /* BHMS-CMP-032: replay */
        if ((e->guard_round != 0u) == inv.guarded && e->inv_len == n - 3u && memcmp(e->inv, p + 3, e->inv_len) == 0)
            send_entry(ep, e, BHMS_KIND_STATUS);
        else
            send_error(ep, p[0], inv.handle, BHMS_E_HANDLE_CONFLICT, 0);
        return;
    }
    if (inv.handle <= ep->last_handle) {
        send_error(ep, p[0], inv.handle, BHMS_E_HANDLE_UNKNOWN, 0);
        return;
    }
    if (inv.action >= ep->dev->n_actions) {
        send_error(ep, p[0], inv.handle, BHMS_E_UNKNOWN_ACTION, inv.action);
        return;
    }
    load_action(ep->dev, inv.action, &a);
    if (inv.guarded != ((a.flags & BHMS_ACT_RUN_GUARD) != 0u) ||
        (inv.guarded && (!ep->session_tag || !ep->on_hold))) {
        send_error(ep, p[0], inv.handle, BHMS_E_UNSUPPORTED, 0);
        return;
    }
    {
        uint16_t min_b = layout_bytes(a.args, a.n_args);
        if (has_var_fields(a.args, a.n_args)) {
            if (inv.n_args < min_b || inv.n_args > BHMS_MAX_ARGS) {
                send_error(ep, p[0], inv.handle, BHMS_E_MALFORMED, 0);
                return;
            }
        } else if (inv.n_args != min_b) {
            send_error(ep, p[0], inv.handle, BHMS_E_MALFORMED, 0);
            return;
        }
    }
    /* BHMS-CMP-040: per-resource fencing (C1 fix): evaluate only the resource slots
     * in this action's resource_mask. Do NOT advance max_fence or fence_floors until
     * all admission, inhibit, TTL, arg, guard, and BUSY checks succeed so a rejected
     * request can never poison the endpoint's fence watermark. */
    {
        uint8_t rmask = action_res_mask(&a);
        uint8_t rbit;
        if ((ep->dev->flags & BHMS_DEV_FENCING) != 0) {
            if (inv.fence != 0) {
                for (rbit = 0; rbit < BHMS_MAX_RESOURCES; ++rbit) {
                    if ((rmask & (uint8_t)(1u << rbit)) != 0u && inv.fence < ep->fence_floors[rbit]) {
                        send_error(ep, p[0], inv.handle, BHMS_E_FENCED, 0);
                        return;
                    }
                }
            }
            if (inv.fence == 0 && (a.flags & BHMS_ACT_REQUIRES_LEASE) != 0) {
                send_error(ep, p[0], inv.handle, BHMS_E_LEASE_REQUIRED, 0);
                return;
            }
        }
    }
    if (ep->inhibit || ep->pin_asserted) {
        send_error(ep, p[0], inv.handle, BHMS_E_INHIBITED, 0);
        return;
    }
    if (inv.ttl_ms != 0 && (uint32_t)(ep->hal->millis(ep->hal->ctx) - rx_ms) > inv.ttl_ms) {
        send_error(ep, p[0], inv.handle, BHMS_E_EXPIRED, 0);
        return;
    }
    if (decode_args(&a, inv.args, inv.n_args, args, &code, &detail) != 0) {
        send_error(ep, p[0], inv.handle, code, detail);
        return;
    }
    /* HOLD targets the resource group. Never share a guarded slot with
     * another outstanding operation, even if a second lease is presented. */
    if (ep->has_guard) {
        uint8_t i;
        for (i = 0; i < BHMS_RING_SIZE; ++i) {
            const bhms_entry *other = &ep->ring[i];
            bhms_action active;
            if (!is_active(other) || (!inv.guarded && !other->guard_round)) continue;
            load_action(ep->dev, other->inv[0], &active);
            if (action_res_mask(&active) & action_res_mask(&a)) {
                send_error(ep, p[0], inv.handle, BHMS_E_BUSY, 0);
                return;
            }
        }
    }
    e = claim_slot(ep);
    if (e == 0 || active_count(ep) >= BHMS_MAX_ACTIVE) {
        send_error(ep, p[0], inv.handle, BHMS_E_BUSY, 0);
        return;
    }
    /* Accepted: from here the handle is consumed. */
    prev_last = ep->last_handle;
    ep->last_handle = inv.handle;
    memset(e, 0, sizeof *e);
    if (++ep->stamp_clock == 0u) {
        /* Guard stamp_clock uint32 wraparound: re-pack live ring timestamps cleanly to 1..RING_SIZE (C2). */
        uint8_t k, sorted_cnt = 0;
        bhms_entry *used[BHMS_RING_SIZE];
        for (k = 0; k < BHMS_RING_SIZE; ++k)
            if (&ep->ring[k] != e && ep->ring[k].stamp != 0u) used[sorted_cnt++] = &ep->ring[k];
        for (k = 0; k < sorted_cnt; ++k) {
            uint8_t j2;
            for (j2 = (uint8_t)(k + 1u); j2 < sorted_cnt; ++j2) {
                if (used[j2]->stamp < used[k]->stamp) {
                    bhms_entry *tmp = used[k];
                    used[k] = used[j2];
                    used[j2] = tmp;
                }
            }
            used[k]->stamp = (uint32_t)(k + 1u);
        }
        ep->stamp_clock = (uint32_t)(sorted_cnt + 1u);
    }
    e->stamp = ep->stamp_clock;
    e->handle = inv.handle;
    e->state = BHMS_ST_ACCEPTED;
    e->cancel = BHMS_CANCEL_NONE;
    e->progress = BHMS_PROGRESS_UNKNOWN;
    e->inv_len = (uint8_t)(n - 3u);
    memcpy(e->inv, p + 3, e->inv_len);

    if (inv.guarded) {
        /* TTL still bounds the initial start, including the permission round trip. */
        commit_fence(ep, &a, inv.fence);
        e->guard_anchor = rx_ms;
        e->guard_limit = inv.ttl_ms && inv.ttl_ms < BHMS_RUN_GUARD_MS ? inv.ttl_ms : BHMS_RUN_GUARD_MS;
        send_entry(ep, e, BHMS_KIND_STATUS);
        send_challenge(ep, e, ep->hal->millis(ep->hal->ctx));
        return;
    }
    run_entry(ep, e, &a, args, prev_last);
}

static void handle_cancel(bhms_endpoint *ep, uint16_t handle) {
    bhms_entry *e = find(ep, handle);
    bhms_action a;
    uint8_t r;
    if (e == 0) {
        send_error(ep, BHMS_MSG_CANCEL, handle, BHMS_E_HANDLE_UNKNOWN, 0);
        return;
    }
    if (!is_active(e)) { /* already terminal: idempotent, answer with the RESULT */
        send_entry(ep, e, BHMS_KIND_STATUS);
        return;
    }
    load_action(ep->dev, e->inv[0], &a);
    if (e->guard_round && e->state == BHMS_ST_ACCEPTED) {
        finish_entry(ep, e, BHMS_ST_CANCELED, BHMS_EV_NONE, 0u, 0, BHMS_KIND_STATUS);
        return;
    }
    e->cancel = BHMS_CANCEL_REQUESTED;
    r = a.cancel != 0 ? a.cancel(ep->dev->user, handle) : (uint8_t)BHMS_CANCEL_REFUSED;
    if (e->state != BHMS_ST_ACCEPTED && e->state != BHMS_ST_RUNNING) return; /* ended inside */
    if (r == BHMS_CANCEL_CONFIRMED) {
        finish_entry(ep, e, BHMS_ST_CANCELED, BHMS_EV_REPORTED, 0, 0, BHMS_KIND_STATUS);
    } else {
        e->cancel = r == BHMS_CANCEL_ACK ? BHMS_CANCEL_ACK : BHMS_CANCEL_REFUSED;
        send_entry(ep, e, BHMS_KIND_STATUS);
    }
}

static void handle_read(bhms_endpoint *ep, const uint8_t *p, size_t n) {
    uint16_t request = rd16(p + 1);
    uint8_t idx = p[3], quality, k, flags = p[4], ev;
    bhms_property prop;
    bhms_value v;
    bhms_sample meta;
    uint8_t b[BHMS_LEN_VALUE_FIXED + BHMS_MAX_RESULT + 4u];
    if (idx >= ep->dev->n_properties) {
        send_error(ep, BHMS_MSG_READ, request, BHMS_E_UNKNOWN_PROPERTY, idx);
        return;
    }
    pgm_copy(&prop, &ep->dev->properties[idx], sizeof prop);
    memset(&v, 0, sizeof v);
    meta.evidence = BHMS_VEV_MEASURED;
    meta.age_ms = BHMS_AGE_UNKNOWN;
    quality = prop.read(ep->dev->user, (uint8_t)((flags & BHMS_READ_FRESH) != 0), &v, &meta);
    if (quality > BHMS_Q_UNKNOWN) quality = BHMS_Q_UNKNOWN;
    if (quality == BHMS_Q_INVALID || quality == BHMS_Q_UNKNOWN) {
        k = 0u;
    } else if (prop.field.type == BHMS_BYTES) {
        uint8_t blen = v.bytes.len;
        if ((size_t)blen + 1u > (size_t)BHMS_MAX_RESULT) blen = (uint8_t)(BHMS_MAX_RESULT - 1u);
        k = (uint8_t)bhms_bytes_put(v.bytes.ptr, blen, b + BHMS_LEN_VALUE_FIXED);
    } else {
        k = bhms_type_width(prop.field.type);
        if (k != 0u) bhms_value_put(prop.field.type, v, b + BHMS_LEN_VALUE_FIXED);
    }
    ev = meta.evidence & (uint8_t)~BHMS_VEV_CHALLENGE_BIT;
    if ((flags & BHMS_READ_CHALLENGE) != 0u && n == BHMS_LEN_READ_CHALLENGE) {
        ev = (uint8_t)(ev | BHMS_VEV_CHALLENGE_BIT);
        memcpy(b + BHMS_LEN_VALUE_FIXED + k, p + 5, 4u);
        k = (uint8_t)(k + 4u);
    }
    send(ep, BHMS_KIND_STATUS, b,
         bhms_enc_value(b, request, idx, quality, ev, ++ep->value_seq, meta.age_ms,
                        b + BHMS_LEN_VALUE_FIXED, k));
}

static void handle_hold(bhms_endpoint *ep, const uint8_t *p, size_t n, uint16_t id) {
    bhms_hold h;
    uint8_t rbit, b[BHMS_LEN_HOLD_ACK_HANDLE], st, mask;
    uint8_t full = (uint8_t)((1u << BHMS_MAX_RESOURCES) - 1u);
    if (ep->negotiated_version != BHMS_VERSION_V3 || ep->on_hold == 0) {
        send_error(ep, BHMS_MSG_HOLD, id, BHMS_E_UNSUPPORTED, 0);
        return;
    }
    if (bhms_dec_hold(p, n, &h) != 0) {
        send_error(ep, BHMS_MSG_HOLD, id, BHMS_E_MALFORMED, 0);
        return;
    }
    mask = h.resource_mask;
    if (h.handle != 0u) {
        bhms_entry *e = find(ep, h.handle);
        bhms_action a;
        if (e == 0 || !is_active(e)) {
            send_error(ep, BHMS_MSG_HOLD, id, BHMS_E_HANDLE_UNKNOWN, 0);
            return;
        }
        if (h.fence == 0u || h.fence != rd32(e->inv + 1)) {
            send_error(ep, BHMS_MSG_HOLD, id, BHMS_E_FENCED, 0);
            return;
        }
        load_action(ep->dev, e->inv[0], &a);
        mask = action_res_mask(&a);
    }
    if (mask == 0u || (mask & full) != mask) {
        send_error(ep, BHMS_MSG_HOLD, id, BHMS_E_OUT_OF_RANGE, 0);
        return;
    }
    if ((ep->dev->flags & BHMS_DEV_FENCING) != 0u) {
        /* Check every slot first. A refused mask must not advance any floor. */
        for (rbit = 0u; rbit < BHMS_MAX_RESOURCES; ++rbit) {
            if ((mask & (uint8_t)(1u << rbit)) != 0u && h.fence < ep->fence_floors[rbit]) {
                send_error(ep, BHMS_MSG_HOLD, id, BHMS_E_FENCED, rbit);
                return;
            }
        }
        for (rbit = 0u; rbit < BHMS_MAX_RESOURCES; ++rbit) {
            if ((mask & (uint8_t)(1u << rbit)) != 0u) ep->fence_floors[rbit] = h.fence;
        }
        ep->fence_floor = ep->fence_floors[0];
        if (h.fence > ep->max_fence) ep->max_fence = h.fence;
    }
    /* A pending guarded start cannot follow a HOLD, including a resource HOLD. */
    if (ep->has_guard) {
        for (rbit = 0u; rbit < BHMS_RING_SIZE; ++rbit) {
            bhms_entry *pending = &ep->ring[rbit];
            bhms_action a;
            if (!is_active(pending) || !pending->guard_round || pending->state != BHMS_ST_ACCEPTED) continue;
            load_action(ep->dev, pending->inv[0], &a);
            if ((mask & action_res_mask(&a)) == 0u) continue;
            pending->guard_tripped = 1u;
            pending->guard_waiting = 0u;
            finish_entry(ep, pending, BHMS_ST_REJECTED, BHMS_EV_NONE, BHMS_E_EXPIRED, 0, BHMS_KIND_TELEMETRY);
            if (h.handle) {
                send(ep, BHMS_KIND_STATUS, b, bhms_enc_hold_ack_handle(b, mask, BHMS_HOLD_UNCONFIRMED, id));
                return;
            }
        }
    }
    st = ep->on_hold(ep->dev->user, mask, h.fence);
    /* Ensure any running guarded operations matching this hold mask are halted/retired cleanly. */
    if (ep->has_guard) {
        for (rbit = 0u; rbit < BHMS_RING_SIZE; ++rbit) {
            bhms_entry *active = &ep->ring[rbit];
            bhms_action a;
            if (!is_active(active) || !active->guard_round) continue;
            load_action(ep->dev, active->inv[0], &a);
            if ((mask & action_res_mask(&a)) == 0u) continue;
            active->guard_waiting = 0u;
            if (st == BHMS_HOLD_REPORTED) {
                if (a.cancel != 0) (void)a.cancel(ep->dev->user, active->handle);
                if (is_active(active))
                    finish_entry(ep, active, BHMS_ST_CANCELED, BHMS_EV_REPORTED, 0u, 0, BHMS_KIND_TELEMETRY);
                active->guard_tripped = 1u;
            } else {
                active->guard_tripped = 1u;
                ep->inhibit = 1u;
            }
        }
    }
    send(ep, BHMS_KIND_STATUS, b, h.handle == 0u ? bhms_enc_hold_ack(b, mask, st) :
         bhms_enc_hold_ack_handle(b, mask, st, h.handle));
}

static void do_stop_silent(bhms_endpoint *ep, uint8_t reason, uint8_t solicited, uint8_t token,
                           uint8_t silent) {
    uint8_t outcome = BHMS_STOPACK_UNSUPPORTED, evidence = BHMS_EV_NONE, count = 0, i;
    uint8_t b[BHMS_LEN_STOP_ACK];
    uint8_t ended[BHMS_RING_SIZE];
    if (ep->dev->stop != 0) outcome = ep->dev->stop(ep->dev->user, reason, &evidence);
    if (outcome > BHMS_STOPACK_UNSUPPORTED) outcome = BHMS_STOPACK_UNSUPPORTED;
    for (i = 0; i < BHMS_RING_SIZE; ++i) {
        bhms_entry *e = &ep->ring[i];
        ended[i] = 0;
        if (!is_active(e)) continue;
        {
            bhms_action a;
            load_action(ep->dev, e->inv[0], &a);
            if (a.cancel != 0 && e->state != BHMS_ST_ACCEPTED) (void)a.cancel(ep->dev->user, e->handle);
        }
        e->state = BHMS_ST_CANCELED;
        e->cancel = BHMS_CANCEL_CONFIRMED;
        e->evidence = evidence;
        e->fault = 0;
        e->res_len = 0;
        ended[i] = 1;
        ++count;
    }
    /* Fence everything seen so far across all resources (saturating). */
    for (i = 0; i < BHMS_MAX_RESOURCES; ++i) {
        if (ep->max_fence != 0xFFFFFFFFu && ep->max_fence + 1u > ep->fence_floors[i])
            ep->fence_floors[i] = ep->max_fence + 1u;
        else if (ep->max_fence == 0xFFFFFFFFu)
            ep->fence_floors[i] = 0xFFFFFFFFu;
    }
    ep->fence_floor = ep->fence_floors[0];
    ep->stop_pending = outcome == BHMS_STOPACK_INITIATED;
    ep->stop_count = count;
    ep->stop_token = token;
    if (!silent) {
        send(ep, solicited ? BHMS_KIND_STATUS : BHMS_KIND_TELEMETRY, b,
             bhms_enc_stop_ack(b, outcome, evidence, count, token));
        for (i = 0; i < BHMS_RING_SIZE; ++i)
            if (ended[i]) send_entry(ep, &ep->ring[i], BHMS_KIND_TELEMETRY);
    }
}

static void do_stop(bhms_endpoint *ep, uint8_t reason, uint8_t solicited, uint8_t token) {
    do_stop_silent(ep, reason, solicited, token, 0u);
}

static void handle_hello_req(bhms_endpoint *ep, const uint8_t *p) {
    uint8_t b[BHMS_LEN_HELLO_V3], flags = 0;
    bhms_hello_req req;
    (void)bhms_dec_hello_req(p, BHMS_LEN_HELLO_REQ, &req);
    if (req.version != BHMS_VERSION && req.version != BHMS_VERSION_V3) {
        send_error(ep, BHMS_MSG_HELLO_REQ, 0, BHMS_E_UNSUPPORTED, BHMS_VERSION);
        return;
    }
    ep->negotiated_version = req.version;
    /* A boot clears this RAM tag even when the epoch repeats. Plain HELLO
     * restores legacy framing. Changing a tag does not purge the replay ring,
     * allowing a same-boot reconnect to adopt a new session_tag while ops are active. */
    ep->session_tag = req.version == BHMS_VERSION_V3 && (req.flags & BHMS_HELLO_REQ_SESSION_TAG) != 0u
                      ? req.nonce : 0u;
    /* BHMS-CMP-023: honoured only when nothing is active, otherwise ignored. */
    if ((req.flags & BHMS_HELLO_REQ_NEW_SESSION) != 0 && active_count(ep) == 0) {
        advance_epoch(ep, ep->epoch, ep->persistent);
        reset_session_state(ep);
    }
    /* BHMS-CMP-050: a HELLO starts a gateway's session. A stop still being carried out stays pending and its confirming
     * ack is still sent, but as an endpoint-originated stop (token 0): the gateway that sent it may be gone, and its
     * successor may reuse the token (a gateway restart says a plain HELLO_REQ, so nothing else is cleared here). */
    ep->stop_token = 0;
    if ((ep->dev->flags & BHMS_DEV_FENCING) != 0) flags |= BHMS_HELLO_FENCING;
    if (ep->persistent) flags |= BHMS_HELLO_PERSISTENT_EPOCH;
    if (ep->dev->stop != 0) flags |= BHMS_HELLO_STOP_SUPPORTED;
    if (req.version == BHMS_VERSION_V3) {
        uint8_t v3_caps = BHMS_V3_MULTIDROP | BHMS_V3_READ_CHALLENGE | BHMS_V3_EXT_TYPES;
        if (ep->on_hold != 0) v3_caps |= BHMS_V3_HOLD | BHMS_V3_HOLD_HANDLE;
        if (ep->session_tag != 0u) v3_caps |= BHMS_V3_SESSION_TAG;
        if (ep->session_tag && ep->on_hold && ep->has_guard) v3_caps |= BHMS_V3_RUN_GUARD;
        send(ep, BHMS_KIND_STATUS, b,
             bhms_enc_hello_v3(b, flags, ep->dev->digest8, ep->epoch, req.nonce, ep->last_handle,
                               BHMS_RING_SIZE, BHMS_MAX_ACTIVE, ep->max_args, ep->node_id, v3_caps));
    } else {
        send(ep, BHMS_KIND_STATUS, b,
             bhms_enc_hello(b, flags, ep->dev->digest8, ep->epoch, req.nonce, ep->last_handle,
                            BHMS_RING_SIZE, BHMS_MAX_ACTIVE, ep->max_args));
    }
}

static void dispatch(bhms_endpoint *ep, const uint8_t *raw, uint32_t rx_ms) {
    const uint8_t *p = raw + HMS_FRAME_HEADER;
    size_t n = ((size_t)raw[18] << 8) | raw[19];
    uint8_t type, i, chan = raw[5], broadcast = 0u;
    uint16_t id = 0;
    uint64_t session = 0;
    size_t expect = 0;

    if (raw[3] != BHMS_KIND_CONTROL) return; /* CMP-001 */
    if (chan == BHMS_CHANNEL) {
        ep->reply_channel = BHMS_CHANNEL;
    } else if (chan == BHMS_CHANNEL_MULTIDROP && ep->multidrop != 0u) {
        if (n < 2u) return;
        {
            uint8_t target = p[0];
            if (target == BHMS_NODE_BROADCAST) {
                broadcast = 1u;
            } else if (target != ep->node_id) {
                return; /* addressed to another node on this bus */
            }
            ++p;
            --n;
            ep->reply_channel = BHMS_CHANNEL_MULTIDROP;
        }
    } else {
        return;
    }
    for (i = 0; i < 8u; ++i) session = (session << 8) | raw[6 + i];
    if (n == 0) {
        send_error(ep, 0, 0, BHMS_E_MALFORMED, 0);
        goto done_reply;
    }
    type = p[0];
    if (n >= 3u) id = rd16(p + 1);
    if (broadcast && type != BHMS_MSG_STOP) goto done_reply;
    switch (type) { /* BHMS-CMP-002: exact lengths */
    case BHMS_MSG_HELLO_REQ: expect = BHMS_LEN_HELLO_REQ; break;
    case BHMS_MSG_CANCEL: expect = BHMS_LEN_CANCEL; break;
    case BHMS_MSG_READ:
        expect = (n == BHMS_LEN_READ_CHALLENGE && (p[4] & BHMS_READ_CHALLENGE) != 0u)
                 ? BHMS_LEN_READ_CHALLENGE : BHMS_LEN_READ;
        break;
    case BHMS_MSG_STOP: expect = BHMS_LEN_STOP; break;
    case BHMS_MSG_QUERY: expect = BHMS_LEN_QUERY; break;
    case BHMS_MSG_HOLD:
        expect = n == BHMS_LEN_HOLD_HANDLE ? BHMS_LEN_HOLD_HANDLE : BHMS_LEN_HOLD;
        id = n == BHMS_LEN_HOLD_HANDLE ? rd16(p + BHMS_LEN_HOLD) : 0u;
        break;
    case BHMS_MSG_RUN_PERMIT: expect = BHMS_LEN_RUN_PERMIT; break;
    case BHMS_MSG_GUARDED_INVOKE:
    case BHMS_MSG_INVOKE:
        if (n < BHMS_LEN_INVOKE_FIXED) expect = BHMS_LEN_INVOKE_FIXED;
        else expect = n;
        break;
    default:
        send_error(ep, type, id, BHMS_E_MALFORMED, 0);
        goto done_reply;
    }
    if (n != expect) {
        send_error(ep, type, id, BHMS_E_MALFORMED, 0);
        goto done_reply;
    }
    if (type != BHMS_MSG_HELLO_REQ && type != BHMS_MSG_STOP && session != frame_session(ep)) {
        send_error(ep, type, id, BHMS_E_SESSION_MISMATCH, 0); /* BHMS-CMP-021 */
        goto done_reply;
    }
    switch (type) {
    case BHMS_MSG_HELLO_REQ: handle_hello_req(ep, p); break;
    case BHMS_MSG_RUN_PERMIT: handle_permit(ep, p); break;
    case BHMS_MSG_GUARDED_INVOKE:
    case BHMS_MSG_INVOKE: handle_invoke(ep, p, n, rx_ms); break;
    case BHMS_MSG_CANCEL: handle_cancel(ep, id); break;
    case BHMS_MSG_READ: handle_read(ep, p, n); break;
    case BHMS_MSG_HOLD: handle_hold(ep, p, n, id); break;
    case BHMS_MSG_STOP: do_stop_silent(ep, p[1], 1, p[2], broadcast); break;
    default: { /* QUERY (BHMS-CMP-034/035) */
        bhms_entry *e = find(ep, id);
        if (e != 0) send_entry(ep, e, BHMS_KIND_STATUS);
        else send_error(ep, BHMS_MSG_QUERY, id, BHMS_E_HANDLE_UNKNOWN, 0);
        break;
    }
    }
done_reply:
    ep->reply_channel = 0u;
    (void)rd32;
}

void bhms_poll(bhms_endpoint *ep) {
    uint16_t budget;
    uint32_t now;
    int pin;
    if (ep == 0 || ep->dev == 0) return; /* not initialised (or init failed) */
    now = ep->hal->millis(ep->hal->ctx);
    pin = ep->hal->stop_pin != 0 && ep->hal->stop_pin(ep->hal->ctx) != 0;

    if (pin && !ep->pin_asserted) {
        ep->pin_asserted = 1;
        /* Token 0: not a gateway's stop. It also replaces the token of a gateway stop still in progress, whose
         * confirming ack then carries 0 too: that gateway stop is not confirmed (BHMS-CMP-050, the safe direction). */
        do_stop(ep, BHMS_STOP_OPERATOR, 0, 0);
    } else if (!pin) {
        ep->pin_asserted = 0;
    }
    service_guards(ep);
    if (ep->rx_started && (uint32_t)(now - ep->frame_start_ms) > BHMS_RX_TIMEOUT_MS) {
        hms_frame_reset(&ep->parser); /* absolute deadline: trickling does not renew it */
        ep->rx_started = 0;
        ++ep->bad_frames;
    }
    for (budget = 0; budget < BHMS_POLL_MAX_BYTES; ++budget) {
        hms_frame_result r;
        int c = ep->hal->uart_read(ep->hal->ctx);
        if (c < 0) break;
        if (c != 0x7e && !ep->rx_started) {
            ep->rx_started = 1;
            ep->frame_start_ms = ep->hal->millis(ep->hal->ctx);
        }
        r = hms_frame_feed(&ep->parser, (uint8_t)c);
        if (c == 0x7e) ep->rx_started = 0;
        if (r == HMS_FRAME_READY) {
            service_guards(ep); /* elapsed during UART drain or preceding callbacks */
            dispatch(ep, ep->parser.raw, ep->frame_start_ms);
        } else if (r == HMS_FRAME_INVALID || r == HMS_FRAME_OVERFLOW) {
            ++ep->bad_frames;
            if (r == HMS_FRAME_OVERFLOW) ep->rx_started = 0;
        }
    }
}

/* ---- Application-facing completion API -------------------------------------- */
bhms_err bhms_op_finish(bhms_endpoint *ep, uint16_t handle, uint8_t state, uint8_t evidence,
                        uint8_t fault, const bhms_value *results) {
    bhms_entry *e;
    bhms_action a;
    if (ep == 0 || ep->dev == 0) return BHMS_ERR_INVALID;
    e = find(ep, handle);
    if (state < BHMS_ST_COMPLETED || state > BHMS_ST_REJECTED) return BHMS_ERR_INVALID;
    if (e == 0) return BHMS_ERR_NO_ENTRY;
    if (!is_active(e)) return BHMS_ERR_STATE;
    if (e->guard_tripped && state == BHMS_ST_COMPLETED) return BHMS_ERR_STATE;
    load_action(ep->dev, e->inv[0], &a);
    if (state == BHMS_ST_COMPLETED && a.n_results != 0 && results == 0) return BHMS_ERR_INVALID;
    finish_entry(ep, e, state, evidence, fault, results, BHMS_KIND_TELEMETRY);
    return BHMS_OK;
}

bhms_err bhms_op_progress(bhms_endpoint *ep, uint16_t handle, uint8_t percent) {
    bhms_entry *e;
    if (ep == 0 || ep->dev == 0) return BHMS_ERR_INVALID;
    e = find(ep, handle);
    if (percent > 100u) return BHMS_ERR_INVALID;
    if (e == 0) return BHMS_ERR_NO_ENTRY;
    if (!is_active(e) || e->guard_tripped) return BHMS_ERR_STATE;
    e->state = BHMS_ST_RUNNING;
    e->progress = percent;
    send_entry(ep, e, BHMS_KIND_TELEMETRY);
    return BHMS_OK;
}

bhms_err bhms_publish(bhms_endpoint *ep, uint8_t property_index) {
    bhms_property prop;
    bhms_value v;
    bhms_sample meta;
    uint8_t quality, k;
    uint8_t b[BHMS_LEN_VALUE_FIXED + BHMS_MAX_RESULT];
    if (ep == 0 || ep->dev == 0 || property_index >= ep->dev->n_properties) return BHMS_ERR_INVALID;
    pgm_copy(&prop, &ep->dev->properties[property_index], sizeof prop);
    memset(&v, 0, sizeof v);
    meta.evidence = BHMS_VEV_MEASURED;
    meta.age_ms = BHMS_AGE_UNKNOWN;
    quality = prop.read(ep->dev->user, 0, &v, &meta);
    if (quality > BHMS_Q_UNKNOWN) quality = BHMS_Q_UNKNOWN;
    if (quality == BHMS_Q_INVALID || quality == BHMS_Q_UNKNOWN) {
        k = 0u;
    } else if (prop.field.type == BHMS_BYTES) {
        uint8_t blen = v.bytes.len;
        if ((size_t)blen + 1u > (size_t)BHMS_MAX_RESULT) blen = (uint8_t)(BHMS_MAX_RESULT - 1u);
        k = (uint8_t)bhms_bytes_put(v.bytes.ptr, blen, b + BHMS_LEN_VALUE_FIXED);
    } else {
        k = bhms_type_width(prop.field.type);
        if (k != 0u) bhms_value_put(prop.field.type, v, b + BHMS_LEN_VALUE_FIXED);
    }
    send(ep, BHMS_KIND_TELEMETRY, b,
         bhms_enc_value(b, 0, property_index, quality, meta.evidence, ++ep->value_seq,
                        meta.age_ms, b + BHMS_LEN_VALUE_FIXED, k));
    return BHMS_OK;
}

void bhms_stop_confirmed(bhms_endpoint *ep, uint8_t evidence) {
    uint8_t b[BHMS_LEN_STOP_ACK];
    if (ep == 0 || ep->dev == 0 || !ep->stop_pending) return;
    ep->stop_pending = 0;
    send(ep, BHMS_KIND_TELEMETRY, b,
         bhms_enc_stop_ack(b, BHMS_STOPACK_CONFIRMED, evidence, ep->stop_count, ep->stop_token));
}

void bhms_set_inhibit(bhms_endpoint *ep, uint8_t inhibited) {
    if (ep == 0 || ep->dev == 0) return;
    ep->inhibit = inhibited ? 1u : 0u;
}

void bhms_set_node_id(bhms_endpoint *ep, uint8_t node_id) {
    if (ep == 0 || node_id == BHMS_NODE_BROADCAST) return;
    ep->node_id = node_id;
    if (node_id != 0u) ep->multidrop = 1u;
}

void bhms_set_hold_handler(bhms_endpoint *ep, bhms_hold_fn on_hold) {
    if (ep == 0) return;
    ep->on_hold = on_hold;
}
