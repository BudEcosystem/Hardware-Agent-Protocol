/* BHMS-Compact message and value codecs (spec/bhms/11-compact-binding.md 11.2, 11.4). */
#include <string.h>

#include "bhms.h"

static void put16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static void put64(uint8_t *p, uint64_t v) {
    put32(p, (uint32_t)v);
    put32(p + 4, (uint32_t)(v >> 32));
}

static uint16_t get16(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }

static uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t get64(const uint8_t *p) {
    return (uint64_t)get32(p) | ((uint64_t)get32(p + 4) << 32);
}

uint8_t bhms_type_width(uint8_t type) {
    switch (type) {
    case BHMS_U8: case BHMS_I8: case BHMS_BOOL: return 1;
    case BHMS_U16: case BHMS_I16: return 2;
    case BHMS_U32: case BHMS_I32: case BHMS_F32: return 4;
    case BHMS_U64: case BHMS_I64: return 8;
    default: return 0;
    }
}

void bhms_value_put(uint8_t type, bhms_value v, uint8_t *out) {
    switch (type) {
    case BHMS_U8: case BHMS_I8: case BHMS_BOOL: out[0] = (uint8_t)v.u; break;
    case BHMS_U16: case BHMS_I16: put16(out, (uint16_t)v.u); break;
    case BHMS_F32: {
        uint32_t bits;
        memcpy(&bits, &v.f, sizeof bits);
        put32(out, bits);
        break;
    }
    case BHMS_U64: put64(out, v.u64); break;
    case BHMS_I64: put64(out, (uint64_t)v.i64); break;
    default: put32(out, v.u); break; /* U32, I32 */
    }
}

int bhms_value_get(uint8_t type, const uint8_t *in, bhms_value *out) {
    memset(out, 0, sizeof *out);
    switch (type) {
    case BHMS_U8: out->u = in[0]; return 0;
    case BHMS_I8: out->i = (int8_t)in[0]; return 0;
    case BHMS_BOOL:
        if (in[0] > 1u) return -1;
        out->u = in[0];
        return 0;
    case BHMS_U16: out->u = get16(in); return 0;
    case BHMS_I16: out->i = (int16_t)get16(in); return 0;
    case BHMS_U32: out->u = get32(in); return 0;
    case BHMS_I32: out->i = (int32_t)get32(in); return 0;
    case BHMS_F32: {
        uint32_t bits = get32(in);
        memcpy(&out->f, &bits, sizeof bits);
        return 0;
    }
    case BHMS_U64: out->u64 = get64(in); return 0;
    case BHMS_I64: out->i64 = (int64_t)get64(in); return 0;
    default: return -1;
    }
}

size_t bhms_bytes_put(const uint8_t *src, uint8_t len, uint8_t *out) {
    if (len != 0u && src != 0) memmove(out + 1, src, len);
    out[0] = len;
    return (size_t)len + 1u;
}

int bhms_bytes_get(const uint8_t *in, size_t n_in, const uint8_t **ptr, uint8_t *len, size_t *consumed) {
    uint8_t blen;
    if (n_in < 1u) return -1;
    blen = in[0];
    if (n_in < 1u + (size_t)blen) return -1;
    if (ptr != 0) *ptr = in + 1;
    if (len != 0) *len = blen;
    if (consumed != 0) *consumed = 1u + (size_t)blen;
    return 0;
}

size_t bhms_enc_hello_req_v(uint8_t *b, uint8_t version, uint8_t flags, uint32_t nonce) {
    b[0] = BHMS_MSG_HELLO_REQ;
    b[1] = version;
    b[2] = flags;
    put32(b + 3, nonce);
    return BHMS_LEN_HELLO_REQ;
}

size_t bhms_enc_hello_req(uint8_t *b, uint8_t flags, uint32_t nonce) {
    return bhms_enc_hello_req_v(b, BHMS_VERSION, flags, nonce);
}

size_t bhms_enc_hello(uint8_t *b, uint8_t flags, const uint8_t digest8[8], uint32_t epoch,
                      uint32_t nonce, uint16_t last_handle, uint8_t ring, uint8_t max_active,
                      uint8_t max_args) {
    b[0] = BHMS_MSG_HELLO;
    b[1] = BHMS_VERSION;
    b[2] = flags;
    memcpy(b + 3, digest8, 8);
    put32(b + 11, epoch);
    put32(b + 15, nonce);
    put16(b + 19, last_handle);
    b[21] = ring;
    b[22] = max_active;
    b[23] = max_args;
    return BHMS_LEN_HELLO;
}

