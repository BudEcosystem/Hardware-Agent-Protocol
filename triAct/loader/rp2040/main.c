/* Pico with two UARTs, two TCA9535 inputs, three STEP/DIR carriers and three
 * independent RC-positioned mechanisms. Hardware gating is specified in
 * wiring.md. */
#include "hardware/i2c.h"
#include "hardware/pwm.h"
#include "hardware/sync.h"
#include "hardware/uart.h"
#include "hardware/watchdog.h"
#include "loader.h"
#include "pico/rand.h"
#include "pico/stdlib.h"
#include <string.h>
#ifdef TRIACT_RETAINED_CASSETTE
#include "hardware/clocks.h"
#include "retained_pwm.h"
#endif

enum {
  EXT_DE = 2,
  AUX_DE = 3,
  MOTION_OK = 6,
  CONDENSER_OK = 28,
  CHAIN_OK = 7,
  RUN_REQUEST = 19,
  BRAKE_RELEASE = 20,
  AUX_REQUEST = 27
};
static const uint step[3] = {10, 11, 12}, dir[3] = {13, 14, 15},
                  wake[3] = {21, 22, 26}, servo[3] = {16, 17, 18};
static const unsigned period_us[3] = {
    2000, 500, 1666}; /* commission against actual travel, pitch and current */
