/*
 * TendoBrick v1.4.0 — Stress-Hardened Portable C99 Embedded Firmware Controller
 * =============================================================================
 * Canonical Spec : universal_arm/spec/architecture.json (TENDOBRICK-V1.4.0)
 * Formal Proofs  : universal_arm/proofs/UniversalArmTheorems.lean (T1..T13)
 * Protocol       : BHMS-Compact v3 (HDLC HM frame + CRC-16/CCITT-FALSE & FCS-16)
 *
 * Zero external dependencies — drops directly into ESP-IDF or Arduino via `tb_hal_t`.
 * Compiles cleanly with: gcc -std=c99 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined
 */

#ifndef TENDOBRICK_CTRL_H
#define TENDOBRICK_CTRL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * Hardware Constants (Zero-Drift Parity with architecture.json & Lean 4)
 * ============================================================================ */

#define TB_SPEC_VERSION_MAJOR       1u
#define TB_SPEC_VERSION_MINOR       4u
#define TB_SPEC_VERSION_PATCH       0u

#define TB_NUM_JOINTS               6u   /* J1..J6 */
#define TB_NUM_PWM_CHANNELS         8u   /* J2, J3, J4A, J4B, TSA, J6, J1, AUX */
#define TB_NUM_INA219               3u   /* 0x40 VM1, 0x41 VM2, 0x44 VM3 */
#define TB_NUM_RID_BINS             24u  /* E24 1% R_id ladder (1.2k .. 56k) */

#define TB_CONTROL_RATE_HZ          250u
#define TB_CONTROL_DT_S             0.004
#define TB_DEADMAN_TIMEOUT_MS       150u /* 150 ms deadman watchdog -> Cat-0 trip */

#define TB_AS5600_CPR               4096u
#define TB_PWM_MAX_DUTY             4095u /* 12-bit ESP32 LEDC PWM */

/* Nominal VM_MOTOR rail trimmed to 11.8 V (+1.7 V below TB6612FNG 13.5 V max) */
#define TB_VM_NOMINAL_V             11.8
#define TB_ESTOP_DIV_RATIO          (22.0 / (100.0 + 22.0)) /* 100k/22k -> 2.128V @ 11.8V */
#define TB_ESTOP_VM_MIN_V           8.0  /* Below 8.0 V on VM_MOTOR => Cat-0 relay open */
#define TB_UVLO_VM_MIN_V            9.8  /* Below 9.8 V on VM_MOTOR => SMPS UVLO brownout lockout */

/* Runtime Fault Watchdog Thresholds (250 Hz tick = 4 ms) */
#define TB_I2C_NACK_TRIP_TICKS      5u   /* 20 ms consecutive AS5600 / INA219 I2C NACK -> SENSOR_LOSS */
#define TB_UVLO_TRIP_TICKS          3u   /* 12 ms sustained VM < 9.8 V -> UVLO lockout */
#define TB_ENC_STALL_TRIP_TICKS     60u  /* 240 ms driven >=2.5V with <=1 LSB motion -> ENCODER_STALL */
#define TB_ENC_STALL_V_MIN          2.5  /* Volts: well above static gravity-hold FF (~0.9 V) */
#define TB_ENC_STALL_ERR_MIN_RAD    0.035 /* ~2.0 deg: above worm backlash & deadband */
#define TB_FOLLOW_TRIP_TICKS        8u   /* 32 ms sign-opposed collapse or runaway divergence */
#define TB_FOLLOW_V_MIN             2.0  /* Volts: active drive required for collapse detection */
#define TB_FOLLOW_ERR_MIN_RAD       0.06 /* Minimum tracking error for sign-opposed collapse */
#define TB_FOLLOW_OPP_VEL_RAD_S     0.18 /* Backdrive/gravity fall velocity against active drive */
#define TB_FOLLOW_DIV_GROWTH_RAD    0.25 /* Uncommanded error growth > 14.3 deg -> tendon snap */

/* v1.4.0 A3144E TSA Hall-Pulse Progression Watchdog (immune to shared VM3 = I_TSA + I_J6) */
#define TB_TSA_HALL_PULSES_PER_REV  4u   /* 4-pole / 4-magnet Hall spool ring (90 deg/pulse) */
#define TB_TSA_STALL_V_MIN          4.5  /* Volts: active TSA drive threshold */
#define TB_TSA_STALL_TRIP_TICKS     65u  /* 260 ms driven >=4.5 V with <2 Hall pulses -> TSA_STALL */
#define TB_TSA_STALL_MIN_PULSES     2u   /* Minimum Hall pulse delta confirming physical spool spin */

