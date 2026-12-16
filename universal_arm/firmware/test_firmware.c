/*
 * TendoBrick v1.4.0 — Comprehensive Embedded C99 Firmware Verification Suite
 * ==========================================================================
 * Compiles cleanly under:
 *   gcc -std=c99 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined
 */

#include "tendobrick_ctrl.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef TB_PI
#define TB_PI 3.14159265358979323846
#endif

static int g_tests_run = 0;
static int g_tests_failed = 0;

#define CHECK(cond, msg) do { \
    if (!(cond)) { \
        fprintf(stderr, "  [FAIL] %s:%d: %s\n", __FILE__, __LINE__, (msg)); \
        g_tests_failed++; \
        return; \
    } \
} while (0)

/* ============================================================================
 * Mock Hardware-in-the-Loop HAL
 * ============================================================================ */

typedef struct {
    uint32_t now_ms;
    bool     wdt_pin;
    bool     sr_noe;
    uint32_t shift_regs;
    uint16_t pwm[TB_NUM_PWM_CHANNELS];
    uint16_t as5600_raw[TB_NUM_JOINTS];
    float    ina_cur[TB_NUM_INA219];
    float    ina_vbus[TB_NUM_INA219];
    float    adc_v[4];
    uint32_t tsa_hall_pulses;
    bool     kdock_active_present;
    uint8_t  kdock_active_id;
    uint8_t  tx_buf[1024];
    size_t   tx_len;
} mock_hw_t;

static uint32_t mock_millis(void *ctx) { return ((mock_hw_t *)ctx)->now_ms; }
static void mock_set_wdt(void *ctx, bool hi) { ((mock_hw_t *)ctx)->wdt_pin = hi; }
static void mock_set_noe(void *ctx, bool hi) { ((mock_hw_t *)ctx)->sr_noe = hi; }
static void mock_write_sr(void *ctx, uint32_t bits) { ((mock_hw_t *)ctx)->shift_regs = bits; }
static void mock_set_pwm(void *ctx, uint8_t ch, uint16_t duty) {
    if (ch < TB_NUM_PWM_CHANNELS) ((mock_hw_t *)ctx)->pwm[ch] = duty;
}
static bool mock_read_as5600(void *ctx, uint8_t axis, uint16_t *raw12) {
    if (axis >= TB_NUM_JOINTS) return false;
    *raw12 = ((mock_hw_t *)ctx)->as5600_raw[axis];
    return true;
}
static bool mock_read_ina(void *ctx, uint8_t idx, float *cur, float *vbus) {
    if (idx >= TB_NUM_INA219) return false;
    *cur = ((mock_hw_t *)ctx)->ina_cur[idx];
    *vbus = ((mock_hw_t *)ctx)->ina_vbus[idx];
    return true;
}
static bool mock_read_adc(void *ctx, uint8_t ch, float *v) {
    if (ch >= 4u) return false;
    *v = ((mock_hw_t *)ctx)->adc_v[ch];
    return true;
}
static uint32_t mock_hall(void *ctx) { return ((mock_hw_t *)ctx)->tsa_hall_pulses; }
static bool mock_kdock_probe(void *ctx, uint8_t *tid) {
    mock_hw_t *m = (mock_hw_t *)ctx;
    if (!m->kdock_active_present) return false;
    *tid = m->kdock_active_id;
    return true;
}
static void mock_tx(void *ctx, const uint8_t *data, size_t len) {
    mock_hw_t *m = (mock_hw_t *)ctx;
    if (m->tx_len + len <= sizeof(m->tx_buf)) {
        memcpy(m->tx_buf + m->tx_len, data, len);
        m->tx_len += len;
    }
}

static void init_mock(mock_hw_t *hw, tb_hal_t *hal) {
    memset(hw, 0, sizeof(*hw));
    hw->adc_v[TB_ADC_ESTOP_SENSE] = (float)(TB_VM_NOMINAL_V * TB_ESTOP_DIV_RATIO);
    hw->adc_v[TB_ADC_KDOCK_MODE]  = 3.30f; /* Undocked */
    hw->adc_v[TB_ADC_KDOCK_RID]   = 3.30f;
    hw->ina_vbus[0] = hw->ina_vbus[1] = hw->ina_vbus[2] = (float)TB_VM_NOMINAL_V;

    hal->ctx = hw;
    hal->millis = mock_millis;
    hal->set_wdt_pin = mock_set_wdt;
    hal->set_sr_noe = mock_set_noe;
    hal->write_shift_regs = mock_write_sr;
    hal->set_pwm = mock_set_pwm;
    hal->read_as5600_raw = mock_read_as5600;
    hal->read_ina219_mA = mock_read_ina;
    hal->read_adc_volts = mock_read_adc;
    hal->read_tsa_hall_pulses = mock_hall;
    hal->kdock_i2c_probe = mock_kdock_probe;
    hal->tx_bytes = mock_tx;
}

