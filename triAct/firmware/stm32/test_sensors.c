#include <assert.h>
#include <stdio.h>
#include "sensors.h"

int main(void) {
    assert(rail_millivolts(0, 1500, 1650) == 0);
    assert(rail_millivolts(2686, 1500, 1650) >= 11999);
    assert(rail_millivolts(2686, 1500, 1650) <= 12004);
    assert(rail_millivolts(4095, 1500, 1650) == 0);
    assert(rail_millivolts(2686, 0, 1650) == 0);
    assert(rail_millivolts(2686, 1500, 0xffff) == 0);
    assert(rail_millivolts(2686, 4095, 1650) == 0);
    assert(rail_millivolts(2686, 100, 1650) == 0);
    for (unsigned before = 0; before < 4; ++before) {
        for (unsigned after = 0; after < 4; ++after) {
            unsigned change = before ^ after, rise = change & after, fall = change & before;
            int step = encoder_delta(before, after, rise, fall, 0);
            if (change == 1 || change == 2) {
                assert(step == 1 || step == -1);
                assert(encoder_delta(after, before, fall, rise, 0) == -step);
                assert(encoder_delta(before, after, fall, rise, 0) == 0);
                assert(encoder_delta(before, after, rise, fall, step > 0 ? INT32_MAX : INT32_MIN) == 0);
            } else assert(step == 0);
        }
    }
    assert(encoder_delta(0, 1, 1, 1, 0) == 0);
    puts("ADC scaling, invalid readings and all 16 quadrature transitions passed");
    return 0;
}
