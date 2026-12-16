/* P0 regressions for BHMS-Compact C SDK: C1 multi-resource fences, C2 stamp_clock wrap,
 * C3 uint16_t layout_bytes bounds verification. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bhms.h"
#include "bhms_hal_host.h"
#include "bhms_test.h"

static uint8_t sync_act(void *u, const bhms_value *a, bhms_call *c) {
    (void)u;
    (void)a;
    c->evidence = BHMS_EV_REPORTED;
    return BHMS_RUN_DONE;
}

static uint8_t async_act(void *u, const bhms_value *a, bhms_call *c) {
    (void)u;
    (void)a;
    (void)c;
    return BHMS_RUN_STARTED;
}

static void test_c1_disjoint_resource_fences(void) {
    bhms_host host;
    bhms_endpoint ep;
    static const bhms_action acts[2] = {
        BHMS_ACTION_RES(sync_act, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_NO_FIELDS, BHMS_NO_FIELDS, 0x01u),
        BHMS_ACTION_RES(sync_act, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_NO_FIELDS, BHMS_NO_FIELDS, 0x02u),
    };
    const bhms_device dev = {{1, 2, 3, 4, 5, 6, 7, 8}, BHMS_DEV_FENCING, acts, 2, 0, 0, 0, 0};
    uint8_t p[32];
    bhms_host_frame f;
    bhms_result res;
    bhms_error er;

    bhms_host_init(&host, 1);
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_OK);

    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, 0, 1, p,
                               bhms_enc_hello_req(p, 0, 1)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1);

    /* Action 1 (tool, mask 0x02) uses fence 11. */
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, ep.epoch, 2, p,
                               bhms_enc_invoke(p, 1, 1, 11u, 0, 0, 0)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &res) == 0 && res.state == BHMS_ST_COMPLETED);

    /* Action 0 (joints, mask 0x01) with active fence 10 (< 11) MUST NOT be fenced by tool! */
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, ep.epoch, 3, p,
                               bhms_enc_invoke(p, 2, 0, 10u, 0, 0, 0)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &res) == 0 && res.state == BHMS_ST_COMPLETED);

    /* Stale fence 10 on tool (mask 0x02, floor 11) MUST still fail BHMS_E_FENCED! */
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, ep.epoch, 4, p,
                               bhms_enc_invoke(p, 3, 1, 10u, 0, 0, 0)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_ERROR);
    CHECK(bhms_dec_error(f.payload, f.length, &er) == 0 && er.code == BHMS_E_FENCED);
}

static void test_c2_stamp_clock_wraparound(void) {
    bhms_host host;
    bhms_endpoint ep;
    static const bhms_action acts[1] = {
        BHMS_ACTION(async_act, 0, 0, BHMS_NO_FIELDS, BHMS_NO_FIELDS),
    };
    const bhms_device dev = {{9, 8, 7, 6, 5, 4, 3, 2}, 0, acts, 1, 0, 0, 0, 0};
    uint8_t p[32];
    bhms_host_frame f;
    bhms_status st;
    bhms_result res;

    bhms_host_init(&host, 1);
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_OK);
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, 0, 1, p,
                               bhms_enc_hello_req(p, 0, 1)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1);

    /* First async op before wrap. */
    ep.stamp_clock = 0xFFFFFFFEu;
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, ep.epoch, 2, p,
                               bhms_enc_invoke(p, 1, 0, 0, 0, 0, 0)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_STATUS);
    CHECK(bhms_dec_status(f.payload, f.length, &st) == 0 && st.state == BHMS_ST_RUNNING);

    /* Next invoke wraps stamp_clock past 0xFFFFFFFF: stamp must not become 0! */
    CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL, ep.epoch, 3, p,
                               bhms_enc_invoke(p, 2, 0, 0, 0, 0, 0)) == 0);
    bhms_poll(&ep);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_STATUS);
    CHECK(bhms_dec_status(f.payload, f.length, &st) == 0 && st.state == BHMS_ST_RUNNING);

    /* Both operations must remain finishable without BHMS_ERR_NO_ENTRY! */
    CHECK(bhms_op_finish(&ep, 1u, BHMS_ST_COMPLETED, BHMS_EV_REPORTED, 0, 0) == BHMS_OK);
    CHECK(bhms_op_finish(&ep, 2u, BHMS_ST_COMPLETED, BHMS_EV_REPORTED, 0, 0) == BHMS_OK);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &res) == 0 && res.handle == 1u);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == BHMS_MSG_RESULT);
    CHECK(bhms_dec_result(f.payload, f.length, &res) == 0 && res.handle == 2u);
}

static void test_c3_layout_bytes_rejects_overflow(void) {
    bhms_host host;
    bhms_endpoint ep;
    static const bhms_field five_u32[5] = {
        BHMS_U32(), BHMS_U32(), BHMS_U32(), BHMS_U32(), BHMS_U32() /* 20 bytes > BHMS_MAX_RESULT (16) */
    };
    static const bhms_action bad_acts[1] = {
        BHMS_ACTION(sync_act, 0, 0, BHMS_NO_FIELDS, BHMS_FIELDS_REF(five_u32)),
    };
    const bhms_device dev = {{1, 1, 1, 1, 1, 1, 1, 1}, 0, bad_acts, 1, 0, 0, 0, 0};

    bhms_host_init(&host, 1);
    CHECK(bhms_init(&ep, &dev, &host.hal) == BHMS_ERR_INVALID);
}

int main(void) {
    test_c1_disjoint_resource_fences();
    test_c2_stamp_clock_wraparound();
    test_c3_layout_bytes_rejects_overflow();
    TEST_FINISH("test_p0_regressions");
}