/* v1.4.0 Digital 60 Hz Low-Pass Derivative Filter (avoids 222.7 Hz unloaded L1 bending mode) */
#define TB_DERIV_LPF_CUTOFF_HZ      60.0
#define TB_DERIV_LPF_ALPHA_250HZ    0.60 /* Exact alpha_d = 0.60 at 250 Hz (dt = 0.004 s) */
#define TB_DERIV_LPF_TAU_S          (TB_CONTROL_DT_S * (1.0 - TB_DERIV_LPF_ALPHA_250HZ) / TB_DERIV_LPF_ALPHA_250HZ)

/* v1.4.0 ISO/TS 15066 Dual Safety Operating Envelopes */
#define TB_TSA_COLLAB_MAX_FORCE_N   15.0 /* Collaborative default: <= 15.0 N pinch (9.0x below 135 N ISO) */
#define TB_TSA_WORKSHOP_MAX_FORCE_N 50.0 /* Workshop guarded cell: <= 50.0 N (light curtain required) */
#define TB_TCP_SPEED_COLLAB_M_S     0.25 /* Collaborative default: <= 0.25 m/s TCP speed (10.7x below ISO) */
#define TB_TCP_SPEED_WORKSHOP_M_S   0.65 /* Workshop guarded cell: <= 0.65 m/s TCP speed */

/* K-DOCK 3.3 V 74HC4053 R_id ladder (R_ref = 22 kOhm 1%, R_ON in [0, 300] Ohm) */
#define TB_KDOCK_VCC_V              3.30
#define TB_KDOCK_RREF_OHM           22000.0
#define TB_KDOCK_RON_MIN_OHM        0.0
#define TB_KDOCK_RON_TYP_OHM        120.0
#define TB_KDOCK_RON_MAX_OHM        300.0
#define TB_KDOCK_RES_TOL            0.01 /* +/-1% metal-film E24 */
#define TB_KDOCK_ADC_CEIL_V         2.40 /* Strict <= 2.40 V (< 2.45 V ESP32 ADC1) */
#define TB_KDOCK_OPEN_THRESH_V      2.60 /* Open-circuit guard (+914 mV above Bin 24) */
#define TB_KDOCK_SHORT_THRESH_V     0.10
#define TB_KDOCK_HYST_V             0.004 /* +/-4 mV hysteresis inside >=24.94 mV gap */

/* Mode-Sense (GPIO39 VN, 100 kOhm pull-up to 3.3 V) thresholds */
#define TB_KDOCK_MODE_PASSIVE_MAX_V 0.30
#define TB_KDOCK_MODE_ACTIVE_MIN_V  1.20
#define TB_KDOCK_MODE_ACTIVE_MAX_V  2.10
#define TB_KDOCK_MODE_OPEN_MIN_V    2.80

/* P2_TSA_BOOSTER physical constants (architecture.json) */
#define TB_TSA_L0_MM                90.0
#define TB_TSA_REFF_MM              0.30
#define TB_TSA_ETA                  0.72
#define TB_TSA_MAX_STROKE_MM        20.0
#define TB_TSA_MAX_FORCE_N          50.0

/* Microscope fine-focus knob defaults (200 um/rev -> 48.83 nm/step @ 4096 CPR) */
#define TB_MICRO_KNOB_PITCH_NM_REV  200000.0

/* ESP32-WROOM-32 PWM channel indices */
typedef enum {
    TB_PWM_J2  = 0,  /* GPIO13 -> TB6612 #1 PWMA (VM1, INA219 0x40) */
    TB_PWM_J3  = 1,  /* GPIO14 -> TB6612 #1 PWMB (VM1, INA219 0x40) */
    TB_PWM_J4A = 2,  /* GPIO16 -> TB6612 #2 PWMA (VM2, INA219 0x41) */
    TB_PWM_J4B = 3,  /* GPIO17 -> TB6612 #2 PWMB (VM2, INA219 0x41) */
    TB_PWM_TSA = 4,  /* GPIO18 -> TB6612 #3 PWMA (VM3, INA219 0x44) */
    TB_PWM_J6  = 5,  /* GPIO19 -> TB6612 #3 PWMB (VM3, INA219 0x44) */
    TB_PWM_J1  = 6,  /* GPIO23 -> TB6612 #4 PWMA (VM4, 1.1A PTC + Back-EMF, NO shunt) */
    TB_PWM_AUX = 7   /* GPIO25 -> TB6612 #4 PWMB (VM4, 1.1A PTC) */
} tb_pwm_ch_t;