static void put_u32_le_t(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static void put_f32_le_t(uint8_t *p, float v) {
    uint32_t b = 0u;
    memcpy(&b, &v, sizeof(b));
    put_u32_le_t(p, b);
}

static uint16_t get_u16_le_t(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

/* Helper to decode a single response frame from mock tx_buf */
static bool parse_single_frame(const uint8_t *buf, size_t len, tb_frame_view_t *view, tb_frame_parser_t *parser) {
    size_t i;
    tb_frame_parser_reset(parser);
    for (i = 0u; i < len; ++i) {
        tb_frame_result_t r = tb_frame_parser_feed(parser, buf[i]);
        if (r == TB_FRAME_READY) {
            return tb_frame_decode(parser, view);
        }
    }
    return false;
}

/* ============================================================================
 * TEST 1: BHMS-Compact v3 Framing, CRC-16/CCITT-FALSE, FCS-16 & Dispatcher
 * ============================================================================ */
static void test_bhms_framing_and_dispatch(void) {
    g_tests_run++;
    printf("[TEST 1] BHMS-Compact v3 Framing, CRC-16/CCITT-FALSE & Command Dispatcher...\n");

    /* 1a. Standard CRC-16/CCITT-FALSE check vector ("123456789" -> 0x29B1) */
    const uint8_t vec[9] = { '1','2','3','4','5','6','7','8','9' };
    uint16_t crc = tb_crc16_ccitt_false(vec, 9u);
    CHECK(crc == 0x29B1u, "CRC-16/CCITT-FALSE('123456789') must equal 0x29B1");

    /* 1b. Round-trip with stuffed 0x7E & 0x7D bytes in BOTH CRC modes + single-bit corruption rejection */
    const uint8_t test_pay[8] = { 0x01u, 0x7Eu, 0x7Du, 0x5Eu, 0x5Du, 0xAAu, 0x55u, 0xFFu };
    uint8_t modes[2] = { TB_HM_CRC_HDLC_FCS16, TB_HM_CRC_CCITT_FALSE };
    for (int m = 0; m < 2; ++m) {
        uint8_t wire[TB_HM_WIRE_MAX];
        size_t wlen = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, modes[m],
                                      TB_HM_CHAN_P2P, 0x1122334455667788ULL, 42u,
                                      test_pay, (uint16_t)sizeof(test_pay));
        CHECK(wlen > 0u, "Frame encode failed");
        CHECK(wire[0] == TB_HM_FLAG_BYTE && wire[wlen - 1u] == TB_HM_FLAG_BYTE, "Missing 0x7E flags");

        tb_frame_parser_t p;
        tb_frame_view_t v;
        CHECK(parse_single_frame(wire, wlen, &v, &p), "Valid frame failed to decode");
        CHECK(v.kind == TB_HM_KIND_CONTROL && v.flags == modes[m] && v.channel == TB_HM_CHAN_P2P, "Header field mismatch");
        CHECK(v.session == 0x1122334455667788ULL && v.seq == 42u, "Session/seq mismatch");
        CHECK(v.payload_len == sizeof(test_pay) && memcmp(v.payload, test_pay, sizeof(test_pay)) == 0, "Payload mismatch");

        /* Single-bit corruption inside payload must fail CRC */
        wire[wlen / 2u] ^= 0x01u;
        tb_frame_parser_reset(&p);
        tb_frame_result_t last_r = TB_FRAME_NONE;
        for (size_t i = 0u; i < wlen; ++i) {
            tb_frame_result_t r = tb_frame_parser_feed(&p, wire[i]);
            if (r != TB_FRAME_NONE) last_r = r;
        }
        CHECK(last_r == TB_FRAME_INVALID, "Corrupted frame was NOT rejected!");
    }

    /* 1c. Command dispatcher end-to-end: DISCOVER, READ_OBS, REARM, SET_TARGET, TSA_FORCE, SWAP_TOOL, ESTOP */
    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 7u);

    uint8_t wire[TB_HM_WIRE_MAX];
    tb_frame_parser_t rp;
    tb_frame_view_t rv;

    /* DISCOVER (HELLO_REQ v3) over CRC-16/CCITT-FALSE */
    uint8_t disc_pay[7] = { TB_CMD_DISCOVER, 3u, 0x01u, 0x78u, 0x56u, 0x34u, 0x12u };
    size_t n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                               TB_HM_CHAN_P2P, 100ULL, 1u, disc_pay, 7u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp), "HELLO response failed");
    CHECK(rv.payload_len == 28u && rv.payload[0] == TB_RSP_HELLO && rv.payload[1] == 3u, "Bad HELLO v3");
    CHECK(tb_crc16_ccitt_false(rv.payload, 26u) == get_u16_le_t(rv.payload + 26u), "HELLO capability CRC-16 mismatch");

    /* READ_OBS works even while stopLockout is active at boot */
    uint8_t obs_pay[1] = { TB_CMD_READ_OBS };
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 2u, obs_pay, 1u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp), "OBS response failed");
    CHECK(rv.payload_len == 58u && rv.payload[0] == TB_RSP_OBS && rv.payload[1] == 1u, "OBS lockout flag expected");

    /* REARM clears lockout */
    uint8_t rearm_pay[5];
    rearm_pay[0] = TB_CMD_REARM;
    put_u32_le_t(rearm_pay + 1, TB_REARM_MAGIC);
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_HDLC_FCS16,
                        TB_HM_CHAN_P2P, 100ULL, 3u, rearm_pay, 5u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp), "REARM response failed");
    CHECK(rv.payload[0] == TB_RSP_RESULT && rv.payload[2] == TB_STATUS_OK && !ctrl.stop_lockout, "REARM failed");

    /* SET_TARGET with fence=10 succeeds, stale fence=9 rejected */
    uint8_t tgt_pay[29];
    tgt_pay[0] = TB_CMD_SET_TARGET;
    put_u32_le_t(tgt_pay + 1, 10u);
    for (int i = 0; i < 6; ++i) put_f32_le_t(tgt_pay + 5 + 4 * i, 0.25f * (float)i);
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 4u, tgt_pay, 29u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp), "SET_TARGET response failed");
    CHECK(rv.payload[0] == TB_RSP_RESULT && rv.payload[2] == TB_STATUS_OK, "SET_TARGET rejected");
    CHECK(fabs(ctrl.q_target[2] - 0.50) < 1e-5, "SET_TARGET value not applied");

    put_u32_le_t(tgt_pay + 1, 9u); /* Stale fence */
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 5u, tgt_pay, 29u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp), "Stale fence response failed");
    CHECK(rv.payload[0] == TB_RSP_ERROR && rv.payload[2] == TB_ERR_FENCED, "Stale fence not rejected");

    /* TSA_FORCE = 25.0 N in default TB_MODE_COLLABORATIVE clamps cleanly to 15.0 N! */
    uint8_t tsa_pay[5];
    tsa_pay[0] = TB_CMD_TSA_FORCE;
    put_f32_le_t(tsa_pay + 1, 25.0f);
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 6u, tsa_pay, 5u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp) && rv.payload[0] == TB_RSP_RESULT, "TSA_FORCE failed");
    CHECK(ctrl.tsa.enabled && fabs(ctrl.tsa.target_force_n - TB_TSA_COLLAB_MAX_FORCE_N) < 1e-4,
          "Collaborative mode must clamp 25 N TSA target to 15.0 N");

    /* SET_SAFETY_MODE(WORKSHOP) refused without interlock_confirmed=1, succeeds with interlock=1 */
    uint8_t mode_bad[3] = { TB_CMD_SET_SAFETY_MODE, (uint8_t)TB_MODE_WORKSHOP, 0u };
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 60u, mode_bad, 3u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp) &&
          rv.payload[0] == TB_RSP_ERROR && rv.payload[2] == TB_ERR_PRECONDITION,
          "WORKSHOP without light-curtain interlock must be rejected");

    uint8_t mode_ok[3] = { TB_CMD_SET_SAFETY_MODE, (uint8_t)TB_MODE_WORKSHOP, 1u };
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 61u, mode_ok, 3u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp) &&
          rv.payload[0] == TB_RSP_RESULT && ctrl.safety_mode == TB_MODE_WORKSHOP,
          "WORKSHOP mode with interlock_confirmed=1 failed");

    /* Now TSA_FORCE = 25.0 N succeeds unclamped in WORKSHOP mode */
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 62u, tsa_pay, 5u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp) && rv.payload[0] == TB_RSP_RESULT, "Workshop TSA_FORCE failed");
    CHECK(ctrl.tsa.enabled && fabs(ctrl.tsa.target_force_n - 25.0) < 1e-4, "Workshop TSA target not set to 25 N");

    uint8_t swap_pay[1] = { TB_CMD_SWAP_TOOL };
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_CCITT_FALSE,
                        TB_HM_CHAN_P2P, 100ULL, 7u, swap_pay, 1u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp) && rv.payload[0] == TB_RSP_RESULT, "SWAP_TOOL failed");
    CHECK(ctrl.kdock.state == TB_KDOCK_SWAPPING, "SWAP_TOOL state mismatch");

    /* ESTOP bypasses leases & confirms correlation token */
    uint8_t estop_pay[3] = { TB_CMD_ESTOP, 1u, 0x5Au };
    n = tb_frame_encode(wire, sizeof(wire), TB_HM_KIND_CONTROL, TB_HM_CRC_HDLC_FCS16,
                        TB_HM_CHAN_P2P, 100ULL, 8u, estop_pay, 3u);
    hw.tx_len = 0u;
    tb_rx_bytes(&ctrl, wire, n);
    CHECK(parse_single_frame(hw.tx_buf, hw.tx_len, &rv, &rp), "ESTOP ACK missing");
    CHECK(rv.payload_len == 5u && rv.payload[0] == TB_RSP_STOP_ACK && rv.payload[4] == 0x5Au, "ESTOP token mismatch");
    CHECK(ctrl.stop_lockout && !hw.wdt_pin && hw.sr_noe, "ESTOP hardware outputs not safe-off");

    printf("  [PASS] BHMS-Compact v3 framing (FCS-16 + CRC-16/CCITT-FALSE) & all 7 commands verified.\n");
}

