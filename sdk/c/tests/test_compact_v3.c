/* Tests for BHMS-Compact v3: v3 HELLO negotiation, multi-drop channel 2, HOLD,
 * READ challenge echo, u64/i64/bytes types, and v2 backward compatibility. */
#include <stdio.h>
#include <string.h>

#include "bhms.h"
#include "bhms_hal_host.h"
#include "bhms_test.h"

static uint8_t hold_calls = 0;
static uint8_t hold_last_mask = 0;
static uint32_t hold_last_fence = 0;

static uint8_t on_hold_cb(void *user, uint8_t mask, uint32_t fence) {
    (void)user;
    ++hold_calls;
    hold_last_mask = mask;
    hold_last_fence = fence;
    return 0u;
}

static uint8_t read_u64_prop(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {
    (void)user;
    (void)fresh;
    out->u64 = 0x1122334455667788ULL;
    meta->evidence = BHMS_VEV_MEASURED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}

static uint8_t noop_act(void *u, const bhms_value *a, bhms_call *c) {
    (void)u;
    (void)a;
    c->evidence = BHMS_EV_REPORTED;
    return BHMS_RUN_DONE;
}

static void feed_md(bhms_host *h, uint8_t node_id, uint64_t sess, uint32_t seq, const uint8_t *msg, size_t n) {
    uint8_t buf[HMS_FRAME_PAYLOAD];
    buf[0] = node_id;
    memcpy(buf + 1, msg, n);
    CHECK(bhms_host_feed_frame(h, BHMS_KIND_CONTROL, BHMS_CHANNEL_MULTIDROP, sess, seq, buf, n + 1u) == 0);
}

static void test_v3_hello_hold_multidrop_and_challenge(void) {
    bhms_host host;
    bhms_endpoint ep;
    static const bhms_action acts[1] = {
        BHMS_ACTION(noop_act, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_NO_FIELDS, BHMS_NO_FIELDS),
    };
    static const bhms_property props[1] = {
        BHMS_PROPERTY(read_u64_prop, BHMS_U64),
    };
    const bhms_device dev = {{9, 8, 7, 6, 5, 4, 3, 2}, BHMS_DEV_FENCING, acts, 1, props, 1, 0, 0};
    uint8_t p[64];
    bhms_host_frame f;
    bhms_hello h;
    bhms_hold_ack ha;
    bhms_valuemsg vm;
    bhms_value dv;

    bhms_host_init(&host, 1);
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_OK);
    /* Reject broadcast/invalid node_id 0xFF. */
    bhms_set_node_id(&ep, BHMS_NODE_BROADCAST);
    CHECK(ep.node_id == 0u && ep.multidrop == 0u);
    bhms_set_node_id(&ep, 0x12u);
    bhms_set_node_id(&ep, BHMS_NODE_BROADCAST);
    CHECK(ep.node_id == 0x12u && ep.multidrop == 1u);
    hold_calls = 0;
    bhms_set_hold_handler(&ep, on_hold_cb);

    /* Ignore frame addressed to another node (0x13) on multi-drop channel 2. */
    feed_md(&host, 0x13u, 0, 1, p, bhms_enc_hello_req_v(p, BHMS_VERSION_V3, 0, 42u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 0);

    /* Addressed HELLO_REQ v3 to node 0x12 answers with 26-byte v3 HELLO. */
    feed_md(&host, 0x12u, 0, 2, p, bhms_enc_hello_req_v(p, BHMS_VERSION_V3, 0, 42u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.channel == BHMS_CHANNEL_MULTIDROP);
    CHECK(f.payload[0] == 0x12u);
    CHECK(bhms_dec_hello(f.payload + 1, f.length - 1u, &h) == 0);
    CHECK(h.version == BHMS_VERSION_V3 && h.node_id == 0x12u && h.nonce == 42u);
    CHECK(bhms_dec_hello(f.payload + 1, BHMS_LEN_HELLO, &h) != 0);
    CHECK((h.v3_caps & (BHMS_V3_HOLD | BHMS_V3_MULTIDROP | BHMS_V3_READ_CHALLENGE | BHMS_V3_EXT_TYPES)) != 0u);

    CHECK((h.v3_caps & (BHMS_V3_HOLD | BHMS_V3_HOLD_HANDLE)) == (BHMS_V3_HOLD | BHMS_V3_HOLD_HANDLE));

    /* HOLD sets fence floor & invokes callback; stale HOLD fails BHMS_E_FENCED. */
    feed_md(&host, 0x12u, ep.epoch, 3, p, bhms_enc_hold(p, 0x03u, 55u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == 0x12u);
    CHECK(bhms_dec_hold_ack(f.payload + 1, f.length - 1u, &ha) == 0 && ha.resource_mask == 0x03u && ha.status == 0u);
    CHECK(hold_calls == 1u && hold_last_mask == 0x03u && hold_last_fence == 55u);

    feed_md(&host, 0x12u, ep.epoch, 4, p, bhms_enc_hold(p, 0x01u, 10u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[1] == BHMS_MSG_ERROR);

    feed_md(&host, 0x12u, ep.epoch, 4, p, bhms_enc_hold(p, 2, 90u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[1] == BHMS_MSG_HOLD_ACK);
    feed_md(&host, 0x12u, ep.epoch, 4, p, bhms_enc_hold(p, 3, 80u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[5] == BHMS_E_FENCED);
    CHECK(ep.fence_floors[0] == 55u && ep.fence_floors[1] == 90u && hold_calls == 2u);
    feed_md(&host, 0x12u, ep.epoch, 4, p, bhms_enc_hold(p, 2, 0));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[5] == BHMS_E_FENCED && hold_calls == 2u);

    /* READ with 4-byte challenge on u64 property echoes challenge + sets bit 0x80 on evidence. */
    feed_md(&host, 0x12u, ep.epoch, 5, p, bhms_enc_read_challenge(p, 7u, 0u, BHMS_READ_FRESH, 0xDEADBEEFu));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[1] == BHMS_MSG_VALUE);
    CHECK(bhms_dec_value(f.payload + 1, f.length - 1u, &vm) == 0);
    CHECK((vm.evidence & BHMS_VEV_CHALLENGE_BIT) != 0u);
    CHECK(vm.n_value == 12u); /* 8 bytes u64 + 4 bytes challenge */
    CHECK(bhms_value_get(BHMS_U64, vm.value, &dv) == 0 && dv.u64 == 0x1122334455667788ULL);
    CHECK(((uint32_t)vm.value[8] | ((uint32_t)vm.value[9] << 8) | ((uint32_t)vm.value[10] << 16) |
           ((uint32_t)vm.value[11] << 24)) == 0xDEADBEEFu);

    /* v2 backward compatibility on channel 1 still returns 24-byte HELLO. */
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, 0, 6, p,
                               bhms_enc_hello_req(p, 0, 99u)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.channel == BHMS_CHANNEL && f.length == BHMS_LEN_HELLO);
    CHECK(bhms_dec_hello(f.payload, f.length, &h) == 0 && h.version == BHMS_VERSION);
    feed_md(&host, 0x12u, ep.epoch, 7, p, bhms_enc_hold(p, 1, 99));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[5] == BHMS_E_UNSUPPORTED && hold_calls == 2u);
}

static void test_tagged_connection(void) {
    static const bhms_action acts[] = {BHMS_ACTION(noop_act, 0, 0, BHMS_NO_FIELDS, BHMS_NO_FIELDS)};
    const bhms_device dev = {{0}, 0, acts, 1, 0, 0, 0, 0};
    bhms_host host;
    bhms_endpoint ep;
    bhms_host_frame f;
    bhms_hello h;
    bhms_error err;
    uint8_t p[32];
    uint64_t first = 0xfedcba9800000001ULL;
    uint64_t second = 0x7654321000000001ULL;
    bhms_host_init(&host, 0);
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_OK);
    bhms_set_node_id(&ep, 0x12u);
    feed_md(&host, 0x12u, 0, 0, p,
            bhms_enc_hello_req_v(p, 3, BHMS_HELLO_REQ_SESSION_TAG, 0xfedcba98u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == first);
    CHECK(bhms_dec_hello(f.payload + 1, f.length - 1u, &h) == 0);
    CHECK((h.v3_caps & BHMS_V3_SESSION_TAG) != 0u && bhms_hello_session(&h) == first);
    CHECK((h.v3_caps & (BHMS_V3_HOLD | BHMS_V3_HOLD_HANDLE)) == 0u);
    feed_md(&host, 0x12u, first, 1, p, bhms_enc_hold(p, 1, 77));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[5] == BHMS_E_UNSUPPORTED);
    feed_md(&host, 0x12u, first, 1, p, bhms_enc_invoke(p, 1, 0, 0, 0, 0, 0));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == first && f.payload[1] == BHMS_MSG_RESULT);

    /* Replacing a connection changes only the context. The old result is still queryable. */
    feed_md(&host, 0x12u, first, 2, p,
            bhms_enc_hello_req_v(p, 3, BHMS_HELLO_REQ_SESSION_TAG, 0x76543210u));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == second);
    CHECK(bhms_dec_hello(f.payload + 1, f.length - 1u, &h) == 0 && h.last_handle == 1u);
    feed_md(&host, 0x12u, second, 3, p, bhms_enc_query(p, 1));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == second && f.payload[1] == BHMS_MSG_RESULT);
    feed_md(&host, 0x12u, first, 4, p, bhms_enc_invoke(p, 2, 0, 0, 0, 0, 0));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == second);
    CHECK(bhms_dec_error(f.payload + 1, f.length - 1u, &err) == 0 && err.code == BHMS_E_SESSION_MISMATCH);
    CHECK(ep.last_handle == 1u);

    /* STOP always reaches the stop path, including when this device reports unsupported. */
    feed_md(&host, 0x12u, first, 5, p, bhms_enc_stop(p, 1, 7));
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == second && f.payload[1] == BHMS_MSG_STOP_ACK);

    /* Boot number repeats. A request still in transit cannot consume handle 1. */
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_OK && ep.epoch == 1u);
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, second, 6, p,
                               bhms_enc_invoke(p, 1, 0, 0, 0, 0, 0)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == 1u);
    CHECK(bhms_dec_error(f.payload, f.length, &err) == 0 && err.code == BHMS_E_SESSION_MISMATCH);
    CHECK(ep.last_handle == 0u);
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, 0, 7, p,
                               bhms_enc_hello_req_v(p, 3, BHMS_HELLO_REQ_SESSION_TAG, 0u)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.session == 1u);
    CHECK(bhms_dec_hello(f.payload, f.length, &h) == 0 && !(h.v3_caps & BHMS_V3_SESSION_TAG));
}