/* 3x SN74HC595N 24-bit latched output bit definitions */
#define TB_SR_BIT_J2_AIN1           (1u << 0)
#define TB_SR_BIT_J2_AIN2           (1u << 1)
#define TB_SR_BIT_J3_BIN1           (1u << 2)
#define TB_SR_BIT_J3_BIN2           (1u << 3)
#define TB_SR_BIT_J4A_AIN1          (1u << 4)
#define TB_SR_BIT_J4A_AIN2          (1u << 5)
#define TB_SR_BIT_J4B_BIN1          (1u << 6)
#define TB_SR_BIT_J4B_BIN2          (1u << 7)
#define TB_SR_BIT_TSA_AIN1          (1u << 8)
#define TB_SR_BIT_TSA_AIN2          (1u << 9)
#define TB_SR_BIT_J6_BIN1           (1u << 10)
#define TB_SR_BIT_J6_BIN2           (1u << 11)
#define TB_SR_BIT_J1_AIN1           (1u << 12)
#define TB_SR_BIT_J1_AIN2           (1u << 13)
#define TB_SR_BIT_AUX_BIN1          (1u << 14)
#define TB_SR_BIT_AUX_BIN2          (1u << 15)
#define TB_SR_BIT_TB_STBY           (1u << 16) /* SR3 Q0 (10k PD -> boot OFF) */
#define TB_SR_BIT_KDOCK_12V_SW_EN   (1u << 17) /* SR3 Q1 (10k PD -> boot OFF) */
#define TB_SR_BIT_KDOCK_I2C_SEL     (1u << 18) /* SR3 Q2 (10k PD -> boot LOW = ADC1) */
#define TB_SR_BIT_T3_TOUCH_EN       (1u << 19) /* SR3 Q3 (10k PD -> boot OFF) */
#define TB_SR_BIT_LED_R             (1u << 20) /* SR3 Q4 Red Fault / E-Stop LED */
#define TB_SR_BIT_LED_G             (1u << 21) /* SR3 Q5 Green Ready LED */
#define TB_SR_BIT_AUX_EN            (1u << 22) /* SR3 Q6 Aux Enable */
#define TB_SR_BIT_SPARE             (1u << 23) /* SR3 Q7 Spare */

/* ADC1 input-only channels (4 / 4 used on ESP32-WROOM-32) */
typedef enum {
    TB_ADC_ESTOP_SENSE = 0, /* GPIO34 */
    TB_ADC_TSA_HALL    = 1, /* GPIO35 */
    TB_ADC_KDOCK_RID   = 2, /* GPIO36 (VP) */
    TB_ADC_KDOCK_MODE  = 3  /* GPIO39 (VN) */
} tb_adc_ch_t;

/* Hardware tier (selects Desktop R_w=24 mm vs Industrial R_w=28 mm Barrett-WAM matrix) */
typedef enum {
    TB_TIER_DESKTOP    = 0,
    TB_TIER_INDUSTRIAL = 1
} tb_tier_t;

/* ISO/TS 15066 Operating Safety Mode (v1.4.0) */
typedef enum {
    TB_MODE_COLLABORATIVE = 0, /* Default: TSA <= 15.0 N, TCP speed <= 0.25 m/s */
    TB_MODE_WORKSHOP      = 1  /* Guarded light-curtain cell ONLY: TSA <= 50.0 N, TCP <= 0.65 m/s */
} tb_safety_mode_t;

/* Fault / E-Stop latch reason codes */
typedef enum {
    TB_FAULT_NONE            = 0,
    TB_FAULT_BOOT_LOCKOUT    = 1,
    TB_FAULT_HW_ESTOP        = 2,
    TB_FAULT_SW_ESTOP        = 3,
    TB_FAULT_DEADMAN_TIMEOUT = 4,
    TB_FAULT_OVERCURRENT     = 5,
    TB_FAULT_SENSOR_LOSS     = 6,
    TB_FAULT_ENCODER_STALL   = 7,
    TB_FAULT_FOLLOWING_ERROR = 8,
    TB_FAULT_UVLO            = 9,
    TB_FAULT_TSA_STALL       = 10
} tb_fault_t;