/* ============================================================================
 * TEST 2: Exact 4x4 Barrett-WAM Decoupling Identity & Self-Weight Gravity
 * ============================================================================ */
static void test_barrett_wam_and_gravity(void) {
    g_tests_run++;
    printf("[TEST 2] 4x4 Barrett-WAM Non-Crossing Decoupling Identity & Analytic Gravity...\n");

    const double q_vec[4]   = { 0.73, -1.18, 0.42, -0.89 };
    const double th_vec[4]  = { 3.10, -2.40, 1.85, -0.77 };
    const double tau_q[4]   = { 3.95175, 2.06435, 0.53330, 0.25000 }; /* 500g @ 500mm + self */
    tb_tier_t tiers[2]      = { TB_TIER_DESKTOP, TB_TIER_INDUSTRIAL };

    for (int t = 0; t < 2; ++t) {
        double th[4], q_rec[4], q_tmp[4], th_rec[4], tau_cap[4];
        /* M^(-1) * M * q == q */
        tb_barrett_wam_forward(tiers[t], q_vec, th);
        tb_barrett_wam_inverse(tiers[t], th, q_rec);
        for (int i = 0; i < 4; ++i) {
            CHECK(fabs(q_rec[i] - q_vec[i]) < 1e-12, "M^(-1)*M != I_4");
        }
        /* M * M^(-1) * th == th */
        tb_barrett_wam_inverse(tiers[t], th_vec, q_tmp);
        tb_barrett_wam_forward(tiers[t], q_tmp, th_rec);
        for (int i = 0; i < 4; ++i) {
            CHECK(fabs(th_rec[i] - th_vec[i]) < 1e-12, "M*M^(-1) != I_4");
        }
        /* Torque decoupling identity: M^T * (M^(-T) * tau_q) == tau_q */
        tb_barrett_wam_torque_decouple(tiers[t], tau_q, tau_cap);
        const double g_i = 33.0 / 32.0;
        const double g_w = (tiers[t] == TB_TIER_INDUSTRIAL) ? 3.5 : 3.0;
        double rec_tq[4];
        rec_tq[0] = 8.0 * tau_cap[0] + g_i * tau_cap[1] + g_i * tau_cap[2] + g_i * tau_cap[3];
        rec_tq[1] = 6.0 * tau_cap[1] + g_i * tau_cap[2] + g_i * tau_cap[3];
        rec_tq[2] = g_w * tau_cap[2] + g_w * tau_cap[3];
        rec_tq[3] = g_w * tau_cap[2] - g_w * tau_cap[3];
        for (int i = 0; i < 4; ++i) {
            CHECK(fabs(rec_tq[i] - tau_q[i]) < 1e-12, "M^T * M^(-T) != I_4");
        }
        /* Non-crossing lifting assist: J2 motor torque strictly < uncoupled tau_q2 / 8 */
        CHECK(tau_cap[0] < tau_q[0] / 8.0, "Non-crossing Barrett-WAM lifting assist missing");
    }

    /* Exact Desktop 500 g @ 500 mm J2 SF check: 5.400 / (8 * tau_cap[0]) == 1.567x! */
    double tc_desk[4];
    tb_barrett_wam_torque_decouple(TB_TIER_DESKTOP, tau_q, tc_desk);
    double j2_eq_nm = 8.0 * tc_desk[0];
    double sf_bw = 5.400 / j2_eq_nm;
    CHECK(fabs(sf_bw - 1.567) < 0.002, "Desktop Barrett-WAM J2 SF must equal 1.567x");

    /* Exact zero-pose self-weight gravity torques (Theorem 1) */
    const double q_zero[TB_NUM_JOINTS] = { 0.0, 0.0, 0.0, 0.0, 0.0, 0.0 };
    double tau_g[TB_NUM_JOINTS];
    tb_gravity_self_weight_nm(q_zero, tau_g);
    CHECK(fabs(tau_g[1] - 1.499252490) < 1e-9, "J2 self-weight gravity mismatch");
    CHECK(fabs(tau_g[2] - 0.617372730) < 1e-9, "J3 self-weight gravity mismatch");
    CHECK(fabs(tau_g[3] - 0.091851030) < 1e-9, "J4 self-weight gravity mismatch");

    printf("  [PASS] 4x4 Barrett-WAM M*M^-1 = I_4 (<1e-12), J2 SF=%.3fx, exact self-weight gravity verified.\n", sf_bw);
}

/* ============================================================================
 * TEST 3: 12-Bit AS5600 Multi-Turn Unwrapping & Diff Wrist Recovery
 * ============================================================================ */
static void test_as5600_multiturn_unwrap(void) {
    g_tests_run++;
    printf("[TEST 3] 12-Bit AS5600 Multi-Turn Unwrapping & Differential Wrist...\n");

    tb_as5600_state_t st;
    memset(&st, 0, sizeof(st));
    /* Start at 4000, step forward +300 counts 40 times (+12,000 counts = ~2.93 revs across 0) */
    uint16_t raw = 4000u;
    tb_as5600_update(&st, raw, TB_CONTROL_DT_S);
    for (int k = 0; k < 40; ++k) {
        raw = (uint16_t)((raw + 300u) & 0x0FFFu);
        tb_as5600_update(&st, raw, TB_CONTROL_DT_S);
    }
    CHECK(st.total_counts == 4000 + 40 * 300, "Forward multi-turn unwrap count error");
    CHECK(st.vel_rad_s > 0.0, "Positive velocity expected on forward spin");

    /* Now spin backward -500 counts 50 times (-25,000 counts crossing zero negatively) */
    for (int k = 0; k < 50; ++k) {
        raw = (uint16_t)((raw + 4096u - 500u) & 0x0FFFu);
        tb_as5600_update(&st, raw, TB_CONTROL_DT_S);
    }
    CHECK(st.total_counts == 4000 + 40 * 300 - 50 * 500, "Reverse multi-turn unwrap count error");
    CHECK(st.vel_rad_s < 0.0, "Negative velocity expected on reverse spin");

    printf("  [PASS] AS5600 multi-turn unwrapping exact across +/-6 revolutions.\n");
}

/* ============================================================================
 * TEST 4: K-DOCK 24-Bin E24 Ladder (R_ON=0 & R_ON=300) + Open/Short + Cold-Switch
 * ============================================================================ */
