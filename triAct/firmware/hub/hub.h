#ifndef TRIACT_HUB_H
#define TRIACT_HUB_H
#include "pod.h"
#include <stdbool.h>
#include <stdint.h>

enum hub_op { HUB_INFO = 1, HUB_TAKE, HUB_FORWARD, HUB_DROP };
enum hub_status {
  HUB_OK,
  HUB_INVALID,
  HUB_STALE,
  HUB_INTERLOCK,
  HUB_BUSY,
  HUB_RAIL_OFF,
  HUB_NO_REPLY
};
enum hub_input {
  GLOBAL_Q = 1,
  FOCUS_Q = 2,
  STOP_OK = 4,
  DATUM_OK = 8,
  CEILING_OK = 16,
  VIN_OK = 32,
  WDO_OK = 64,
  ARM_SENSE = 128
};
#define HUB_RX 54u
#define HUB_TX 102u
#define HUB_TTL_MS 850u

typedef struct {
  uint16_t inputs, adc[3];
  bool connected;
  uint32_t now;
} hub_sample;

typedef struct {
  void *ctx;
  void (*rail)(void *ctx, uint8_t port); /* 0 = remove every request */
  bool (*transfer)(void *ctx, uint8_t port, const uint8_t *q, uint8_t *r);
} hub_io;

typedef struct {
  hub_io io;
  uint64_t generation;
  uint32_t sequence, deadline, loader_stop_tag, next_stop_attempt;
  uint16_t previous_inputs;
  uint8_t active, used, buf[HUB_RX];
  bool connected, loader_stop_pending, stop_attempted;
} hub;

uint16_t hub_crc(const uint8_t *bytes, unsigned n);
void hub_init(hub *h, hub_io io, uint64_t boot_nonce);
void hub_tick(hub *h, hub_sample sample);
/* Called only by the outer service loop, never from within a UART transaction.
 */
void hub_service_loader_stop(hub *h, uint32_t now);
/* Pass a fresh sample on each byte. Reply contains correlated, CRC-checked pod
 * bytes on a successful FORWARD. Call hub_tick during bounded UART waits and
 * when USB is idle. */
bool hub_byte(hub *h, uint8_t byte, hub_sample s, uint8_t out[HUB_TX]);
#endif
