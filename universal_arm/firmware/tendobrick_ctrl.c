/*
 * TendoBrick v1.4.0 — Stress-Hardened Portable C99 Embedded Firmware Implementation
 * =================================================================================
 * Pure C99, zero dynamic memory allocation, zero external library dependencies.
 */

#include "tendobrick_ctrl.h"

#include <math.h>
#include <string.h>

#ifndef TB_PI
#define TB_PI 3.14159265358979323846
#endif

/* ============================================================================
 * Static Constant Tables (Exact Parity with architecture.json & Lean 4)
 * ============================================================================ */

/* Exact 24-bin E24 1% metal-film R_id ladder (1.2 kOhm .. 56 kOhm) */
static const double k_e24_rid_bins_ohm[TB_NUM_RID_BINS] = {
    1200.0,  1800.0,  2400.0,  3300.0,  4300.0,  5100.0,
    6200.0,  7500.0,  9100.0,  11000.0, 13000.0, 15000.0,
    18000.0, 20000.0, 22000.0, 24000.0, 27000.0, 30000.0,
    33000.0, 36000.0, 43000.0, 47000.0, 51000.0, 56000.0
};

/* Per-channel DC motor physical parameters (architecture.json v1.4.0) */
static const tb_motor_model_t k_motor_models[TB_NUM_PWM_CHANNELS] = {
    /* TB_PWM_J2  : JGY-370 W23 23 RPM (8:1 capstan) */
    { 6.67,  1.4244, 4.982, 1.0, 8.0 },
    /* TB_PWM_J3  : JGY-370 W23 23 RPM (6:1 capstan) */
    { 6.67,  1.4244, 4.982, 1.0, 6.0 },
    /* TB_PWM_J4A : JGY-370 W40 40 RPM (3:1 capstan) */
    { 8.00,  0.7493, 2.865, 1.0, 3.0 },
    /* TB_PWM_J4B : JGY-370 W40 40 RPM (3:1 capstan) */
    { 8.00,  0.7493, 2.865, 1.0, 3.0 },
    /* TB_PWM_TSA : N20 12V 600 RPM forearm TSA booster */
    { 14.00, 0.0880, 0.191, 0.8, 1.0 },
    /* TB_PWM_J6  : Local L3 N20 12V 60 RPM (4:1 open-air capstan, 0 Bowden drag) */
    { 16.00, 0.5072, 1.910, 0.5, 4.0 },
    /* TB_PWM_J1  : Pedestal MTR-QC6224 60 RPM (7.5:1 capstan, VM4 NO shunt) */
    { 8.57,  0.5860, 1.910, 0.8, 7.5 },
    /* TB_PWM_AUX : Optional 7th-DOF N20 humeral roll (VM4 NO shunt) */
    { 16.00, 0.5072, 1.910, 0.5, 4.0 }
};

/* Firmware capability digest (8-byte truncated descriptor hash for HELLO v3, v1.4.0) */
static const uint8_t k_device_digest8[8] = {
    0x54u, 0x42u, 0x01u, 0x40u, 0xA4u, 0xB3u, 0xC2u, 0xD1u
};

/* ============================================================================
 * Byte-Order Helpers (No Unaligned Access — 100% UBSan Clean)
 * ============================================================================ */

static void put_u16_le(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
}