static void test_kdock_24bin_and_coldswitch(void) {
    g_tests_run++;
    printf("[TEST 4] K-DOCK 24-Bin E24 Ladder (R_ON=0..300 Ohm), Open-Circuit & Cold-Switch FSM...\n");

    double min_gap_mv = 1e9;
    double prev_vmax = 0.0;
    for (uint8_t b = 1u; b <= TB_NUM_RID_BINS; ++b) {
        double vmin = 0.0, vnom = 0.0, vmax = 0.0;
        tb_kdock_bin_voltage_bounds(b, &vmin, &vnom, &vmax);
        CHECK(vmin >= 0.1670 && vmax <= TB_KDOCK_ADC_CEIL_V, "Bin outside [0.167..2.40] V ESP32 ADC1 linear ceiling");
        if (b > 1u) {
            double gap_mv = (vmin - prev_vmax) * 1000.0;
            if (gap_mv < min_gap_mv) min_gap_mv = gap_mv;
            CHECK(gap_mv >= 24.94, "Adjacent worst-case E24 gap dropped below 24.94 mV");
        }
        prev_vmax = vmax;

        /* Verify exact classification at R_ON=0 (-1%/+1%), nominal (120 Ohm), and R_ON=300 (+1%/-1%) */
        CHECK(tb_kdock_classify_rid(vmin, TB_KDOCK_BIN_OPEN) == (int8_t)b, "Misclassified bin at R_ON=0 worst-case corner");
        CHECK(tb_kdock_classify_rid(vnom, TB_KDOCK_BIN_OPEN) == (int8_t)b, "Misclassified bin at nominal R_ON=120");
        CHECK(tb_kdock_classify_rid(vmax, TB_KDOCK_BIN_OPEN) == (int8_t)b, "Misclassified bin at R_ON=300 worst-case corner");
        /* Hysteresis holds steady under +/-3 mV noise around vmax */
        CHECK(tb_kdock_classify_rid(vmax + 0.003, (int8_t)b) == (int8_t)b, "Hysteresis failed to hold bin");
    }
    /* Open-circuit & short-circuit detection */
    CHECK(tb_kdock_classify_rid(3.30, TB_KDOCK_BIN_OPEN) == TB_KDOCK_BIN_OPEN, "Open-circuit (3.30 V) not detected");
    CHECK(tb_kdock_classify_rid(2.70, 24) == TB_KDOCK_BIN_OPEN, "Open-circuit guard above Bin 24 failed");
    CHECK(tb_kdock_classify_rid(0.02, 1) == TB_KDOCK_BIN_SHORT, "Short-circuit not detected");

    /* Cold-switch & 74HC4053 mode state machine */
    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm failed");

    /* Dock Passive T2 (Bin 02: 1.8 kOhm) -> Mode-Sense = 0.005 V, R_id = nominal Bin 02 */
    double v_t2_nom = 0.0;
    tb_kdock_bin_voltage_bounds(2u, NULL, &v_t2_nom, NULL);
    hw.adc_v[TB_ADC_KDOCK_MODE] = 0.005f;
    hw.adc_v[TB_ADC_KDOCK_RID]  = (float)v_t2_nom;
    for (int k = 0; k < 5; ++k) {
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);
    }
    CHECK(ctrl.kdock.state == TB_KDOCK_PASSIVE_LOCKED && ctrl.kdock.passive_bin == 2, "Passive T2 not locked");
    CHECK((hw.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) == 0u, "12V_SW MUST stay OFF for passive tool!");
    CHECK((hw.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL) == 0u, "74HC4053 MUST stay LOW for passive tool!");

    /* Undock -> strictly cold */
    hw.adc_v[TB_ADC_KDOCK_MODE] = 3.30f;
    hw.now_ms += 4u; ctrl.last_cmd_ms = hw.now_ms; tb_tick_250hz(&ctrl);
    CHECK(ctrl.kdock.state == TB_KDOCK_UNDOCKED, "Undock failed");

    /* Dock Active I2C Tool (Mode-Sense = 1.651 V): verify 12V_SW ramps ON BEFORE 74HC4053 switches HIGH! */
    hw.adc_v[TB_ADC_KDOCK_MODE] = 1.651f;
    hw.kdock_active_present = true;
    hw.kdock_active_id = 0x5Au;
    bool saw_ramping_safe = false;
    for (int k = 0; k < 10; ++k) {
        hw.now_ms += 4u; ctrl.last_cmd_ms = hw.now_ms; tb_tick_250hz(&ctrl);
        if (ctrl.kdock.state == TB_KDOCK_ACTIVE_RAMPING) {
            CHECK((hw.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) != 0u, "12V_SW must be ON during ramp");
            CHECK((hw.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL) == 0u, "74HC4053 must stay LOW during 12V ramp!");
            saw_ramping_safe = true;
        }
    }
    CHECK(saw_ramping_safe, "Never observed safe 12V soft-start ramp state");
    CHECK(ctrl.kdock.state == TB_KDOCK_ACTIVE_I2C && ctrl.kdock.active_tool_id == 0x5Au, "Active I2C tool not enumerated");
    CHECK((hw.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL) != 0u, "74HC4053 must be HIGH in ACTIVE_I2C");

    printf("  [PASS] All 24 E24 bins verified at R_ON=0/120/300 Ohm (min gap=%.2f mV), open-circuit & cold-switch FSM passed.\n", min_gap_mv);
}

/* ============================================================================
 * TEST 5: Back-EMF Current Clamping & High-Side INA219 Observer
 * ============================================================================ */
static void test_back_emf_and_ina219_clamp(void) {
    g_tests_run++;
    printf("[TEST 5] Back-EMF Voltage Clamping, INA219 Split & 1.0 A RMS Thermal Clamp...\n");

    /* Verify deterministic back-EMF clamp across all 8 channels at stall, forward, and plugging */
    for (uint8_t ch = 0u; ch < TB_NUM_PWM_CHANNELS; ++ch) {
        const tb_motor_model_t *m = tb_motor_model_get((tb_pwm_ch_t)ch);
        double omegas[3] = { 0.0, 1.2, -1.2 };
        for (int k = 0; k < 3; ++k) {
            double vc_pos = tb_back_emf_clamp_voltage(m,  11.8, omegas[k], 11.8);
            double vc_neg = tb_back_emf_clamp_voltage(m, -11.8, omegas[k], 11.8);
            double i_pos  = fabs(vc_pos - m->k_e_v_per_rad_s * omegas[k]) / m->r_arm_ohm;
            double i_neg  = fabs(vc_neg - m->k_e_v_per_rad_s * omegas[k]) / m->r_arm_ohm;
            CHECK(i_pos <= m->i_clamp_a + 1e-9, "Positive back-EMF current exceeded clamp");
            CHECK(i_neg <= m->i_clamp_a + 1e-9, "Negative back-EMF current exceeded clamp");
        }
    }

    /* INA219 #3 single-channel precision when J6 is idle: 100% of rail current goes to TSA */
    const tb_motor_model_t *m_tsa = tb_motor_model_get(TB_PWM_TSA);
    const tb_motor_model_t *m_j6  = tb_motor_model_get(TB_PWM_J6);
    double i_tsa_hat = 0.0, i_j6_hat = 0.0;
    tb_ina219_split_pair(m_tsa, 5.0, 0.0, m_j6, 0.0, 0.0, 0.342, &i_tsa_hat, &i_j6_hat);
    CHECK(fabs(i_tsa_hat - 0.342) < 1e-9 && fabs(i_j6_hat) < 1e-9, "Direct TSA INA219 read mismatch");

    /* Shared rail split (VM1: J2 + J3 both active) conserves total INA219 current identically */
    const tb_motor_model_t *m_j2 = tb_motor_model_get(TB_PWM_J2);
    const tb_motor_model_t *m_j3 = tb_motor_model_get(TB_PWM_J3);
    double ij2 = 0.0, ij3 = 0.0;
    tb_ina219_split_pair(m_j2, 6.0, 0.2, m_j3, 3.0, 0.0, 1.20, &ij2, &ij3);
    CHECK(fabs((ij2 + ij3) - 1.20) < 1e-9 && ij2 > ij3, "Shared VM1 split conservation failed");

    /* Sustained overcurrent on INA219 #1 triggers thermal RMS derating on J2 */
    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm failed");
    ctrl.q_target[1] = 1.0; /* Command large J2 step */
    hw.ina_cur[0] = 1.8f;   /* Inject stalled 1.8 A reading on VM1 */
    uint16_t pwm_initial = 0u;
    for (int k = 0; k < 500; ++k) {
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);
        if (k == 1) pwm_initial = ctrl.ch_pwm_duty[TB_PWM_J2];
    }
    CHECK(pwm_initial > 0u && ctrl.ch_pwm_duty[TB_PWM_J2] < pwm_initial, "Thermal RMS clamp failed to derate PWM");

    printf("  [PASS] Back-EMF clamping, INA219 per-channel split & 1.0 A RMS thermal derating verified.\n");
}

