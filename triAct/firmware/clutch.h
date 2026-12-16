/* Rev D optical challenge. A slot is held for one millisecond before reading.
 * Bits 0/1 are respectively ENG/REL, positive when transmitted light is seen. */
#ifndef TRIACT_CLUTCH_H
#define TRIACT_CLUTCH_H
#include "pod.h"
typedef struct {
    uint8_t slot, engaged;
    bool bad;
    enum pod_clutch result;
} clutch_scan;

static inline enum pod_clutch clutch_sample(clutch_scan *s, unsigned elapsed, unsigned pins) {
    if (elapsed != 1 || pins > 3) {
        *s = (clutch_scan){.result=POD_CL_INVALID};
        return s->result;
    }
    if (s->slot == 0) {
        s->bad = pins != 0; /* both LEDs off */
    } else if (s->slot == 1) {
        s->engaged = (uint8_t)(pins & 1u);
        s->bad |= (pins & 2u) != 0u;
        if (!s->engaged && s->result == POD_CL_ENGAGED) s->result = POD_CL_TRANSITION;
    } else {
        s->bad |= (pins & 1u) != 0u;
        bool released = (pins & 2u) != 0u;
        s->bad |= s->engaged && released;
        s->result = s->engaged ? POD_CL_ENGAGED : released ? POD_CL_RELEASED : POD_CL_TRANSITION;
    }
    if (s->bad) s->result = POD_CL_INVALID;
    s->slot = (uint8_t)((s->slot + 1u) % 3u);
    return s->result;
}
#endif
