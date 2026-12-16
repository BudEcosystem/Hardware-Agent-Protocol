#ifndef TRIACT_G031_SENSORS_H
#define TRIACT_G031_SENSORS_H

#include <limits.h>
#include <stdint.h>

/* Zero means unusable and inhibits the motion core. R20/R21 = 100k/22k. */
static inline uint16_t rail_millivolts(uint32_t rail, uint32_t ref, uint32_t cal) {
    if (!ref || ref >= 4095u || rail >= 4095u || !cal || cal > 4095u) return 0;
    uint32_t vdda = (3000u * cal + ref / 2u) / ref;
    if (vdda < 2800u || vdda > 3600u) return 0;
    return (uint16_t)((rail * vdda * 122u + 4095u * 11u) / (4095u * 22u));
}

/* Return zero for ambiguous/unrepresentable counts. rising/falling contain PA0..1 only. */
static inline int encoder_delta(uint8_t previous, uint8_t current, uint32_t rising,
                                uint32_t falling, int32_t position) {
    static const int8_t delta[16] = {0,1,-1,0,-1,0,0,1,1,0,0,-1,0,-1,1,0};
    uint8_t changed = previous ^ current;
    int step = delta[(previous << 2) | current];
    if (rising != (changed & current) || falling != (changed & previous) ||
        (step > 0 && position == INT32_MAX) || (step < 0 && position == INT32_MIN)) return 0;
    return step;
}
#endif