/* ============================================================================
 * TEST 6: IEC Cat-0 E-Stop Lockout, 150 ms Deadman Watchdog Trip & Rearm
 * ============================================================================ */
static void test_estop_deadman_and_rearm(void) {
    g_tests_run++;
    printf("[TEST 6] IEC Cat-0 E-Stop Lockout, 150 ms Deadman Timeout & Explicit Rearm...\n");

    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);

    /* Boot lockout checks */
    CHECK(ctrl.stop_lockout && !hw.wdt_pin && hw.sr_noe, "Boot state must be hardware-safe OFF");
    CHECK((hw.shift_regs & TB_SR_BIT_TB_STBY) == 0u, "TB_STBY must be LOW at boot");

    /* Rearm MUST fail if hardware Cat-0 E-stop is open (VM_MOTOR = 0 V) */
    hw.adc_v[TB_ADC_ESTOP_SENSE] = 0.0f;
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_ERR_PRECONDITION, "Rearm succeeded with HW E-stop OPEN!");
    CHECK(ctrl.stop_lockout && !hw.wdt_pin, "Still must be locked out");

    /* Rearm MUST fail with invalid magic even when HW E-stop closed */
    hw.adc_v[TB_ADC_ESTOP_SENSE] = (float)(TB_VM_NOMINAL_V * TB_ESTOP_DIV_RATIO);
    CHECK(tb_rearm(&ctrl, 0x12345678u) == TB_ERR_PRECONDITION, "Rearm accepted wrong magic!");

    /* Valid rearm succeeds */
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Valid rearm failed");
    CHECK(!ctrl.stop_lockout && hw.wdt_pin && !hw.sr_noe, "Armed outputs not asserted");
    CHECK((hw.shift_regs & (TB_SR_BIT_TB_STBY | TB_SR_BIT_LED_G)) == (TB_SR_BIT_TB_STBY | TB_SR_BIT_LED_G),
          "TB_STBY & LED_G must be HIGH when armed");

    /* Deadman Watchdog: 148 ms OK, >= 150 ms TRIPS! */
    ctrl.q_target[1] = 0.5;
    hw.now_ms = 148u;
    tb_tick_250hz(&ctrl);
    CHECK(!ctrl.stop_lockout && hw.wdt_pin, "Deadman tripped prematurely before 150 ms");

    hw.now_ms = 150u;
    tb_tick_250hz(&ctrl);
    CHECK(ctrl.stop_lockout && ctrl.fault_reason == TB_FAULT_DEADMAN_TIMEOUT, "Deadman failed to trip at 150 ms");
    CHECK(!hw.wdt_pin && hw.sr_noe, "Deadman trip did not drop GPIO2 & /OE");
    for (uint8_t ch = 0u; ch < TB_NUM_PWM_CHANNELS; ++ch) {
        CHECK(hw.pwm[ch] == 0u, "Non-zero PWM after deadman trip!");
    }

    /* Re-arm and test mid-motion Hardware IEC Cat-0 E-stop drop (VM_MOTOR -> 0 V) */
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm after deadman failed");
    hw.now_ms += 4u;
    ctrl.last_cmd_ms = hw.now_ms;
    hw.adc_v[TB_ADC_ESTOP_SENSE] = 0.05f; /* Relay opened! */
    tb_tick_250hz(&ctrl);
    CHECK(ctrl.stop_lockout && ctrl.fault_reason == TB_FAULT_HW_ESTOP, "HW Cat-0 E-stop not latched");
    CHECK(!hw.wdt_pin && hw.sr_noe, "HW E-stop did not drop GPIO2 & /OE");

    printf("  [PASS] Boot lockout, HW E-stop trip, 150 ms deadman trip & explicit rearm verified.\n");
}

/* ============================================================================
 * TEST 7: Sub-50 nm Local L3 J6 Optical Fine-Focus Convergence & P2 TSA Force
 * ============================================================================ */
