/* TriAct bench carrier for the original non-W Raspberry Pi Pico. */
#include "hardware/adc.h"
#include "hardware/uart.h"
#include "hardware/watchdog.h"
#include "hub.h"
#include "pico/rand.h"
#include "pico/stdio_usb.h"
#include "pico/stdlib.h"

#include "pins.h"
static hub controller;
static uint32_t last_heart;
static bool beat;

static void output(unsigned pin, bool state) {
  gpio_init(pin);
  gpio_put(pin, state);
  gpio_set_dir(pin, GPIO_OUT);
}
static void strobe(unsigned pin) {
  gpio_put(pin, 1);
  busy_wait_us_32(1);
  gpio_put(pin, 0);
}
static void rail(void *ctx, uint8_t port) {
  (void)ctx;
  gpio_put(GP_MASK_OE_N,
           1); /* disable the old output before changing the selected load */
  gpio_put(GP_LOADER_REQ, 0);
  uint8_t bits = 0;
  if (port && port <= 8)
    bits = (uint8_t)(1u << (port - 1u));
  for (unsigned i = 0; i < 8; ++i) {
    gpio_put(GP_MASK_SER, (bits & 0x80u) != 0);
    strobe(GP_MASK_CLK);
    bits = (uint8_t)(bits << 1);
  }
  strobe(GP_MASK_LATCH);
  if (port == 9)
    gpio_put(GP_LOADER_REQ, 1);
  else if (port)
    gpio_put(GP_MASK_OE_N, 0);
}
static hub_sample sample(bool analog) {
  uint32_t levels = gpio_get_all();
  hub_sample s = {.connected = stdio_usb_connected(),
                  .now = to_ms_since_boot(get_absolute_time())};
  static const unsigned sense[8] = {GP_GLOBAL_Q, GP_FOCUS_Q,    GP_STOP_OK,
                                    GP_DATUM_OK, GP_CEILING_OK, GP_VIN_OK,
                                    GP_WDO_OK,   GP_ARM_EDGE};
  for (unsigned i = 0; i < 8; ++i)
    if (levels & (1u << sense[i]))
      s.inputs |= (uint16_t)(1u << i);
  if (analog)
    for (unsigned i = 0; i < 3; ++i) {
      adc_select_input(i);
      (void)adc_read();
      s.adc[i] = adc_read();
    }
  return s;
}
static void service(void) {
  hub_sample s = sample(false);
  hub_tick(&controller, s);
  if (s.now - last_heart >= 10u) {
    last_heart = s.now;
    beat = !beat;
    gpio_put(GP_HEARTBEAT, beat);
  }
  watchdog_update();
}
static bool transfer(void *ctx, uint8_t port, const uint8_t *q, uint8_t *r) {
  (void)ctx;
  uart_inst_t *u = port == 9 ? uart1 : uart0;
  unsigned de = port == 9 ? GP_LD_DE : GP_BUS_DE;
  uint64_t epoch = controller.generation;
  gpio_put(GP_BUS_DE, 0);
  gpio_put(GP_LD_DE, 0);
  if (port <= 8)
    gpio_put_masked(7u << GP_ADR0, ((uint32_t)port - 1u) << GP_ADR0);
  busy_wait_us_32(3);
  /* Bound draining even with a noisy or shorted serial cable. */
  for (unsigned n = 0; n < 64 && uart_is_readable(u); ++n)
    (void)uart_getc(u);
  if (uart_is_readable(u))
    return false;
  absolute_time_t end = make_timeout_time_ms(port == 9 ? 60 : 25);
  gpio_put(de, 1);
  busy_wait_us_32(3);
  unsigned sent = 0, got = 0;
  while (sent < POD_REQUEST_BYTES ||
         (uart_get_hw(u)->fr & UART_UARTFR_BUSY_BITS)) {
    if (sent < POD_REQUEST_BYTES && uart_is_writable(u))
      uart_get_hw(u)->dr = q[sent++];
    service();
    if (time_reached(end) || controller.generation != epoch) {
      gpio_put(de, 0);
      return false;
    }
  }
  gpio_put(de, 0);
  while (got < POD_REPLY_BYTES) {
    if (uart_is_readable(u)) {
      uint32_t data = uart_get_hw(u)->dr;
      if (data & 0xf00u)
        return false;
      r[got++] = (uint8_t)data;
    }
    service();
    if (time_reached(end) || controller.generation != epoch)
      return false;
  }
  return true;
}
int main(void) {
  output(GP_MASK_OE_N, 1);
  output(GP_LOADER_REQ, 0);
  output(GP_BUS_DE, 0);
  output(GP_LD_DE, 0);
  output(GP_MASK_SER, 0);
  output(GP_MASK_CLK, 0);
  output(GP_MASK_LATCH, 0);
  output(GP_ADR0, 0);
  output(GP_ADR1, 0);
  output(GP_ADR2, 0);
  output(GP_HEARTBEAT, 0);
  static const unsigned inputs[] = {GP_GLOBAL_Q, GP_FOCUS_Q,    GP_STOP_OK,
                                    GP_DATUM_OK, GP_CEILING_OK, GP_VIN_OK,
                                    GP_WDO_OK,   GP_ARM_EDGE};
  for (unsigned i = 0; i < sizeof(inputs) / sizeof(inputs[0]); ++i) {
    gpio_init(inputs[i]);
    gpio_pull_down(inputs[i]);
  }
  adc_init();
  adc_gpio_init(GP_DATUM_ADC);
  adc_gpio_init(GP_CEILING_ADC);
  adc_gpio_init(GP_MAIN_CURRENT);
  uart_init(uart0, 115200);
  uart_init(uart1, 115200);
  gpio_set_function(GP_BUS_TX, GPIO_FUNC_UART);
  gpio_set_function(GP_BUS_RX, GPIO_FUNC_UART);
  gpio_set_function(GP_LD_TX, GPIO_FUNC_UART);
  gpio_set_function(GP_LD_RX, GPIO_FUNC_UART);
  hub_init(&controller, (hub_io){NULL, rail, transfer}, get_rand_64());
  stdio_init_all();
  watchdog_enable(100, true);
  uint8_t out[HUB_TX];
  for (;;) {
    service();
    hub_service_loader_stop(&controller, to_ms_since_boot(get_absolute_time()));
    int c = getchar_timeout_us(0);
    if (c < 0)
      continue;
    if (hub_byte(&controller, (uint8_t)c, sample(controller.used == HUB_RX - 1),
                 out))
      stdio_put_string((const char *)out, HUB_TX, false, false);
  }
}
