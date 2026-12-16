#include "link.h"
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

uint32_t ds_crc(const char *p, size_t n) {
  uint32_t c = ~(uint32_t)0;
  for (size_t i = 0; i < n; i++) {
    c ^= (unsigned char)p[i];
    for (unsigned j = 0; j < 8; j++)
      c = (c >> 1) ^ (0xedb88320u & -(c & 1));
  }
  return ~c;
}
static bool hexn(const char *str, unsigned n, uint64_t *out) {
  uint64_t v = 0;
  for (unsigned i = 0; i < n; i++) {
    unsigned char c = str[i];
    if (c >= '0' && c <= '9')
      v = (v << 4) | (c - '0');
    else if (c >= 'a' && c <= 'f')
      v = (v << 4) | (c - 'a' + 10);
    else
      return false;
  }
  *out = v;
  return true;
}
bool ds_frame(struct link *l, struct ds *s, const char *raw, char *out,
              size_t room, uint32_t now, uint32_t inputs, uint64_t nonce) {
  if (!strcmp(raw, "DS1?")) {
    l->issued = now;
    l->pending = true;
    l->nonce = nonce;
    snprintf(out, room,
             "DS1 BENCH %016" PRIx64 " %016" PRIx64 " %016" PRIx64 " %08" PRIx32
             " %03" PRIx32 " %u %u",
             l->uid, l->boot, l->nonce, inputs, s->outputs, (unsigned)s->phase,
             (unsigned)s->fault);
    return false;
  }
  // Fixed-width transaction: DS1 uid boot one-use-challenge mode predicates
  // crc32.
  uint64_t u, b, k, flags, crc;
  bool available = l->pending && now - l->issued < 60;
  l->pending = false;
  if (strlen(raw) != 68 || strncmp(raw, "DS1 ", 4) || raw[20] != ' ' ||
      raw[37] != ' ' || raw[54] != ' ' || raw[56] != ' ' || raw[59] != ' ' ||
      !hexn(raw + 4, 16, &u) || !hexn(raw + 21, 16, &b) ||
      !hexn(raw + 38, 16, &k) || !hexn(raw + 57, 2, &flags) ||
      !hexn(raw + 60, 8, &crc) || !available || u != l->uid || b != l->boot ||
      k != l->nonce || raw[55] < '0' || raw[55] > '4' || flags > 63 ||
      crc != ds_crc(raw, 59)) {
    // A damaged/late transaction cancels the owner's live permission
    // immediately.
    s->valid_cmd = false;
    snprintf(out, room, "DS1 REFUSED");
    return false;
  }
  ds_request(s, (enum mode)(raw[55] - '0'), (unsigned)flags, now);
  snprintf(out, room, "DS1 ACK %016" PRIx64, k);
  return true;
}