static void test_bytes_and_i64_codecs(void) {
    uint8_t buf[32];
    bhms_value in_v, out_v;
    const uint8_t raw[4] = {0xAA, 0xBB, 0xCC, 0xDD};
    const uint8_t *out_p = 0;
    uint8_t out_len = 0;
    size_t consumed = 0, wn;

    in_v.i64 = -9876543210123LL;
    bhms_value_put(BHMS_I64, in_v, buf);
    CHECK(bhms_value_get(BHMS_I64, buf, &out_v) == 0 && out_v.i64 == -9876543210123LL);

    wn = bhms_bytes_put(raw, 4u, buf);
    CHECK(wn == 5u);
    CHECK(bhms_bytes_get(buf, wn, &out_p, &out_len, &consumed) == 0);
    CHECK(out_len == 4u && consumed == 5u && memcmp(out_p, raw, 4u) == 0);
}

static uint16_t moving;
static unsigned starts;
static uint8_t start_guarded(void *user, const bhms_value *args, bhms_call *c) {
    (void)user;
    (void)args;
    moving = c->handle;
    ++starts;
    return BHMS_RUN_STARTED;
}

static uint8_t hold_reported_only(void *user, uint8_t mask, uint32_t fence) {
    (void)on_hold_cb(user, mask, fence);
    return BHMS_HOLD_REPORTED;
}