static void put_u32_le(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static void put_f32_le(uint8_t *p, float v) {
    uint32_t bits = 0u;
    memcpy(&bits, &v, sizeof(bits));
    put_u32_le(p, bits);
}

static uint16_t get_u16_le(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t get_u32_le(const uint8_t *p) {
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static float get_f32_le(const uint8_t *p) {
    uint32_t bits = get_u32_le(p);
    float v = 0.0f;
    memcpy(&v, &bits, sizeof(v));
    return v;
}

static uint16_t get_u16_be(const uint8_t *p) {
    return (uint16_t)(((uint16_t)p[0] << 8) | (uint16_t)p[1]);
}

static uint32_t get_u32_be(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) |
           ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) |
           (uint32_t)p[3];
}

static uint64_t get_u64_be(const uint8_t *p) {
    return ((uint64_t)get_u32_be(p) << 32) | (uint64_t)get_u32_be(p + 4);
}

static double clamp_d(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

/* ============================================================================
 * 1. CRC-16/CCITT-FALSE & HDLC Complemented FCS-16 + BHMS-Compact v3 Framing
 * ============================================================================ */

/* Standard CRC-16/CCITT-FALSE: poly=0x1021, init=0xFFFF, no reflection, xorout=0x0000.
 * Check("123456789") == 0x29B1. */
uint16_t tb_crc16_ccitt_false(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFFu;
    size_t i;
    if (data == NULL && len > 0u) return 0u;
    for (i = 0u; i < len; ++i) {
        uint8_t bit;
        crc = (uint16_t)(crc ^ ((uint16_t)data[i] << 8));
        for (bit = 0u; bit < 8u; ++bit) {
            if ((crc & 0x8000u) != 0u) {
                crc = (uint16_t)((crc << 1) ^ 0x1021u);
            } else {
                crc = (uint16_t)(crc << 1);
            }
        }
    }
    return crc;
}

/* Raw reflected CRC-16/IBM-SDLC (poly=0x8408, init=0xFFFF) matching hms/protocol/serial/frame.c */
static uint16_t fcs16_raw(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFFu;
    size_t i;
    if (data == NULL && len > 0u) return 0u;
    for (i = 0u; i < len; ++i) {
        uint8_t bit;
        crc = (uint16_t)(crc ^ data[i]);
        for (bit = 0u; bit < 8u; ++bit) {
            crc = (uint16_t)((crc >> 1) ^ ((crc & 1u) ? 0x8408u : 0u));
        }
    }
    return crc;
}

/* Complemented HDLC FCS-16 (matches bhms_tx.c: crc ^ 0xFFFF) */
uint16_t tb_fcs16_hdlc(const uint8_t *data, size_t len) {
    return (uint16_t)(fcs16_raw(data, len) ^ 0xFFFFu);
}

void tb_frame_parser_reset(tb_frame_parser_t *p) {
    if (p == NULL) return;
    p->length = 0u;
    p->active = 0u;
    p->escaped = 0u;
    p->discarding = 0u;
}

static bool frame_validate(const tb_frame_parser_t *p) {
    uint16_t payload_len;
    uint8_t flags;
    if (p->length < TB_HM_HEADER_LEN + 2u || p->length > TB_HM_RAW_MAX) return false;
    if (p->raw[0] != 'H' || p->raw[1] != 'M' || p->raw[2] != 1u) return false;
    if (p->raw[3] < 1u || p->raw[3] > 4u) return false;
    flags = p->raw[4];
    if (flags != TB_HM_CRC_HDLC_FCS16 && flags != TB_HM_CRC_CCITT_FALSE) return false;
    payload_len = get_u16_be(p->raw + 18);
    if (payload_len > TB_HM_MAX_PAYLOAD) return false;
    if (p->length != (uint16_t)(TB_HM_HEADER_LEN + payload_len + 2u)) return false;

    if (flags == TB_HM_CRC_CCITT_FALSE) {
        uint16_t calc = tb_crc16_ccitt_false(p->raw, (size_t)(p->length - 2u));
        uint16_t wire = get_u16_le(p->raw + p->length - 2u);
        return calc == wire;
    }
    return fcs16_raw(p->raw, p->length) == 0xF0B8u;
}

tb_frame_result_t tb_frame_parser_feed(tb_frame_parser_t *p, uint8_t byte) {
    tb_frame_result_t res = TB_FRAME_NONE;
    if (p == NULL) return TB_FRAME_INVALID;

    if (byte == TB_HM_FLAG_BYTE) {
        if (p->active && !p->discarding) {
            if (p->escaped) {
                res = TB_FRAME_INVALID;
            } else if (p->length > 0u) {
                res = frame_validate(p) ? TB_FRAME_READY : TB_FRAME_INVALID;
            }
        }
        /* Keep raw buffer intact on READY so caller can call tb_frame_decode() synchronously */
        p->length = 0u;
        p->active = 1u;
        p->escaped = 0u;
        p->discarding = 0u;
        return res;
    }

    if (!p->active || p->discarding) return TB_FRAME_NONE;

    if (p->escaped) {
        byte = (uint8_t)(byte ^ 0x20u);
        p->escaped = 0u;
    } else if (byte == TB_HM_ESC_BYTE) {
        p->escaped = 1u;
        return TB_FRAME_NONE;
    }

    if (p->length >= TB_HM_RAW_MAX) {
        p->length = 0u;
        p->discarding = 1u;
        return TB_FRAME_OVERFLOW;
    }
    p->raw[p->length++] = byte;
    return TB_FRAME_NONE;
}

bool tb_frame_decode(const tb_frame_parser_t *p, tb_frame_view_t *out) {
    uint16_t payload_len;
    if (p == NULL || out == NULL) return false;
    if (p->raw[0] != 'H' || p->raw[1] != 'M' || p->raw[2] != 1u) return false;
    payload_len = get_u16_be(p->raw + 18);
    if (payload_len > TB_HM_MAX_PAYLOAD) return false;
    out->kind = p->raw[3];
    out->flags = p->raw[4];
    out->channel = p->raw[5];
    out->session = get_u64_be(p->raw + 6);
    out->seq = get_u32_be(p->raw + 14);
    out->payload = p->raw + TB_HM_HEADER_LEN;
    out->payload_len = payload_len;
    return true;
}

static bool emit_stuffed(uint8_t *out, size_t cap, size_t *pos, uint8_t b) {
    if (b == TB_HM_FLAG_BYTE || b == TB_HM_ESC_BYTE) {
        if (*pos + 2u > cap) return false;
        out[(*pos)++] = TB_HM_ESC_BYTE;
        out[(*pos)++] = (uint8_t)(b ^ 0x20u);
    } else {
        if (*pos + 1u > cap) return false;
        out[(*pos)++] = b;
    }
    return true;
}

size_t tb_frame_encode(uint8_t *out, size_t cap,
                       uint8_t kind, uint8_t flags, uint8_t channel,
                       uint64_t session, uint32_t seq,
                       const uint8_t *payload, uint16_t payload_len) {
    uint8_t raw[TB_HM_RAW_MAX];
    size_t raw_len;
    size_t pos = 0u;
    size_t i;
    uint16_t crc;

    if (out == NULL || payload_len > TB_HM_MAX_PAYLOAD) return 0u;
    if (payload_len > 0u && payload == NULL) return 0u;
    if (flags != TB_HM_CRC_HDLC_FCS16 && flags != TB_HM_CRC_CCITT_FALSE) return 0u;

    raw[0] = 'H';
    raw[1] = 'M';
    raw[2] = 1u;
    raw[3] = kind;
    raw[4] = flags;
    raw[5] = channel;
    for (i = 0u; i < 8u; ++i) {
        raw[6u + i] = (uint8_t)((session >> (56u - 8u * i)) & 0xFFu);
    }
    for (i = 0u; i < 4u; ++i) {
        raw[14u + i] = (uint8_t)((seq >> (24u - 8u * i)) & 0xFFu);
    }
    raw[18] = (uint8_t)((payload_len >> 8) & 0xFFu);
    raw[19] = (uint8_t)(payload_len & 0xFFu);
    if (payload_len > 0u) {
        memcpy(raw + TB_HM_HEADER_LEN, payload, payload_len);
    }
    raw_len = (size_t)TB_HM_HEADER_LEN + (size_t)payload_len;

    if (flags == TB_HM_CRC_CCITT_FALSE) {
        crc = tb_crc16_ccitt_false(raw, raw_len);
    } else {
        crc = tb_fcs16_hdlc(raw, raw_len);
    }
    raw[raw_len]      = (uint8_t)(crc & 0xFFu);
    raw[raw_len + 1u] = (uint8_t)((crc >> 8) & 0xFFu);
    raw_len += 2u;

    if (cap < 2u) return 0u;
    out[pos++] = TB_HM_FLAG_BYTE;
    for (i = 0u; i < raw_len; ++i) {
        if (!emit_stuffed(out, cap, &pos, raw[i])) return 0u;
    }
    if (pos + 1u > cap) return 0u;
    out[pos++] = TB_HM_FLAG_BYTE;
    return pos;
}

/* ============================================================================
 * 2. Exact 4x4 Barrett-WAM Non-Crossing Kinematic & Torque Decoupling
 * ============================================================================ */

void tb_barrett_wam_forward(tb_tier_t tier, const double q2345[4], double theta_cap[4]) {
    const double g_i = 33.0 / 32.0; /* r_idler / r_c = 8.25 / 8.0 = 1.03125 exact */
    const double g_w = (tier == TB_TIER_INDUSTRIAL) ? 3.5 : 3.0; /* 28/8 or 24/8 */
    const double q2 = q2345[0];
    const double q3 = q2345[1];
    const double q4 = q2345[2];
    const double q5 = q2345[3];

    theta_cap[0] = 8.0 * q2;
    theta_cap[1] = g_i * q2 + 6.0 * q3;
    theta_cap[2] = g_i * q2 + g_i * q3 + g_w * (q4 + q5);
    theta_cap[3] = g_i * q2 + g_i * q3 + g_w * (q4 - q5);
}

void tb_barrett_wam_inverse(tb_tier_t tier, const double theta_cap[4], double q2345[4]) {
    const double t2 = theta_cap[0];
    const double t3 = theta_cap[1];
    const double tA = theta_cap[2];
    const double tB = theta_cap[3];

    if (tier == TB_TIER_INDUSTRIAL) {
        /* Exact rational inverse from Lean Theorem 12 (barrettMinvInd / 172032) */
        const double inv_d = 1.0 / 172032.0;
        q2345[0] = (21504.0 * t2) * inv_d;
        q2345[1] = (-3696.0 * t2 + 28672.0 * t3) * inv_d;
        q2345[2] = (-5247.0 * t2 - 8448.0 * t3 + 24576.0 * tA + 24576.0 * tB) * inv_d;
        q2345[3] = (24576.0 * tA - 24576.0 * tB) * inv_d;
    } else {
        /* Exact rational inverse from Lean Theorem 12 (barrettMinvDesk / 49152) */
        const double inv_d = 1.0 / 49152.0;
        q2345[0] = (6144.0 * t2) * inv_d;
        q2345[1] = (-1056.0 * t2 + 8192.0 * t3) * inv_d;
        q2345[2] = (-1749.0 * t2 - 2816.0 * t3 + 8192.0 * tA + 8192.0 * tB) * inv_d;
        q2345[3] = (8192.0 * tA - 8192.0 * tB) * inv_d;
    }
}

void tb_barrett_wam_torque_decouple(tb_tier_t tier, const double tau_q2345[4], double tau_cap[4]) {
    /* Exact static torque decoupling: tau_capstan = M^(-T) * tau_q */
    const double tq2 = tau_q2345[0];
    const double tq3 = tau_q2345[1];
    const double tq4 = tau_q2345[2];
    const double tq5 = tau_q2345[3];

    if (tier == TB_TIER_INDUSTRIAL) {
        const double inv_d = 1.0 / 172032.0;
        tau_cap[0] = (21504.0 * tq2 - 3696.0 * tq3 - 5247.0 * tq4) * inv_d;
        tau_cap[1] = (28672.0 * tq3 - 8448.0 * tq4) * inv_d;
        tau_cap[2] = (24576.0 * tq4 + 24576.0 * tq5) * inv_d;
        tau_cap[3] = (24576.0 * tq4 - 24576.0 * tq5) * inv_d;
    } else {
        const double inv_d = 1.0 / 49152.0;
        tau_cap[0] = (6144.0 * tq2 - 1056.0 * tq3 - 1749.0 * tq4) * inv_d;
        tau_cap[1] = (8192.0 * tq3 - 2816.0 * tq4) * inv_d;
        tau_cap[2] = (8192.0 * tq4 + 8192.0 * tq5) * inv_d;
        tau_cap[3] = (8192.0 * tq4 - 8192.0 * tq5) * inv_d;
    }
}

/* ============================================================================
 * 3. Analytic Arm-Only Self-Weight Gravity Feedforward (Zero Oracle Payload)
 * ============================================================================ */

void tb_gravity_self_weight_nm(const double q[TB_NUM_JOINTS], double tau_g[TB_NUM_JOINTS]) {
    /* Exact honest 520 g distal mass moments (kg*m) from architecture.json:
     *   S_L1 = 0.089896, S_L2 = 0.053570, S_L3 = 0.009363
     *   At q = 0: J2 = 1.499252490 Nm, J3 = 0.617372730 Nm, J4 = 0.091851030 Nm */
    const double g = 9.81;
    const double c2   = cos(q[1]);
    const double c23  = cos(q[1] + q[2]);
    const double c234 = cos(q[1] + q[2] + q[3]);
    const double m_l3 = 0.009363 * c234;
    const double m_l2 = 0.053570 * c23;
    const double m_l1 = 0.089896 * c2;

    tau_g[0] = 0.0; /* Vertical J1 yaw */
    tau_g[1] = g * (m_l1 + m_l2 + m_l3);
    tau_g[2] = g * (m_l2 + m_l3);
    tau_g[3] = g * m_l3;
    tau_g[4] = 0.0; /* J5 wrist yaw */
    tau_g[5] = 0.0; /* Coaxial J6 roll */
}

/* ============================================================================
 * 4. 12-Bit AS5600 Multi-Turn Unwrapper, 1-Rev Eccentricity LUT & 60 Hz LPF
 * ============================================================================ */

double tb_lpf_60hz_step(double prev_y, double x, double dt_s) {
    double alpha;
    if (dt_s <= 1e-6) {
        alpha = TB_DERIV_LPF_ALPHA_250HZ;
    } else if (fabs(dt_s - TB_CONTROL_DT_S) < 1e-6) {
        alpha = TB_DERIV_LPF_ALPHA_250HZ; /* Exact 0.60 at nominal 250 Hz */
    } else {
        alpha = dt_s / (TB_DERIV_LPF_TAU_S + dt_s);
        alpha = clamp_d(alpha, 0.0, 1.0);
    }
    return prev_y + alpha * (x - prev_y);
}

void tb_set_as5600_eccentricity_cal(tb_ctrl_t *ctrl, uint8_t axis,
                                    double amp_sin_rad, double amp_cos_rad) {
    tb_as5600_state_t *st;
    if (ctrl == NULL || axis >= TB_NUM_JOINTS) return;
    if (!isfinite(amp_sin_rad) || !isfinite(amp_cos_rad)) return;
    st = &ctrl->enc[axis];
    st->ecc_sin_rad = amp_sin_rad;
    st->ecc_cos_rad = amp_cos_rad;
    if (st->initialized) {
        const double rad_per_cnt = (2.0 * TB_PI) / (double)TB_AS5600_CPR;
        double q_mod = (double)(st->prev_raw & 0x0FFFu) * rad_per_cnt;
        double ecc_corr = st->ecc_sin_rad * sin(q_mod) + st->ecc_cos_rad * cos(q_mod);
        st->angle_rad = st->raw_angle_rad - ecc_corr;
    }
}

void tb_as5600_update(tb_as5600_state_t *st, uint16_t raw12, double dt_s) {
    const double rad_per_cnt = (2.0 * TB_PI) / (double)TB_AS5600_CPR;
    const double tau_f = 0.015; /* 15 ms causal velocity filter from architecture.json */
    uint16_t masked = (uint16_t)(raw12 & 0x0FFFu);
    double q_mod = (double)masked * rad_per_cnt;
    double ecc_corr;
    double raw_angle;
    double new_angle;

    if (st == NULL) return;
    ecc_corr = st->ecc_sin_rad * sin(q_mod) + st->ecc_cos_rad * cos(q_mod);

    if (!st->initialized) {
        st->initialized = true;
        st->prev_raw = masked;
        st->total_counts = (int64_t)masked;
        raw_angle = (double)st->total_counts * rad_per_cnt;
        st->raw_angle_rad = raw_angle;
        st->angle_rad = raw_angle - ecc_corr;
        st->vel_rad_s = 0.0;
        return;
    }

    int32_t delta = (int32_t)masked - (int32_t)st->prev_raw;
    if (delta > (int32_t)(TB_AS5600_CPR / 2u)) {
        delta -= (int32_t)TB_AS5600_CPR;
    } else if (delta < -(int32_t)(TB_AS5600_CPR / 2u)) {
        delta += (int32_t)TB_AS5600_CPR;
    }
    st->prev_raw = masked;
    st->total_counts += (int64_t)delta;

    raw_angle = (double)st->total_counts * rad_per_cnt;
    st->raw_angle_rad = raw_angle;
    new_angle = raw_angle - ecc_corr;
    if (dt_s > 1e-6) {
        double raw_vel = (new_angle - st->angle_rad) / dt_s;
        double alpha = dt_s / (tau_f + dt_s);
        st->vel_rad_s += alpha * (raw_vel - st->vel_rad_s);
    }
    st->angle_rad = new_angle;
}

/* ============================================================================
 * 5. K-DOCK 24-Bin E24 Auto-ID Classifier (R_ref=22k, V<=2.40V, R_ON<=300)
 * ============================================================================ */

double tb_kdock_bin_resistance_ohm(uint8_t bin_1_to_24) {
    if (bin_1_to_24 < 1u || bin_1_to_24 > TB_NUM_RID_BINS) return 0.0;
    return k_e24_rid_bins_ohm[bin_1_to_24 - 1u];
}

void tb_kdock_bin_voltage_bounds(uint8_t bin_1_to_24, double *v_min, double *v_nom, double *v_max) {
    double r = tb_kdock_bin_resistance_ohm(bin_1_to_24);
    double r_lo = (1.0 - TB_KDOCK_RES_TOL) * r + TB_KDOCK_RON_MIN_OHM;
    double r_hi = (1.0 + TB_KDOCK_RES_TOL) * r + TB_KDOCK_RON_MAX_OHM;
    double ref_hi = (1.0 + TB_KDOCK_RES_TOL) * TB_KDOCK_RREF_OHM;
    double ref_lo = (1.0 - TB_KDOCK_RES_TOL) * TB_KDOCK_RREF_OHM;

    if (v_min != NULL) *v_min = TB_KDOCK_VCC_V * r_lo / (ref_hi + r_lo);
    if (v_nom != NULL) *v_nom = TB_KDOCK_VCC_V * (r + TB_KDOCK_RON_TYP_OHM) /
                                (TB_KDOCK_RREF_OHM + r + TB_KDOCK_RON_TYP_OHM);
    if (v_max != NULL) *v_max = TB_KDOCK_VCC_V * r_hi / (ref_lo + r_hi);
}

int8_t tb_kdock_classify_rid(double v_adc, int8_t prev_bin) {
    uint8_t i;
    if (v_adc < TB_KDOCK_SHORT_THRESH_V) return TB_KDOCK_BIN_SHORT;
    if (v_adc >= TB_KDOCK_OPEN_THRESH_V) return TB_KDOCK_BIN_OPEN;

    /* Hysteresis band: stay in prev_bin if within expanded midpoint decision window */
    if (prev_bin >= 1 && prev_bin <= (int8_t)TB_NUM_RID_BINS) {
        double v_lo_cur, v_hi_cur, lo_edge, hi_edge;
        tb_kdock_bin_voltage_bounds((uint8_t)prev_bin, &v_lo_cur, NULL, &v_hi_cur);
        if (prev_bin == 1) {
            lo_edge = TB_KDOCK_SHORT_THRESH_V;
        } else {
            double prev_max;
            tb_kdock_bin_voltage_bounds((uint8_t)(prev_bin - 1), NULL, NULL, &prev_max);
            lo_edge = 0.5 * (prev_max + v_lo_cur) - TB_KDOCK_HYST_V;
        }
        if (prev_bin == (int8_t)TB_NUM_RID_BINS) {
            hi_edge = TB_KDOCK_OPEN_THRESH_V;
        } else {
            double next_min;
            tb_kdock_bin_voltage_bounds((uint8_t)(prev_bin + 1), &next_min, NULL, NULL);
            hi_edge = 0.5 * (v_hi_cur + next_min) + TB_KDOCK_HYST_V;
        }
        if (v_adc >= lo_edge && v_adc <= hi_edge) {
            return prev_bin;
        }
    }

    /* Partition [SHORT .. OPEN] cleanly by exact midpoints between adjacent worst-case bands */
    for (i = 1u; i <= TB_NUM_RID_BINS; ++i) {
        double v_hi_i;
        double upper_edge;
        tb_kdock_bin_voltage_bounds(i, NULL, NULL, &v_hi_i);
        if (i == TB_NUM_RID_BINS) {
            upper_edge = TB_KDOCK_OPEN_THRESH_V;
        } else {
            double v_lo_next;
            tb_kdock_bin_voltage_bounds((uint8_t)(i + 1u), &v_lo_next, NULL, NULL);
            upper_edge = 0.5 * (v_hi_i + v_lo_next);
        }
        if (v_adc < upper_edge) {
            return (int8_t)i;
        }
    }
    return TB_KDOCK_BIN_OPEN;
}

/* ============================================================================
 * 6. Back-EMF Voltage Clamping & High-Side INA219 Per-Channel Current Split
 * ============================================================================ */

const tb_motor_model_t *tb_motor_model_get(tb_pwm_ch_t ch) {
    if ((uint8_t)ch >= TB_NUM_PWM_CHANNELS) return &k_motor_models[0];
    return &k_motor_models[ch];
}

double tb_back_emf_clamp_voltage(const tb_motor_model_t *m, double v_cmd, double omega_m, double vm_v) {
    double e_emf;
    double v_lo;
    double v_hi;
    if (m == NULL) return 0.0;
    if (vm_v <= 0.0) return 0.0;

    /* Enforce |(V_cmd - K_e * omega_m) / R_a| <= I_clamp deterministically */
    e_emf = m->k_e_v_per_rad_s * omega_m;
    v_lo = e_emf - m->i_clamp_a * m->r_arm_ohm;
    v_hi = e_emf + m->i_clamp_a * m->r_arm_ohm;

    if (v_lo < -vm_v) v_lo = -vm_v;
    if (v_hi >  vm_v) v_hi =  vm_v;
    if (v_lo >  vm_v) v_lo =  vm_v;
    if (v_hi < -vm_v) v_hi = -vm_v;

    return clamp_d(v_cmd, v_lo, v_hi);
}

void tb_ina219_split_pair(const tb_motor_model_t *ma, double va, double wa,
                          const tb_motor_model_t *mb, double vb, double wb,
                          double i_rail_meas_a, double *ia_hat, double *ib_hat) {
    double ia_mod = 0.0;
    double ib_mod = 0.0;
    double sum_mod;
    double i_pos = (i_rail_meas_a > 0.0) ? i_rail_meas_a : 0.0;

    if (ma != NULL && fabs(va) > 1e-4) {
        ia_mod = fabs(va - ma->k_e_v_per_rad_s * wa) / ma->r_arm_ohm;
    }
    if (mb != NULL && fabs(vb) > 1e-4) {
        ib_mod = fabs(vb - mb->k_e_v_per_rad_s * wb) / mb->r_arm_ohm;
    }

    sum_mod = ia_mod + ib_mod;
    if (sum_mod <= 1e-6) {
        /* Both channels idle (or coasting): split quiescent draw evenly */
        if (ia_hat != NULL) *ia_hat = 0.5 * i_pos;
        if (ib_hat != NULL) *ib_hat = 0.5 * i_pos;
        return;
    }
    /* When channel B is idle (ib_mod == 0, e.g., TSA active while J6 idle),
     * ia_hat receives 100% of INA219 rail current directly at 0.8 mA resolution! */
    if (ia_hat != NULL) *ia_hat = i_pos * (ia_mod / sum_mod);
    if (ib_hat != NULL) *ib_hat = i_pos * (ib_mod / sum_mod);
}

/* ============================================================================
 * 7. Hardware Output Application & Safety Lockout Helpers
 * ============================================================================ */

static void set_dir_bits(uint32_t *sr, uint32_t in1_bit, uint32_t in2_bit, double v_cmd) {
    *sr &= ~(in1_bit | in2_bit);
    if (v_cmd > 1e-3) {
        *sr |= in1_bit;
    } else if (v_cmd < -1e-3) {
        *sr |= in2_bit;
    }
    /* Zero => coast (0, 0); worm axes hold passively at 0.0 W */
}

static void apply_hardware_safe_off(tb_ctrl_t *ctrl) {
    uint8_t ch;
    ctrl->wdt_pin_state = false;
    ctrl->sr_noe_state  = true; /* Active-LOW /OE HIGH => all 74HC595 outputs Hi-Z */

    ctrl->shift_reg_shadow = TB_SR_BIT_LED_R; /* Red fault LED bit; STBY=0, 12V_SW=0, I2C_SEL=0, T3=0 */

    for (ch = 0u; ch < TB_NUM_PWM_CHANNELS; ++ch) {
        ctrl->ch_cmd_v[ch] = 0.0;
        ctrl->ch_pwm_duty[ch] = 0u;
        if (ctrl->hal.set_pwm != NULL) {
            ctrl->hal.set_pwm(ctrl->hal.ctx, ch, 0u);
        }
    }
    if (ctrl->hal.set_wdt_pin != NULL) {
        ctrl->hal.set_wdt_pin(ctrl->hal.ctx, false);
    }
    if (ctrl->hal.set_sr_noe != NULL) {
        ctrl->hal.set_sr_noe(ctrl->hal.ctx, true);
    }
    if (ctrl->hal.write_shift_regs != NULL) {
        ctrl->hal.write_shift_regs(ctrl->hal.ctx, ctrl->shift_reg_shadow);
    }

    /* Guarantee K-DOCK cold-switch & 74HC4053 immediately return to safe ADC1 state */
    if (ctrl->kdock.state == TB_KDOCK_ACTIVE_I2C || ctrl->kdock.state == TB_KDOCK_ACTIVE_RAMPING) {
        ctrl->kdock.state = TB_KDOCK_UNDOCKED;
    }
    ctrl->kdock.t3_touch_active = false;
    ctrl->tsa.enabled = false;
    ctrl->tsa.target_force_n = 0.0;
    ctrl->tsa.integral_err = 0.0;
    ctrl->tsa_stall_ticks = 0u;
    ctrl->j6_focus.active = false;
    ctrl->j6_focus.derr_filt = 0.0;
}

double tb_safety_tsa_max_force_n(const tb_ctrl_t *ctrl) {
    if (ctrl == NULL) return TB_TSA_COLLAB_MAX_FORCE_N;
    return (ctrl->safety_mode == TB_MODE_WORKSHOP) ? TB_TSA_WORKSHOP_MAX_FORCE_N : TB_TSA_COLLAB_MAX_FORCE_N;
}

double tb_safety_tcp_max_speed_m_s(const tb_ctrl_t *ctrl) {
    if (ctrl == NULL) return TB_TCP_SPEED_COLLAB_M_S;
    return (ctrl->safety_mode == TB_MODE_WORKSHOP) ? TB_TCP_SPEED_WORKSHOP_M_S : TB_TCP_SPEED_COLLAB_M_S;
}

tb_status_t tb_set_safety_mode(tb_ctrl_t *ctrl, tb_safety_mode_t mode) {
    if (ctrl == NULL) return TB_ERR_MALFORMED;
    if (mode != TB_MODE_COLLABORATIVE && mode != TB_MODE_WORKSHOP) {
        return TB_ERR_OUT_OF_RANGE;
    }
    ctrl->safety_mode = mode;
    if (mode == TB_MODE_COLLABORATIVE && ctrl->tsa.target_force_n > TB_TSA_COLLAB_MAX_FORCE_N) {
        ctrl->tsa.target_force_n = TB_TSA_COLLAB_MAX_FORCE_N;
    }
    return TB_STATUS_OK;
}

void tb_init(tb_ctrl_t *ctrl, const tb_hal_t *hal, tb_tier_t tier, uint8_t node_id, uint32_t boot_epoch) {
    if (ctrl == NULL) return;
    memset(ctrl, 0, sizeof(*ctrl));
    if (hal != NULL) {
        ctrl->hal = *hal;
    }
    ctrl->tier = tier;
    ctrl->safety_mode = TB_MODE_COLLABORATIVE; /* ISO/TS 15066 safe collaborative default */
    ctrl->node_id = node_id;
    ctrl->boot_epoch = (boot_epoch == 0u) ? 1u : boot_epoch;
    ctrl->stop_lockout = true;
    ctrl->fault_reason = TB_FAULT_BOOT_LOCKOUT;
    ctrl->kdock.state = TB_KDOCK_UNDOCKED;
    ctrl->kdock.passive_bin = TB_KDOCK_BIN_OPEN;
    ctrl->j6_focus.knob_pitch_nm_per_rev = TB_MICRO_KNOB_PITCH_NM_REV;
    if (ctrl->hal.millis != NULL) {
        uint32_t now = ctrl->hal.millis(ctrl->hal.ctx);
        ctrl->last_cmd_ms = now;
        ctrl->last_tick_ms = now;
    }
    tb_frame_parser_reset(&ctrl->parser);
    apply_hardware_safe_off(ctrl);
}

void tb_trip_estop(tb_ctrl_t *ctrl, tb_fault_t reason) {
    if (ctrl == NULL) return;
    ctrl->stop_lockout = true;
    ctrl->fault_reason = reason;
    apply_hardware_safe_off(ctrl);
}

tb_status_t tb_rearm(tb_ctrl_t *ctrl, uint32_t magic) {
    float v_estop_adc = 0.0f;
    double vm_v = 0.0;
    uint8_t i;

    if (ctrl == NULL) return TB_ERR_MALFORMED;
    if (magic != TB_REARM_MAGIC) return TB_ERR_PRECONDITION;

    /* Check post-relay / E-Stop hardware sense & SMPS UVLO if ADC available */
    if (ctrl->hal.read_adc_volts != NULL &&
        ctrl->hal.read_adc_volts(ctrl->hal.ctx, TB_ADC_ESTOP_SENSE, &v_estop_adc)) {
        vm_v = (double)v_estop_adc / TB_ESTOP_DIV_RATIO;
        ctrl->vm_motor_v = vm_v;
        ctrl->hw_estop_open = (vm_v < TB_ESTOP_VM_MIN_V);
        if (ctrl->hw_estop_open || vm_v < TB_UVLO_VM_MIN_V) {
            /* Hardware Cat-0 relay open OR SMPS brownout (< 9.8 V UVLO) — refuse rearm! */
            apply_hardware_safe_off(ctrl);
            return TB_ERR_PRECONDITION;
        }
    }

    /* Bumpless target synchronization & watchdog reset so arm never jerks upon re-arm */
    for (i = 0u; i < TB_NUM_JOINTS; ++i) {
        ctrl->q_target[i] = ctrl->q_meas[i];
        ctrl->q_target_prev[i] = ctrl->q_meas[i];
        ctrl->q_int_err[i] = 0.0;
        ctrl->enc_nack_cnt[i] = 0u;
        ctrl->enc_stall_ticks[i] = 0u;
        ctrl->enc_stall_ref_counts[i] = ctrl->enc[i].total_counts;
        ctrl->follow_err_ticks[i] = 0u;
        ctrl->err_min_abs[i] = 0.0;
        ctrl->qd_hat_prev[i] = 0.0;
        ctrl->d_filt[i] = 0.0;
    }
    for (i = 0u; i < TB_NUM_INA219; ++i) {
        ctrl->ina_nack_cnt[i] = 0u;
    }
    ctrl->uvlo_ticks = 0u;
    ctrl->tsa_stall_ticks = 0u;
    ctrl->tsa_stall_ref_pulses = ctrl->tsa.last_hall_pulses;
    ctrl->j6_focus.integral_err = 0.0;
    ctrl->j6_focus.derr_filt = 0.0;
    ctrl->tsa.integral_err = 0.0;

    ctrl->stop_lockout = false;
    ctrl->fault_reason = TB_FAULT_NONE;
    if (ctrl->hal.millis != NULL) {
        ctrl->last_cmd_ms = ctrl->hal.millis(ctrl->hal.ctx);
    }

    /* Safe bring-up order:
     * 1. Pre-load shift registers with TB_STBY=1, LED_G=1, LED_R=0, K-DOCK OFF/LOW
     * 2. Enable /OE (LOW)
     * 3. Assert GPIO2 SAFETY_WDT_EN (HIGH) */
    ctrl->shift_reg_shadow = TB_SR_BIT_TB_STBY | TB_SR_BIT_LED_G;
    if (ctrl->hal.write_shift_regs != NULL) {
        ctrl->hal.write_shift_regs(ctrl->hal.ctx, ctrl->shift_reg_shadow);
    }
    ctrl->sr_noe_state = false;
    if (ctrl->hal.set_sr_noe != NULL) {
        ctrl->hal.set_sr_noe(ctrl->hal.ctx, false);
    }
    ctrl->wdt_pin_state = true;
    if (ctrl->hal.set_wdt_pin != NULL) {
        ctrl->hal.set_wdt_pin(ctrl->hal.ctx, true);
    }
    return TB_STATUS_OK;
}

/* ============================================================================
 * 8. K-DOCK Cold-Switch & 74HC4053 Mode State Machine
 * ============================================================================ */

static void update_kdock_fsm(tb_ctrl_t *ctrl) {
    float v_mode_f = 3.3f;
    float v_rid_f  = 3.3f;
    double v_mode;
    double v_rid;

    if (ctrl->hal.read_adc_volts == NULL) return;

    /* In ACTIVE_I2C mode, 74HC4053 S=HIGH isolates Pins 3/4 from ADC1;
     * tool health is monitored via I2C probe on PCA9548A ch5. */
    if (ctrl->kdock.state == TB_KDOCK_ACTIVE_I2C) {
        if (ctrl->stop_lockout) {
            /* Drop I2C mux first, then 12V_SW (cold disconnect) */
            ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_I2C_SEL | TB_SR_BIT_KDOCK_12V_SW_EN);
            ctrl->kdock.state = TB_KDOCK_UNDOCKED;
            return;
        }
        if (ctrl->hal.kdock_i2c_probe != NULL) {
            uint8_t tid = 0u;
            if (!ctrl->hal.kdock_i2c_probe(ctrl->hal.ctx, &tid)) {
                /* Active tool disconnected: cold-switch OFF immediately within 1 tick */
                ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_I2C_SEL | TB_SR_BIT_KDOCK_12V_SW_EN);
                ctrl->kdock.active_tool_id = 0u;
                ctrl->kdock.passive_bin = TB_KDOCK_BIN_OPEN;
                ctrl->kdock.state = TB_KDOCK_UNDOCKED;
                if (ctrl->hal.write_shift_regs != NULL) {
                    ctrl->hal.write_shift_regs(ctrl->hal.ctx, ctrl->shift_reg_shadow);
                }
            } else {
                ctrl->kdock.active_tool_id = tid;
            }
        }
        return;
    }

    /* Otherwise 74HC4053 S=LOW: read Mode-Sense (GPIO39) & R_id (GPIO36) cleanly isolated */
    ctrl->shift_reg_shadow &= ~TB_SR_BIT_KDOCK_I2C_SEL;
    if (ctrl->hal.read_adc_volts(ctrl->hal.ctx, TB_ADC_KDOCK_MODE, &v_mode_f)) {
        ctrl->kdock.last_mode_v = (double)v_mode_f;
    }
    if (ctrl->hal.read_adc_volts(ctrl->hal.ctx, TB_ADC_KDOCK_RID, &v_rid_f)) {
        ctrl->kdock.last_rid_v = (double)v_rid_f;
    }
    v_mode = ctrl->kdock.last_mode_v;
    v_rid  = ctrl->kdock.last_rid_v;

    if (v_mode >= TB_KDOCK_MODE_OPEN_MIN_V) {
        /* Undocked: strictly 0 V / 0 A cold state */
        ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL | TB_SR_BIT_T3_TOUCH_EN);
        ctrl->kdock.state = TB_KDOCK_UNDOCKED;
        ctrl->kdock.passive_bin = TB_KDOCK_BIN_OPEN;
        ctrl->kdock.active_tool_id = 0u;
        ctrl->kdock.debounce_ticks = 0u;
        ctrl->kdock.ramp_ticks = 0u;
        return;
    }

    if (ctrl->kdock.state == TB_KDOCK_UNDOCKED || ctrl->kdock.state == TB_KDOCK_SWAPPING) {
        ctrl->kdock.state = TB_KDOCK_DEBOUNCING;
        ctrl->kdock.debounce_ticks = 1u;
        ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL);
        return;
    }

    if (ctrl->kdock.state == TB_KDOCK_DEBOUNCING) {
        if (++ctrl->kdock.debounce_ticks < 3u) return; /* 12 ms mechanical contact debounce */
        if (v_mode <= TB_KDOCK_MODE_PASSIVE_MAX_V) {
            ctrl->kdock.state = TB_KDOCK_PASSIVE_LOCKED;
            ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL);
            ctrl->kdock.passive_bin = tb_kdock_classify_rid(v_rid, TB_KDOCK_BIN_OPEN);
        } else if (v_mode >= TB_KDOCK_MODE_ACTIVE_MIN_V && v_mode <= TB_KDOCK_MODE_ACTIVE_MAX_V) {
            if (!ctrl->stop_lockout) {
                /* Active tool verified (~1.65 V): initiate 5 ms IRF9540N soft-start ramp! */
                ctrl->kdock.state = TB_KDOCK_ACTIVE_RAMPING;
                ctrl->kdock.ramp_ticks = 0u;
                ctrl->shift_reg_shadow |= TB_SR_BIT_KDOCK_12V_SW_EN;
                ctrl->shift_reg_shadow &= ~TB_SR_BIT_KDOCK_I2C_SEL;
            }
        } else {
            ctrl->kdock.debounce_ticks = 0u;
        }
        return;
    }

    if (ctrl->kdock.state == TB_KDOCK_PASSIVE_LOCKED) {
        ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL);
        if (v_mode > TB_KDOCK_MODE_PASSIVE_MAX_V) {
            ctrl->kdock.state = TB_KDOCK_DEBOUNCING;
            ctrl->kdock.debounce_ticks = 0u;
            return;
        }
        /* Only sample R_id when T3 capacitive touch GND FET is OFF */
        if (!ctrl->kdock.t3_touch_active) {
            ctrl->kdock.passive_bin = tb_kdock_classify_rid(v_rid, ctrl->kdock.passive_bin);
        }
        if (ctrl->kdock.t3_touch_active && ctrl->kdock.passive_bin == 3 && !ctrl->stop_lockout) {
            ctrl->shift_reg_shadow |= TB_SR_BIT_T3_TOUCH_EN;
        } else {
            ctrl->shift_reg_shadow &= ~TB_SR_BIT_T3_TOUCH_EN;
        }
        return;
    }

    if (ctrl->kdock.state == TB_KDOCK_ACTIVE_RAMPING) {
        if (ctrl->stop_lockout) {
            ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL);
            ctrl->kdock.state = TB_KDOCK_UNDOCKED;
            return;
        }
        /* Wait 3 ticks (12 ms > 5 ms IRF9540N ramp) before bridging 74HC4053 to PCA9548A ch5 */
        if (++ctrl->kdock.ramp_ticks >= 3u) {
            if (ctrl->hal.kdock_i2c_probe != NULL) {
                uint8_t tid = 0u;
                if (ctrl->hal.kdock_i2c_probe(ctrl->hal.ctx, &tid)) {
                    ctrl->shift_reg_shadow |= (TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL);
                    ctrl->kdock.state = TB_KDOCK_ACTIVE_I2C;
                    ctrl->kdock.active_tool_id = tid;
                } else {
                    /* Active tool vanished before/at ramp handoff: cold-kill 12V_SW immediately! */
                    ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_I2C_SEL | TB_SR_BIT_KDOCK_12V_SW_EN);
                    ctrl->kdock.active_tool_id = 0u;
                    ctrl->kdock.passive_bin = TB_KDOCK_BIN_OPEN;
                    ctrl->kdock.state = TB_KDOCK_UNDOCKED;
                    ctrl->kdock.ramp_ticks = 0u;
                    if (ctrl->hal.write_shift_regs != NULL) {
                        ctrl->hal.write_shift_regs(ctrl->hal.ctx, ctrl->shift_reg_shadow);
                    }
                }
            } else {
                ctrl->shift_reg_shadow |= (TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_KDOCK_I2C_SEL);
                ctrl->kdock.state = TB_KDOCK_ACTIVE_I2C;
            }
        }
    }
}

