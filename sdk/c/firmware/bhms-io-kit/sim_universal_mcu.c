/* Host-runnable BHMS-Universal (bhms-io-kit v2) MCU simulator over POSIX stdin/stdout PTY.
 * Simulates realistic hardware modules wired to an Arduino/RP2040:
 *   - I2C bus 0 @ 0x44: Sensirion SHT31 temperature & humidity sensor (exact CRC-8 poly 0x31)
 *   - I2C bus 0 @ 0x40: TI INA219 bus voltage (5.04 V) & current (142 mA) monitor
 *   - I2C bus 0 @ 0x3C: SSD1306 OLED display (captures written commands/text)
 *   - SPI bus 0: JEDEC Flash ID (0x9F -> 0xEF 0x40 0x18) + echo
 *   - 32 GPIO pins (pins 0 & 1 reserved for UART TX/RX), PWM, Servo, 8 ADC channels.
 *
 *   sim_universal_mcu [--epoch FILE] [--temp-c 24.5] [--rh 42.0]
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bhms_hal_posix.h"
#include "bhms_io_kit.h"
#include "io_kit_digest.h"

typedef struct {
    uint8_t pin_levels[BHMS_IO_MAX_PINS];
    uint8_t pin_modes[BHMS_IO_MAX_PINS];
    uint16_t pwm_duty[BHMS_IO_MAX_PINS];
    uint16_t servo_us[BHMS_IO_MAX_PINS];
    uint16_t adc_raw[16];
    double temp_c;
    double rh_pct;
    uint8_t ina_reg;
    uint8_t oled_buf[128];
    uint8_t oled_len;
    uint32_t safe_calls;
} sim_board;

static uint8_t sht31_crc8(const uint8_t *data, size_t len) {
    uint8_t crc = 0xFFu;
    size_t i;
    int b;
    for (i = 0; i < len; ++i) {
        crc ^= data[i];
        for (b = 0; b < 8; ++b)
            crc = (crc & 0x80u) ? (uint8_t)((crc << 1) ^ 0x31u) : (uint8_t)(crc << 1);
    }
    return crc;
}

static int sim_pin_mode(void *ctx, uint8_t pin, uint8_t output) {
    sim_board *b = (sim_board *)ctx;
    if (pin >= BHMS_IO_MAX_PINS) return -1;
    b->pin_modes[pin] = output ? BHMS_PIN_OUTPUT : BHMS_PIN_INPUT;
    return 0;
}

static int sim_pin_mode_ex(void *ctx, uint8_t pin, uint8_t mode) {
    sim_board *b = (sim_board *)ctx;
    if (pin >= BHMS_IO_MAX_PINS) return -1;
    b->pin_modes[pin] = mode;
    if (mode == BHMS_PIN_INPUT_PULLUP) b->pin_levels[pin] = 1u;
    return 0;
}

static int sim_digital_write(void *ctx, uint8_t pin, uint8_t level) {
    sim_board *b = (sim_board *)ctx;
    if (pin >= BHMS_IO_MAX_PINS) return -1;
    b->pin_levels[pin] = level ? 1u : 0u;
    return 0;
}

static int sim_digital_read(void *ctx, uint8_t pin, uint8_t *level) {
    sim_board *b = (sim_board *)ctx;
    if (pin >= BHMS_IO_MAX_PINS) return -1;
    *level = b->pin_levels[pin];
    return 0;
}

static int sim_pwm_write(void *ctx, uint8_t pin, uint16_t duty) {
    sim_board *b = (sim_board *)ctx;
    if (pin >= BHMS_IO_MAX_PINS) return -1;
    b->pwm_duty[pin] = duty;
    return 0;
}

static int sim_servo_write(void *ctx, uint8_t pin, uint16_t pulse_us) {
    sim_board *b = (sim_board *)ctx;
    if (pin >= BHMS_IO_MAX_PINS) return -1;
    b->servo_us[pin] = pulse_us;
    return 0;
}

static int sim_analog_read(void *ctx, uint8_t ch, uint16_t *raw) {
    sim_board *b = (sim_board *)ctx;
    if (ch >= 16u) return -1;
    *raw = b->adc_raw[ch];
    return 0;
}

static void sim_safe_all(void *ctx) {
    sim_board *b = (sim_board *)ctx;
    size_t i;
    b->safe_calls++;
    for (i = 0; i < BHMS_IO_MAX_PINS; ++i) {
        b->pwm_duty[i] = 0u;
        b->servo_us[i] = 0u;
    }
}

static int sim_i2c_scan(void *ctx, uint8_t bus, uint8_t mask16[16]) {
    (void)ctx;
    memset(mask16, 0, 16u);
    if (bus != 0u) return 0;
    /* Present devices on bus 0: 0x3C (SSD1306), 0x40 (INA219), 0x44 (SHT31) */
    mask16[0x3Cu / 8u] |= (uint8_t)(1u << (0x3Cu % 8u));
    mask16[0x40u / 8u] |= (uint8_t)(1u << (0x40u % 8u));
    mask16[0x44u / 8u] |= (uint8_t)(1u << (0x44u % 8u));
    return 0;
}