static uint8_t guard_hold(void *user, uint8_t mask, uint32_t fence) {
    (void)on_hold_cb(user, mask, fence);
    CHECK(bhms_op_finish((bhms_endpoint *)user, moving, BHMS_ST_CANCELED, BHMS_EV_REPORTED, 0, NULL) == BHMS_OK);
    moving = 0;
    return BHMS_HOLD_REPORTED;
}

static void test_run_guard(void) {
    static const bhms_action acts[] = {
        BHMS_ACTION_RES(start_guarded, 0, BHMS_ACT_REQUIRES_LEASE | BHMS_ACT_RUN_GUARD, BHMS_NO_FIELDS, BHMS_NO_FIELDS, 4),
    };
    bhms_host host;
    bhms_endpoint ep;
    const bhms_device dev = {{0}, BHMS_DEV_FENCING, acts, 1, NULL, 0, NULL, &ep};
    bhms_host_frame f;
    bhms_hello hello;
    bhms_error err;
    bhms_result result;
    bhms_run_permit req;
    bhms_guard_trip trip;
    uint8_t p[32];
    uint32_t seq = 0;
    uint64_t session = 0;
#define INPUT(n) do { CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, session, ++seq, p, (n)) == 0); \
                      bhms_poll(&ep); } while (0)