/* ============================================================================
 * 9. 250 Hz Zero-Oracle Control Loop (AS5600, Barrett-WAM, INA219, J6, TSA)
 * ============================================================================ */

void tb_j6_focus_enable(tb_ctrl_t *ctrl, double knob_pitch_nm_per_rev) {
    if (ctrl == NULL) return;
    ctrl->j6_focus.knob_pitch_nm_per_rev =
        (knob_pitch_nm_per_rev > 1000.0) ? knob_pitch_nm_per_rev : TB_MICRO_KNOB_PITCH_NM_REV;
    ctrl->j6_focus.z_origin_rad = ctrl->q_meas[5];
    ctrl->j6_focus.target_z_nm = 0.0;
    ctrl->j6_focus.meas_z_nm = 0.0;
    ctrl->j6_focus.integral_err = 0.0;
    ctrl->j6_focus.prev_err_rad = 0.0;
    ctrl->j6_focus.derr_filt = 0.0;
    ctrl->j6_focus.active = true;
}

void tb_j6_focus_set_target_nm(tb_ctrl_t *ctrl, double target_z_nm) {
    if (ctrl == NULL) return;
    ctrl->j6_focus.target_z_nm = target_z_nm;
    ctrl->j6_focus.active = true;
    ctrl->q_target[5] = ctrl->j6_focus.z_origin_rad +
                        (target_z_nm / ctrl->j6_focus.knob_pitch_nm_per_rev) * (2.0 * TB_PI);
}

