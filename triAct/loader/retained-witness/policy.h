#ifndef CASSETTE_WITNESS_H
#define CASSETTE_WITNESS_H
#include <stdbool.h>
#include <stdint.h>
enum { NOPT = 10 };
enum station {
  NEAR_OPEN,
  NEAR_GRIP,
  FAR_OPEN,
  FAR_GRIP,
  J_BOLT,
  J_KEY,
  G_OPEN,
  G_CLOSED,
  G_BOLT,
  G_KEY
};
typedef struct {
  uint16_t dark[NOPT], active[NOPT][NOPT], shunt[NOPT], idle_shunt;
  uint16_t force_word, elapsed_us;
  uint16_t carrier, readback[4];
  uint8_t previous_command;
  bool force_ack;
} cw_sample;
typedef struct {
  uint16_t bright_min[NOPT], dark_max[NOPT], force_lo, force_hi;
  bool commissioned;
} cw_profile;
typedef struct {
  uint8_t bits;
  bool valid;
} cw_result;
typedef struct {
  uint8_t previous;
  bool healthy;
} cw_filter;
cw_result cw_publish(cw_filter *, cw_result);
cw_result cw_evaluate(const cw_sample *, const cw_profile *);
#endif