/* K-DOCK Dual-Mode Cold-Switch State Machine */
typedef enum {
    TB_KDOCK_UNDOCKED       = 0,
    TB_KDOCK_DEBOUNCING     = 1,
    TB_KDOCK_PASSIVE_LOCKED = 2,
    TB_KDOCK_ACTIVE_RAMPING = 3,
    TB_KDOCK_ACTIVE_I2C     = 4,
    TB_KDOCK_SWAPPING       = 5
} tb_kdock_state_t;

/* Special return codes for 24-bin E24 R_id classifier */
#define TB_KDOCK_BIN_SHORT   (-1)
#define TB_KDOCK_BIN_OPEN    (0)
/* Valid passive tool bins: 1..24 (1=T1, 2=T2, 3=T3, 4=T4, 5=T5, 6..24=Custom) */

/* ============================================================================
 * BHMS-Compact v3 Framing & Command Constants (Matches hms/sdk/c/ & frame.h)
 * ============================================================================ */

#define TB_HM_FLAG_BYTE             0x7Eu
#define TB_HM_ESC_BYTE              0x7Du
#define TB_HM_HEADER_LEN            20u
#define TB_HM_MAX_PAYLOAD           192u
#define TB_HM_RAW_MAX               (TB_HM_HEADER_LEN + TB_HM_MAX_PAYLOAD + 2u)
#define TB_HM_WIRE_MAX              (2u * TB_HM_RAW_MAX + 2u)

#define TB_HM_KIND_CONTROL          1u
#define TB_HM_KIND_STATUS           2u
#define TB_HM_KIND_TELEMETRY        3u

#define TB_HM_CHAN_P2P              1u
#define TB_HM_CHAN_MULTIDROP        2u

/* Header flags byte: 0 = HDLC complemented FCS-16 (0x8408, residue 0xF0B8);
 *                    1 = CRC-16/CCITT-FALSE (0x1021, init 0xFFFF, direct match). */
#define TB_HM_CRC_HDLC_FCS16        0x00u
#define TB_HM_CRC_CCITT_FALSE       0x01u

/* BHMS-Compact v3 HELLO capability flags */
#define TB_BHMS_VERSION_V3          3u
#define TB_BHMS_HELLO_FENCING       0x01u
#define TB_BHMS_HELLO_PERSIST_EPOCH 0x02u
#define TB_BHMS_HELLO_STOP_SUPP     0x04u
#define TB_BHMS_V3_CAP_HOLD         0x01u
#define TB_BHMS_V3_CAP_MULTIDROP    0x02u
#define TB_BHMS_V3_CAP_READ_CHAL    0x04u
#define TB_BHMS_V3_CAP_RUN_GUARD    0x40u

/* BHMS-Compact v3 TendoBrick Command Opcodes (Payload byte 0) */
typedef enum {
    TB_CMD_DISCOVER     = 0x01, /* BHMS HELLO_REQ -> HELLO v3 */
    TB_CMD_SET_TARGET   = 0x02, /* BHMS INVOKE arm.move_joints / micro_focus_step */
    TB_CMD_READ_OBS     = 0x04, /* BHMS READ -> VALUE telemetry (live in E-stop!) */
    TB_CMD_ESTOP        = 0x05, /* BHMS STOP -> STOP_ACK (bypasses leases & queues!) */
    TB_CMD_SWAP_TOOL    = 0x10, /* BHMS INVOKE atc.swap_tool */
    TB_CMD_TSA_FORCE    = 0x11, /* BHMS INVOKE tsa.set_force */
    TB_CMD_REARM           = 0x12, /* BHMS INVOKE arm.rearm (clears stopLockout) */
    TB_CMD_MICRO_FOCUS     = 0x13, /* BHMS INVOKE arm.micro_focus_step (nm Z-step) */
    TB_CMD_SET_SAFETY_MODE = 0x14  /* BHMS INVOKE arm.set_safety_mode (collab/workshop) */
} tb_cmd_opcode_t;

