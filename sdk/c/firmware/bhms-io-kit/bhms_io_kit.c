/* BHMS-Universal (bhms-io-kit v2) firmware implementation (zero dynamic allocation). */
#include <string.h>
#include "bhms_io_kit.h"

typedef char bhms_io_assert_pins[(BHMS_IO_MAX_PINS >= 1u && BHMS_IO_MAX_PINS <= 64u) ? 1 : -1];
typedef char bhms_io_assert_scratch[(BHMS_IO_RX_SCRATCH_BYTES >= 16u) ? 1 : -1];

static int pin_is_reserved(const bhms_io_node *n, uint8_t pin) {
    if (pin >= BHMS_IO_MAX_PINS || pin >= 64u) return 1;
    if (n->io == 0) return 1;
    return ((n->io->reserved_pin_mask >> pin) & UINT64_C(1)) != 0u;
}

/* Try all outputs even after a failure. A HAL write is a report, not readback. */
static uint8_t apply_safe_states(bhms_io_node *n) {
    uint8_t p, ok = 1u;
    if (n->io == 0) return 0u;
    for (p = 0u; p < BHMS_IO_MAX_PINS; ++p) {
        if (n->pin_modes[p] == BHMS_PIN_OUTPUT) {
            if (n->io->digital_write == 0 ||
                n->io->digital_write(n->io->ctx, p, n->pin_safe_level[p] ? 1u : 0u) != 0) ok = 0u;
        } else if (n->pin_modes[p] == BHMS_PIN_PWM) {
            if (n->io->pwm_write == 0 || n->io->pwm_write(n->io->ctx, p, 0u) != 0) ok = 0u;
        } else if (n->pin_modes[p] == BHMS_PIN_SERVO) {
            if (n->io->servo_write == 0 || n->io->servo_write(n->io->ctx, p, 0u) != 0) ok = 0u;
        }
    }
    if (n->io->safe_all != 0) n->io->safe_all(n->io->ctx);
    return ok;
}

