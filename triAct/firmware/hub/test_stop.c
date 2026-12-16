#include "../../loader/loader.h"
#include "hub.h"
#include <assert.h>
#include <string.h>

typedef struct {
  unsigned calls, reply;
  uint8_t rail;
} fixture;
static void rail(void *ctx, uint8_t port) { ((fixture *)ctx)->rail = port; }
static void checksum(uint8_t *b, unsigned n) {
  uint16_t c = hub_crc(b, n);
  b[n] = (uint8_t)c;
  b[n + 1] = (uint8_t)(c >> 8);
}
static bool forward(void *ctx, uint8_t port, const uint8_t *q, uint8_t *r) {
  fixture *f = ctx;
  ++f->calls;
  assert(port == 9 && !memcmp(q, "TL\1", 3) && q[3] == LD_STOP);
  uint16_t crc = hub_crc(q, 30);
  assert(q[30] == (uint8_t)crc && q[31] == (uint8_t)(crc >> 8));
  if (!f->reply)
    return false;
  memset(r, 0, 64);
  memcpy(r, "TS\1", 3);
  r[3] = LD_STOP;
  r[32] = LF_STOP;
  memcpy(r + 36, q + 16, 4);
  memcpy(r + 60, q + 30, 2);
  if (f->reply == 1)
    r[36] ^= 1; /* Correct CRC, different request. */
  if (f->reply == 2)
    r[35] = 1; /* Loader retained reconciliation. */
  if (f->reply == 3)
    r[44] = 1; /* The next claim could energize the loader without a key. */
  checksum(r, 62);
  return true;
}
static unsigned take(hub *h, hub_sample s, uint8_t port) {
  uint8_t q[HUB_RX] = {'T', 'H', 1, HUB_TAKE, port}, r[HUB_TX];
  for (unsigned i = 0; i < 8; ++i)
    q[8 + i] = (uint8_t)(h->generation >> (8 * i));
  q[16] = (uint8_t)(h->sequence + 1u);
  checksum(q, 52);
  for (unsigned i = 0; i < HUB_RX; ++i)
    assert(hub_byte(h, q[i], s, r) == (i + 1u == HUB_RX));
  return r[5];
}
int main(void) {
  hub h;
  fixture f = {0};
  hub_sample s = {.connected = true, .inputs = 0x7f, .now = 100};
  hub_init(&h, (hub_io){&f, rail, forward}, 42);
  hub_tick(&h, s);
  assert(take(&h, s, 9) == HUB_INTERLOCK && !f.rail);
  for (unsigned n = 0; n < 4; ++n) {
    f.reply = n;
    hub_service_loader_stop(&h, s.now);
    assert(h.loader_stop_pending && f.calls == n + 1u &&
           take(&h, s, 9) == HUB_INTERLOCK);
    hub_service_loader_stop(&h, s.now + 100u);
    assert(f.calls == n + 1u);
    s.now += 250u;
  }
  f.reply = 4;
  hub_service_loader_stop(&h, s.now);
  assert(!h.loader_stop_pending);
  /* A global trip must invalidate the remote even with its motor supply off. */
  s.inputs = (uint16_t)(s.inputs & (unsigned)~STOP_OK);
  hub_tick(&h, s);
  assert(!f.rail && h.loader_stop_pending);
  s.inputs = 0x7f;
  hub_tick(&h, s);
  assert(take(&h, s, 9) == HUB_INTERLOCK);
  hub_service_loader_stop(&h, s.now);
  assert(take(&h, s, 9) == HUB_OK && f.rail == 9);
  s.connected = false;
  hub_tick(&h, s);
  assert(!f.rail && h.loader_stop_pending);
  hub_service_loader_stop(&h, s.now);
  assert(!h.loader_stop_pending);
  return 0;
}