/* Response Opcodes (Payload byte 0) */
typedef enum {
    TB_RSP_HELLO        = 0x81,
    TB_RSP_RESULT       = 0x83,
    TB_RSP_OBS          = 0x84,
    TB_RSP_STOP_ACK     = 0x85,
    TB_RSP_ERROR        = 0xFF
} tb_rsp_opcode_t;

/* Error / status codes (matches bhms.h BHMS_E_*) */
typedef enum {
    TB_STATUS_OK            = 0,
    TB_ERR_MALFORMED        = 1,
    TB_ERR_UNKNOWN_CMD      = 2,
    TB_ERR_OUT_OF_RANGE     = 4,
    TB_ERR_FENCED           = 5,
    TB_ERR_PRECONDITION     = 12,
    TB_ERR_INHIBITED        = 13
} tb_status_t;

#define TB_REARM_MAGIC              0x52454152u /* "REAR" explicit safety token */

/* ============================================================================
 * Data Structures
 * ============================================================================ */

/* Thin portable HAL vtable (ESP-IDF / Arduino / Host Unit-Test Harness) */
typedef struct {
    void *ctx;
    uint32_t (*millis)(void *ctx);
    void     (*set_wdt_pin)(void *ctx, bool high);
    void     (*set_sr_noe)(void *ctx, bool high);
    void     (*write_shift_regs)(void *ctx, uint32_t bits24);
    void     (*set_pwm)(void *ctx, uint8_t ch, uint16_t duty_q12);
    bool     (*read_as5600_raw)(void *ctx, uint8_t axis, uint16_t *raw12);
    bool     (*read_ina219_mA)(void *ctx, uint8_t idx, float *current_A, float *bus_V);
    bool     (*read_adc_volts)(void *ctx, uint8_t adc_ch, float *volts);
    uint32_t (*read_tsa_hall_pulses)(void *ctx);
    bool     (*kdock_i2c_probe)(void *ctx, uint8_t *active_tool_id);
    void     (*tx_bytes)(void *ctx, const uint8_t *data, size_t len);
} tb_hal_t;

/* Streaming HDLC HM Frame Parser */
typedef struct {
    uint8_t  raw[TB_HM_RAW_MAX];
    uint16_t length;
    uint8_t  active;
    uint8_t  escaped;
    uint8_t  discarding;
} tb_frame_parser_t;

typedef enum {
    TB_FRAME_NONE     = 0,
    TB_FRAME_READY    = 1,
    TB_FRAME_INVALID  = 2,
    TB_FRAME_OVERFLOW = 3
} tb_frame_result_t;

/* Decoded HM Frame View */
typedef struct {
    uint8_t        kind;
    uint8_t        flags;
    uint8_t        channel;
    uint64_t       session;
    uint32_t       seq;
    const uint8_t *payload;
    uint16_t       payload_len;
} tb_frame_view_t;

/* 12-bit AS5600 Multi-Turn Unwrapper with 1-Rev First-Harmonic Eccentricity LUT */
typedef struct {
    bool     initialized;
    uint16_t prev_raw;
    int64_t  total_counts;
    double   raw_angle_rad;
    double   ecc_sin_rad;
    double   ecc_cos_rad;
    double   angle_rad;
    double   vel_rad_s;
} tb_as5600_state_t;

/* Per-channel DC motor electrical model (Zero-Oracle Back-EMF observer) */
typedef struct {
    double r_arm_ohm;
    double k_t_nm_per_a;
    double k_e_v_per_rad_s;
    double i_clamp_a;
    double gear_capstan_ratio;
} tb_motor_model_t;

/* K-DOCK Dual-Mode State Machine Context */
typedef struct {
    tb_kdock_state_t state;
    int8_t           passive_bin;     /* -1=short, 0=open, 1..24=E24 bin */
    uint8_t          active_tool_id;  /* I2C active tool ID when ACTIVE_I2C */
    uint8_t          debounce_ticks;
    uint8_t          ramp_ticks;
    double           last_rid_v;
    double           last_mode_v;
    bool             t3_touch_active;
} tb_kdock_ctx_t;

/* P2_TSA_BOOSTER Closed-Loop Force Controller State */
typedef struct {
    double   target_force_n;
    double   est_force_n;
    double   stroke_mm;
    double   integral_err;
    uint32_t last_hall_pulses;
    bool     enabled;
} tb_tsa_ctx_t;