static int sim_i2c_xfer(void *ctx, uint8_t bus, uint8_t addr, const uint8_t *tx, uint8_t tx_len,
                        uint8_t *rx, uint8_t rx_len, uint8_t *actual_rx) {
    sim_board *b = (sim_board *)ctx;
    *actual_rx = 0u;
    if (bus != 0u) return -1;
    if (addr == 0x44u) { /* SHT31 */
        if (rx_len >= 6u) {
            uint16_t t_raw = (uint16_t)(((b->temp_c + 45.0) / 175.0) * 65535.0);
            uint16_t rh_raw = (uint16_t)((b->rh_pct / 100.0) * 65535.0);
            rx[0] = (uint8_t)(t_raw >> 8);
            rx[1] = (uint8_t)(t_raw & 0xFFu);
            rx[2] = sht31_crc8(rx, 2u);
            rx[3] = (uint8_t)(rh_raw >> 8);
            rx[4] = (uint8_t)(rh_raw & 0xFFu);
            rx[5] = sht31_crc8(rx + 3, 2u);
            *actual_rx = 6u;
        }
        return 0;
    }
    if (addr == 0x40u) { /* INA219 */
        if (tx_len >= 1u) b->ina_reg = tx[0];
        if (rx_len >= 2u) {
            if (b->ina_reg == 0x02u) {
                /* Bus voltage: 5.04 V => 1260 * 4mV, shifted left by 3 bits */
                uint16_t vreg = (uint16_t)(1260u << 3);
                rx[0] = (uint8_t)(vreg >> 8);
                rx[1] = (uint8_t)(vreg & 0xFFu);
            } else if (b->ina_reg == 0x04u) {
                /* Current: 142 mA (1 mA/LSB) + 35 mA if relay pin 7 is active */
                uint16_t ma = (uint16_t)(142u + (b->pin_levels[7] ? 35u : 0u));
                rx[0] = (uint8_t)(ma >> 8);
                rx[1] = (uint8_t)(ma & 0xFFu);
            } else {
                rx[0] = 0x39u;
                rx[1] = 0x9Fu;
            }
            *actual_rx = 2u;
        }
        return 0;
    }
    if (addr == 0x3Cu) { /* SSD1306 OLED */
        if (tx_len > 0u) {
            uint8_t copy_n = tx_len < sizeof b->oled_buf ? tx_len : (uint8_t)sizeof b->oled_buf;
            memcpy(b->oled_buf, tx, copy_n);
            b->oled_len = copy_n;
        }
        if (rx_len >= 1u) {
            rx[0] = 0x40u; /* display on, ready */
            *actual_rx = 1u;
        }
        return 0;
    }
    return -1; /* NACK */
}

static int sim_spi_xfer(void *ctx, uint8_t bus, uint8_t cs_pin, uint8_t mode, uint16_t clk_khz,
                        const uint8_t *tx, uint8_t len, uint8_t *rx) {
    (void)ctx; (void)bus; (void)cs_pin; (void)mode; (void)clk_khz;
    if (len >= 4u && tx[0] == 0x9Fu) {
        rx[0] = 0x00u; rx[1] = 0xEFu; rx[2] = 0x40u; rx[3] = 0x18u;
        return 0;
    }
    if (len > 0u) memcpy(rx, tx, len);
    return 0;
}

int main(int argc, char **argv) {
    const char *epoch_path = NULL;
    sim_board board;
    bhms_io_hal io;
    bhms_posix px;
    bhms_io_node node;
    uint8_t digest8[8] = BHMS_DIGEST8;
    int i;

    memset(&board, 0, sizeof board);
    board.temp_c = 23.8;
    board.rh_pct = 41.5;
    board.adc_raw[0] = 512u;
    board.adc_raw[1] = 2048u;
    board.adc_raw[2] = 3300u;
    board.pin_levels[2] = 1u; /* simulated reed switch closed on D2 */

    for (i = 1; i + 1 < argc; i += 2) {
        if (strcmp(argv[i], "--epoch") == 0) epoch_path = argv[i + 1];
        else if (strcmp(argv[i], "--temp-c") == 0) board.temp_c = atof(argv[i + 1]);
        else if (strcmp(argv[i], "--rh") == 0) board.rh_pct = atof(argv[i + 1]);
        else return 2;
    }

    memset(&io, 0, sizeof io);
    io.ctx = &board;
    io.pin_mode = sim_pin_mode;
    io.pin_mode_ex = sim_pin_mode_ex;
    io.digital_write = sim_digital_write;
    io.digital_read = sim_digital_read;
    io.pwm_write = sim_pwm_write;
    io.servo_write = sim_servo_write;
    io.analog_read = sim_analog_read;
    io.safe_all = sim_safe_all;
    io.i2c_scan = sim_i2c_scan;
    io.i2c_xfer = sim_i2c_xfer;
    io.spi_xfer = sim_spi_xfer;
    io.reserved_pin_mask = 0x03ull; /* reserve pins 0 & 1 (UART TX/RX) */

    bhms_posix_init(&px, 0, 1, epoch_path);
    if (bhms_io_kit_init(&node, &io, &px.hal, 0u, digest8) != BHMS_OK) return 3;
    for (;;) {
        (void)bhms_posix_wait(&px, 5);
        bhms_io_kit_poll(&node);
    }
}