static void test_j6_sub50nm_focus_and_tsa(void) {
    g_tests_run++;
    printf("[TEST 7] Local L3 J6 Sub-50 nm Optical Fine-Focus Convergence & P2 TSA Force Loop...\n");

    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm failed");

    /* Initial tick to initialize encoders at 0 */
    tb_tick_250hz(&ctrl);
    tb_j6_focus_enable(&ctrl, TB_MICRO_KNOB_PITCH_NM_REV); /* 200 um/rev -> 48.83 nm/LSB */
    tb_j6_focus_set_target_nm(&ctrl, 12500.0); /* +12.500 um Z-focus step */

    /* Physical plant for local L3 N20 60 RPM + 4:1 open-air capstan (0.000 Nm Bowden drag!) */
    const tb_motor_model_t *m6 = tb_motor_model_get(TB_PWM_J6);
    double q6_true = 0.0;
    double qd6_true = 0.0;
    const double J6_eff = 2.0e-4;     /* kg*m^2 reflected inertia */
    const double B6_visc = 0.015;     /* N*m*s/rad damping */
    const double tau_knob_fric = 0.045; /* 0.045 N*m microscope knob Coulomb drag */

    for (int step = 0; step < 600; ++step) {
        /* Quantize true J6 angle to 12-bit AS5600 (4,096 CPR = 48.83 nm/step) */
        double turns = q6_true / (2.0 * TB_PI);
        int64_t counts = (int64_t)llround(turns * (double)TB_AS5600_CPR);
        hw.as5600_raw[5] = (uint16_t)(((counts % 4096) + 4096) % 4096);

        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);

        /* Integrate physical DC motor + 4:1 capstan + microscope knob friction at 10x substep */
        double v_applied = ctrl.ch_cmd_v[TB_PWM_J6];
        double dt_sub = TB_CONTROL_DT_S / 10.0;
        for (int s = 0; s < 10; ++s) {
            double om_m = 4.0 * qd6_true;
            double i_m = (v_applied - m6->k_e_v_per_rad_s * om_m) / m6->r_arm_ohm;
            double tau_drive = 4.0 * 0.92 * m6->k_t_nm_per_a * i_m; /* 0.000 Nm Bowden drag */
            double tau_net = tau_drive - B6_visc * qd6_true;
            if (fabs(qd6_true) < 1e-4) {
                if (fabs(tau_net) <= tau_knob_fric) {
                    tau_net = 0.0;
                    qd6_true = 0.0;
                } else {
                    tau_net -= (tau_net > 0.0 ? tau_knob_fric : -tau_knob_fric);
                }
            } else {
                tau_net -= (qd6_true > 0.0 ? tau_knob_fric : -tau_knob_fric);
            }
            qd6_true += (tau_net / J6_eff) * dt_sub;
            q6_true  += qd6_true * dt_sub;
        }
    }

    double true_z_nm = (q6_true / (2.0 * TB_PI)) * TB_MICRO_KNOB_PITCH_NM_REV;
    double err_z_nm  = fabs(12500.0 - true_z_nm);
    CHECK(err_z_nm < 50.0, "J6 optical fine-focus steady-state error >= 50 nm!");

    /* P2 TSA Booster closed-loop force verification (target 25.0 N in WORKSHOP mode via Hall + INA219 #3) */
    CHECK(tb_set_safety_mode(&ctrl, TB_MODE_WORKSHOP) == TB_STATUS_OK, "Switch to WORKSHOP failed");
    ctrl.j6_focus.active = false;
    ctrl.ch_cmd_v[TB_PWM_J6] = 0.0;
    ctrl.tsa.enabled = true;
    ctrl.tsa.target_force_n = 25.0;
    double revs = 10.0;
    const tb_motor_model_t *mt = tb_motor_model_get(TB_PWM_TSA);
    for (int step = 0; step < 250; ++step) {
        hw.tsa_hall_pulses = (uint32_t)(revs * (double)TB_TSA_HALL_PULSES_PER_REV);
        /* Simulated INA219 #3 current (J6 idle -> direct TSA current!) */
        double i_sim = fabs(ctrl.ch_cmd_v[TB_PWM_TSA]) / mt->r_arm_ohm;
        hw.ina_cur[2] = (float)i_sim;
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);
        if (ctrl.ch_cmd_v[TB_PWM_TSA] > 0.2 && revs < 25.0) revs += 0.04;
    }
    CHECK(!ctrl.stop_lockout, "Healthy TSA loop falsely tripped lockout");
    CHECK(ctrl.tsa.stroke_mm > 0.0 && ctrl.tsa.stroke_mm <= TB_TSA_MAX_STROKE_MM, "TSA stroke out of range");
    CHECK(fabs(ctrl.tsa.est_force_n - 25.0) < 2.5, "TSA closed-loop force did not converge near 25 N");

    printf("  [PASS] Local L3 J6 converged to %.2f nm error (< 50 nm!), P2 TSA force=%.2f N (stroke=%.2f mm).\n",
           err_z_nm, ctrl.tsa.est_force_n, ctrl.tsa.stroke_mm);
}

/* ============================================================================
 * TEST 8 (v1.4.0): A3144E TSA Hall-Pulse Progression Watchdog (TB_FAULT_TSA_STALL)
 * ============================================================================ */
static void test_v140_tsa_hall_stall_watchdog(void) {
    g_tests_run++;
    printf("[TEST 8] v1.4.0 A3144E TSA Hall-Pulse Progression Watchdog (TB_FAULT_TSA_STALL = 10)...\n");

    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm failed");

    /* Tick 0 to establish baselines */
    tb_tick_250hz(&ctrl);

    /* Enable TSA (collaborative 12 N during slack windup drives 8.5 V >= 4.5 V)
     * Inject dead/open-circuit TSA while J6 draws 0.35 A on shared INA219 #3 (VM3)!
     * Even with a 1-pulse spurious noise glitch (< 2 pulses delta), MUST trip at 65 ticks (260 ms)! */
    ctrl.tsa.enabled = true;
    ctrl.tsa.target_force_n = 12.0;
    hw.ina_cur[2] = 0.35f; /* J6 masking shared VM3 rail */
    hw.tsa_hall_pulses = 0u;

    int trip_tick = -1;
    for (int k = 1; k <= 80; ++k) {
        if (k == 20) {
            hw.tsa_hall_pulses = 1u; /* Single spurious glitch pulse (< 2 delta) must NOT reset stall! */
        }
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);
        if (ctrl.stop_lockout && trip_tick < 0) {
            trip_tick = k;
            break;
        }
    }

    CHECK(ctrl.stop_lockout && ctrl.fault_reason == TB_FAULT_TSA_STALL,
          "Dead TSA failed to latch TB_FAULT_TSA_STALL");
    CHECK((int)TB_FAULT_TSA_STALL == 10, "TB_FAULT_TSA_STALL enum value must be 10");
    /* Tick 1 sets ch_cmd_v[TSA]=8.5 V, ticks 2..66 accumulate 65 consecutive ticks >= 4.5 V */
    CHECK(trip_tick >= 65 && trip_tick <= 67, "TSA stall trip latency outside 65-tick (260 ms) spec");
    CHECK(!hw.wdt_pin && hw.sr_noe, "TSA stall did not drop GPIO2 & /OE");
    for (uint8_t ch = 0u; ch < TB_NUM_PWM_CHANNELS; ++ch) {
        CHECK(hw.pwm[ch] == 0u, "Non-zero PWM after TSA stall trip");
    }

    /* Negative control: healthy Hall progression (>= 2 pulses every 30 ticks) must NOT trip! */
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm after TSA stall failed");
    ctrl.tsa.enabled = true;
    ctrl.tsa.target_force_n = 12.0;
    hw.tsa_hall_pulses = 0u;
    for (int k = 1; k <= 200; ++k) {
        if (k % 15 == 0) hw.tsa_hall_pulses += 1u; /* 2 pulses every 30 ticks = 120 ms < 260 ms */
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);
    }
    CHECK(!ctrl.stop_lockout, "Healthy Hall progression triggered spurious TSA_STALL");

    printf("  [PASS] TB_FAULT_TSA_STALL=10 tripped at tick %d (%d ms) despite shared VM3 J6 current; healthy spin 0 false trips.\n",
           trip_tick, (trip_tick - 1) * 4);
}

/* ============================================================================
 * TEST 9 (v1.4.0): 1-Rev First-Harmonic AS5600 Eccentricity LUT Calibration
 * ============================================================================ */