/* Local L3 J6 Sub-50 nm Optical Fine-Focus PID State */
typedef struct {
    bool   active;
    double knob_pitch_nm_per_rev; /* 200,000 nm/rev (default) or 100,000 nm/rev */
    double target_z_nm;
    double meas_z_nm;
    double z_origin_rad;
    double integral_err;
    double prev_err_rad;
    double derr_filt;
} tb_j6_focus_ctx_t;

/* Complete TendoBrick v1.4.0 Controller Instance (Static Allocation — Zero Heap!) */
typedef struct {
    tb_hal_t          hal;
    tb_tier_t         tier;
    tb_safety_mode_t  safety_mode;
    uint8_t           node_id;
    uint32_t          boot_epoch;
    uint32_t          fence_floor;
    uint32_t          tx_seq;
    uint64_t          session_id;

    /* Safety & Deadman Watchdog State */
    bool              stop_lockout;
    tb_fault_t        fault_reason;
    bool              hw_estop_open;
    bool              wdt_pin_state;
    bool              sr_noe_state;
    uint32_t          shift_reg_shadow;
    uint32_t          last_cmd_ms;
    uint32_t          last_tick_ms;
    uint32_t          tick_count;
    double            vm_motor_v;

    /* Sensors & Zero-Oracle Estimators */
    tb_as5600_state_t enc[TB_NUM_JOINTS];      /* Raw encoders: J1, J2, J3, J4A, J4B, J6 */
    double            q_meas[TB_NUM_JOINTS];   /* Joint angles [J1, J2, J3, J4_pitch, J5_yaw, J6] */
    double            qd_hat[TB_NUM_JOINTS];   /* Filtered finite-diff velocities (rad/s) */
    double            q_target[TB_NUM_JOINTS]; /* Commanded joint targets (rad) */
    double            q_int_err[TB_NUM_JOINTS];

    /* High-Side INA219 + Back-EMF Per-Channel Current Observer & RMS Thermal Clamp */
    double            ina_rail_a[TB_NUM_INA219];
    double            ina_bus_v[TB_NUM_INA219];
    double            ch_current_est_a[TB_NUM_PWM_CHANNELS];
    double            ch_rms_sq_a2[TB_NUM_PWM_CHANNELS];
    double            ch_cmd_v[TB_NUM_PWM_CHANNELS];
    uint16_t          ch_pwm_duty[TB_NUM_PWM_CHANNELS];

    /* Subsystems */
    tb_kdock_ctx_t    kdock;
    tb_tsa_ctx_t      tsa;
    tb_j6_focus_ctx_t j6_focus;
    tb_frame_parser_t parser;

    /* Embedded Hardware Fault Watchdog State (AS5600/INA219 NACK, Stall, Snap, UVLO) */
    uint8_t           enc_nack_cnt[TB_NUM_JOINTS];
    uint8_t           ina_nack_cnt[TB_NUM_INA219];
    uint8_t           uvlo_ticks;
    uint16_t          enc_stall_ticks[TB_NUM_JOINTS];
    int64_t           enc_stall_ref_counts[TB_NUM_JOINTS];
    uint8_t           follow_err_ticks[TB_NUM_JOINTS];
    double            err_min_abs[TB_NUM_JOINTS];
    double            q_target_prev[TB_NUM_JOINTS];
    double            qd_hat_prev[TB_NUM_JOINTS];
    double            d_filt[TB_NUM_JOINTS];   /* v1.4.0 60 Hz LPF derivative state per joint */
    uint16_t          tsa_stall_ticks;         /* v1.4.0 A3144E Hall-pulse progression watchdog */
    uint32_t          tsa_stall_ref_pulses;
    double            tcp_speed_est_m_s;       /* v1.4.0 conservative TCP speed upper bound (m/s) */
} tb_ctrl_t;

/* ============================================================================
 * Public API
 * ============================================================================ */

/* --- CRC & BHMS-Compact v3 Binary Framing --- */
uint16_t tb_crc16_ccitt_false(const uint8_t *data, size_t len);
uint16_t tb_fcs16_hdlc(const uint8_t *data, size_t len);

