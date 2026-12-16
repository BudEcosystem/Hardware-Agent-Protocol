#ifndef TRIACT_FOCUS_WIRE_H
#define TRIACT_FOCUS_WIRE_H
#include <stdbool.h>
#include <stdint.h>
#define FOCUS_REQUEST 22u
#define FOCUS_REPLY 82u
#define PARK_REPLY 85u
#define FOCUS_PHASES 3u
#define FOCUS_CHANNELS 4u
typedef struct {
  uint8_t data[FOCUS_REQUEST];
  unsigned used;
} focus_decoder;
typedef struct {
  uint8_t uid[8];
  uint64_t boot;
  uint32_t sequence;
  uint64_t start_us;
  uint64_t end_us;
  uint16_t adc[FOCUS_PHASES][FOCUS_CHANNELS];
} focus_measurement;
bool focus_byte(focus_decoder *d, uint8_t ch, uint8_t challenge[16]);
enum focus_kind { FOCUS_INCOMPLETE, FOCUS_OPTICAL, FOCUS_WITH_PARK };
enum focus_kind focus_request_byte(focus_decoder *d, uint8_t ch, uint8_t challenge[16]);
void focus_reply(uint8_t out[FOCUS_REPLY], const uint8_t challenge[16],
                 const focus_measurement *m);
void focus_park_reply(uint8_t out[PARK_REPLY], const uint8_t challenge[16],
                      const focus_measurement *m, const uint8_t contacts[3]);
#endif