size_t bhms_enc_hello_v3(uint8_t *b, uint8_t flags, const uint8_t digest8[8], uint32_t epoch,
                         uint32_t nonce, uint16_t last_handle, uint8_t ring, uint8_t max_active,
                         uint8_t max_args, uint8_t node_id, uint8_t v3_caps) {
    (void)bhms_enc_hello(b, flags, digest8, epoch, nonce, last_handle, ring, max_active, max_args);
    b[1] = BHMS_VERSION_V3;
    b[24] = node_id;
    b[25] = v3_caps;
    return BHMS_LEN_HELLO_V3;
}

size_t bhms_enc_invoke(uint8_t *b, uint16_t handle, uint8_t action, uint32_t fence,
                       uint16_t ttl_ms, const uint8_t *args, size_t n_args) {
    if (n_args != 0 && args != 0) memmove(b + BHMS_LEN_INVOKE_FIXED, args, n_args);
    b[0] = BHMS_MSG_INVOKE;
    put16(b + 1, handle);
    b[3] = action;
    put32(b + 4, fence);
    put16(b + 8, ttl_ms);
    return BHMS_LEN_INVOKE_FIXED + n_args;
}

size_t bhms_enc_guarded_invoke(uint8_t *b, uint16_t handle, uint8_t action, uint32_t fence,
                               uint16_t ttl_ms, const uint8_t *args, size_t n_args) {
    size_t n = bhms_enc_invoke(b, handle, action, fence, ttl_ms, args, n_args);
    b[0] = BHMS_MSG_GUARDED_INVOKE;
    return n;
}

size_t bhms_enc_run_permit(uint8_t *b, uint16_t handle, uint32_t fence, uint32_t round, uint16_t duration_ms) {
    b[0] = BHMS_MSG_RUN_PERMIT;
    put16(b + 1, handle);
    put32(b + 3, fence);
    put32(b + 7, round);
    put16(b + 11, duration_ms);
    return BHMS_LEN_RUN_PERMIT;
}

size_t bhms_enc_run_challenge(uint8_t *b, uint16_t handle, uint32_t fence, uint32_t round, uint16_t window_ms) {
    (void)bhms_enc_run_permit(b, handle, fence, round, window_ms);
    b[0] = BHMS_MSG_RUN_CHALLENGE;
    return BHMS_LEN_RUN_CHALLENGE;
}

size_t bhms_enc_guard_trip(uint8_t *b, uint16_t handle, uint32_t fence, uint8_t status) {
    b[0] = BHMS_MSG_GUARD_TRIP;
    put16(b + 1, handle);
    put32(b + 3, fence);
    b[7] = status;
    return BHMS_LEN_GUARD_TRIP;
}

size_t bhms_enc_cancel(uint8_t *b, uint16_t handle) {
    b[0] = BHMS_MSG_CANCEL;
    put16(b + 1, handle);
    return BHMS_LEN_CANCEL;
}

size_t bhms_enc_query(uint8_t *b, uint16_t handle) {
    b[0] = BHMS_MSG_QUERY;
    put16(b + 1, handle);
    return BHMS_LEN_QUERY;
}

size_t bhms_enc_read(uint8_t *b, uint16_t request, uint8_t property, uint8_t flags) {
    b[0] = BHMS_MSG_READ;
    put16(b + 1, request);
    b[3] = property;
    b[4] = flags;
    return BHMS_LEN_READ;
}

size_t bhms_enc_read_challenge(uint8_t *b, uint16_t request, uint8_t property, uint8_t flags, uint32_t challenge) {
    (void)bhms_enc_read(b, request, property, (uint8_t)(flags | BHMS_READ_CHALLENGE));
    put32(b + 5, challenge);
    return BHMS_LEN_READ_CHALLENGE;
}

size_t bhms_enc_hold(uint8_t *b, uint8_t resource_mask, uint32_t fence) {
    b[0] = BHMS_MSG_HOLD;
    b[1] = resource_mask;
    put32(b + 2, fence);
    return BHMS_LEN_HOLD;
}

size_t bhms_enc_hold_ack(uint8_t *b, uint8_t resource_mask, uint8_t status) {
    b[0] = BHMS_MSG_HOLD_ACK;
    b[1] = resource_mask;
    b[2] = status;
    return BHMS_LEN_HOLD_ACK;
}

size_t bhms_enc_hold_handle(uint8_t *b, uint16_t handle, uint32_t fence) {
    (void)bhms_enc_hold(b, 0u, fence);
    put16(b + BHMS_LEN_HOLD, handle);
    return BHMS_LEN_HOLD_HANDLE;
}

size_t bhms_enc_hold_ack_handle(uint8_t *b, uint8_t mask, uint8_t status, uint16_t handle) {
    (void)bhms_enc_hold_ack(b, mask, status);
    put16(b + BHMS_LEN_HOLD_ACK, handle);
    return BHMS_LEN_HOLD_ACK_HANDLE;
}