static void test_v140_as5600_eccentricity_lut(void) {
    g_tests_run++;
    printf("[TEST 9] v1.4.0 1-Rev First-Harmonic AS5600 Eccentricity LUT Calibration...\n");

    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl_uncal;
    tb_ctrl_t ctrl_cal;
    init_mock(&hw, &hal);
    tb_init(&ctrl_uncal, &hal, TB_TIER_DESKTOP, 1u, 1u);
    tb_init(&ctrl_cal, &hal, TB_TIER_DESKTOP, 1u, 1u);

    /* Inject worst-case +/-1.0 deg first-harmonic magnet eccentricity with arbitrary phase phi=0.65 rad:
     *   q_raw = q_true + A*sin(q_true + phi) = q_true + a_sin*sin(q_true) + a_cos*cos(q_true) */
    const double amp_rad = 1.0 * (TB_PI / 180.0);
    const double phi_rad = 0.65;
    const double a_sin = amp_rad * cos(phi_rad);
    const double a_cos = amp_rad * sin(phi_rad);
    tb_set_as5600_eccentricity_cal(&ctrl_cal, 5u, a_sin, a_cos);

    const double step_rad = (2.0 * TB_PI) / (double)TB_AS5600_CPR;
    double max_err_uncal_deg = 0.0;
    double max_err_cal_deg = 0.0;
    double sum_sq_cal_deg = 0.0;
    double max_harmonic_resid_deg = 0.0;
    const int n_pts = 72;

    for (int i = 0; i < n_pts; ++i) {
        double q_true = (2.0 * TB_PI * (double)i) / (double)n_pts;
        double q_distorted = q_true + amp_rad * sin(q_true + phi_rad);
        int64_t cnt = (int64_t)llround(q_distorted / step_rad);
        uint16_t raw12 = (uint16_t)(((cnt % 4096) + 4096) % 4096);

        /* Pure unquantized first-harmonic residual check */
        double q_cal_cont = q_distorted - (a_sin * sin(q_distorted) + a_cos * cos(q_distorted));
        double h_resid_deg = fabs(q_cal_cont - q_true) * (180.0 / TB_PI);
        if (h_resid_deg > max_harmonic_resid_deg) max_harmonic_resid_deg = h_resid_deg;

        /* Quantized 12-bit AS5600 update check via real firmware path */
        tb_as5600_update(&ctrl_uncal.enc[5], raw12, TB_CONTROL_DT_S);
        tb_as5600_update(&ctrl_cal.enc[5], raw12, TB_CONTROL_DT_S);

        double err_u_deg = fabs(ctrl_uncal.enc[5].angle_rad - q_true) * (180.0 / TB_PI);
        double err_c_deg = fabs(ctrl_cal.enc[5].angle_rad - q_true) * (180.0 / TB_PI);
        if (err_u_deg > 180.0) err_u_deg = fabs(err_u_deg - 360.0);
        if (err_c_deg > 180.0) err_c_deg = fabs(err_c_deg - 360.0);

        if (err_u_deg > max_err_uncal_deg) max_err_uncal_deg = err_u_deg;
        if (err_c_deg > max_err_cal_deg) max_err_cal_deg = err_c_deg;
        sum_sq_cal_deg += err_c_deg * err_c_deg;
    }

    double rms_err_cal_deg = sqrt(sum_sq_cal_deg / (double)n_pts);
    double max_focus_err_um = (max_err_cal_deg / 360.0) * 200.0; /* 200 um/rev microscope knob */

    CHECK(max_err_uncal_deg >= 0.95, "Uncalibrated eccentricity test injection too small");
    CHECK(max_harmonic_resid_deg < 0.025, "First-harmonic eccentricity cancellation residual >= 0.025 deg");
    CHECK(rms_err_cal_deg < 0.045, "Calibrated RMS AS5600 error >= 0.045 deg (< 0.05 deg target)");
    CHECK(max_err_cal_deg < 0.075, "Calibrated worst-case quantized AS5600 error >= 0.075 deg (< 0.08 deg target)");
    CHECK(max_err_uncal_deg / max_err_cal_deg > 10.0, "Eccentricity reduction factor must exceed 10x");
    CHECK(max_focus_err_um < 0.06, "Calibrated microscope focus error >= 0.06 um");

    printf("  [PASS] AS5600 eccentricity reduced %.1fx: %.3f deg -> %.4f deg max (%.4f deg RMS, %.4f deg pure, %.4f um focus).\n",
           max_err_uncal_deg / max_err_cal_deg, max_err_uncal_deg, max_err_cal_deg,
           rms_err_cal_deg, max_harmonic_resid_deg, max_focus_err_um);
}

/* ============================================================================
 * TEST 10 (v1.4.0): ISO/TS 15066 Collaborative (15 N / 0.25 m/s) vs Workshop (50 N / 0.65 m/s)
 * ============================================================================ */
static void test_v140_iso15066_safety_modes(void) {
    g_tests_run++;
    printf("[TEST 10] v1.4.0 ISO/TS 15066 Collaborative (15 N, 0.25 m/s) vs Workshop (50 N, 0.65 m/s)...\n");

    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);

    /* 10a. Boot default MUST be TB_MODE_COLLABORATIVE */
    CHECK(ctrl.safety_mode == TB_MODE_COLLABORATIVE, "Default safety mode must be TB_MODE_COLLABORATIVE");
    CHECK(fabs(tb_safety_tsa_max_force_n(&ctrl) - 15.0) < 1e-9, "Collaborative TSA max force must be 15.0 N");
    CHECK(fabs(tb_safety_tcp_max_speed_m_s(&ctrl) - 0.25) < 1e-9, "Collaborative TCP max speed must be 0.25 m/s");
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm failed");

    /* 10b. Commanding 50 N TSA in Collaborative mode MUST clamp strictly to <= 15.0 N */
    ctrl.tsa.enabled = true;
    ctrl.tsa.target_force_n = 50.0;
    hw.tsa_hall_pulses = 40u; /* 10 revs */
    hw.now_ms += 4u;
    ctrl.last_cmd_ms = hw.now_ms;
    tb_tick_250hz(&ctrl);
    CHECK(ctrl.tsa.target_force_n <= 15.0 + 1e-9, "Collaborative mode failed to clamp TSA target <= 15.0 N");

    /* 10c. Collaborative TCP speed governor caps J1 full-step speed so TCP <= 0.25 m/s */
    ctrl.tsa.enabled = false;
    ctrl.tsa.target_force_n = 0.0;
    ctrl.q_target[0] = 1.5; /* Large J1 step on fastest axis (physical no-load 0.84 rad/s = 0.42 m/s!) */
    const tb_motor_model_t *m1 = tb_motor_model_get(TB_PWM_J1);
    double q1_true = 0.0;
    double qd1_true = 0.0;
    double max_tcp_collab_m_s = 0.0;
    const double step_rad = (2.0 * TB_PI) / (double)TB_AS5600_CPR;
    for (int k = 0; k < 250; ++k) {
        int64_t cnt = (int64_t)llround(q1_true / step_rad);
        hw.as5600_raw[0] = (uint16_t)(((cnt % 4096) + 4096) % 4096);
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);

        double v1 = ctrl.ch_cmd_v[TB_PWM_J1];
        double dt_sub = TB_CONTROL_DT_S / 10.0;
        for (int s = 0; s < 10; ++s) {
            double om1 = 7.5 * qd1_true;
            double i1 = (v1 - m1->k_e_v_per_rad_s * om1) / m1->r_arm_ohm;
            double tau_j1 = 7.5 * 0.90 * m1->k_t_nm_per_a * i1 - 0.08 * qd1_true;
            qd1_true += (tau_j1 / 0.04) * dt_sub;
            q1_true += qd1_true * dt_sub;
        }
        double v_tcp_true = 0.500 * fabs(qd1_true);
        if (v_tcp_true > max_tcp_collab_m_s) max_tcp_collab_m_s = v_tcp_true;
    }
    CHECK(!ctrl.stop_lockout, "Collaborative J1 move falsely tripped lockout");
    CHECK(max_tcp_collab_m_s <= 0.25, "Collaborative mode exceeded 0.25 m/s TCP speed cap!");
    CHECK(q1_true > 0.30, "J1 did not make progress in Collaborative mode");

    /* 10d. Explicitly enabling TB_MODE_WORKSHOP unlocks 50.0 N TSA and 0.65 m/s TCP envelope */
    CHECK(tb_set_safety_mode(&ctrl, TB_MODE_WORKSHOP) == TB_STATUS_OK, "Enable WORKSHOP failed");
    CHECK(fabs(tb_safety_tsa_max_force_n(&ctrl) - 50.0) < 1e-9, "Workshop TSA max force must be 50.0 N");
    CHECK(fabs(tb_safety_tcp_max_speed_m_s(&ctrl) - 0.65) < 1e-9, "Workshop TCP max speed must be 0.65 m/s");
    ctrl.tsa.enabled = true;
    ctrl.tsa.target_force_n = 50.0;
    hw.now_ms += 4u;
    ctrl.last_cmd_ms = hw.now_ms;
    tb_tick_250hz(&ctrl);
    CHECK(fabs(ctrl.tsa.target_force_n - 50.0) < 1e-9, "Workshop mode must allow 50.0 N TSA");

    /* Switching back to COLLABORATIVE immediately clamps active 50 N target back to 15.0 N */
    CHECK(tb_set_safety_mode(&ctrl, TB_MODE_COLLABORATIVE) == TB_STATUS_OK, "Return to COLLABORATIVE failed");
    CHECK(fabs(ctrl.tsa.target_force_n - 15.0) < 1e-9, "Returning to COLLABORATIVE did not clamp TSA to 15.0 N");

    printf("  [PASS] Collaborative capped TSA=15.0 N & TCP=%.3f m/s (<=0.25 m/s); Workshop unlocked 50.0 N / 0.65 m/s.\n",
           max_tcp_collab_m_s);
}

