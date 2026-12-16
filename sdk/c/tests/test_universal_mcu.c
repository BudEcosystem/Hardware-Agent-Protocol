/* C99 unit tests for BHMS-Compact v3 BHMS_BYTES & BHMS-Universal (bhms-io-kit v2). */
#include <stdio.h>
#include <string.h>

#include "bhms_hal_host.h"
#include "bhms_io_kit.h"

static int g_failures = 0;
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); g_failures++; } } while (0)

typedef struct {
    uint8_t pins[64];
    uint16_t pwm[64];
    uint16_t servo[64];
    uint16_t adc[16];
    uint8_t safe_calls, fail_pin, bogus_i2c_rx;
} mock_hw;

static int m_pin_mode(void *c, uint8_t p, uint8_t out) { (void)c; (void)p; (void)out; return 0; }
static int m_dwrite(void *c, uint8_t p, uint8_t l) {
    if (((mock_hw *)c)->fail_pin == p) return -1;
    ((mock_hw *)c)->pins[p] = l;
    return 0;
}
static int m_dread(void *c, uint8_t p, uint8_t *l) { *l = ((mock_hw *)c)->pins[p]; return 0; }
static int m_pwm(void *c, uint8_t p, uint16_t d) { ((mock_hw *)c)->pwm[p] = d; return 0; }
static int m_servo(void *c, uint8_t p, uint16_t u) { ((mock_hw *)c)->servo[p] = u; return 0; }
static int m_adc(void *c, uint8_t ch, uint16_t *r) { *r = ((mock_hw *)c)->adc[ch]; return 0; }
static void m_safe(void *c) { ((mock_hw *)c)->safe_calls++; }

static int m_i2c_scan(void *c, uint8_t bus, uint8_t mask[16]) {
    (void)c; (void)bus;
    memset(mask, 0, 16u);
    mask[0x44u / 8u] |= (uint8_t)(1u << (0x44u % 8u));
    mask[0x3Cu / 8u] |= (uint8_t)(1u << (0x3Cu % 8u));
    return 0;
}

static int m_i2c_xfer(void *c, uint8_t bus, uint8_t addr, const uint8_t *tx, uint8_t tx_len,
                      uint8_t *rx, uint8_t rx_len, uint8_t *actual) {
    mock_hw *hw = (mock_hw *)c;
    (void)bus;
    if (hw->bogus_i2c_rx) {
        *actual = 200u; /* exceeds rx_len and rx_scratch */
        return 0;
    }
    if (addr != 0x44u) return -1;
    if (rx_len >= 2u && tx_len >= 1u) {
        rx[0] = (uint8_t)(tx[0] ^ 0xFFu);
        rx[1] = 0xA5u;
        *actual = 2u;
        return 0;
    }
    *actual = 0u;
    return 0;
}

static int m_spi_xfer(void *c, uint8_t bus, uint8_t cs, uint8_t mode, uint16_t khz,
                      const uint8_t *tx, uint8_t len, uint8_t *rx) {
    uint8_t i;
    (void)c; (void)bus; (void)cs; (void)mode; (void)khz;
    for (i = 0; i < len; ++i) rx[i] = (uint8_t)(tx[i] + 1u);
    return 0;
}

static int send_and_recv(bhms_host *host, bhms_io_node *node, uint8_t kind, const uint8_t *msg, size_t n,
                         uint8_t *out_payload, size_t *out_len) {
    bhms_host_frame f;
    if (bhms_host_feed_frame(host, kind, BHMS_CHANNEL, node->ep.epoch, 1u, msg, n) != 0) return 0;
    bhms_io_kit_poll(node);
    if (bhms_host_next_tx(host, &f) != 1) return 0;
    memcpy(out_payload, f.payload, f.length);
    *out_len = f.length;
    return 1;
}