#define NEXT(type) CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == (type))
    bhms_host_init(&host, 1);
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_OK);
    hold_calls = 0;
    bhms_set_hold_handler(&ep, guard_hold);
    INPUT(bhms_enc_hello_req_v(p, 3, BHMS_HELLO_REQ_SESSION_TAG, 12));
    NEXT(BHMS_MSG_HELLO);
    session = f.session;
    CHECK(bhms_dec_hello(f.payload, f.length, &hello) == 0 && (hello.v3_caps & BHMS_V3_RUN_GUARD));
    INPUT(bhms_enc_invoke(p, 1, 0, 7, 0, NULL, 0));
    NEXT(BHMS_MSG_ERROR);
    CHECK(bhms_dec_error(f.payload, f.length, &err) == 0 && err.code == BHMS_E_UNSUPPORTED);
    INPUT(bhms_enc_guarded_invoke(p, 1, 0, 7, 20, NULL, 0));
    NEXT(BHMS_MSG_STATUS);
    NEXT(BHMS_MSG_RUN_CHALLENGE);
    CHECK(bhms_dec_run_challenge(f.payload, f.length, &req) == 0 && req.round == 1 && req.fence == 7);
    host.now_ms += 20;
    INPUT(bhms_enc_run_permit(p, 1, 7, 1, 80));
    NEXT(BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &result) == 0 && result.state == BHMS_ST_REJECTED);
    CHECK(starts == 0 && hold_calls == 0);

    /* Cross millis() wrap. A delayed permit still expires relative to challenge issue. */
    host.now_ms = UINT32_MAX - 25u;
    INPUT(bhms_enc_guarded_invoke(p, 2, 0, 8, 0, NULL, 0));
    NEXT(BHMS_MSG_STATUS);
    NEXT(BHMS_MSG_RUN_CHALLENGE);
    host.now_ms += 10;
    INPUT(bhms_enc_run_permit(p, 2, 7, 1, 80));
    INPUT(bhms_enc_run_permit(p, 2, 8, 2, 80));
    CHECK(starts == 0);
    INPUT(bhms_enc_run_permit(p, 2, 8, 1, 80));
    NEXT(BHMS_MSG_STATUS);
    CHECK(starts == 1 && moving == 2);
    host.now_ms += 30;
    bhms_poll(&ep);
    NEXT(BHMS_MSG_RUN_CHALLENGE);
    CHECK(bhms_dec_run_challenge(f.payload, f.length, &req) == 0 && req.round == 2);
    host.now_ms += 39;
    INPUT(bhms_enc_run_permit(p, 2, 8, 1, 100));
    INPUT(bhms_enc_run_permit(p, 2, 8, 2, 39));
    INPUT(bhms_enc_guarded_invoke(p, 2, 0, 8, 0, NULL, 0));
    NEXT(BHMS_MSG_STATUS);
    CHECK(hold_calls == 0 && starts == 1);
    host.now_ms++;
    INPUT(bhms_enc_run_permit(p, 2, 8, 2, 80));
    NEXT(BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &result) == 0 && result.state == BHMS_ST_CANCELED &&
          result.fault == BHMS_GUARD_EXPIRED);
    NEXT(BHMS_MSG_GUARD_TRIP);
    CHECK(bhms_dec_guard_trip(f.payload, f.length, &trip) == 0 && trip.handle == 2 && trip.status == BHMS_HOLD_REPORTED);
    CHECK(hold_calls == 1 && hold_last_mask == 4 && hold_last_fence == 8 && moving == 0);

    /* A failed local hold is neither retried forever nor reported as cancellation. */
    bhms_set_hold_handler(&ep, on_hold_cb);
    INPUT(bhms_enc_guarded_invoke(p, 3, 0, 9, 0, NULL, 0));
    NEXT(BHMS_MSG_STATUS);
    NEXT(BHMS_MSG_RUN_CHALLENGE);
    INPUT(bhms_enc_run_permit(p, 3, 9, 1, 50));
    NEXT(BHMS_MSG_STATUS);
    host.now_ms += 50;
    bhms_poll(&ep);
    NEXT(BHMS_MSG_GUARD_TRIP);
    CHECK(bhms_dec_guard_trip(f.payload, f.length, &trip) == 0 && trip.status == BHMS_HOLD_UNCONFIRMED);
    INPUT(bhms_enc_run_permit(p, 3, 9, 2, 100));
    bhms_poll(&ep);
    CHECK(ep.inhibit && hold_calls == 2 && starts == 2 && moving == 3);
    CHECK(bhms_host_next_tx(&host, &f) == 0);

    /* Guard-tripped op MUST NOT be allowed to finish COMPLETED or emit progress. */
    CHECK(bhms_op_finish(&ep, 3, BHMS_ST_COMPLETED, BHMS_EV_REPORTED, 0, NULL) == BHMS_ERR_STATE);
    CHECK(bhms_op_progress(&ep, 3, 50) == BHMS_ERR_STATE);
    CHECK(bhms_host_next_tx(&host, &f) == 0);
    /* Same-boot reconnect HELLO_REQ with a new SESSION_TAG succeeds while active without
     * corrupting active ops, while NEW_SESSION is still ignored (BHMS-CMP-023). */
    {
        uint32_t prev_epoch = ep.epoch;
        INPUT(bhms_enc_hello_req_v(p, 3, BHMS_HELLO_REQ_SESSION_TAG | BHMS_HELLO_REQ_NEW_SESSION, 77));
        NEXT(BHMS_MSG_HELLO);
        CHECK(bhms_dec_hello(f.payload, f.length, &hello) == 0);
        CHECK(hello.epoch == prev_epoch && hello.last_handle == 3u && hello.nonce == 77u);
        CHECK((hello.v3_caps & BHMS_V3_SESSION_TAG) != 0u);
        CHECK(ep.session_tag == 77u && f.session == bhms_hello_session(&hello));
        session = f.session;
    }
    /* Active handle 3 remains intact and guard-tripped after tag rotation. */
    CHECK(bhms_op_finish(&ep, 3, BHMS_ST_COMPLETED, BHMS_EV_REPORTED, 0, NULL) == BHMS_ERR_STATE);
    /* Finishing a tripped op as CANCELED still works and reports BHMS_GUARD_EXPIRED. */
    CHECK(bhms_op_finish(&ep, 3, BHMS_ST_CANCELED, BHMS_EV_REPORTED, 0, NULL) == BHMS_OK);
    NEXT(BHMS_MSG_RESULT);
    CHECK(f.session == session);
    CHECK(bhms_dec_result(f.payload, f.length, &result) == 0 && result.state == BHMS_ST_CANCELED &&
          result.fault == BHMS_GUARD_EXPIRED);
    bhms_set_inhibit(&ep, 0);

    /* HOLD on a running guarded op whose callback reports BHMS_HOLD_REPORTED without calling
     * bhms_op_finish() must still halt/cancel the guarded op cleanly. */
    bhms_set_hold_handler(&ep, hold_reported_only);
    INPUT(bhms_enc_guarded_invoke(p, 4, 0, 10, 0, NULL, 0));
    NEXT(BHMS_MSG_STATUS);
    NEXT(BHMS_MSG_RUN_CHALLENGE);
    INPUT(bhms_enc_run_permit(p, 4, 10, 1, 80));
    NEXT(BHMS_MSG_STATUS);
    INPUT(bhms_enc_hold_handle(p, 4, 10));
    NEXT(BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &result) == 0 && result.handle == 4 &&
          result.state == BHMS_ST_CANCELED);
    NEXT(BHMS_MSG_HOLD_ACK);
    CHECK(f.payload[2] == BHMS_HOLD_REPORTED);
    CHECK(bhms_op_finish(&ep, 4, BHMS_ST_COMPLETED, BHMS_EV_REPORTED, 0, NULL) == BHMS_ERR_STATE);

    /* HOLD on a running guarded op whose callback fails (BHMS_HOLD_UNCONFIRMED) must trip the
     * guard, inhibit new invokes, and block COMPLETED. */
    bhms_set_hold_handler(&ep, on_hold_cb);
    INPUT(bhms_enc_guarded_invoke(p, 5, 0, 11, 0, NULL, 0));
    NEXT(BHMS_MSG_STATUS);
    NEXT(BHMS_MSG_RUN_CHALLENGE);
    INPUT(bhms_enc_run_permit(p, 5, 11, 1, 80));
    NEXT(BHMS_MSG_STATUS);
    INPUT(bhms_enc_hold(p, 4, 11));
    NEXT(BHMS_MSG_HOLD_ACK);
    CHECK(f.payload[2] == BHMS_HOLD_UNCONFIRMED && ep.inhibit == 1u);
    CHECK(bhms_op_finish(&ep, 5, BHMS_ST_COMPLETED, BHMS_EV_REPORTED, 0, NULL) == BHMS_ERR_STATE);
    CHECK(bhms_op_finish(&ep, 5, BHMS_ST_CANCELED, BHMS_EV_REPORTED, 0, NULL) == BHMS_OK);
    NEXT(BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &result) == 0 && result.handle == 5 &&
          result.state == BHMS_ST_CANCELED);
#undef INPUT
#undef NEXT
}

int main(void) {
    test_run_guard();
    test_v3_hello_hold_multidrop_and_challenge();
    test_tagged_connection();
    test_bytes_and_i64_codecs();
    TEST_FINISH("test_compact_v3");
}