static void read_sensors_250hz(tb_ctrl_t *ctrl, double dt_s) {
    uint8_t i;
    float estop_v = 0.0f;

    /* 1. Always-on 6x AS5600 absolute encoders (live even during E-Stop!) */
    if (ctrl->hal.read_as5600_raw != NULL) {
        for (i = 0u; i < TB_NUM_JOINTS; ++i) {
            uint16_t raw12 = 0u;
            if (ctrl->hal.read_as5600_raw(ctrl->hal.ctx, i, &raw12)) {
                tb_as5600_update(&ctrl->enc[i], raw12, dt_s);
                ctrl->enc_nack_cnt[i] = 0u;
            } else {
                if (ctrl->enc_nack_cnt[i] < 255u) {
                    ctrl->enc_nack_cnt[i]++;
                }
            }
        }
        /* Direct axes: J1(0), J2(1), J3(2), J6(5) */
        ctrl->q_meas[0] = ctrl->enc[0].angle_rad;
        ctrl->qd_hat[0] = ctrl->enc[0].vel_rad_s;
        ctrl->q_meas[1] = ctrl->enc[1].angle_rad;
        ctrl->qd_hat[1] = ctrl->enc[1].vel_rad_s;
        ctrl->q_meas[2] = ctrl->enc[2].angle_rad;
        ctrl->qd_hat[2] = ctrl->enc[2].vel_rad_s;
        /* Differential 1:1 wrist from solid lateral stubs qA (enc[3]) & qB (enc[4]) */
        ctrl->q_meas[3] = 0.5 * (ctrl->enc[3].angle_rad + ctrl->enc[4].angle_rad);
        ctrl->qd_hat[3] = 0.5 * (ctrl->enc[3].vel_rad_s + ctrl->enc[4].vel_rad_s);
        ctrl->q_meas[4] = 0.5 * (ctrl->enc[3].angle_rad - ctrl->enc[4].angle_rad);
        ctrl->qd_hat[4] = 0.5 * (ctrl->enc[3].vel_rad_s - ctrl->enc[4].vel_rad_s);
        ctrl->q_meas[5] = ctrl->enc[5].angle_rad;
        ctrl->qd_hat[5] = ctrl->enc[5].vel_rad_s;
    }

    if (ctrl->j6_focus.active) {
        ctrl->j6_focus.meas_z_nm =
            ((ctrl->q_meas[5] - ctrl->j6_focus.z_origin_rad) / (2.0 * TB_PI)) *
            ctrl->j6_focus.knob_pitch_nm_per_rev;
    }

    /* 2. Always-on 3x High-Side INA219 rails (VM1 0x40, VM2 0x41, VM3 0x44) */
    if (ctrl->hal.read_ina219_mA != NULL) {
        for (i = 0u; i < TB_NUM_INA219; ++i) {
            float cur = 0.0f, vbus = 0.0f;
            if (ctrl->hal.read_ina219_mA(ctrl->hal.ctx, i, &cur, &vbus)) {
                ctrl->ina_rail_a[i] = (double)cur;
                ctrl->ina_bus_v[i]  = (double)vbus;
                ctrl->ina_nack_cnt[i] = 0u;
            } else {
                if (ctrl->ina_nack_cnt[i] < 255u) {
                    ctrl->ina_nack_cnt[i]++;
                }
            }
        }
    }

    /* 3. Hardware IEC Cat-0 E-stop post-relay VM_MOTOR sense (GPIO34) */
    if (ctrl->hal.read_adc_volts != NULL &&
        ctrl->hal.read_adc_volts(ctrl->hal.ctx, TB_ADC_ESTOP_SENSE, &estop_v)) {
        ctrl->vm_motor_v = (double)estop_v / TB_ESTOP_DIV_RATIO;
        ctrl->hw_estop_open = (ctrl->vm_motor_v < TB_ESTOP_VM_MIN_V);
    } else {
        ctrl->vm_motor_v = TB_VM_NOMINAL_V;
        ctrl->hw_estop_open = false;
    }

    /* 4. Forearm P2_TSA_BOOSTER A3144E Hall stroke estimator (4 pulses / spool rev) */
    if (ctrl->hal.read_tsa_hall_pulses != NULL) {
        uint32_t pulses = ctrl->hal.read_tsa_hall_pulses(ctrl->hal.ctx);
        double theta = (2.0 * TB_PI / (double)TB_TSA_HALL_PULSES_PER_REV) * (double)pulses;
        double tr = theta * TB_TSA_REFF_MM;
        double l0_sq = TB_TSA_L0_MM * TB_TSA_L0_MM;
        double under = l0_sq - tr * tr;
        ctrl->tsa.last_hall_pulses = pulses;
        if (under > 1.0) {
            ctrl->tsa.stroke_mm = TB_TSA_L0_MM - sqrt(under);
        } else {
            ctrl->tsa.stroke_mm = TB_TSA_MAX_STROKE_MM;
        }
    }
}