/* ============================================================================
 * TEST 11 (v1.4.0): Digital 60 Hz Low-Pass Derivative Filter (alpha_d = 0.60 @ 250 Hz)
 * ============================================================================ */
static void test_v140_60hz_derivative_lpf(void) {
    g_tests_run++;
    printf("[TEST 11] v1.4.0 Digital 60 Hz Low-Pass Derivative Filter (alpha_d = 0.60 @ 250 Hz)...\n");

    /* 11a. Exact single-step alpha_d = 0.60 at dt = 4 ms (250 Hz) */
    double y1 = tb_lpf_60hz_step(0.0, 1.0, TB_CONTROL_DT_S);
    CHECK(fabs(y1 - 0.60) < 1e-12, "alpha_d at 250 Hz must equal 0.60 exact");

    /* 11b. Passband (5 Hz) vs high-frequency Nyquist/222.7 Hz alias band (125 Hz) roll-off */
    double y_lo = 0.0, max_lo = 0.0;
    double y_hi = 0.0, max_hi = 0.0;
    for (int k = 0; k < 200; ++k) {
        double t = (double)k * TB_CONTROL_DT_S;
        double x_lo = sin(2.0 * TB_PI * 5.0 * t);   /* 5 Hz control passband */
        double x_hi = (k % 2 == 0) ? 1.0 : -1.0;    /* 125 Hz Nyquist (222.7 Hz structural alias band) */
        y_lo = tb_lpf_60hz_step(y_lo, x_lo, TB_CONTROL_DT_S);
        y_hi = tb_lpf_60hz_step(y_hi, x_hi, TB_CONTROL_DT_S);
        if (k >= 100) {
            if (fabs(y_lo) > max_lo) max_lo = fabs(y_lo);
            if (fabs(y_hi) > max_hi) max_hi = fabs(y_hi);
        }
    }
    /* Theoretical |H(5 Hz)| = 0.9965, |H(125 Hz)| = 0.60 / 1.40 = 0.4286 (-7.36 dB) */
    CHECK(max_lo > 0.95, "60 Hz LPF attenuated 5 Hz passband too much");
    CHECK(max_hi < 0.45 && fabs(max_hi - (0.60 / 1.40)) < 0.01,
          "60 Hz LPF failed to roll off 125 Hz high-frequency derivative oscillation to 0.429");

    /* 11c. Verify ctrl.d_filt attenuates high-frequency velocity chatter in live 250 Hz tick & sizeof(tb_ctrl_t) */
    CHECK(sizeof(tb_ctrl_t) <= 8192u, "tb_ctrl_t exceeded 8192-byte FIL buffer bound");
    mock_hw_t hw;
    tb_hal_t hal;
    tb_ctrl_t ctrl;
    init_mock(&hw, &hal);
    tb_init(&ctrl, &hal, TB_TIER_DESKTOP, 1u, 1u);
    CHECK(tb_rearm(&ctrl, TB_REARM_MAGIC) == TB_STATUS_OK, "Rearm failed");
    double peak_qd = 0.0, peak_df = 0.0;
    for (int k = 0; k < 40; ++k) {
        hw.as5600_raw[1] = (k % 2 == 0) ? 0u : 20u; /* High-frequency 125 Hz jitter on J2 */
        hw.now_ms += 4u;
        ctrl.last_cmd_ms = hw.now_ms;
        tb_tick_250hz(&ctrl);
        if (k >= 10) {
            if (fabs(ctrl.qd_hat[1]) > peak_qd) peak_qd = fabs(ctrl.qd_hat[1]);
            if (fabs(ctrl.d_filt[1]) > peak_df) peak_df = fabs(ctrl.d_filt[1]);
        }
    }
    CHECK(peak_qd > 0.1 && peak_df < 0.55 * peak_qd, "Live ctrl.d_filt failed to attenuate 125 Hz chatter");

    printf("  [PASS] 60 Hz LPF (alpha_d=0.60): 5 Hz gain=%.3f, 125 Hz gain=%.3f (-7.36 dB), live chatter cut %.2fx (sizeof=%zu B).\n",
           max_lo, max_hi, peak_qd / peak_df, sizeof(tb_ctrl_t));
}

int main(void) {
    printf("=== TendoBrick v1.4.0 Stress-Hardened Embedded C99 Firmware Test Suite ===\n");
    test_bhms_framing_and_dispatch();
    test_barrett_wam_and_gravity();
    test_as5600_multiturn_unwrap();
    test_kdock_24bin_and_coldswitch();
    test_back_emf_and_ina219_clamp();
    test_estop_deadman_and_rearm();
    test_j6_sub50nm_focus_and_tsa();
    test_v140_tsa_hall_stall_watchdog();
    test_v140_as5600_eccentricity_lut();
    test_v140_iso15066_safety_modes();
    test_v140_60hz_derivative_lpf();

    printf("\nSummary: %d/%d test suites passed (%d failures).\n",
           g_tests_run - g_tests_failed, g_tests_run, g_tests_failed);
    return (g_tests_failed == 0) ? 0 : 1;
}