static uint8_t act_digital_write(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t pin = (uint8_t)args[0].u;
    uint8_t level = (uint8_t)(args[1].u != 0u ? 1u : 0u);
    if (n->safe_tripped || n->io == 0 || n->io->digital_write == 0) {
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }
    if (pin_is_reserved(n, pin)) {
        call->error = BHMS_E_PRECONDITION;
        call->detail = pin;
        return BHMS_RUN_REJECTED;
    }
    if (n->io->pin_mode != 0 && n->io->pin_mode(n->io->ctx, pin, 1u) != 0) {
        call->fault = 1u;
        return BHMS_RUN_FAILED;
    }
    n->pin_modes[pin] = BHMS_PIN_OUTPUT;
    if (n->io->digital_write(n->io->ctx, pin, level) != 0) {
        call->fault = 1u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = level;
    return BHMS_RUN_DONE;
}

static uint8_t act_pwm_write(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t pin = (uint8_t)args[0].u;
    uint16_t duty = (uint16_t)args[1].u;
    if (n->safe_tripped || n->io == 0 || n->io->pwm_write == 0) {
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }
    if (pin_is_reserved(n, pin)) {
        call->error = BHMS_E_PRECONDITION;
        call->detail = pin;
        return BHMS_RUN_REJECTED;
    }
    n->pin_modes[pin] = BHMS_PIN_PWM;
    if (n->io->pwm_write(n->io->ctx, pin, duty) != 0) {
        call->fault = 2u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = duty;
    return BHMS_RUN_DONE;
}

static uint8_t act_pin_configure(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t pin = (uint8_t)args[0].u;
    uint8_t mode = (uint8_t)args[1].u;
    uint8_t safe_level = (uint8_t)(args[2].u != 0u ? 1u : 0u);
    if (n->safe_tripped || n->io == 0) {
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }
    if (pin_is_reserved(n, pin) || mode > BHMS_PIN_SERVO) {
        call->error = BHMS_E_PRECONDITION;
        call->detail = pin;
        return BHMS_RUN_REJECTED;
    }
    if (n->io->pin_mode_ex != 0) {
        if (n->io->pin_mode_ex(n->io->ctx, pin, mode) != 0) {
            call->fault = 3u;
            return BHMS_RUN_FAILED;
        }
    } else if (n->io->pin_mode != 0) {
        uint8_t is_out = (mode == BHMS_PIN_OUTPUT || mode == BHMS_PIN_PWM || mode == BHMS_PIN_SERVO) ? 1u : 0u;
        if (n->io->pin_mode(n->io->ctx, pin, is_out) != 0) {
            call->fault = 3u;
            return BHMS_RUN_FAILED;
        }
    }
    n->pin_modes[pin] = mode;
    n->pin_safe_level[pin] = safe_level;
    if (mode == BHMS_PIN_OUTPUT && (n->io->digital_write == 0 ||
                                    n->io->digital_write(n->io->ctx, pin, safe_level) != 0)) {
        call->fault = 3u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = 1u;
    return BHMS_RUN_DONE;
}

static uint8_t act_digital_read_mask(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t bank = (uint8_t)args[0].u;
    uint32_t mask = 0u;
    uint8_t i;
    if (n->io == 0 || n->io->digital_read == 0) {
        call->error = BHMS_E_UNSUPPORTED;
        return BHMS_RUN_REJECTED;
    }
    for (i = 0u; i < 32u; ++i) {
        uint16_t pin = (uint16_t)((uint16_t)bank * 32u + i);
        uint8_t lvl = 0u;
        if (pin < BHMS_IO_MAX_PINS && n->io->digital_read(n->io->ctx, (uint8_t)pin, &lvl) == 0 && lvl != 0u) {
            mask |= (UINT32_C(1) << i);
        }
    }
    call->evidence = BHMS_EV_MEASURED;
    call->results[0].u = mask;
    return BHMS_RUN_DONE;
}

static uint8_t act_analog_read_ch(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t ch = (uint8_t)args[0].u;
    uint16_t raw = 0u;
    if (n->io == 0 || n->io->analog_read == 0) {
        call->error = BHMS_E_UNSUPPORTED;
        return BHMS_RUN_REJECTED;
    }
    if (n->io->analog_read(n->io->ctx, ch, &raw) != 0) {
        call->fault = 4u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_MEASURED;
    call->results[0].u = raw;
    return BHMS_RUN_DONE;
}

static uint8_t act_servo_write(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t pin = (uint8_t)args[0].u;
    uint16_t pulse_us = (uint16_t)args[1].u;
    if (n->safe_tripped || n->io == 0 || n->io->servo_write == 0) {
        call->error = n->safe_tripped ? BHMS_E_INHIBITED : BHMS_E_UNSUPPORTED;
        return BHMS_RUN_REJECTED;
    }
    if (pin_is_reserved(n, pin)) {
        call->error = BHMS_E_PRECONDITION;
        call->detail = pin;
        return BHMS_RUN_REJECTED;
    }
    n->pin_modes[pin] = BHMS_PIN_SERVO;
    if (n->io->servo_write(n->io->ctx, pin, pulse_us) != 0) {
        call->fault = 5u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = pulse_us;
    return BHMS_RUN_DONE;
}

static uint8_t act_i2c_scan(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t bus = (uint8_t)args[0].u;
    if (n->io == 0 || n->io->i2c_scan == 0 || 17u > (size_t)BHMS_MAX_RESULT) {
        call->error = BHMS_E_UNSUPPORTED;
        return BHMS_RUN_REJECTED;
    }
    memset(n->rx_scratch, 0, 16u);
    if (n->io->i2c_scan(n->io->ctx, bus, n->rx_scratch) != 0) {
        call->fault = 6u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_MEASURED;
    call->results[0].bytes.ptr = n->rx_scratch;
    call->results[0].bytes.len = 16u;
    return BHMS_RUN_DONE;
}

static uint8_t act_i2c_xfer(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t bus = (uint8_t)args[0].u;
    uint8_t addr = (uint8_t)args[1].u;
    const uint8_t *tx = args[2].bytes.ptr;
    uint8_t tx_len = args[2].bytes.len;
    uint8_t rx_len = (uint8_t)args[3].u;
    uint8_t actual_rx = 0u;
    if (n->safe_tripped || n->io == 0 || n->io->i2c_xfer == 0) {
        call->error = n->safe_tripped ? BHMS_E_INHIBITED : BHMS_E_UNSUPPORTED;
        return BHMS_RUN_REJECTED;
    }
    if ((size_t)rx_len > sizeof n->rx_scratch || (size_t)rx_len + 1u > (size_t)BHMS_MAX_RESULT) {
        call->error = BHMS_E_OUT_OF_RANGE;
        call->detail = 3u;
        return BHMS_RUN_REJECTED;
    }
    memset(n->rx_scratch, 0, rx_len);
    if (n->io->i2c_xfer(n->io->ctx, bus, addr, tx, tx_len, n->rx_scratch, rx_len, &actual_rx) != 0) {
        call->fault = 7u; /* NACK / bus error */
        return BHMS_RUN_FAILED;
    }
    if (actual_rx > rx_len || (size_t)actual_rx > sizeof n->rx_scratch) {
        call->fault = 7u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_MEASURED;
    call->results[0].bytes.ptr = n->rx_scratch;
    call->results[0].bytes.len = actual_rx;
    return BHMS_RUN_DONE;
}

static uint8_t act_spi_xfer(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t bus = (uint8_t)args[0].u;
    uint8_t cs_pin = (uint8_t)args[1].u;
    uint8_t mode = (uint8_t)args[2].u;
    uint16_t clk_khz = (uint16_t)args[3].u;
    const uint8_t *tx = args[4].bytes.ptr;
    uint8_t len = args[4].bytes.len;
    if (n->safe_tripped || n->io == 0 || n->io->spi_xfer == 0) {
        call->error = n->safe_tripped ? BHMS_E_INHIBITED : BHMS_E_UNSUPPORTED;
        return BHMS_RUN_REJECTED;
    }
    if (pin_is_reserved(n, cs_pin) || (size_t)len > sizeof n->rx_scratch ||
        (size_t)len + 1u > (size_t)BHMS_MAX_RESULT) {
        call->error = BHMS_E_OUT_OF_RANGE;
        return BHMS_RUN_REJECTED;
    }
    memset(n->rx_scratch, 0, len);
    if (n->io->spi_xfer(n->io->ctx, bus, cs_pin, mode, clk_khz, tx, len, n->rx_scratch) != 0) {
        call->fault = 8u;
        return BHMS_RUN_FAILED;
    }
    call->evidence = BHMS_EV_MEASURED;
    call->results[0].bytes.ptr = n->rx_scratch;
    call->results[0].bytes.len = len;
    return BHMS_RUN_DONE;
}

static uint8_t act_stop_unlatch(void *user, const bhms_value *args, bhms_call *call) {
    bhms_io_node *n = (bhms_io_node *)user;
    if (args[0].u != 1u) {
        call->error = BHMS_E_PRECONDITION;
        call->detail = 0u;
        return BHMS_RUN_REJECTED;
    }
    if (n->ep.pin_asserted) {
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }
    if (n->link_hal != 0 && n->link_hal->stop_pin != 0 &&
        n->link_hal->stop_pin(n->link_hal->ctx) != 0) {
        n->safe_tripped = 1u;
        (void)apply_safe_states(n);
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }
    n->safe_tripped = 0u;
    n->hold_active = 0u;
    bhms_set_inhibit(&n->ep, 0u);
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = n->safe_tripped;
    return BHMS_RUN_DONE;
}

static uint8_t prop_digital_read(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint8_t lvl = 0u;
    (void)fresh;
    if (n->io == 0 || n->io->digital_read == 0) return BHMS_Q_UNKNOWN;
    if (n->io->digital_read(n->io->ctx, 0u, &lvl) != 0) return BHMS_Q_INVALID;
    out->u = lvl != 0u ? 1u : 0u;
    meta->evidence = BHMS_VEV_MEASURED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}

static uint8_t prop_analog_read(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint16_t raw = 0u;
    (void)fresh;
    if (n->io == 0 || n->io->analog_read == 0) return BHMS_Q_UNKNOWN;
    if (n->io->analog_read(n->io->ctx, 0u, &raw) != 0) return BHMS_Q_INVALID;
    out->u = raw;
    meta->evidence = BHMS_VEV_MEASURED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}

static uint8_t prop_safe_tripped(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {
    bhms_io_node *n = (bhms_io_node *)user;
    (void)fresh;
    out->u = n->safe_tripped ? 1u : 0u;
    meta->evidence = BHMS_VEV_REPORTED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}

static uint8_t prop_gpio_mask_0(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {
    bhms_io_node *n = (bhms_io_node *)user;
    uint32_t mask = 0u;
    uint8_t i;
    (void)fresh;
    if (n->io == 0 || n->io->digital_read == 0) return BHMS_Q_UNKNOWN;
    for (i = 0u; i < 32u && i < BHMS_IO_MAX_PINS; ++i) {
        uint8_t lvl = 0u;
        if (n->io->digital_read(n->io->ctx, i, &lvl) == 0 && lvl != 0u) mask |= (UINT32_C(1) << i);
    }
    out->u = mask;
    meta->evidence = BHMS_VEV_MEASURED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}

static uint8_t io_stop(void *user, uint8_t reason, uint8_t *evidence) {
    bhms_io_node *n = (bhms_io_node *)user;
    (void)reason;
    n->safe_tripped = 1u;
    if (!apply_safe_states(n)) {
        *evidence = BHMS_EV_NONE;
        return BHMS_STOPACK_INITIATED; /* latch set, no confirmation */
    }
    *evidence = BHMS_EV_REPORTED;
    return BHMS_STOPACK_CONFIRMED;
}

static uint8_t io_hold(void *user, uint8_t resource_mask, uint32_t fence) {
    bhms_io_node *n = (bhms_io_node *)user;
    (void)fence;
    if (resource_mask == 0u || (resource_mask & (uint8_t)~BHMS_IO_RES_ALL) != 0u)
        return BHMS_HOLD_UNCONFIRMED;
    n->hold_active = (uint8_t)(n->hold_active | resource_mask);
    n->safe_tripped = 1u;
    return apply_safe_states(n) ? BHMS_HOLD_REPORTED : BHMS_HOLD_UNCONFIRMED;
}

BHMS_FIELDS(io_dig_in) = { BHMS_U8_RANGE(0, BHMS_IO_MAX_PINS - 1u), BHMS_BOOL() };
BHMS_FIELDS(io_dig_out) = { BHMS_U8() };
BHMS_FIELDS(io_pwm_in) = { BHMS_U8_RANGE(0, BHMS_IO_MAX_PINS - 1u), BHMS_U16() };
BHMS_FIELDS(io_pwm_out) = { BHMS_U16() };
BHMS_FIELDS(io_cfg_in) = { BHMS_U8_RANGE(0, BHMS_IO_MAX_PINS - 1u), BHMS_U8_RANGE(0, 4), BHMS_U8_RANGE(0, 1) };
BHMS_FIELDS(io_cfg_out) = { BHMS_U8() };
BHMS_FIELDS(io_mask_in) = { BHMS_U8_RANGE(0, 1) };
BHMS_FIELDS(io_mask_out) = { BHMS_U32() };
BHMS_FIELDS(io_adc_in) = { BHMS_U8_RANGE(0, 15) };
BHMS_FIELDS(io_adc_out) = { BHMS_U16() };
BHMS_FIELDS(io_servo_in) = { BHMS_U8_RANGE(0, BHMS_IO_MAX_PINS - 1u), BHMS_U16_RANGE(500, 2500) };
BHMS_FIELDS(io_servo_out) = { BHMS_U16() };
BHMS_FIELDS(io_scan_in) = { BHMS_U8_RANGE(0, 3) };
BHMS_FIELDS(io_bytes_out) = { BHMS_BYTES_T() };
BHMS_FIELDS(io_i2c_in) = { BHMS_U8_RANGE(0, 3), BHMS_U8_RANGE(8, 119), BHMS_BYTES_T(), BHMS_U8_RANGE(0, 64) };
BHMS_FIELDS(io_spi_in) = { BHMS_U8_RANGE(0, 3), BHMS_U8_RANGE(0, BHMS_IO_MAX_PINS - 1u), BHMS_U8_RANGE(0, 3), BHMS_U16_RANGE(10, 20000), BHMS_BYTES_T() };
BHMS_FIELDS(io_unlatch_in) = { BHMS_U8() };
BHMS_FIELDS(io_unlatch_out) = { BHMS_U8() };

static const bhms_action io_actions[] BHMS_PROGMEM = {
    BHMS_ACTION_RES(act_digital_write, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_dig_in), BHMS_FIELDS_REF(io_dig_out), BHMS_IO_RES_PINS),
    BHMS_ACTION_RES(act_pwm_write, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_pwm_in), BHMS_FIELDS_REF(io_pwm_out), BHMS_IO_RES_PINS),
    BHMS_ACTION_RES(act_pin_configure, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_cfg_in), BHMS_FIELDS_REF(io_cfg_out), BHMS_IO_RES_PINS),
    BHMS_ACTION(act_digital_read_mask, 0, 0u, BHMS_FIELDS_REF(io_mask_in), BHMS_FIELDS_REF(io_mask_out)),
    BHMS_ACTION(act_analog_read_ch, 0, 0u, BHMS_FIELDS_REF(io_adc_in), BHMS_FIELDS_REF(io_adc_out)),
    BHMS_ACTION_RES(act_servo_write, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_servo_in), BHMS_FIELDS_REF(io_servo_out), BHMS_IO_RES_PINS),
    BHMS_ACTION(act_i2c_scan, 0, 0u, BHMS_FIELDS_REF(io_scan_in), BHMS_FIELDS_REF(io_bytes_out)),
    BHMS_ACTION_RES(act_i2c_xfer, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_i2c_in), BHMS_FIELDS_REF(io_bytes_out), BHMS_IO_RES_I2C),
    BHMS_ACTION_RES(act_spi_xfer, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_spi_in), BHMS_FIELDS_REF(io_bytes_out), BHMS_IO_RES_SPI),
    BHMS_ACTION_RES(act_stop_unlatch, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(io_unlatch_in), BHMS_FIELDS_REF(io_unlatch_out), BHMS_IO_RES_PINS),
};

static const bhms_property io_props[] BHMS_PROGMEM = {
    BHMS_PROPERTY(prop_digital_read, BHMS_BOOL),
    BHMS_PROPERTY(prop_analog_read, BHMS_U16),
    BHMS_PROPERTY(prop_safe_tripped, BHMS_BOOL),
    BHMS_PROPERTY(prop_gpio_mask_0, BHMS_U32),
};

bhms_err bhms_io_kit_init(bhms_io_node *node, const bhms_io_hal *io, const bhms_hal *link_hal,
                          uint8_t node_id, const uint8_t digest8[8]) {
    bhms_err err;
    if (node == 0 || io == 0 || link_hal == 0 || digest8 == 0 || node_id == BHMS_NODE_BROADCAST)
        return BHMS_ERR_INVALID;
    memset(node, 0, sizeof *node);
    node->io = io;
    node->link_hal = link_hal;
    node->node_id = node_id;
    memcpy(node->digest8, digest8, 8u);
    memcpy(node->dev.digest8, digest8, 8u);
    node->dev.flags = BHMS_DEV_FENCING;
    node->dev.actions = io_actions;
    node->dev.n_actions = (uint8_t)(sizeof(io_actions) / sizeof(io_actions[0]));
    node->dev.properties = io_props;
    node->dev.n_properties = (uint8_t)(sizeof(io_props) / sizeof(io_props[0]));
    node->dev.stop = io_stop;
    node->dev.user = node;
    err = bhms_init(&node->ep, &node->dev, link_hal);
    if (err == BHMS_OK) {
        if (node_id != 0u) bhms_set_node_id(&node->ep, node_id);
        bhms_set_hold_handler(&node->ep, io_hold);
    }
    return err;
}

void bhms_io_kit_poll(bhms_io_node *node) {
    if (node != 0) bhms_poll(&node->ep);
}