static void update_current_observers(tb_ctrl_t *ctrl, double dt_s) {
    double qd2345[4] = { ctrl->qd_hat[1], ctrl->qd_hat[2], ctrl->qd_hat[3], ctrl->qd_hat[4] };
    double omega_cap[4];
    double alpha_rms = dt_s / (1.0 + dt_s); /* 1.0 s thermal RMS window */
    uint8_t ch;

    tb_barrett_wam_forward(ctrl->tier, qd2345, omega_cap);

    /* Split INA219 #1 (VM1: J2 + J3); fall back to back-EMF estimate if INA219 NACKs */
    if (ctrl->ina_nack_cnt[0] == 0u) {
        tb_ina219_split_pair(&k_motor_models[TB_PWM_J2], ctrl->ch_cmd_v[TB_PWM_J2], omega_cap[0],
                             &k_motor_models[TB_PWM_J3], ctrl->ch_cmd_v[TB_PWM_J3], omega_cap[1],
                             ctrl->ina_rail_a[0],
                             &ctrl->ch_current_est_a[TB_PWM_J2],
                             &ctrl->ch_current_est_a[TB_PWM_J3]);
    } else {
        ctrl->ch_current_est_a[TB_PWM_J2] =
            fabs(ctrl->ch_cmd_v[TB_PWM_J2] - k_motor_models[TB_PWM_J2].k_e_v_per_rad_s * omega_cap[0]) /
            k_motor_models[TB_PWM_J2].r_arm_ohm;
        ctrl->ch_current_est_a[TB_PWM_J3] =
            fabs(ctrl->ch_cmd_v[TB_PWM_J3] - k_motor_models[TB_PWM_J3].k_e_v_per_rad_s * omega_cap[1]) /
            k_motor_models[TB_PWM_J3].r_arm_ohm;
    }

    /* Split INA219 #2 (VM2: J4A + J4B); fall back to back-EMF estimate if INA219 NACKs */
    if (ctrl->ina_nack_cnt[1] == 0u) {
        tb_ina219_split_pair(&k_motor_models[TB_PWM_J4A], ctrl->ch_cmd_v[TB_PWM_J4A], omega_cap[2],
                             &k_motor_models[TB_PWM_J4B], ctrl->ch_cmd_v[TB_PWM_J4B], omega_cap[3],
                             ctrl->ina_rail_a[1],
                             &ctrl->ch_current_est_a[TB_PWM_J4A],
                             &ctrl->ch_current_est_a[TB_PWM_J4B]);
    } else {
        ctrl->ch_current_est_a[TB_PWM_J4A] =
            fabs(ctrl->ch_cmd_v[TB_PWM_J4A] - k_motor_models[TB_PWM_J4A].k_e_v_per_rad_s * omega_cap[2]) /
            k_motor_models[TB_PWM_J4A].r_arm_ohm;
        ctrl->ch_current_est_a[TB_PWM_J4B] =
            fabs(ctrl->ch_cmd_v[TB_PWM_J4B] - k_motor_models[TB_PWM_J4B].k_e_v_per_rad_s * omega_cap[3]) /
            k_motor_models[TB_PWM_J4B].r_arm_ohm;
    }

    /* Split INA219 #3 (VM3: P2 TSA + Local L3 J6); fall back to back-EMF estimate if NACKs */
    if (ctrl->ina_nack_cnt[2] == 0u) {
        tb_ina219_split_pair(&k_motor_models[TB_PWM_TSA], ctrl->ch_cmd_v[TB_PWM_TSA], 0.0,
                             &k_motor_models[TB_PWM_J6],  ctrl->ch_cmd_v[TB_PWM_J6],  4.0 * ctrl->qd_hat[5],
                             ctrl->ina_rail_a[2],
                             &ctrl->ch_current_est_a[TB_PWM_TSA],
                             &ctrl->ch_current_est_a[TB_PWM_J6]);
    } else {
        ctrl->ch_current_est_a[TB_PWM_TSA] =
            fabs(ctrl->ch_cmd_v[TB_PWM_TSA]) / k_motor_models[TB_PWM_TSA].r_arm_ohm;
        ctrl->ch_current_est_a[TB_PWM_J6] =
            fabs(ctrl->ch_cmd_v[TB_PWM_J6] - k_motor_models[TB_PWM_J6].k_e_v_per_rad_s * (4.0 * ctrl->qd_hat[5])) /
            k_motor_models[TB_PWM_J6].r_arm_ohm;
    }

    /* VM4 (J1 + AUX): NO physical shunt — deterministic back-EMF model estimate */
    ctrl->ch_current_est_a[TB_PWM_J1] =
        fabs(ctrl->ch_cmd_v[TB_PWM_J1] - k_motor_models[TB_PWM_J1].k_e_v_per_rad_s * (7.5 * ctrl->qd_hat[0])) /
        k_motor_models[TB_PWM_J1].r_arm_ohm;
    ctrl->ch_current_est_a[TB_PWM_AUX] =
        fabs(ctrl->ch_cmd_v[TB_PWM_AUX]) / k_motor_models[TB_PWM_AUX].r_arm_ohm;

    /* Update per-channel thermal RMS^2 trackers */
    for (ch = 0u; ch < TB_NUM_PWM_CHANNELS; ++ch) {
        double ic = ctrl->ch_current_est_a[ch];
        ctrl->ch_rms_sq_a2[ch] += alpha_rms * (ic * ic - ctrl->ch_rms_sq_a2[ch]);
    }
}

static double apply_rms_thermal_clamp(tb_ctrl_t *ctrl, tb_pwm_ch_t ch, double v_cmd, double omega_m, double vm_v) {
    const tb_motor_model_t *m = &k_motor_models[ch];
    double v_clamped = tb_back_emf_clamp_voltage(m, v_cmd, omega_m, vm_v);
    double i_rms = sqrt(ctrl->ch_rms_sq_a2[ch]);

    /* Smooth thermal derating if exponential RMS approaches/exceeds I_clamp (1.0 A on J2-J5) */
    if (i_rms > m->i_clamp_a && i_rms > 1e-6) {
        double scale = m->i_clamp_a / i_rms;
        v_clamped *= scale;
    }
    return v_clamped;
}

