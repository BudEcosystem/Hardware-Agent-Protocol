#include "pod.h"

static uint16_t crc16(const uint8_t *data, unsigned count) {
    uint16_t crc = 0xffff;
    for (unsigned i = 0; i < count; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (unsigned j = 0; j < 8; ++j)
            crc = (uint16_t)((crc & 0x8000u) ? (uint32_t)crc << 1 ^ 0x1021u : (uint32_t)crc << 1);
    }
    return crc;
}
static uint32_t u32(const uint8_t *b) {
    return b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24;
}
static void put32(uint8_t *b, uint32_t n) {
    for (unsigned i = 0; i < 4; ++i)
        b[i] = (uint8_t)(n >> (8 * i));
}
static void put16(uint8_t *b, uint16_t n) {
    b[0] = (uint8_t)n;
    b[1] = (uint8_t)(n >> 8);
}

/* On a framing error retain the next possible sync prefix, including an
 * embedded complete start following a truncated frame. */
static void align_start(pod_decoder *d) {
    unsigned i = 0;
    while (i < d->used && (d->data[i] != 'T' || (i + 1 < d->used && d->data[i + 1] != 'P')))
        ++i;
    if (!i)
        return;
    for (unsigned j = i; j < d->used; ++j)
        d->data[j - i] = d->data[j];
    d->used = (uint8_t)(d->used - i);
}
bool pod_receive(pod_decoder *d, uint8_t byte, pod_request *out) {
    d->data[d->used++] = byte;
    align_start(d);
    if (d->used < POD_REQUEST_BYTES)
        return false;
    uint8_t *b = d->data;
    if (b[2] == 1 && !b[28] && !b[29] && crc16(b, 30) == (uint16_t)(b[30] | b[31] << 8)) {
        *out = (pod_request){b[3],
                             u32(b + 4),
                             u32(b + 8),
                             u32(b + 12),
                             (int32_t)u32(b + 16),
                             (int32_t)u32(b + 20),
                             (int32_t)u32(b + 24)};
        d->used = 0;
        return true;
    }
    b[0] = 0;
    align_start(d);
    return false;
}

void pod_reply(uint8_t out[POD_REPLY_BYTES], const pod_state *p, const pod_request *r,
               enum pod_status status, uint32_t now, pod_inputs in, const uint32_t uid[3]) {
    for (unsigned i = 0; i < POD_REPLY_BYTES; ++i)
        out[i] = 0;
    out[0] = 'T';
    out[1] = 'R';
    out[2] = 1;
    out[3] = r->op;
    put32(out + 4, r->sequence);
    out[8] = (uint8_t)status;
    out[9] = (uint8_t)p->mode;
    out[10] = (uint8_t)p->fault;
    out[11] = (uint8_t)(p->permit | (p->positive << 1) | (in.driver_fault << 2) | (p->phase_index << 3));
    put32(out + 12, p->boot);
    put32(out + 16, p->owner);
    put32(out + 20, p->sequence);
    put32(out + 24, (uint32_t)p->position);
    put32(out + 28, (uint32_t)in.encoder);
    put32(out + 32, (uint32_t)(p->target - p->position));
    put32(out + 36, p->move_sequence);
    for (unsigned i = 0; i < 3; ++i)
        put32(out + 40 + 4 * i, uid[i]);
    put16(out + 52, in.vm_mv);
    uint32_t remaining = p->deadline_ms - now;
    uint16_t lease = p->mode >= POD_CLAIMED && p->mode <= POD_HOLD && remaining <= 3000 ? (uint16_t)remaining : 0;
    /* This opt-in passive READ substitutes model displacement and backlash for
     * the usual remaining/sequence fields. The marker distinguishes older
     * firmware, which responds to all READs with its normal status. */
    if (r->op == POD_READ && r->a == POD_READ_PLAY) {
        put32(out + 32, (uint32_t)p->modeled_spindle);
        put32(out + 36, ((uint32_t)p->play_width << 8) | p->play_flank);
        lease |= 0x1000u;
    }
    if ((r->op == POD_READ && (r->a == POD_READ_PHASE || r->a == POD_READ_PLAY)) ||
        r->op == POD_PROBE_REFERENCE || r->op == POD_RECOVER_MANUAL ||
        (r->op == POD_RELEASE && p->probe))
        lease |= (uint16_t)(0x8000u | (p->phase_known ? 0x4000u : 0u) | (p->bridge_enabled ? 0x2000u : 0u));
    if (r->op == POD_READ && r->a == POD_READ_CLUTCH) {
        put32(out + 32, p->clutch_epoch);
        put32(out + 36, POD_CLUTCH_TAG | (uint32_t)p->clutch_state);
        lease |= 0x1000u; /* without the 0x8000 phase diagnostic flag */
    }
    if (r->op == POD_READ && r->a == POD_READ_PROBE && p->probe) {
        put32(out + 32, (uint32_t)(int32_t)p->probe_lower);
        put32(out + 36, (uint32_t)(int32_t)p->probe_upper);
        lease |= 0x2000u;
    }
    if (r->op == POD_READ && r->a == POD_READ_STAGE_CAP &&
        p->clutch_monitored && p->fault != POD_HARDWARE && p->fault != POD_STORAGE) {
        put32(out + 32, POD_PROBE_ENGAGE_MS);
        put32(out + 36, POD_STAGE_CAP_TAG);
        lease |= 0x3000u;
    }
    put16(out + 54, lease);
    put32(out + 56, in.invalid_edges);
    uint8_t request_body[30] = {'T', 'P', 1, r->op};
    put32(request_body + 4, r->boot);
    put32(request_body + 8, r->owner);
    put32(request_body + 12, r->sequence);
    put32(request_body + 16, (uint32_t)r->a);
    put32(request_body + 20, (uint32_t)r->b);
    put32(request_body + 24, (uint32_t)r->c);
    put16(out + 60, crc16(request_body, sizeof request_body));
    put16(out + 62, crc16(out, 62));
}