size_t bhms_enc_stop(uint8_t *b, uint8_t reason, uint8_t token) {
    b[0] = BHMS_MSG_STOP;
    b[1] = reason;
    b[2] = token;
    return BHMS_LEN_STOP;
}

size_t bhms_enc_status(uint8_t *b, uint16_t handle, uint8_t state, uint8_t cancel,
                       uint8_t progress) {
    b[0] = BHMS_MSG_STATUS;
    put16(b + 1, handle);
    b[3] = state;
    b[4] = cancel;
    b[5] = progress;
    return BHMS_LEN_STATUS;
}

size_t bhms_enc_result(uint8_t *b, uint16_t handle, uint8_t state, uint8_t evidence,
                       uint8_t fault, const uint8_t *fields, size_t n_fields) {
    if (n_fields != 0 && fields != 0) memmove(b + BHMS_LEN_RESULT_FIXED, fields, n_fields);
    b[0] = BHMS_MSG_RESULT;
    put16(b + 1, handle);
    b[3] = state;
    b[4] = evidence;
    b[5] = fault;
    return BHMS_LEN_RESULT_FIXED + n_fields;
}

size_t bhms_enc_value(uint8_t *b, uint16_t request, uint8_t property, uint8_t quality,
                      uint8_t evidence, uint32_t sequence, uint32_t age_ms,
                      const uint8_t *value, size_t n_value) {
    if (n_value != 0 && value != 0) memmove(b + BHMS_LEN_VALUE_FIXED, value, n_value);
    b[0] = BHMS_MSG_VALUE;
    put16(b + 1, request);
    b[3] = property;
    b[4] = quality;
    b[5] = evidence;
    put32(b + 6, sequence);
    put32(b + 10, age_ms);
    return BHMS_LEN_VALUE_FIXED + n_value;
}

size_t bhms_enc_stop_ack(uint8_t *b, uint8_t outcome, uint8_t evidence, uint8_t canceled, uint8_t token) {
    b[0] = BHMS_MSG_STOP_ACK;
    b[1] = outcome;
    b[2] = evidence;
    b[3] = canceled;
    b[4] = token;
    return BHMS_LEN_STOP_ACK;
}

size_t bhms_enc_error(uint8_t *b, uint8_t request_type, uint16_t id, uint8_t code,
                      uint8_t detail) {
    b[0] = BHMS_MSG_ERROR;
    b[1] = request_type;
    put16(b + 2, id);
    b[4] = code;
    b[5] = detail;
    return BHMS_LEN_ERROR;
}

int bhms_dec_hello_req(const uint8_t *p, size_t n, bhms_hello_req *o) {
    if (n != BHMS_LEN_HELLO_REQ || p[0] != BHMS_MSG_HELLO_REQ) return -1;
    o->version = p[1];
    o->flags = p[2];
    o->nonce = get32(p + 3);
    return 0;
}

uint64_t bhms_hello_session(const bhms_hello *hello) {
    uint32_t tag = hello->version == BHMS_VERSION_V3 && (hello->v3_caps & BHMS_V3_SESSION_TAG) != 0u
                   ? hello->nonce : 0u;
    return ((uint64_t)tag << 32) | hello->epoch;
}

int bhms_dec_hello(const uint8_t *p, size_t n, bhms_hello *o) {
    if (p == 0 || o == 0) return -1;
    if (p[0] != BHMS_MSG_HELLO) return -1;
    if (!((p[1] == BHMS_VERSION && n == BHMS_LEN_HELLO) ||
          (p[1] == BHMS_VERSION_V3 && n == BHMS_LEN_HELLO_V3)))
        return -1;
    o->version = p[1];
    o->flags = p[2];
    memcpy(o->digest8, p + 3, 8);
    o->epoch = get32(p + 11);
    o->nonce = get32(p + 15);
    o->last_handle = get16(p + 19);
    o->ring = p[21];
    o->max_active = p[22];
    o->max_args = p[23];
    o->node_id = n == BHMS_LEN_HELLO_V3 ? p[24] : 0u;
    o->v3_caps = n == BHMS_LEN_HELLO_V3 ? p[25] : 0u;
    return 0;
}

int bhms_dec_invoke(const uint8_t *p, size_t n, bhms_invoke *o) {
    if (n < BHMS_LEN_INVOKE_FIXED || (p[0] != BHMS_MSG_INVOKE && p[0] != BHMS_MSG_GUARDED_INVOKE)) return -1;
    o->guarded = p[0] == BHMS_MSG_GUARDED_INVOKE;
    o->handle = get16(p + 1);
    o->action = p[3];
    o->fence = get32(p + 4);
    o->ttl_ms = get16(p + 8);
    o->args = p + BHMS_LEN_INVOKE_FIXED;
    o->n_args = n - BHMS_LEN_INVOKE_FIXED;
    return 0;
}