void tb_tick_250hz(tb_ctrl_t *ctrl) {
    uint32_t now_ms = 0u;
    double dt_s = TB_CONTROL_DT_S;
    double vm_v;
    uint8_t ch;

    if (ctrl == NULL) return;
    if (ctrl->hal.millis != NULL) {
        now_ms = ctrl->hal.millis(ctrl->hal.ctx);
        if (ctrl->tick_count > 0u && now_ms > ctrl->last_tick_ms) {
            uint32_t dms = now_ms - ctrl->last_tick_ms;
            if (dms <= 50u) dt_s = (double)dms * 1e-3;
        }
        ctrl->last_tick_ms = now_ms;
    }
    ctrl->tick_count++;

    /* Always read sensors & K-DOCK even in stopLockout (always-on logic telemetry!) */
    read_sensors_250hz(ctrl, dt_s);
    update_current_observers(ctrl, dt_s);
    update_kdock_fsm(ctrl);

    /* Hardware IEC Cat-0 E-Stop check (VM_MOTOR < 8.0 V) */
    if (!ctrl->stop_lockout && ctrl->hw_estop_open) {
        tb_trip_estop(ctrl, TB_FAULT_HW_ESTOP);
        return;
    }

    /* SMPS Under-Voltage Lockout (UVLO < 9.8 V on VM_MOTOR or active INA219 rails) */
    if (!ctrl->stop_lockout) {
        bool undervolt = (ctrl->vm_motor_v < TB_UVLO_VM_MIN_V);
        if (ctrl->hal.read_ina219_mA != NULL) {
            uint8_t k;
            for (k = 0u; k < TB_NUM_INA219; ++k) {
                if (ctrl->ina_nack_cnt[k] == 0u &&
                    ctrl->ina_bus_v[k] > 0.1 &&
                    ctrl->ina_bus_v[k] < TB_UVLO_VM_MIN_V) {
                    undervolt = true;
                }
            }
        }
        if (undervolt) {
            if (++ctrl->uvlo_ticks >= TB_UVLO_TRIP_TICKS) {
                tb_trip_estop(ctrl, TB_FAULT_UVLO);
                return;
            }
        } else {
            ctrl->uvlo_ticks = 0u;
        }
    }

    /* I2C Sensor Loss Watchdog (AS5600 encoders & 3x INA219 high-side shunts) */
    if (!ctrl->stop_lockout) {
        uint8_t k;
        for (k = 0u; k < TB_NUM_JOINTS; ++k) {
            if (ctrl->enc_nack_cnt[k] >= TB_I2C_NACK_TRIP_TICKS) {
                tb_trip_estop(ctrl, TB_FAULT_SENSOR_LOSS);
                return;
            }
        }
        for (k = 0u; k < TB_NUM_INA219; ++k) {
            if (ctrl->ina_nack_cnt[k] >= TB_I2C_NACK_TRIP_TICKS) {
                tb_trip_estop(ctrl, TB_FAULT_SENSOR_LOSS);
                return;
            }
        }
    }

    /* Encoder Stall / Frozen-Sensor & Following-Error / Tendon-Snap Watchdogs */
    if (!ctrl->stop_lockout && ctrl->hal.read_as5600_raw != NULL) {
        double v_axis[TB_NUM_JOINTS];
        double err_axis[TB_NUM_JOINTS];
        double v_joint[TB_NUM_JOINTS];
        uint8_t k;

        /* Account for any external target changes so err_min_abs never false-trips */
        for (k = 0u; k < TB_NUM_JOINTS; ++k) {
            double dq_tgt = fabs(ctrl->q_target[k] - ctrl->q_target_prev[k]);
            if (dq_tgt > 1e-9) {
                ctrl->err_min_abs[k] += dq_tgt;
                ctrl->q_target_prev[k] = ctrl->q_target[k];
            }
        }

        /* 1. Per-encoder stall / frozen AS5600 watchdog */
        v_axis[0] = ctrl->ch_cmd_v[TB_PWM_J1];
        v_axis[1] = ctrl->ch_cmd_v[TB_PWM_J2];
        v_axis[2] = ctrl->ch_cmd_v[TB_PWM_J3];
        v_axis[3] = ctrl->ch_cmd_v[TB_PWM_J4A];
        v_axis[4] = ctrl->ch_cmd_v[TB_PWM_J4B];
        v_axis[5] = ctrl->ch_cmd_v[TB_PWM_J6];

        err_axis[0] = ctrl->q_target[0] - ctrl->q_meas[0];
        err_axis[1] = ctrl->q_target[1] - ctrl->q_meas[1];
        err_axis[2] = ctrl->q_target[2] - ctrl->q_meas[2];
        err_axis[3] = (ctrl->q_target[3] + ctrl->q_target[4]) - (ctrl->q_meas[3] + ctrl->q_meas[4]);
        err_axis[4] = (ctrl->q_target[3] - ctrl->q_target[4]) - (ctrl->q_meas[3] - ctrl->q_meas[4]);
        err_axis[5] = ctrl->q_target[5] - ctrl->q_meas[5];

        for (k = 0u; k < TB_NUM_JOINTS; ++k) {
            int64_t dc = ctrl->enc[k].total_counts - ctrl->enc_stall_ref_counts[k];
            if (dc < 0) dc = -dc;
            if (fabs(v_axis[k]) >= TB_ENC_STALL_V_MIN &&
                fabs(err_axis[k]) >= TB_ENC_STALL_ERR_MIN_RAD &&
                dc <= 1) {
                if (++ctrl->enc_stall_ticks[k] >= TB_ENC_STALL_TRIP_TICKS) {
                    tb_trip_estop(ctrl, TB_FAULT_ENCODER_STALL);
                    return;
                }
            } else {
                ctrl->enc_stall_ticks[k] = 0u;
                ctrl->enc_stall_ref_counts[k] = ctrl->enc[k].total_counts;
            }
        }

        /* 2. Per-joint following-error / tendon-snap collapse detector */
        v_joint[0] = ctrl->ch_cmd_v[TB_PWM_J1];
        v_joint[1] = ctrl->ch_cmd_v[TB_PWM_J2];
        v_joint[2] = ctrl->ch_cmd_v[TB_PWM_J3];
        v_joint[3] = 0.5 * (ctrl->ch_cmd_v[TB_PWM_J4A] + ctrl->ch_cmd_v[TB_PWM_J4B]);
        v_joint[4] = 0.5 * (ctrl->ch_cmd_v[TB_PWM_J4A] - ctrl->ch_cmd_v[TB_PWM_J4B]);
        v_joint[5] = ctrl->ch_cmd_v[TB_PWM_J6];

        for (k = 0u; k < TB_NUM_JOINTS; ++k) {
            double err = ctrl->q_target[k] - ctrl->q_meas[k];
            double abs_err = fabs(err);
            double abs_qd = fabs(ctrl->qd_hat[k]);
            bool opp_dir;
            bool not_braking;
            bool opp_collapse;
            bool runaway_div;

            /* Only tighten baseline error when not flying through target at high speed */
            if (abs_err < ctrl->err_min_abs[k] && abs_qd < 0.30) {
                ctrl->err_min_abs[k] = abs_err;
            }
            opp_dir = (fabs(v_joint[k]) >= TB_FOLLOW_V_MIN) &&
                      (v_joint[k] * err > 0.0) &&
                      (abs_err >= TB_FOLLOW_ERR_MIN_RAD) &&
                      (v_joint[k] * ctrl->qd_hat[k] < 0.0) &&
                      (abs_qd >= TB_FOLLOW_OPP_VEL_RAD_S);
            /* Distinguish active braking during normal step overshoot (rapidly decelerating)
             * from genuine tendon-snap / gravity collapse (accelerating or sustained fall) */
            not_braking = (abs_qd >= fabs(ctrl->qd_hat_prev[k]) - 0.015);
            opp_collapse = opp_dir && not_braking;
            runaway_div = (abs_err > ctrl->err_min_abs[k] + TB_FOLLOW_DIV_GROWTH_RAD) &&
                          (fabs(v_joint[k]) >= TB_FOLLOW_V_MIN) &&
                          (v_joint[k] * err > 0.0) &&
                          (v_joint[k] * ctrl->qd_hat[k] <= 0.0);
            ctrl->qd_hat_prev[k] = ctrl->qd_hat[k];

            if (opp_collapse || runaway_div) {
                if (++ctrl->follow_err_ticks[k] >= TB_FOLLOW_TRIP_TICKS) {
                    tb_trip_estop(ctrl, TB_FAULT_FOLLOWING_ERROR);
                    return;
                }
            } else if (ctrl->follow_err_ticks[k] > 0u) {
                ctrl->follow_err_ticks[k]--;
            }
        }
    }

    /* A3144E TSA Hall-Pulse Progression Watchdog (direct open-circuit/dead-TSA detection;
     * immune to shared INA219 #3 VM3 = I_TSA + I_J6 masking) */
    if (!ctrl->stop_lockout && ctrl->hal.read_tsa_hall_pulses != NULL) {
        uint32_t cur_pulses = ctrl->tsa.last_hall_pulses;
        uint32_t dp = (cur_pulses >= ctrl->tsa_stall_ref_pulses)
                          ? (cur_pulses - ctrl->tsa_stall_ref_pulses)
                          : (ctrl->tsa_stall_ref_pulses - cur_pulses);
        if (fabs(ctrl->ch_cmd_v[TB_PWM_TSA]) >= TB_TSA_STALL_V_MIN &&
            dp < TB_TSA_STALL_MIN_PULSES) {
            if (++ctrl->tsa_stall_ticks >= TB_TSA_STALL_TRIP_TICKS) {
                tb_trip_estop(ctrl, TB_FAULT_TSA_STALL);
                return;
            }
        } else {
            ctrl->tsa_stall_ticks = 0u;
            ctrl->tsa_stall_ref_pulses = cur_pulses;
        }
    }

    /* 150 ms Deadman Watchdog check */
    if (!ctrl->stop_lockout && ctrl->hal.millis != NULL) {
        if ((uint32_t)(now_ms - ctrl->last_cmd_ms) >= TB_DEADMAN_TIMEOUT_MS) {
            tb_trip_estop(ctrl, TB_FAULT_DEADMAN_TIMEOUT);
            return;
        }
    }

    if (ctrl->stop_lockout) {
        apply_hardware_safe_off(ctrl);
        return;
    }

    vm_v = (ctrl->vm_motor_v >= TB_ESTOP_VM_MIN_V) ? ctrl->vm_motor_v : TB_VM_NOMINAL_V;

    /* ---- 1. Zero-Oracle Arm Position PID + Analytic Self-Weight Feedforward ---- */
    double tau_g[TB_NUM_JOINTS];
    double tau_q2345[4];
    double tau_cap[4];
    double qd2345[4] = { ctrl->qd_hat[1], ctrl->qd_hat[2], ctrl->qd_hat[3], ctrl->qd_hat[4] };
    double omega_cap[4];
    static const double k_kp[TB_NUM_JOINTS] = {  8.0, 32.0, 24.0, 12.0,  8.0, 4.5 };
    static const double k_ki[TB_NUM_JOINTS] = {  1.0, 10.0,  7.0,  3.5,  2.0, 1.5 };
    static const double k_kd[TB_NUM_JOINTS] = { 0.65,  1.6,  1.4, 0.50, 0.50, 0.12 };
    double v_tcp_est;
    double v_tcp_lim;
    double speed_scale;
    uint8_t j;

    /* Update 60 Hz low-pass derivative filter (alpha_d = 0.60 @ 250 Hz) on all 6 axes
     * to avoid exciting the 222.7 Hz unloaded L1 structural bending mode */
    for (j = 0u; j < TB_NUM_JOINTS; ++j) {
        ctrl->d_filt[j] = tb_lpf_60hz_step(ctrl->d_filt[j], ctrl->qd_hat[j], dt_s);
    }

    /* ISO/TS 15066 exact 3D Cartesian TCP speed governor (<= 0.25 m/s Collab, <= 0.65 m/s Workshop)
     * computed from exact forward-kinematics Jacobian (L1=205, L2=205, L3=90 mm) on 60 Hz LPF d_filt */
    {
        double c2   = cos(ctrl->q_meas[1]);
        double s2   = sin(ctrl->q_meas[1]);
        double c23  = cos(ctrl->q_meas[1] + ctrl->q_meas[2]);
        double s23  = sin(ctrl->q_meas[1] + ctrl->q_meas[2]);
        double c234 = cos(ctrl->q_meas[1] + ctrl->q_meas[2] + ctrl->q_meas[3]);
        double s234 = sin(ctrl->q_meas[1] + ctrl->q_meas[2] + ctrl->q_meas[3]);
        double r_xy = 0.205 * c2 + 0.205 * c23 + 0.090 * c234;
        double w2   = ctrl->d_filt[1];
        double w23  = w2 + ctrl->d_filt[2];
        double w234 = w23 + ctrl->d_filt[3];
        double v_r   = -(0.205 * s2 * w2 + 0.205 * s23 * w23 + 0.090 * s234 * w234);
        double v_z   =  (0.205 * c2 * w2 + 0.205 * c23 * w23 + 0.090 * c234 * w234);
        double v_lat = r_xy * ctrl->d_filt[0] + 0.090 * ctrl->d_filt[4];
        v_tcp_est = sqrt(v_r * v_r + v_z * v_z + v_lat * v_lat);
    }
    ctrl->tcp_speed_est_m_s = v_tcp_est;
    v_tcp_lim = tb_safety_tcp_max_speed_m_s(ctrl);
    speed_scale = 1.0;
    if (v_tcp_est > 0.85 * v_tcp_lim) {
        speed_scale = clamp_d((v_tcp_lim - v_tcp_est) / (0.15 * v_tcp_lim), 0.0, 1.0);
    }

    tb_gravity_self_weight_nm(ctrl->q_meas, tau_g);
    tb_barrett_wam_forward(ctrl->tier, qd2345, omega_cap);

    for (j = 0u; j < 5u; ++j) {
        double err = ctrl->q_target[j] - ctrl->q_meas[j];
        /* Anti-windup: pause positive integral growth while ISO 15066 speed governor actively clips */
        if (speed_scale >= 0.99 || (err * ctrl->q_int_err[j] < 0.0)) {
            ctrl->q_int_err[j] = clamp_d(ctrl->q_int_err[j] + err * dt_s, -1.5, 1.5);
        }
    }

    /* J1 Base Yaw (VM4: back-EMF clamped <= 0.8 A, NO INA219 shunt; ISO 15066 speed governed) */
    {
        const tb_motor_model_t *m1 = &k_motor_models[TB_PWM_J1];
        double e1 = ctrl->q_target[0] - ctrl->q_meas[0];
        double qd1_lim = (ctrl->safety_mode == TB_MODE_WORKSHOP) ? 0.85 : 0.36;
        double tau_j1 = k_kp[0] * e1 + k_ki[0] * ctrl->q_int_err[0];
        if (tau_j1 * ctrl->d_filt[0] > 0.0) {
            tau_j1 *= speed_scale;
        }
        tau_j1 -= k_kd[0] * ctrl->d_filt[0];
        double tau_m1 = tau_j1 / (7.5 * 0.90);
        double om1 = 7.5 * ctrl->qd_hat[0];
        double v1 = (tau_m1 / m1->k_t_nm_per_a) * m1->r_arm_ohm + m1->k_e_v_per_rad_s * om1;
        /* Cap steady-state J1 back-EMF voltage in Collaborative mode so 0.50 m * |qd1| <= 0.25 m/s */
        double v1_speed_cap = m1->k_e_v_per_rad_s * (7.5 * qd1_lim) + 0.15 * m1->r_arm_ohm;
        if (ctrl->safety_mode == TB_MODE_COLLABORATIVE && fabs(v1) > v1_speed_cap) {
            /* Anti-windup: unwind integrator when speed cap saturates J1 voltage */
            if (e1 * v1 > 0.0) {
                ctrl->q_int_err[0] = clamp_d(ctrl->q_int_err[0] - e1 * dt_s, -1.5, 1.5);
            }
            v1 = clamp_d(v1, -v1_speed_cap, v1_speed_cap);
        }
        ctrl->ch_cmd_v[TB_PWM_J1] = apply_rms_thermal_clamp(ctrl, TB_PWM_J1, v1, om1, vm_v);
    }

    /* J2, J3, J4 Pitch, J5 Yaw -> Exact 4x4 Barrett-WAM Torque Decoupling */
    for (j = 0u; j < 4u; ++j) {
        uint8_t idx = (uint8_t)(j + 1u);
        double err = ctrl->q_target[idx] - ctrl->q_meas[idx];
        double motion_tau = k_kp[idx] * err + k_ki[idx] * ctrl->q_int_err[idx];
        /* Preserve gravity feedforward tau_g unconditionally while governing acceleration speed */
        if (motion_tau * ctrl->d_filt[idx] > 0.0) {
            motion_tau *= speed_scale;
        }
        tau_q2345[j] = tau_g[idx] + motion_tau - k_kd[idx] * ctrl->d_filt[idx];
    }
    tb_barrett_wam_torque_decouple(ctrl->tier, tau_q2345, tau_cap);

    {
        static const double eta_cap[4] = { 0.90, 0.88, 0.84, 0.84 };
        static const tb_pwm_ch_t ch_map[4] = { TB_PWM_J2, TB_PWM_J3, TB_PWM_J4A, TB_PWM_J4B };
        static const uint8_t ina_map[4] = { 0u, 0u, 1u, 1u };
        for (j = 0u; j < 4u; ++j) {
            const tb_motor_model_t *m = &k_motor_models[ch_map[j]];
            double tau_m = tau_cap[j] / eta_cap[j];
            /* If high-side INA219 on this rail NACKed, use conservative omega=0 back-EMF clamp
             * so even an instantaneous mechanical jam never exceeds I_clamp before SENSOR_LOSS trips! */
            double om_clamp = (ctrl->ina_nack_cnt[ina_map[j]] > 0u) ? 0.0 : omega_cap[j];
            double v_cmd = (tau_m / m->k_t_nm_per_a) * m->r_arm_ohm + m->k_e_v_per_rad_s * om_clamp;
            ctrl->ch_cmd_v[ch_map[j]] = apply_rms_thermal_clamp(ctrl, ch_map[j], v_cmd, om_clamp, vm_v);
        }
    }

    /* ---- 2. Local L3 J6 Sub-50 nm Optical Fine-Focus PID (0.000 Nm Bowden Drag) ---- */
    {
        const tb_motor_model_t *m6 = &k_motor_models[TB_PWM_J6];
        double err6 = ctrl->q_target[5] - ctrl->q_meas[5];
        double om6 = 4.0 * ctrl->qd_hat[5];
        double v6;

        if (ctrl->j6_focus.active) {
            /* Sub-50 nm precision optical fine-focus PID on 4:1 open-air capstan + 60 Hz LPF derivative */
            double raw_derr = (err6 - ctrl->j6_focus.prev_err_rad) / dt_s;
            double half_lsb_rad = TB_PI / (double)TB_AS5600_CPR; /* 24.41 nm on 200 um/rev knob */
            ctrl->j6_focus.prev_err_rad = err6;
            ctrl->j6_focus.derr_filt = tb_lpf_60hz_step(ctrl->j6_focus.derr_filt, raw_derr, dt_s);
            if (fabs(err6) <= 0.5 * half_lsb_rad) {
                /* Seated inside sub-1-count optical lock band */
                v6 = 0.0;
            } else {
                ctrl->j6_focus.integral_err =
                    clamp_d(ctrl->j6_focus.integral_err + err6 * dt_s, -0.8, 0.8);
                double tau_j6 = 28.0 * err6 + 120.0 * ctrl->j6_focus.integral_err + 0.35 * ctrl->j6_focus.derr_filt;
                double tau_m6 = tau_j6 / (4.0 * 0.92);
                v6 = (tau_m6 / m6->k_t_nm_per_a) * m6->r_arm_ohm + m6->k_e_v_per_rad_s * om6;
            }
        } else {
            ctrl->q_int_err[5] = clamp_d(ctrl->q_int_err[5] + err6 * dt_s, -0.4, 0.4);
            double tau_j6 = k_kp[5] * err6 + k_ki[5] * ctrl->q_int_err[5] - k_kd[5] * ctrl->d_filt[5];
            double tau_m6 = tau_j6 / (4.0 * 0.92);
            v6 = (tau_m6 / m6->k_t_nm_per_a) * m6->r_arm_ohm + m6->k_e_v_per_rad_s * om6;
        }
        ctrl->ch_cmd_v[TB_PWM_J6] = apply_rms_thermal_clamp(ctrl, TB_PWM_J6, v6, om6, vm_v);
    }

    /* ---- 3. Forearm P2_TSA_BOOSTER Closed-Loop Force Controller (Hall + INA219 #3) ---- */
    {
        const tb_motor_model_t *mt = &k_motor_models[TB_PWM_TSA];
        const double i0_tsa = 0.06; /* N20 600 RPM no-load current (architecture.json) */
        const uint32_t slack_min_pulses = 5u * TB_TSA_HALL_PULSES_PER_REV; /* 5.0 spool revs */
        double tsa_force_limit = tb_safety_tsa_max_force_n(ctrl);
        double tsa_target_eff;
        double i_tsa = ctrl->ch_current_est_a[TB_PWM_TSA];
        double i_net = (i_tsa > i0_tsa) ? (i_tsa - i0_tsa) : 0.0;
        double tau_tsa_nm = mt->k_t_nm_per_a * i_net;
        double eff_pulses = (double)(ctrl->tsa.last_hall_pulses > 0u ? ctrl->tsa.last_hall_pulses : 1u);
        double theta = (2.0 * TB_PI / (double)TB_TSA_HALL_PULSES_PER_REV) * eff_pulses;
        double tr = theta * TB_TSA_REFF_MM;
        double l_cur = sqrt(fmax(1.0, TB_TSA_L0_MM * TB_TSA_L0_MM - tr * tr));

        /* Enforce ISO/TS 15066 mode force clamp unconditionally (<= 15 N Collab, <= 50 N Workshop) */
        tsa_target_eff = clamp_d(ctrl->tsa.target_force_n, 0.0, tsa_force_limit);
        if (ctrl->tsa.target_force_n > tsa_force_limit) {
            ctrl->tsa.target_force_n = tsa_target_eff;
        }

        /* Below 5 spool revolutions (<0.49 mm stroke), string is in slack pre-windup where
         * 1/theta diverges; zero est_force_n to avoid bogus >100 N singularity lockup. */
        if (ctrl->tsa.last_hall_pulses < slack_min_pulses) {
            ctrl->tsa.est_force_n = 0.0;
        } else {
            /* F = eta * tau * L_cur / (theta * r_eff^2); units: tau[N*m] * 1000 [mm/m] / mm = N */
            ctrl->tsa.est_force_n = TB_TSA_ETA * (tau_tsa_nm * 1000.0) * l_cur /
                                    (theta * TB_TSA_REFF_MM * TB_TSA_REFF_MM);
        }

        double vt = 0.0;
        if (ctrl->tsa.enabled && tsa_target_eff > 0.1) {
            if (ctrl->tsa.stroke_mm >= TB_TSA_MAX_STROKE_MM) {
                vt = 0.0; /* Hard 20.0 mm max stroke guard */
            } else if (ctrl->tsa.last_hall_pulses < slack_min_pulses) {
                /* Rapidly clear pre-twist slack zone with moderate bumpless handoff */
                vt = clamp_d(8.5, 0.0, vm_v);
                ctrl->tsa.integral_err = 3.5;
            } else {
                /* Exact gain-scheduled inverse-TSA feedforward + unconditionally stable PI trim:
                 * dv_df [V/N] normalizes discrete loop gain to 0.25 at ALL twist angles -> ZERO Nyquist limit-cycle! */
                double tau_per_n = (theta * TB_TSA_REFF_MM * TB_TSA_REFF_MM) /
                                   (TB_TSA_ETA * l_cur * 1000.0);
                double dv_df = (tau_per_n / mt->k_t_nm_per_a) * mt->r_arm_ohm;
                double v_ff = (tsa_target_eff * dv_df) + i0_tsa * mt->r_arm_ohm;
                double ferr = tsa_target_eff - ctrl->tsa.est_force_n;
                /* Anti-windup integral voltage cap scaled by target force (3.8 V @ 25N, 7.6 V @ 50N)
                 * with fast bleed when overshooting so TSA settles crisply without slamming 20mm stop */
                double int_hi = clamp_d(0.15 * tsa_target_eff, 2.5, 8.5);
                double ki_mult = (ferr < 0.0) ? 45.0 : 18.0;
                ctrl->tsa.integral_err = clamp_d(ctrl->tsa.integral_err + (ki_mult * dv_df) * ferr * dt_s, -2.5, int_hi);
                vt = v_ff + (0.25 * dv_df) * ferr + ctrl->tsa.integral_err;
                vt = clamp_d(vt, (ferr < -2.0) ? -2.0 : 0.0, vm_v);
            }
        } else if (ctrl->tsa.stroke_mm > 0.2) {
            /* Gentle unwind to zero stroke on release */
            vt = -3.0;
        }
        ctrl->ch_cmd_v[TB_PWM_TSA] = apply_rms_thermal_clamp(ctrl, TB_PWM_TSA, vt, 0.0, vm_v);
    }

    ctrl->ch_cmd_v[TB_PWM_AUX] = 0.0;

    /* ---- 4. Latch 3x SN74HC595N Directions & Update 8x 12-Bit LEDC PWMs ---- */
    ctrl->shift_reg_shadow |= (TB_SR_BIT_TB_STBY | TB_SR_BIT_LED_G);
    ctrl->shift_reg_shadow &= ~TB_SR_BIT_LED_R;

    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_J2_AIN1,  TB_SR_BIT_J2_AIN2,  ctrl->ch_cmd_v[TB_PWM_J2]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_J3_BIN1,  TB_SR_BIT_J3_BIN2,  ctrl->ch_cmd_v[TB_PWM_J3]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_J4A_AIN1, TB_SR_BIT_J4A_AIN2, ctrl->ch_cmd_v[TB_PWM_J4A]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_J4B_BIN1, TB_SR_BIT_J4B_BIN2, ctrl->ch_cmd_v[TB_PWM_J4B]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_TSA_AIN1, TB_SR_BIT_TSA_AIN2, ctrl->ch_cmd_v[TB_PWM_TSA]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_J6_BIN1,  TB_SR_BIT_J6_BIN2,  ctrl->ch_cmd_v[TB_PWM_J6]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_J1_AIN1,  TB_SR_BIT_J1_AIN2,  ctrl->ch_cmd_v[TB_PWM_J1]);
    set_dir_bits(&ctrl->shift_reg_shadow, TB_SR_BIT_AUX_BIN1, TB_SR_BIT_AUX_BIN2, ctrl->ch_cmd_v[TB_PWM_AUX]);

    if (ctrl->hal.write_shift_regs != NULL) {
        ctrl->hal.write_shift_regs(ctrl->hal.ctx, ctrl->shift_reg_shadow);
    }

    for (ch = 0u; ch < TB_NUM_PWM_CHANNELS; ++ch) {
        double frac = fabs(ctrl->ch_cmd_v[ch]) / vm_v;
        uint16_t duty = (uint16_t)clamp_d(frac * (double)TB_PWM_MAX_DUTY + 0.5, 0.0, (double)TB_PWM_MAX_DUTY);
        ctrl->ch_pwm_duty[ch] = duty;
        if (ctrl->hal.set_pwm != NULL) {
            ctrl->hal.set_pwm(ctrl->hal.ctx, ch, duty);
        }
    }
}

