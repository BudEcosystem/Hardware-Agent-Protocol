#include "hub.h"
#include "../../loader/loader.h"
#include <string.h>

uint16_t hub_crc(const uint8_t *b, unsigned n) {
  uint16_t crc = 0xffffu;
  for (unsigned i = 0; i < n; ++i) {
    crc ^= (uint16_t)((unsigned)b[i] << 8);
    for (unsigned j = 0; j < 8; ++j)
      crc = (uint16_t)((crc & 0x8000u) ? (unsigned)crc << 1 ^ 0x1021u
                                       : (unsigned)crc << 1);
  }
  return crc;
}
static uint16_t word(const uint8_t *p) {
  return (uint16_t)(p[0] | (unsigned)p[1] << 8);
}
static uint32_t dword(const uint8_t *p) {
  return word(p) | (uint32_t)word(p + 2) << 16;
}
static uint64_t qword(const uint8_t *p) {
  return dword(p) | (uint64_t)dword(p + 4) << 32;
}
static void put16(uint8_t *p, uint16_t n) {
  p[0] = (uint8_t)n;
  p[1] = (uint8_t)(n >> 8);
}
static void put32(uint8_t *p, uint32_t n) {
  put16(p, (uint16_t)n);
  put16(p + 2, (uint16_t)(n >> 16));
}
static void put64(uint8_t *p, uint64_t n) {
  put32(p, (uint32_t)n);
  put32(p + 4, (uint32_t)(n >> 32));
}

