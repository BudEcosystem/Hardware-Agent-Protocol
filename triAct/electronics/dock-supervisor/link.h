#ifndef DS1_LINK_H
#define DS1_LINK_H
#include "policy.h"
#include <stddef.h>
struct link {
  uint64_t uid, boot, nonce;
  uint32_t issued;
  bool pending;
};
uint32_t ds_crc(const char *, size_t);
bool ds_frame(struct link *, struct ds *, const char *, char *, size_t,
              uint32_t, uint32_t, uint64_t);
#endif