/* ============================================================================
 * 10. BHMS-Compact v3 Command Dispatcher
 * ============================================================================ */

static void refresh_deadman(tb_ctrl_t *ctrl) {
    if (ctrl->hal.millis != NULL) {
        ctrl->last_cmd_ms = ctrl->hal.millis(ctrl->hal.ctx);
    }
}

tb_status_t tb_dispatch_frame(tb_ctrl_t *ctrl, const tb_frame_view_t *req,
                              uint8_t *rsp_buf, size_t rsp_cap, size_t *rsp_len) {
    uint8_t pay[TB_HM_MAX_PAYLOAD];
    uint16_t pay_len = 0u;
    uint8_t rsp_kind = TB_HM_KIND_STATUS;
    tb_status_t st = TB_STATUS_OK;
    uint8_t opcode;

    if (ctrl == NULL || req == NULL || rsp_len == NULL) return TB_ERR_MALFORMED;
    *rsp_len = 0u;
    if (req->payload_len < 1u) {
        st = TB_ERR_MALFORMED;
        goto send_err;
    }

    opcode = req->payload[0];

    /* STOP / ESTOP bypasses leases, fences, and operation queues unconditionally! */
    if (opcode == TB_CMD_ESTOP) {
        uint8_t token = (req->payload_len >= 3u) ? req->payload[2] : 0u;
        tb_trip_estop(ctrl, TB_FAULT_SW_ESTOP);
        pay[0] = TB_RSP_STOP_ACK;
        pay[1] = 1u; /* BHMS_STOPACK_CONFIRMED */
        pay[2] = 2u; /* BHMS_EV_MEASURED */
        pay[3] = 0u; /* canceled ops */
        pay[4] = token;
        pay_len = 5u;
        goto encode_rsp;
    }

    /* DISCOVER (BHMS HELLO_REQ v3) — always allowed, even in stopLockout */
    if (opcode == TB_CMD_DISCOVER) {
        uint32_t nonce = (req->payload_len >= 7u) ? get_u32_le(req->payload + 3) : 0u;
        uint16_t cap_crc;
        ctrl->session_id = req->session;
        pay[0] = TB_RSP_HELLO;
        pay[1] = TB_BHMS_VERSION_V3;
        pay[2] = (uint8_t)(TB_BHMS_HELLO_FENCING | TB_BHMS_HELLO_PERSIST_EPOCH | TB_BHMS_HELLO_STOP_SUPP);
        memcpy(pay + 3, k_device_digest8, 8u);
        put_u32_le(pay + 11, ctrl->boot_epoch);
        put_u32_le(pay + 15, nonce);
        put_u16_le(pay + 19, 0u);     /* last_handle */
        pay[21] = 8u;                 /* replay_ring_size = 8 */
        pay[22] = 4u;                 /* max_concurrent_ops = 4 */
        pay[23] = 32u;                /* max_args */
        pay[24] = ctrl->node_id;
        pay[25] = (uint8_t)(TB_BHMS_V3_CAP_HOLD | TB_BHMS_V3_CAP_MULTIDROP |
                            TB_BHMS_V3_CAP_READ_CHAL | TB_BHMS_V3_CAP_RUN_GUARD);
        cap_crc = tb_crc16_ccitt_false(pay, 26u);
        put_u16_le(pay + 26, cap_crc);
        pay_len = 28u;
        goto encode_rsp;
    }

    /* READ_OBS — always live even during IEC Cat-0 E-stop! */
    if (opcode == TB_CMD_READ_OBS) {
        uint8_t i;
        rsp_kind = TB_HM_KIND_TELEMETRY;
        pay[0] = TB_RSP_OBS;
        pay[1] = (uint8_t)(ctrl->stop_lockout ? 1u : 0u);
        pay[2] = (uint8_t)ctrl->fault_reason;
        pay[3] = (uint8_t)ctrl->kdock.state;
        pay[4] = (uint8_t)ctrl->kdock.passive_bin;
        pay[5] = ctrl->kdock.active_tool_id;
        put_f32_le(pay + 6, (float)ctrl->vm_motor_v);
        for (i = 0u; i < TB_NUM_JOINTS; ++i) {
            put_f32_le(pay + 10u + 4u * i, (float)ctrl->q_meas[i]);
        }
        for (i = 0u; i < TB_NUM_INA219; ++i) {
            put_f32_le(pay + 34u + 4u * i, (float)ctrl->ina_rail_a[i]);
        }
        put_f32_le(pay + 46, (float)ctrl->tsa.stroke_mm);
        put_f32_le(pay + 50, (float)ctrl->tsa.est_force_n);
        put_f32_le(pay + 54, (float)ctrl->j6_focus.meas_z_nm);
        pay_len = 58u;
        goto encode_rsp;
    }

    /* REARM — explicit operator re-arm with safety magic */
    if (opcode == TB_CMD_REARM) {
        uint32_t magic;
        if (req->payload_len < 5u) {
            st = TB_ERR_MALFORMED;
            goto send_err;
        }
        magic = get_u32_le(req->payload + 1);
        st = tb_rearm(ctrl, magic);
        if (st != TB_STATUS_OK) goto send_err;
        pay[0] = TB_RSP_RESULT;
        pay[1] = TB_CMD_REARM;
        pay[2] = TB_STATUS_OK;
        pay_len = 3u;
        goto encode_rsp;
    }

    /* SET_SAFETY_MODE — allowed even during lockout; WORKSHOP requires interlock_confirmed == 1 */
    if (opcode == TB_CMD_SET_SAFETY_MODE) {
        uint8_t mode_b;
        uint8_t interlock_ok;
        if (req->payload_len < 3u) {
            st = TB_ERR_MALFORMED;
            goto send_err;
        }
        mode_b = req->payload[1];
        interlock_ok = req->payload[2];
        if (mode_b > (uint8_t)TB_MODE_WORKSHOP) {
            st = TB_ERR_OUT_OF_RANGE;
            goto send_err;
        }
        if (mode_b == (uint8_t)TB_MODE_WORKSHOP && interlock_ok == 0u) {
            st = TB_ERR_PRECONDITION;
            goto send_err;
        }
        st = tb_set_safety_mode(ctrl, (tb_safety_mode_t)mode_b);
        if (st != TB_STATUS_OK) goto send_err;
        pay[0] = TB_RSP_RESULT;
        pay[1] = TB_CMD_SET_SAFETY_MODE;
        pay[2] = TB_STATUS_OK;
        pay[3] = (uint8_t)ctrl->safety_mode;
        pay_len = 4u;
        goto encode_rsp;
    }

    /* All actuation commands below are strictly inhibited during stopLockout! */
    if (ctrl->stop_lockout) {
        st = TB_ERR_INHIBITED;
        goto send_err;
    }

    if (opcode == TB_CMD_SET_TARGET) {
        /* Layout: [0]=opcode, [1..4]=fence(u32 LE), [5..28]=6x float32 q_target (rad) */
        uint32_t fence;
        double q_new[TB_NUM_JOINTS];
        uint8_t i;
        if (req->payload_len < 29u) {
            st = TB_ERR_MALFORMED;
            goto send_err;
        }
        fence = get_u32_le(req->payload + 1);
        if (fence < ctrl->fence_floor) {
            st = TB_ERR_FENCED;
            goto send_err;
        }
        /* Validate ALL 6 target floats atomically BEFORE mutating fence_floor or q_target */
        for (i = 0u; i < TB_NUM_JOINTS; ++i) {
            float qf = get_f32_le(req->payload + 5u + 4u * i);
            if (!isfinite(qf) || fabs((double)qf) > 4.0 * TB_PI) {
                st = TB_ERR_OUT_OF_RANGE;
                goto send_err;
            }
            q_new[i] = (double)qf;
        }
        ctrl->fence_floor = fence;
        for (i = 0u; i < TB_NUM_JOINTS; ++i) {
            ctrl->err_min_abs[i] += fabs(q_new[i] - ctrl->q_target[i]);
            ctrl->q_target[i] = q_new[i];
            ctrl->q_target_prev[i] = q_new[i];
        }
        ctrl->j6_focus.active = false;
        refresh_deadman(ctrl);
        pay[0] = TB_RSP_RESULT;
        pay[1] = TB_CMD_SET_TARGET;
        pay[2] = TB_STATUS_OK;
        pay_len = 3u;
        goto encode_rsp;
    }

    if (opcode == TB_CMD_MICRO_FOCUS) {
        /* Layout: [0]=opcode, [1..4]=target_z_nm (f32 LE) */
        float z_nm;
        if (req->payload_len < 5u) {
            st = TB_ERR_MALFORMED;
            goto send_err;
        }
        z_nm = get_f32_le(req->payload + 1);
        if (!isfinite(z_nm) || fabs((double)z_nm) > 200000.0) {
            st = TB_ERR_OUT_OF_RANGE;
            goto send_err;
        }
        if (!ctrl->j6_focus.active) {
            tb_j6_focus_enable(ctrl, TB_MICRO_KNOB_PITCH_NM_REV);
        }
        tb_j6_focus_set_target_nm(ctrl, (double)z_nm);
        refresh_deadman(ctrl);
        pay[0] = TB_RSP_RESULT;
        pay[1] = TB_CMD_MICRO_FOCUS;
        pay[2] = TB_STATUS_OK;
        pay_len = 3u;
        goto encode_rsp;
    }

    if (opcode == TB_CMD_TSA_FORCE) {
        /* Layout: [0]=opcode, [1..4]=force_N (f32 LE) */
        float f_n;
        double max_f;
        if (req->payload_len < 5u) {
            st = TB_ERR_MALFORMED;
            goto send_err;
        }
        f_n = get_f32_le(req->payload + 1);
        if (!isfinite(f_n) || f_n < 0.0f || f_n > (float)TB_TSA_MAX_FORCE_N) {
            st = TB_ERR_OUT_OF_RANGE;
            goto send_err;
        }
        max_f = tb_safety_tsa_max_force_n(ctrl);
        ctrl->tsa.target_force_n = clamp_d((double)f_n, 0.0, max_f);
        ctrl->tsa.enabled = (ctrl->tsa.target_force_n > 0.1);
        refresh_deadman(ctrl);
        pay[0] = TB_RSP_RESULT;
        pay[1] = TB_CMD_TSA_FORCE;
        pay[2] = TB_STATUS_OK;
        pay_len = 3u;
        goto encode_rsp;
    }

    if (opcode == TB_CMD_SWAP_TOOL) {
        /* Safe cold-switch disconnect: drop 74HC4053 S=LOW first, then 12V_SW OFF */
        ctrl->shift_reg_shadow &= ~(TB_SR_BIT_KDOCK_I2C_SEL | TB_SR_BIT_KDOCK_12V_SW_EN | TB_SR_BIT_T3_TOUCH_EN);
        ctrl->kdock.state = TB_KDOCK_SWAPPING;
        ctrl->kdock.debounce_ticks = 0u;
        ctrl->kdock.ramp_ticks = 0u;
        ctrl->kdock.t3_touch_active = false;
        if (ctrl->hal.write_shift_regs != NULL) {
            ctrl->hal.write_shift_regs(ctrl->hal.ctx, ctrl->shift_reg_shadow);
        }
        refresh_deadman(ctrl);
        pay[0] = TB_RSP_RESULT;
        pay[1] = TB_CMD_SWAP_TOOL;
        pay[2] = TB_STATUS_OK;
        pay[3] = (uint8_t)ctrl->kdock.passive_bin;
        pay_len = 4u;
        goto encode_rsp;
    }

    st = TB_ERR_UNKNOWN_CMD;

send_err:
    pay[0] = TB_RSP_ERROR;
    pay[1] = (req->payload_len >= 1u) ? req->payload[0] : 0u;
    pay[2] = (uint8_t)st;
    pay_len = 3u;

encode_rsp:
    if (rsp_buf != NULL && rsp_cap > 0u) {
        *rsp_len = tb_frame_encode(rsp_buf, rsp_cap, rsp_kind, req->flags, req->channel,
                                   req->session, ++ctrl->tx_seq, pay, pay_len);
    }
    return st;
}

void tb_rx_bytes(tb_ctrl_t *ctrl, const uint8_t *data, size_t len) {
    size_t i;
    if (ctrl == NULL || data == NULL) return;
    for (i = 0u; i < len; ++i) {
        tb_frame_result_t r = tb_frame_parser_feed(&ctrl->parser, data[i]);
        if (r == TB_FRAME_READY) {
            tb_frame_view_t view;
            if (tb_frame_decode(&ctrl->parser, &view)) {
                uint8_t rsp[TB_HM_WIRE_MAX];
                size_t rsp_len = 0u;
                (void)tb_dispatch_frame(ctrl, &view, rsp, sizeof(rsp), &rsp_len);
                if (rsp_len > 0u && ctrl->hal.tx_bytes != NULL) {
                    ctrl->hal.tx_bytes(ctrl->hal.ctx, rsp, rsp_len);
                }
            }
        }
    }
}
