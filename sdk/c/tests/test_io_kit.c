/* Tests for configurable no-sketch BHMS-Compact v3 IO-Kit node. */
#include <stdio.h>
#include <string.h>

#include "bhms_io_kit.h"
#include "bhms_hal_host.h"
#include "bhms_test.h"

typedef struct {
    uint8_t dig_out[64];
    uint16_t pwm[64];
    uint8_t dig_in0;
    uint16_t adc0;
    uint8_t safe_called;
} mock_io_state;

static int m_pin_mode(void *ctx, uint8_t pin, uint8_t output) { (void)ctx; (void)pin; (void)output; return 0; }
static int m_dig_write(void *ctx, uint8_t pin, uint8_t lvl) { ((mock_io_state *)ctx)->dig_out[pin] = lvl; return 0; }
static int m_dig_read(void *ctx, uint8_t pin, uint8_t *lvl) { (void)pin; *lvl = ((mock_io_state *)ctx)->dig_in0; return 0; }
static int m_pwm_write(void *ctx, uint8_t pin, uint16_t duty) { ((mock_io_state *)ctx)->pwm[pin] = duty; return 0; }
static int m_adc_read(void *ctx, uint8_t ch, uint16_t *raw) { (void)ch; *raw = ((mock_io_state *)ctx)->adc0; return 0; }
static void m_safe(void *ctx) {
    mock_io_state *s = (mock_io_state *)ctx;
    memset(s->dig_out, 0, sizeof s->dig_out);
    memset(s->pwm, 0, sizeof s->pwm);
    s->safe_called = 1u;
}

int main(void) {
    mock_io_state st;
    bhms_io_hal io = {&st, m_pin_mode, m_dig_write, m_dig_read, m_pwm_write, m_adc_read, m_safe};
    bhms_host host;
    bhms_io_node node;
    const uint8_t dig8[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    uint8_t msg[32], args[4], wrapped[36];
    bhms_host_frame f;
    bhms_result res;
    bhms_valuemsg vm;
    bhms_value val;

    memset(&st, 0, sizeof st);
    st.dig_in0 = 1u;
    st.adc0 = 4095u;
    bhms_host_init(&host, 1);
    CHECK(bhms_io_kit_init(&node, &io, &host.hal, 0x05u, dig8) == BHMS_OK);

    /* Invoke PWM write on channel 2 node 0x05: pin=3, duty=1200. */
    args[0] = 3u;
    args[1] = (uint8_t)(1200u & 0xFFu);
    args[2] = (uint8_t)(1200u >> 8);
    {
        size_t n = bhms_enc_invoke(msg, 1u, 1u, 10u, 0u, args, 3u);
        wrapped[0] = 0x05u;
        memcpy(wrapped + 1, msg, n);
        CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL_MULTIDROP, node.ep.epoch, 1, wrapped, n + 1u) == 0);
    }
    bhms_io_kit_poll(&node);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[0] == 0x05u);
    CHECK(bhms_dec_result(f.payload + 1, f.length - 1u, &res) == 0 && res.state == BHMS_ST_COMPLETED);
    CHECK(st.pwm[3] == 1200u);

    /* Read analog_in_0 (index 1). */
    {
        size_t n = bhms_enc_read(msg, 2u, 1u, BHMS_READ_FRESH);
        wrapped[0] = 0x05u;
        memcpy(wrapped + 1, msg, n);
        CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL_MULTIDROP, node.ep.epoch, 2, wrapped, n + 1u) == 0);
    }
    bhms_io_kit_poll(&node);
    CHECK(bhms_host_next_tx(&host, &f) == 1 && f.payload[1] == BHMS_MSG_VALUE);
    CHECK(bhms_dec_value(f.payload + 1, f.length - 1u, &vm) == 0);
    CHECK(bhms_value_get(BHMS_U16, vm.value, &val) == 0 && val.u == 4095u && vm.age_ms == 0u);

    /* Broadcast stop (0xFF) zeros outputs cleanly with no bus collision reply. */
    {
        size_t n = bhms_enc_stop(msg, BHMS_STOP_GATEWAY, 7u);
        wrapped[0] = BHMS_NODE_BROADCAST;
        memcpy(wrapped + 1, msg, n);
        CHECK(bhms_host_feed_frame(&host, BHMS_KIND_CONTROL, BHMS_CHANNEL_MULTIDROP, 0, 3, wrapped, n + 1u) == 0);
    }
    bhms_io_kit_poll(&node);
    CHECK(st.safe_called == 1u && st.pwm[3] == 0u);
    CHECK(bhms_host_next_tx(&host, &f) == 0);

    TEST_FINISH("test_io_kit");
}
