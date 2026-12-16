#include "wire.h"
#include <string.h>

static uint16_t crc16(const uint8_t *p, unsigned count) {
  uint16_t val = 0xffffu;
  for (unsigned i = 0; i < count; ++i) {
    val ^= (uint16_t)((uint16_t)p[i] << 8);
    for (unsigned k = 0; k < 8; ++k)
      val = (uint16_t)(((uint32_t)val << 1) ^ ((val & 0x8000u) ? 0x1021u : 0u));
  }
  return val;
}

static void little(uint8_t *out, uint64_t v, unsigned bytes) {
  for (unsigned i = 0; i < bytes; ++i) {
    out[i] = (uint8_t)v;
    v >>= 8;
  }
}

enum focus_kind focus_request_byte(focus_decoder *d, uint8_t ch, uint8_t challenge[16]) {
  d->data[d->used++] = ch;
  while (d->used) {
    unsigned n = d->used < 4 ? d->used : 4;
    if (!memcmp(d->data, "FHQ1", n) || !memcmp(d->data, "FPQ1", n))
      break;
    --d->used;
    memmove(d->data, d->data + 1, d->used);
  }
  if (d->used != FOCUS_REQUEST)
    return FOCUS_INCOMPLETE;
  uint16_t got = (uint16_t)(d->data[20] | ((uint16_t)d->data[21] << 8));
  if (crc16(d->data, 20) != got) {
    --d->used;
    memmove(d->data, d->data + 1, d->used);
    return FOCUS_INCOMPLETE;
  }
  memcpy(challenge, d->data + 4, 16);
  d->used = 0;
  return d->data[1] == 'P' ? FOCUS_WITH_PARK : FOCUS_OPTICAL;
}

bool focus_byte(focus_decoder *d, uint8_t ch, uint8_t challenge[16]) {
  return focus_request_byte(d, ch, challenge) == FOCUS_OPTICAL;
}

void focus_reply(uint8_t out[FOCUS_REPLY], const uint8_t challenge[16],
                 const focus_measurement *m) {
  memcpy(out, "FHR1", 4);
  memcpy(out + 4, m->uid, 8);
  little(out + 12, m->boot, 8);
  little(out + 20, m->sequence, 4);
  memcpy(out + 24, challenge, 16);
  little(out + 40, m->start_us, 8);
  little(out + 48, m->end_us, 8);
  for (unsigned i = 0; i < FOCUS_PHASES; ++i)
    for (unsigned j = 0; j < FOCUS_CHANNELS; ++j)
      little(out + 56 + 2 * (i * FOCUS_CHANNELS + j), m->adc[i][j], 2);
  little(out + 80, crc16(out, 80), 2);
}

void focus_park_reply(uint8_t out[PARK_REPLY], const uint8_t challenge[16],
                      const focus_measurement *m, const uint8_t contacts[3]) {
  focus_reply(out, challenge, m);
  memcpy(out, "FPR1", 4);
  memcpy(out + 80, contacts, 3);
  little(out + 83, crc16(out, 83), 2);
}