static volatile int step_axis = -1;
static volatile uint32_t refreshed_us;
static uint32_t next_step, low_at;
static bool pulse_hi;
static unsigned moving_slot;
static enum action current;
static uint32_t sample, io_sample_at;
static bool io_configured;
static volatile bool irq_inhibit;
static loader machine;
static uint32_t ms(void) { return to_ms_since_boot(get_absolute_time()); }
static bool physical_permit(void) {
  bool glass = gpio_get(MOTION_OK) && gpio_get(CHAIN_OK);
#ifdef TRIACT_SPLIT_SUPPLY
  glass = glass && !gpio_get(CONDENSER_OK);
#endif
  return glass;
}
static bool physical_aux_permit(void) {
#ifdef TRIACT_SPLIT_SUPPLY
  return gpio_get(CHAIN_OK) && gpio_get(CONDENSER_OK) && !gpio_get(MOTION_OK);
#else
  return physical_permit();
#endif
}
#include "motion_io.h"
static bool reg_write(uint8_t address, uint8_t reg, uint8_t value) {
  uint8_t data[] = {reg, value};
  return i2c_write_timeout_us(i2c0, address, data, 2, false, 800) == 2;
}
static bool read_inputs(uint8_t address, uint16_t *out) {
  uint8_t reg = 0x00, data[2];
  if (i2c_write_timeout_us(i2c0, address, &reg, 1, true, 800) != 1 ||
      i2c_read_timeout_us(i2c0, address, data, 2, false, 800) != 2)
    return false;
  *out = (uint16_t)(data[0] | (unsigned)data[1] << 8);
  return true;
}
static uint32_t input_sense(void) {
  uint16_t a = 0, b = 0;
  uint32_t s = 0;
#ifdef TRIACT_SPLIT_SUPPLY
  s |= BIT(S_SPLIT_SUPPLY);
  if (gpio_get(CONDENSER_OK))
    s |= BIT(S_AUX_SUPPLY);
#endif
  if (gpio_get(MOTION_OK))
    s |= BIT(S_MOTION);
  if (gpio_get(CHAIN_OK))
    s |= BIT(S_CHAIN);
  if (!io_configured || !read_inputs(0x20, &a) || !read_inputs(0x21, &b))
    return s;
  static const uint8_t map_a[] = {S_RACK,   S_X_CLEAR, S_X_STAGE,
                                  S_X_SLOT, S_Y_STAGE, S_Y_SLOT};
  static const uint8_t upper_a[] = {S_JAW_OPEN, S_JAW_GRIP, S_GLASS_GRIP,
                                    S_STAGE_GLASS};
  static const uint8_t map_b[] = {
      S_SLOT_GLASS,   S_CLIP_OPEN,  S_CLIP_CLOSED, S_GATE_OPEN, S_GATE_CLOSED,
      S_INDEX_BRAKED, S_SINGLE,     S_STAGE_SAFE,  S_RECONCILE, S_STAGE_EMPTY,
      S_SLOT_EMPTY,   S_GRIP_EMPTY, S_BRAKE_FREE};
  for (unsigned i = 0; i < 6; i++)
    if (a & (1u << i))
      s |= BIT(map_a[i]);
  for (unsigned i = 0; i < 4; i++)
    if (a & (1u << (i + 12)))
      s |= BIT(upper_a[i]);
  for (unsigned i = 0; i < 13; i++)
    if (b & (1u << i))
      s |= BIT(map_b[i]);
  unsigned flags = (a >> 6) & 63u;
  if (flags && !(flags & (flags - 1u))) {
    for (unsigned i = 0; i < 6; i++)
      if (flags == (1u << i))
        s |= BIT(S_INDEX_VALID) | (i << S_INDEX_1);
  } else if (flags) {
    /* Multiple detents are an invalid rather than a dark in-transit code. */
    s |= BIT(S_INDEX_VALID) | (7u << S_INDEX_1);
  }
  /* A sleeping Pololu carrier shares its nFAULT pull-up with nSLEEP. Only
     an awake driver has a meaningful electronic fault indication. The
     three plug-present loops independently remain in the hard NC chain. */
  bool healthy = true;
  for (unsigned i = 0; i < 3; ++i)
    if (gpio_get(wake[i]) && !(b & (1u << (13 + i))))
      healthy = false;
  if (healthy)
    s |= BIT(S_IO_HEALTHY);
  return s;
}
static bool reached_axis(unsigned axis, uint32_t s) {
  if (axis == 0)
    return s & BIT(current == ACT_X_CLEAR  ? S_X_CLEAR
                   : current == ACT_X_SLOT ? S_X_SLOT
                                           : S_X_STAGE);
  if (axis == 1)
    return s & BIT(current == ACT_Y_SLOT ? S_Y_SLOT : S_Y_STAGE);
  return (s & BIT(S_INDEX_VALID)) && ((s >> S_INDEX_1) & 7u) + 1 == moving_slot;
}
static void drive(void *ctx, enum action a, unsigned slot) {
  (void)ctx;
  current = a;
  moving_slot = slot;
  uint32_t irq = save_and_disable_interrupts();
  if (a == ACT_HOLD && machine.index_outputs == IZ_WAKE && physical_permit() &&
      !irq_inhibit) {
    /* Stationary torque after a soft brake fault. STEP was already gated and
     * brake release dropped by index_pins. No servo is allowed to continue. */
    for (unsigned i = 0; i < 3; i++)
      pwm_set_gpio_level(servo[i], 0);
    restore_interrupts(irq);
    return;
  }
  stop_steps();
  if (a == ACT_OFF || !physical_permit() || irq_inhibit) {
    gpio_put(RUN_REQUEST, 0);
    for (unsigned i = 0; i < 3; i++)
      pwm_set_gpio_level(servo[i], 0);
    restore_interrupts(irq);
    return;
  }
  gpio_put(RUN_REQUEST, 1);
  if (a == ACT_INDEX) {
    gpio_put(dir[2], slot > ((sample >> S_INDEX_1) & 7u) + 1u);
  } else if (a >= ACT_JAW_OPEN && a <= ACT_GATE_CLOSE) {
    unsigned which = a <= ACT_JAW_GRIP ? 0 : a <= ACT_CLIP_CLOSE ? 1 : 2;
#ifdef TRIACT_RETAINED_CASSETTE
    pwm_set_gpio_level(servo[which], (uint16_t)retained_pulse_us(a));
#else
    bool high =
        (a == ACT_JAW_GRIP || a == ACT_CLIP_CLOSE || a == ACT_GATE_CLOSE);
    pwm_set_gpio_level(servo[which], high ? 1700 : 1300);
#endif
  } else if (a != ACT_HOLD) {
    unsigned i = (a == ACT_Y_SLOT || a == ACT_Y_STAGE) ? 1u : 0u;
    if (!reached_axis(i, sample)) {
      gpio_put(dir[i], i == 1 ? a == ACT_Y_STAGE : a != ACT_X_CLEAR);
      gpio_put(wake[i], 1);
      next_step = time_us_32() + 2500u;
      step_axis = (int)i;
    }
  }
  restore_interrupts(irq);
}
static void sense_and_tick(void) {
  uint32_t now = ms();
  if (now - io_sample_at >= 2) {
    io_sample_at = now;
    uint32_t observed = input_sense();
    uint32_t irq = save_and_disable_interrupts();
    if (irq_inhibit)
      loader_interrupt(&machine);
    sample = observed;
    if (step_axis >= 0 && step_axis < 2 &&
        reached_axis((unsigned)step_axis, sample))
      stop_steps();
    refreshed_us = time_us_32();
    loader_tick(&machine, now, sample);
    irq_inhibit = false;
    restore_interrupts(irq);
  }
  gpio_put(AUX_REQUEST, loader_aux_permitted(&machine, sample) &&
                            physical_aux_permit() && !irq_inhibit);
  watchdog_update();
}
static bool send_frame(uart_inst_t *uart, unsigned enable, const uint8_t *data,
                       unsigned length, uint32_t limit) {
  gpio_put(enable, 1);
  for (unsigned i = 0; i < length; i++) {
    while (!uart_is_writable(uart)) {
      if ((int32_t)(ms() - limit) >= 0)
        goto timeout;
    }
    uart_putc_raw(uart, data[i]);
  }
  while (uart_get_hw(uart)->fr & UART_UARTFR_BUSY_BITS) {
    if ((int32_t)(ms() - limit) >= 0)
      goto timeout;
  }
  gpio_put(enable, 0);
  return true;
timeout:
  gpio_put(enable, 0);
  return false;
}
static bool auxiliary(void *ctx, const uint8_t q[32], uint8_t r[64]) {
  (void)ctx;
  uint32_t limit = ms() + 43;
  unsigned count = 0;
  while (uart_is_readable(uart1))
    uart_getc(uart1);
  if (!send_frame(uart1, AUX_DE, q, 32, limit))
    return false;
  while (count < 64) {
    sense_and_tick();
    if (q[3] != 1 && q[3] != 6 &&
        (!loader_aux_permitted(&machine, sample) || !physical_aux_permit()))
      return false;
    if ((int32_t)(ms() - limit) >= 0)
      return false;
    if (uart_is_readable(uart1))
      r[count++] = (uint8_t)uart_getc(uart1);
  }
  return true;
}
static void output(uint n) {
  gpio_init(n);
  gpio_put(n, 0);
  gpio_set_dir(n, GPIO_OUT);
}
int main(void) {
  for (unsigned i = 0; i < 3; i++) {
    output(step[i]);
    output(dir[i]);
    output(wake[i]);
    output(servo[i]);
  }
  output(EXT_DE);
  output(AUX_DE);
  output(RUN_REQUEST);
  output(AUX_REQUEST);
  output(BRAKE_RELEASE);
  for (unsigned i = 6; i <= 7; i++) {
    gpio_init(i);
    gpio_pull_down(i);
  }
#ifdef TRIACT_SPLIT_SUPPLY
  gpio_init(CONDENSER_OK);
  gpio_pull_down(CONDENSER_OK);
#endif
  uart_init(uart0, 115200);
  uart_init(uart1, 115200);
  for (unsigned i = 0; i < 2; i++) {
    gpio_set_function(i, GPIO_FUNC_UART);
    gpio_set_function(i + 4, GPIO_FUNC_UART);
  }
  i2c_init(i2c0, 400000);
  gpio_set_function(8, GPIO_FUNC_I2C);
  gpio_set_function(9, GPIO_FUNC_I2C);
  io_configured = true;
  /* TCA9535 registers 6/7 configure all sixteen pins as inputs. */
  for (uint8_t dev = 0x20; dev <= 0x21; dev++)
    for (uint8_t reg = 6; reg <= 7; reg++)
      if (!reg_write(dev, reg, 0xff))
        io_configured = false;
  for (unsigned i = 0; i < 3; i++) {
    gpio_set_function(servo[i], GPIO_FUNC_PWM);
    uint s = pwm_gpio_to_slice_num(servo[i]);
    pwm_config c = pwm_get_default_config();
#ifdef TRIACT_RETAINED_CASSETTE
    pwm_config_set_clkdiv(&c, (float)clock_get_hz(clk_sys) / 1000000.0f);
#else
    pwm_config_set_clkdiv(&c, 125.0f);
#endif
    pwm_config_set_wrap(&c, 19999);
    pwm_init(s, &c, true);
    pwm_set_gpio_level(servo[i], 0);
  }
  uint64_t boot = get_rand_64();
  if (!boot)
    boot = 1;
  loader_init(&machine, (loader_io){NULL, auxiliary, drive, index_pins}, boot);
  repeating_timer_t timer;
  if (!add_repeating_timer_us(-50, pulse_tick, NULL, &timer))
    return 1;
  watchdog_enable(150, true);
  for (;;) {
    sense_and_tick();
    if (uart_is_readable(uart0)) {
      uint8_t r[64];
      if (loader_receive(&machine, (uint8_t)uart_getc(uart0), ms(), sample,
                         r)) {
        sense_and_tick(); /* Apply GP27 before acknowledging a local CLAIM or
                             STOP. */
        send_frame(uart0, EXT_DE, r, 64, ms() + 12);
      }
    }
  }
}