static int dec_run(const uint8_t *p, size_t n, uint8_t type, bhms_run_permit *o) {
    if (n != BHMS_LEN_RUN_PERMIT || p[0] != type) return -1;
    o->handle = get16(p + 1);
    o->fence = get32(p + 3);
    o->round = get32(p + 7);
    o->duration_ms = get16(p + 11);
    return o->handle && o->fence && o->round && o->duration_ms ? 0 : -1;
}

int bhms_dec_run_challenge(const uint8_t *p, size_t n, bhms_run_permit *o) {
    return dec_run(p, n, BHMS_MSG_RUN_CHALLENGE, o);
}

int bhms_dec_run_permit(const uint8_t *p, size_t n, bhms_run_permit *o) {
    return dec_run(p, n, BHMS_MSG_RUN_PERMIT, o);
}

int bhms_dec_guard_trip(const uint8_t *p, size_t n, bhms_guard_trip *o) {
    if (n != BHMS_LEN_GUARD_TRIP || p[0] != BHMS_MSG_GUARD_TRIP) return -1;
    o->handle = get16(p + 1);
    o->fence = get32(p + 3);
    o->status = p[7];
    return o->handle && o->fence && o->status <= BHMS_HOLD_REPORTED ? 0 : -1;
}

int bhms_dec_status(const uint8_t *p, size_t n, bhms_status *o) {
    if (n != BHMS_LEN_STATUS || p[0] != BHMS_MSG_STATUS) return -1;
    o->handle = get16(p + 1);
    o->state = p[3];
    o->cancel = p[4];
    o->progress = p[5];
    return 0;
}

int bhms_dec_result(const uint8_t *p, size_t n, bhms_result *o) {
    if (n < BHMS_LEN_RESULT_FIXED || p[0] != BHMS_MSG_RESULT) return -1;
    o->handle = get16(p + 1);
    o->state = p[3];
    o->evidence = p[4];
    o->fault = p[5];
    o->fields = p + BHMS_LEN_RESULT_FIXED;
    o->n_fields = n - BHMS_LEN_RESULT_FIXED;
    return 0;
}

int bhms_dec_value(const uint8_t *p, size_t n, bhms_valuemsg *o) {
    if (n < BHMS_LEN_VALUE_FIXED || p[0] != BHMS_MSG_VALUE) return -1;
    o->request = get16(p + 1);
    o->property = p[3];
    o->quality = p[4];
    o->evidence = p[5];
    o->sequence = get32(p + 6);
    o->age_ms = get32(p + 10);
    o->value = p + BHMS_LEN_VALUE_FIXED;
    o->n_value = n - BHMS_LEN_VALUE_FIXED;
    return 0;
}

int bhms_dec_stop_ack(const uint8_t *p, size_t n, bhms_stop_ack *o) {
    if (n != BHMS_LEN_STOP_ACK || p[0] != BHMS_MSG_STOP_ACK) return -1;
    o->outcome = p[1];
    o->evidence = p[2];
    o->canceled = p[3];
    o->token = p[4];
    return 0;
}

int bhms_dec_hold(const uint8_t *p, size_t n, bhms_hold *o) {
    if ((n != BHMS_LEN_HOLD && n != BHMS_LEN_HOLD_HANDLE) || p[0] != BHMS_MSG_HOLD) return -1;
    o->handle = n == BHMS_LEN_HOLD ? 0u : get16(p + BHMS_LEN_HOLD);
    if (n == BHMS_LEN_HOLD_HANDLE && (o->handle == 0u || p[1] != 0u)) return -1;
    o->resource_mask = p[1];
    o->fence = get32(p + 2);
    return 0;
}

int bhms_dec_hold_ack(const uint8_t *p, size_t n, bhms_hold_ack *o) {
    if ((n != BHMS_LEN_HOLD_ACK && n != BHMS_LEN_HOLD_ACK_HANDLE) || p[0] != BHMS_MSG_HOLD_ACK) return -1;
    o->handle = n == BHMS_LEN_HOLD_ACK ? 0u : get16(p + BHMS_LEN_HOLD_ACK);
    if (n == BHMS_LEN_HOLD_ACK_HANDLE && (o->handle == 0u || p[1] == 0u)) return -1;
    o->resource_mask = p[1];
    o->status = p[2];
    return 0;
}

int bhms_dec_error(const uint8_t *p, size_t n, bhms_error *o) {
    if (n != BHMS_LEN_ERROR || p[0] != BHMS_MSG_ERROR) return -1;
    o->request_type = p[1];
    o->id = get16(p + 2);
    o->code = p[4];
    o->detail = p[5];
    return 0;
}
