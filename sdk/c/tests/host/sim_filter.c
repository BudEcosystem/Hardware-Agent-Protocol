/* Host-only optical filter. A second simulated instrument sees the physical
 * peak on stderr. The agent sees only the Compact endpoint and its sensors. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "bhms.h"
#include "bhms_hal_posix.h"
#include "filter_digest.h"

static bhms_endpoint endpoint;
static uint32_t target, peak;
static unsigned scenario, current;
static int matrix;
static int locked;

static int fault(unsigned n) { return current == n; }

static uint8_t tune(void *user, const bhms_value *args, bhms_call *call) {
    (void)user;
    target = args[0].u;
    /* In matrix mode one board serves the conformance fixture. Commands
     * 550..561 nm select the same twelve cases as distinct lab boards. */
    if (matrix) current = target >= 5500u && target <= 5610u ? (target - 5500u) / 10u : 0u;
    else current = target == 5500u ? scenario : 0u;
    peak = target;
    locked = 1;
    /* Inject drift between the controller's own check and the independent
     * read. Units are 0.1 nm. */
    if (fault(1)) peak += 5;
    if (fault(2)) peak -= 5;
    if (fault(3)) peak += 500;
    if (fault(4)) peak -= 500;
    if (fault(5) || fault(6)) locked = 0;
    if (fault(6) || fault(7) || fault(8)) peak += 500;
    call->evidence = fault(11) ? BHMS_EV_REPORTED : BHMS_EV_MEASURED;
    fprintf(stderr, "TUNE %u %u %d\n", (unsigned)target, (unsigned)peak, locked);
    fflush(stderr);
    return BHMS_RUN_DONE;
}

static uint8_t spectral_peak(void *user, uint8_t fresh, bhms_value *out, bhms_sample *sample) {
    (void)user;
    if (!fresh || !target || fault(9)) return BHMS_Q_INVALID;
    out->u = (fault(7) || fault(8)) ? target : peak;
    sample->age_ms = fault(7) ? 8000u : (fault(8) ? BHMS_AGE_UNKNOWN : 0u);
    sample->evidence = fault(10) ? BHMS_VEV_REPORTED : BHMS_VEV_MEASURED;
    return BHMS_Q_VALID;
}

static uint8_t lock_state(void *user, uint8_t fresh, bhms_value *out, bhms_sample *sample) {
    (void)user;
    if (!fresh || !target) return BHMS_Q_INVALID;
    sample->age_ms = 0;
    sample->evidence = BHMS_VEV_MEASURED;
    out->u = (uint32_t)locked;
    return BHMS_Q_VALID;
}

static uint8_t stop(void *user, uint8_t reason, uint8_t *evidence) {
    (void)user;
    (void)reason;
    *evidence = BHMS_EV_REPORTED;
    return BHMS_STOPACK_CONFIRMED;
}

BHMS_FIELDS(band) = {BHMS_U16_RANGE(4000, 7000)};
static const bhms_action actions[] = {
    BHMS_ACTION(tune, 0, BHMS_ACT_REQUIRES_LEASE, BHMS_FIELDS_REF(band), BHMS_NO_FIELDS)};
static const bhms_property properties[] = {
    BHMS_PROPERTY(spectral_peak, BHMS_U16), BHMS_PROPERTY(lock_state, BHMS_BOOL)};
static const bhms_device device = {BHMS_DIGEST8, BHMS_DEV_FENCING, actions, 1, properties, 2, stop, 0};

int main(int argc, char **argv) {
    bhms_posix px;
    const char *epoch = NULL;
    int i;
    for (i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--epoch") && i + 1 < argc) epoch = argv[++i];
        else if (!strcmp(argv[i], "--matrix")) matrix = 1;
        else if (!strcmp(argv[i], "--scenario") && i + 1 < argc) scenario = (unsigned)strtoul(argv[++i], NULL, 10);
        else return 2;
    }
    if (scenario > 11) return 2;
    bhms_posix_init(&px, 0, 1, epoch);
    if (bhms_init(&endpoint, &device, &px.hal) != BHMS_OK) return 3;
    for (;;) {
        (void)bhms_posix_wait(&px, 5);
        bhms_poll(&endpoint);
    }
}
