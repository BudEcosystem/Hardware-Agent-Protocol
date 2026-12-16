/* BHMS-Universal (bhms-io-kit v2) — Generic, safe-by-default real-time MCU I/O & Bus Bridge.
 * Zero dynamic allocation; supports GPIO, safe pin-mux with fail-safe defaults, PWM, Servo,
 * multi-channel ADC, I2C scan & passthrough, SPI passthrough, STOP/HOLD fail-safe latching & unlatch. */
#ifndef BHMS_IO_KIT_H
#define BHMS_IO_KIT_H

#include <stdint.h>
#include "bhms.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    BHMS_PIN_INPUT = 0,
    BHMS_PIN_INPUT_PULLUP = 1,
    BHMS_PIN_OUTPUT = 2,
    BHMS_PIN_PWM = 3,
    BHMS_PIN_SERVO = 4
};

#define BHMS_IO_MAX_PINS 64u
#define BHMS_IO_RX_SCRATCH_BYTES 96u

#define BHMS_IO_RES_PINS 0x01u
#define BHMS_IO_RES_I2C  0x02u
#define BHMS_IO_RES_SPI  0x04u
#define BHMS_IO_RES_ALL  (BHMS_IO_RES_PINS | BHMS_IO_RES_I2C | BHMS_IO_RES_SPI)

typedef struct {
    void *ctx;
    int (*pin_mode)(void *ctx, uint8_t pin, uint8_t output);
    int (*digital_write)(void *ctx, uint8_t pin, uint8_t level);
    int (*digital_read)(void *ctx, uint8_t pin, uint8_t *level);
    int (*pwm_write)(void *ctx, uint8_t pin, uint16_t duty);
    int (*analog_read)(void *ctx, uint8_t channel, uint16_t *raw);
    void (*safe_all)(void *ctx);
    /* Optional v2 universal callbacks (NULL if unsupported on a minimal target): */
    int (*pin_mode_ex)(void *ctx, uint8_t pin, uint8_t mode);
    int (*servo_write)(void *ctx, uint8_t pin, uint16_t pulse_us);
    int (*i2c_scan)(void *ctx, uint8_t bus, uint8_t mask16[16]);
    int (*i2c_xfer)(void *ctx, uint8_t bus, uint8_t addr, const uint8_t *tx, uint8_t tx_len,
                    uint8_t *rx, uint8_t rx_len, uint8_t *actual_rx);
    int (*spi_xfer)(void *ctx, uint8_t bus, uint8_t cs_pin, uint8_t mode, uint16_t clk_khz,
                    const uint8_t *tx, uint8_t len, uint8_t *rx);
    uint64_t reserved_pin_mask; /* pins that MUST NEVER be reconfigured (e.g. UART TX/RX, E-stop) */
} bhms_io_hal;

typedef struct {
    const bhms_io_hal *io;
    const bhms_hal *link_hal;
    uint8_t node_id;
    uint8_t digest8[8];
    bhms_endpoint ep;
    bhms_device dev;
    uint8_t safe_tripped;
    uint8_t hold_active;
    uint8_t pin_modes[BHMS_IO_MAX_PINS];
    uint8_t pin_safe_level[BHMS_IO_MAX_PINS];
    uint8_t rx_scratch[BHMS_IO_RX_SCRATCH_BYTES]; /* static zero-heap scratch for I2C/SPI/scan byte results */
} bhms_io_node;

/* Action table (indices 0..1 preserved from v1 for backward compatibility):
 *   0: digital_write(pin: u8, level: bool) -> (level: u8)
 *   1: pwm_write(pin: u8, duty: u16) -> (duty: u16)
 *   2: pin_configure(pin: u8, mode: u8, safe_level: u8) -> (ok: u8)
 *   3: digital_read_mask(bank: u8) -> (mask: u32)
 *   4: analog_read_ch(channel: u8) -> (raw: u16)
 *   5: servo_write(pin: u8, pulse_us: u16) -> (pulse_us: u16)
 *   6: i2c_scan(bus: u8) -> (mask: bytes[16])
 *   7: i2c_xfer(bus: u8, addr: u8, tx: bytes, rx_len: u8) -> (rx: bytes)
 *   8: spi_xfer(bus: u8, cs_pin: u8, mode: u8, clk_khz: u16, tx: bytes) -> (rx: bytes)
 *   9: stop_unlatch(token: u8) -> (safe_tripped: u8)
 * Property table (indices 0..1 preserved from v1):
 *   0: digital_in_0 (bool)
 *   1: analog_in_0 (u16)
 *   2: safe_tripped (bool)
 *   3: gpio_mask_0 (u32)
 */
bhms_err bhms_io_kit_init(bhms_io_node *node, const bhms_io_hal *io, const bhms_hal *link_hal,
                          uint8_t node_id, const uint8_t digest8[8]);
void bhms_io_kit_poll(bhms_io_node *node);

#ifdef __cplusplus
}
#endif
#endif