int main(void) {
    mock_hw hw;
    bhms_io_hal io;
    bhms_host host;
    bhms_io_node node;
    uint8_t d8[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    uint8_t tx[128], rx[192], args[96];
    size_t rx_n = 0;
    uint16_t h = 1u;

    memset(&hw, 0, sizeof hw);
    hw.adc[3] = 4095u;
    hw.pins[5] = 1u;

    memset(&io, 0, sizeof io);
    io.ctx = &hw;
    io.pin_mode = m_pin_mode;
    io.digital_write = m_dwrite;
    io.digital_read = m_dread;
    io.pwm_write = m_pwm;
    io.servo_write = m_servo;
    io.analog_read = m_adc;
    io.safe_all = m_safe;
    io.i2c_scan = m_i2c_scan;
    io.i2c_xfer = m_i2c_xfer;
    io.spi_xfer = m_spi_xfer;
    io.reserved_pin_mask = 0x03ull; /* pins 0, 1 reserved */

    bhms_host_init(&host, 1);
    /* Reject invalid broadcast node_id 0xFF. */
    CHECK(bhms_io_kit_init(&node, &io, &host.hal, BHMS_NODE_BROADCAST, d8) == BHMS_ERR_INVALID);
    CHECK(bhms_io_kit_init(&node, &io, &host.hal, 0u, d8) == BHMS_OK);

    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hello_req_v(tx, BHMS_VERSION_V3, 0, 1), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HELLO && (rx[25] & BHMS_V3_HOLD));
    /* 1. Reserved pin 0 refused on pin_configure */
    args[0] = 0u; args[1] = BHMS_PIN_OUTPUT; args[2] = 0u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 2u, 1u, 0u, args, 3u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_PRECONDITION);

    /* 2. Configure pin 7 as OUTPUT with fail-safe level 0, then drive HIGH */
    args[0] = 7u; args[1] = BHMS_PIN_OUTPUT; args[2] = 0u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 2u, 2u, 0u, args, 3u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_COMPLETED);

    args[0] = 7u; args[1] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 0u, 2u, 0u, args, 2u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && hw.pins[7] == 1u);

    /* 3. BHMS_BYTES round-trip: i2c_scan (action 6) returns 16-byte mask with 0x3C and 0x44 set */
    args[0] = 0u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 6u, 0u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_COMPLETED);
    CHECK(rx[6] == 16u); /* TLV len = 16 */
    CHECK((rx[7 + (0x44u / 8u)] & (1u << (0x44u % 8u))) != 0u);
    CHECK((rx[7 + (0x3Cu / 8u)] & (1u << (0x3Cu % 8u))) != 0u);

    /* 4. BHMS_BYTES round-trip: i2c_xfer (action 7) */
    {
        size_t pos = 0;
        uint8_t cmd[2] = {0x24u, 0x00u};
        args[pos++] = 0u;      /* bus */
        args[pos++] = 0x44u;   /* addr */
        pos += bhms_bytes_put(cmd, 2u, args + pos);
        args[pos++] = 2u;      /* rx_len */
        CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                            tx, bhms_enc_invoke(tx, h++, 7u, 2u, 0u, args, pos), rx, &rx_n));
        CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_COMPLETED);
        CHECK(rx[6] == 2u && rx[7] == (uint8_t)(0x24u ^ 0xFFu) && rx[8] == 0xA5u);
    }

    /* 5. BHMS_BYTES round-trip: spi_xfer (action 8) */
    {
        size_t pos = 0;
        uint8_t spi_tx[3] = {0x10u, 0x20u, 0x30u};
        args[pos++] = 0u;  /* bus */
        args[pos++] = 10u; /* cs_pin */
        args[pos++] = 0u;  /* mode */
        args[pos++] = 0xE8u; args[pos++] = 0x03u; /* 1000 kHz LE */
        pos += bhms_bytes_put(spi_tx, 3u, args + pos);
        CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                            tx, bhms_enc_invoke(tx, h++, 8u, 2u, 0u, args, pos), rx, &rx_n));
        CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_COMPLETED);
        CHECK(rx[6] == 3u && rx[7] == 0x11u && rx[8] == 0x21u && rx[9] == 0x31u);
    }

    /* 6. HOLD restores safe pin 7 to 0 and confirms */
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hold(tx, 1u, 3u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HOLD_ACK && rx[2] == 1u && hw.pins[7] == 0u);

    CHECK(node.safe_tripped && node.hold_active);
    args[0] = 7u; args[1] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 0u, 4u, 0u, args, 2u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_INHIBITED && hw.pins[7] == 0u);
    /* Wrong unlatch tokens (0, 42) must be rejected and keep safe_tripped latched. */
    args[0] = 0u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 9u, 4u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_PRECONDITION && node.safe_tripped == 1u);
    args[0] = 42u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 9u, 4u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_PRECONDITION && node.safe_tripped == 1u);
    /* Correct confirmation token=1 unlatches cleanly when hardware stop-pin is clear. */
    args[0] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 9u, 4u, 0u, args, 1u), rx, &rx_n));
    CHECK(!node.safe_tripped && !node.hold_active);

    /* 7. Drive pin 7 HIGH and servo pin 5 to 2000 us; STOP latches safe_tripped=1 and
     * drives both digital output and servo pin to safe 0. */
    args[0] = 7u; args[1] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 0u, 4u, 0u, args, 2u), rx, &rx_n));
    CHECK(hw.pins[7] == 1u);
    args[0] = 5u; args[1] = (uint8_t)(2000u & 0xFFu); args[2] = (uint8_t)(2000u >> 8);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 5u, 4u, 0u, args, 3u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && hw.servo[5] == 2000u && node.pin_modes[5] == BHMS_PIN_SERVO);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_stop(tx, BHMS_STOP_CLIENT, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_STOP_ACK && node.safe_tripped == 1u && hw.pins[7] == 0u && hw.servo[5] == 0u);

    /* 8. digital_write refused while latched; stop_unlatch refuses if stop_pin asserted,
     * succeeds with token=1 once stop_pin clears. */
    args[0] = 7u; args[1] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 0u, 5u, 0u, args, 2u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_INHIBITED);

    host.pin = 1;
    bhms_io_kit_poll(&node);
    {
        bhms_host_frame drain;
        while (bhms_host_next_tx(&host, &drain) == 1) {}
    }
    args[0] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 9u, 5u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_INHIBITED && node.safe_tripped == 1u);
    host.pin = 0;
    bhms_io_kit_poll(&node);

    args[0] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 9u, 5u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_COMPLETED && node.safe_tripped == 0u);

    /* 9. Multi-resource HOLD (io/i2c=0x02, io/spi=0x04, all=0x07) succeeds; unknown bit 0x08 unconfirmed. */
    args[0] = 5u; args[1] = (uint8_t)(1800u & 0xFFu); args[2] = (uint8_t)(1800u >> 8);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 5u, 5u, 0u, args, 3u), rx, &rx_n));
    CHECK(hw.servo[5] == 1800u);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hold(tx, BHMS_IO_RES_I2C, 5u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HOLD_ACK && rx[1] == BHMS_IO_RES_I2C && rx[2] == BHMS_HOLD_REPORTED && hw.servo[5] == 0u);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hold(tx, BHMS_IO_RES_SPI, 5u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HOLD_ACK && rx[1] == BHMS_IO_RES_SPI && rx[2] == BHMS_HOLD_REPORTED);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hold(tx, BHMS_IO_RES_ALL, 5u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HOLD_ACK && rx[1] == BHMS_IO_RES_ALL && rx[2] == BHMS_HOLD_REPORTED);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hold(tx, 0x08u, 5u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HOLD_ACK && rx[1] == 0x08u && rx[2] == BHMS_HOLD_UNCONFIRMED);

    args[0] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 9u, 5u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && node.safe_tripped == 0u);

    /* 10. Fence poisoning prevention & high-bit GPIO read (bit 31) & actual_rx bounds check. */
    args[0] = 99u; args[1] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 0u, 9999u, 0u, args, 2u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_ERROR && rx[4] == BHMS_E_OUT_OF_RANGE && node.ep.max_fence == 5u);
    hw.pins[31] = 1u;
    args[0] = 0u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 3u, 5u, 0u, args, 1u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_COMPLETED && rx[9] == 0x80u); /* bit 31 set */
    hw.bogus_i2c_rx = 1u;
    {
        size_t pos = 0;
        uint8_t cmd[1] = {0x01u};
        args[pos++] = 0u;
        args[pos++] = 0x44u;
        pos += bhms_bytes_put(cmd, 1u, args + pos);
        args[pos++] = 2u;
        CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                            tx, bhms_enc_invoke(tx, h++, 7u, 5u, 0u, args, pos), rx, &rx_n));
        CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_FAILED && rx[5] == 7u);
    }
    hw.bogus_i2c_rx = 0u;

    args[0] = 7u; args[1] = 1u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 0u, 5u, 0u, args, 2u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && hw.pins[7] == 1u);

    hw.fail_pin = 7u;
    args[0] = 7u; args[1] = BHMS_PIN_OUTPUT; args[2] = 0u;
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_invoke(tx, h++, 2u, 5u, 0u, args, 3u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_RESULT && rx[3] == BHMS_ST_FAILED && hw.pins[7]);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_hold(tx, 1u, 5u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_HOLD_ACK && rx[2] == BHMS_HOLD_UNCONFIRMED && node.safe_tripped && hw.pins[7]);
    CHECK(send_and_recv(&host, &node, BHMS_KIND_CONTROL,
                        tx, bhms_enc_stop(tx, BHMS_STOP_CLIENT, 2u), rx, &rx_n));
    CHECK(rx[0] == BHMS_MSG_STOP_ACK && rx[1] == BHMS_STOPACK_INITIATED && rx[2] == BHMS_EV_NONE);

    printf("test_universal_mcu: %s (%d failures)\n", g_failures ? "FAILED" : "PASSED", g_failures);
    return g_failures ? 1 : 0;
}