static void drop(hub *h) {
  h->io.rail(h->io.ctx, 0);
  h->active = 0;
  h->sequence = 0;
  ++h->generation;
  if (!h->generation)
    ++h->generation;
}
static void request_loader_stop(hub *h) {
  ++h->loader_stop_tag;
  h->loader_stop_pending = true;
  h->stop_attempted = false;
}
void hub_init(hub *h, hub_io io, uint64_t boot_nonce) {
  *h = (hub){.io = io, .generation = boot_nonce};
  drop(h);
  h->loader_stop_tag = (uint32_t)boot_nonce;
  request_loader_stop(h);
}
static bool allowed(uint8_t port, uint16_t inputs) {
#ifdef TRIACT_NATIVE_XY_DOCK
  if (((port==3 || port==4) && (inputs & 0x100u)) || (port==9 && (inputs & 0x200u)))
    return false;
#endif
  unsigned mask = GLOBAL_Q | STOP_OK | VIN_OK | WDO_OK;
  if (port <= 2)
    mask |= FOCUS_Q | DATUM_OK | CEILING_OK;
  return (inputs & mask) == mask;
}
void hub_tick(hub *h, hub_sample s) {
  const unsigned global = GLOBAL_Q | STOP_OK | VIN_OK | WDO_OK;
  if ((h->connected && !s.connected) ||
      (h->previous_inputs & ~s.inputs & global) ||
      (h->active == 9 && s.now - h->deadline < 0x80000000u))
    request_loader_stop(h);
  if (h->connected != s.connected) {
    h->used = 0;
    drop(h);
    h->connected = s.connected;
  } else if (!h->active && ((s.inputs ^ h->previous_inputs) & 0x7fu)) {
    /* A grant prepared before the operator re-armed cannot start a new move. */
    drop(h);
  } else if (h->active && (!allowed(h->active, s.inputs) ||
                           s.now - h->deadline < 0x80000000u))
    drop(h);
  h->previous_inputs = s.inputs;
}
static bool valid_reply(const uint8_t *q, const uint8_t *r, bool local_loader) {
  bool header = local_loader
                    ? (!memcmp(r, "TS\1", 3) && dword(r + 36) == dword(q + 16))
                    : (!memcmp(r, "TR\1", 3) && dword(r + 4) == dword(q + 12));
  return header && r[3] == q[3] && word(r + 60) == word(q + 30) &&
         word(r + 62) == hub_crc(r, 62);
}
void hub_service_loader_stop(hub *h, uint32_t now) {
  if (!h->loader_stop_pending ||
      (h->stop_attempted && now - h->next_stop_attempt >= 0x80000000u))
    return;
  h->stop_attempted = true;
  h->next_stop_attempt = now + 250u;
  uint32_t tag = h->loader_stop_tag;
  uint8_t q[POD_REQUEST_BYTES] = {'T', 'L', 1, LD_STOP}, r[POD_REPLY_BYTES];
  put32(q + 16, tag);
  put16(q + 30, hub_crc(q, 30));
  if (h->io.transfer(h->io.ctx, 9, q, r) && valid_reply(q, r, true) &&
      r[4] == LD_OK && !r[5] && !r[7] && !dword(r + 16) && r[32] == LF_STOP &&
      !r[35] && !r[44] && h->loader_stop_tag == tag)
    h->loader_stop_pending = false;
}
static enum hub_status command(hub *h, hub_sample s, uint8_t *body) {
  const uint8_t *q = h->buf, *pod = q + 20;
  uint8_t op = q[3], port = q[4];
  uint32_t seq = dword(q + 16);
  if (!s.connected || q[5] || q[6] || q[7] || port > 9)
    return HUB_INVALID;
  if (op != HUB_FORWARD) {
    for (unsigned i = 0; i < POD_REQUEST_BYTES; ++i)
      if (pod[i])
        return HUB_INVALID;
  }
  if (op == HUB_INFO) {
    if (port) return HUB_INVALID;
    /* The historical v1 INFO returned a zero-filled 64-byte body. */
    memcpy(body, "SRH\1", 4);
    return HUB_OK;
  }
  if (op == HUB_DROP && !port) {
    drop(h);
    request_loader_stop(h);
    return HUB_OK;
  } /* priority global inhibit */
  if (!port || op < HUB_TAKE || op > HUB_DROP)
    return HUB_INVALID;
  if (qword(q + 8) != h->generation || !seq || seq != h->sequence + 1u)
    return HUB_STALE;
  h->sequence = seq;
  if (op == HUB_DROP) {
    if (h->active != port)
      return HUB_RAIL_OFF;
    drop(h);
    return HUB_OK;
  }
  if (op == HUB_TAKE) {
    if (h->active)
      return HUB_BUSY;
    if (!allowed(port, s.inputs) || (port == 9 && h->loader_stop_pending))
      return HUB_INTERLOCK;
    h->active = port;
    h->deadline = s.now + HUB_TTL_MS;
    h->io.rail(h->io.ctx, port);
    return HUB_OK;
  }
  bool local_loader = port == 9 && !memcmp(pod, "TL\1", 3);
  if ((!local_loader && memcmp(pod, "TP\1", 3)) || pod[3] < 1 ||
      pod[3] > (local_loader ? LD_AUX_ENABLE : POD_RECOVER_MANUAL) ||
      (!local_loader && pod[3] >= POD_PROBE_REFERENCE && port != 3 && port != 4) ||
      word(pod + 28) || word(pod + 30) != hub_crc(pod, 30))
    return HUB_INVALID;
  if (local_loader && dword(pod + 24))
    return HUB_INVALID;
  bool passive = local_loader ? (pod[3] == LD_READ || pod[3] == LD_STOP)
                              : (pod[3] == POD_READ || pod[3] == POD_STOP);
  if (!passive && h->active != port)
    return HUB_RAIL_OFF;
  uint64_t before = h->generation;
  bool matched = h->io.transfer(h->io.ctx, port, pod, body) &&
                 valid_reply(pod, body, local_loader);
  if (h->generation != before)
    return HUB_INTERLOCK;
  if (!matched) {
    if (h->active == port)
      drop(h); /* unknown effect: remove the requested supply */
    return HUB_NO_REPLY;
  }
  if (h->active == port && !passive &&
      (local_loader ? body[4] == LD_OK : body[8] == POD_OK))
    h->deadline = s.now + HUB_TTL_MS;
  return HUB_OK;
}
static void resync(hub *h) {
  unsigned i = 1;
  while (i < h->used &&
         (h->buf[i] != 'T' || (i + 1u < h->used && h->buf[i + 1] != 'H')))
    ++i;
  h->used = (uint8_t)(h->used - i);
  memmove(h->buf, h->buf + i, h->used);
}
bool hub_byte(hub *h, uint8_t b, hub_sample s, uint8_t out[HUB_TX]) {
  hub_tick(h, s);
  if (!s.connected)
    return false;
  h->buf[h->used++] = b;
  if (h->buf[0] != 'T' || (h->used > 1 && h->buf[1] != 'H'))
    resync(h);
  if (h->used < HUB_RX)
    return false;
  uint16_t tag = word(h->buf + 52);
  if (h->buf[2] != 1 || hub_crc(h->buf, 52) != tag) {
    resync(h);
    return false;
  }
  h->used = 0;
  memset(out, 0, HUB_TX);
  memcpy(out, "TS\1", 3);
  out[3] = h->buf[3];
  out[4] = h->buf[4];
  memcpy(out + 16, h->buf + 16, 4);
  enum hub_status result = command(h, s, out + 32);
  out[5] = (uint8_t)result;
  if (result != HUB_OK)
    memset(out + 32, 0, 64);
  put16(out + 6, s.inputs);
  put64(out + 8, h->generation);
  out[20] = h->active;
  out[21] = (uint8_t)h->loader_stop_pending;
  put16(out + 22, h->active ? (uint16_t)(h->deadline - s.now) : 0);
  for (unsigned i = 0; i < 3; ++i)
    put16(out + 24 + 2 * i, s.adc[i]);
  put16(out + 30, tag);
  put32(out + 96, h->sequence);
  put16(out + 100, hub_crc(out, 100));
  return true;
}