void              tb_frame_parser_reset(tb_frame_parser_t *p);
tb_frame_result_t tb_frame_parser_feed(tb_frame_parser_t *p, uint8_t byte);
bool              tb_frame_decode(const tb_frame_parser_t *p, tb_frame_view_t *out);
size_t            tb_frame_encode(uint8_t *out, size_t cap,
                                  uint8_t kind, uint8_t flags, uint8_t channel,
                                  uint64_t session, uint32_t seq,
                                  const uint8_t *payload, uint16_t payload_len);

/* --- Exact 4x4 Barrett-WAM Non-Crossing Decoupling (Theorem 12) --- */
void tb_barrett_wam_forward(tb_tier_t tier, const double q2345[4], double theta_cap[4]);
void tb_barrett_wam_inverse(tb_tier_t tier, const double theta_cap[4], double q2345[4]);
void tb_barrett_wam_torque_decouple(tb_tier_t tier, const double tau_q2345[4], double tau_cap[4]);

/* --- Analytic Arm-Only Self-Weight Gravity Feedforward (Zero Oracle Payload) --- */
void tb_gravity_self_weight_nm(const double q[TB_NUM_JOINTS], double tau_g[TB_NUM_JOINTS]);

/* --- 12-Bit AS5600 Multi-Turn Unwrapper & 1-Rev Eccentricity LUT --- */
void tb_as5600_update(tb_as5600_state_t *st, uint16_t raw12, double dt_s);
void tb_set_as5600_eccentricity_cal(tb_ctrl_t *ctrl, uint8_t axis,
                                    double amp_sin_rad, double amp_cos_rad);

/* --- v1.4.0 Digital 60 Hz Low-Pass Derivative Filter (alpha_d = 0.60 @ 250 Hz) --- */
double tb_lpf_60hz_step(double prev_y, double x, double dt_s);

/* --- v1.4.0 ISO/TS 15066 Safety Operating Mode --- */
tb_status_t tb_set_safety_mode(tb_ctrl_t *ctrl, tb_safety_mode_t mode);
double      tb_safety_tsa_max_force_n(const tb_ctrl_t *ctrl);
double      tb_safety_tcp_max_speed_m_s(const tb_ctrl_t *ctrl);

/* --- K-DOCK 24-Bin E24 Auto-ID Classifier (R_ref=22k, V<=2.40V, R_ON in [0,300]) --- */
double tb_kdock_bin_resistance_ohm(uint8_t bin_1_to_24);
void   tb_kdock_bin_voltage_bounds(uint8_t bin_1_to_24, double *v_min, double *v_nom, double *v_max);
int8_t tb_kdock_classify_rid(double v_adc, int8_t prev_bin);

/* --- DC Back-EMF Voltage Clamping & High-Side INA219 Per-Channel Observer --- */
const tb_motor_model_t *tb_motor_model_get(tb_pwm_ch_t ch);
double tb_back_emf_clamp_voltage(const tb_motor_model_t *m, double v_cmd, double omega_m, double vm_v);
void   tb_ina219_split_pair(const tb_motor_model_t *ma, double va, double wa,
                            const tb_motor_model_t *mb, double vb, double wb,
                            double i_rail_meas_a, double *ia_hat, double *ib_hat);

/* --- Core Controller Lifecycle, Safety & Control Loop --- */
void tb_init(tb_ctrl_t *ctrl, const tb_hal_t *hal, tb_tier_t tier, uint8_t node_id, uint32_t boot_epoch);
void tb_trip_estop(tb_ctrl_t *ctrl, tb_fault_t reason);
tb_status_t tb_rearm(tb_ctrl_t *ctrl, uint32_t magic);

/* Main 250 Hz deterministic control & safety tick */
void tb_tick_250hz(tb_ctrl_t *ctrl);

/* J6 Sub-50 nm Optical Fine-Focus Helpers */
void tb_j6_focus_enable(tb_ctrl_t *ctrl, double knob_pitch_nm_per_rev);
void tb_j6_focus_set_target_nm(tb_ctrl_t *ctrl, double target_z_nm);

/* Feed incoming bytes from UART/Wi-Fi into BHMS-Compact v3 dispatcher */
void tb_rx_bytes(tb_ctrl_t *ctrl, const uint8_t *data, size_t len);
tb_status_t tb_dispatch_frame(tb_ctrl_t *ctrl, const tb_frame_view_t *req,
                              uint8_t *rsp_buf, size_t rsp_cap, size_t *rsp_len);

#ifdef __cplusplus
}
#endif

#endif /* TENDOBRICK_CTRL_H */
