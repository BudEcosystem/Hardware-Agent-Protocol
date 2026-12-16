/* Native UART endpoint for the pod firmware. stdin/stdout carry only binary frames. */
#define _POSIX_C_SOURCE 200809L
#include "pod.h"
#include "clutch.h"
#include "load_plant.h"
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static uint64_t milliseconds(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t))
        exit(2);
    return (uint64_t)t.tv_sec * 1000u + (uint64_t)t.tv_nsec / 1000000u;
}

static void transmit(const uint8_t *b, size_t n) {
    while (n) {
        ssize_t done = write(STDOUT_FILENO, b, n);
        if (done < 0 && errno == EINTR)
            continue;
        if (done <= 0)
            exit(2);
        b += done;
        n -= (size_t)done;
    }
}

/* Optional private plant channel for the optical twin. This separate file descriptor
 * is held by the scene, never passed to the agent's BHMS device or serial gateway. */
static void plant_write(int fd, const load_plant *p) {
    if (fd < 0)
        return;
    int64_t fields[] = {p->knob, p->spindle, p->commanded, p->emitted,
                        p->stalled, p->slipped, p->takeup, p->rotor, p->upstream_takeup,
                        p->downstream_takeup, p->engagements, p->alignment_steps, p->alignment_blocked};
    uint8_t data[sizeof fields];
    for (unsigned k = 0; k < sizeof fields / sizeof fields[0]; ++k)
        for (unsigned i = 0; i < 8; ++i)
            data[8*k+i] = (uint8_t)((uint64_t)fields[k] >> (8 * i));
    if (pwrite(fd, data, sizeof data, 0) != (ssize_t)sizeof data)
        exit(2);
}
/* The DRV8428 indexer restarts at its home vector on sleep/VM loss.
 * On engagement the load model applies the difference from the physical rotor
 * phase through the same torque limits and mechanical play as commanded travel. */
typedef struct {
    bool enabled;
    unsigned index;
} translator;

static void apply_driver(translator *driver, const pod_state *pod, pod_inputs *in,
                         load_plant *plant, enum pod_pulse pulse, bool first) {
    if (!pod->permit || in->vm_mv < POD_MIN_VM_MV) {
        *driver = (translator){0};
    } else {
        if (pulse == POD_PRELOAD_PULSE) driver->index = (driver->index + 1u) % 32u;
        if (pod->bridge_enabled && !driver->enabled)
            load_plant_engage(plant, driver->index);
        driver->enabled = pod->bridge_enabled;
        if (pulse == POD_DRIVE_PULSE && driver->enabled) {
            driver->index = (driver->index + (pod->positive ? 1u : 31u)) % 32u;
            load_plant_step(plant, pod->positive, first, pod->interval_ms);
        }
    }
    in->driver_fault = !driver->enabled;
}

int main(int argc, char **argv) {
    int plant_fd = -1, rail_fd = -1, aux_permit_fd = -1, load_fd = -1, clutch_fd = -1, axis = 0;
    bool switched_logic = false;
    if (argc != 1) {
        if (argc < 5 || strcmp(argv[1], "--axis") || strcmp(argv[3], "--plant-fd"))
            return 2;
        char *end;
        long n = strtol(argv[2], &end, 10);
        if (*end || n < 1 || n > 9)
            return 2;
        axis = (int)n;
        n = strtol(argv[4], &end, 10);
        if (*end || n < 3 || n > INT_MAX)
            return 2;
        plant_fd = (int)n;
        for (int i = 5; i < argc; ++i) {
            if (axis == 9 && !strcmp(argv[i], "--logic-follows-ext")) {
                switched_logic = true;
                continue;
            }
            int *fd;
            if (!strcmp(argv[i], "--clutch-fd")) fd = &clutch_fd;
            else if (!strcmp(argv[i], "--rail-fd")) fd = &rail_fd;
            else if (!strcmp(argv[i], "--load-fd")) fd = &load_fd;
            else if (axis == 9 && !strcmp(argv[i], "--aux-permit-fd")) fd = &aux_permit_fd;
            else return 2;
            if (*fd != -1 || ++i == argc) return 2;
            n = strtol(argv[i], &end, 10);
            if (*end || n < 3 || n > INT_MAX) return 2;
            *fd = (int)n;
        }
        if ((switched_logic || aux_permit_fd >= 0) && rail_fd < 0) return 2;
    }
    pod_state p;
    pod_init(&p, 1);
    p.clutch_monitored = clutch_fd >= 0;
    clutch_scan scan = {.result=POD_CL_INVALID};
    int32_t last_hand = 0;
    pod_decoder decoder = {0};
    pod_inputs in = {.vm_mv = 12000, .driver_fault = true};
    const uint32_t uid[3] = {0x01234567, 0x89abcdef,
                             axis ? 0x13579bd0u + (unsigned)axis : 0x13579bdfu};
    translator driver = {0};
    load_plant plant = {0};
    if (load_fd >= 0) {
        FILE *profile = fdopen(load_fd, "r");
        if (!profile || !load_plant_read(&plant, profile)) return 2;
        fclose(profile);
    }
    plant_write(plant_fd, &plant);
    uint32_t t = 0;
    uint64_t last = milliseconds();
    bool powered = !switched_logic;
    uint32_t boot = 1;
    int64_t encoder_origin = 0;
    struct pollfd poller = {.fd = STDIN_FILENO, .events = POLLIN};
    for (;;) {
        int ready = poll(&poller, 1, 1);
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready < 0)
            return 2;
        bool selected_for_motion = true;
        if (rail_fd >= 0) {
            uint8_t selected = 0;
            if (pread(rail_fd, &selected, 1, 0) != 1) selected = 0;
            selected_for_motion = selected == axis;
            char local = '0';
            bool local_permit = aux_permit_fd < 0 ||
                (pread(aux_permit_fd, &local, 1, 0) == 1 && local == '1');
            in.vm_mv = selected_for_motion && local_permit ? 12000 : 0;
        }
        uint64_t now = milliseconds();
        bool supplied = !switched_logic || selected_for_motion;
        if (supplied && !powered) {
            pod_init(&p, ++boot);
            p.clutch_monitored = clutch_fd >= 0;
            scan = (clutch_scan){.result=POD_CL_INVALID};
            memset(&decoder, 0, sizeof decoder);
            t = 0;
            encoder_origin = plant.spindle;
            in.encoder = 0;
            in.driver_fault = true;
        }
        powered = supplied;
        if (!powered) {
            last = now;
            driver = (translator){0};
        }
        /* The portable core sees a deterministic 1 ms interrupt, independent of the
         * workload on the host. Do not use this to qualify real interrupt latency. */
        for (; last < now; ++last) {
            bool engaged = true;
            if (clutch_fd >= 0) {
                uint8_t event[5];
                if (pread(clutch_fd, event, sizeof event, 0) != (ssize_t)sizeof event) {
                    in.clutch = clutch_sample(&scan, 0, 0);
                    engaged = false;
                } else {
                    int32_t hand = (int32_t)((uint32_t)event[1] | (uint32_t)event[2]<<8 |
                        (uint32_t)event[3]<<16 | (uint32_t)event[4]<<24);
                    if (hand != last_hand) {
                        int64_t delta = (int64_t)hand-last_hand;
                        plant.knob += delta;
                        plant.spindle += delta;
                        last_hand=hand;
                        plant_write(plant_fd,&plant);
                    }
                    unsigned slot = scan.slot;
                    unsigned pins = (event[0] >> 2) & 3u; /* stuck-high fixture faults */
                    if (slot) pins |= event[0] & (1u << (slot-1));
                    in.clutch = clutch_sample(&scan,1,pins);
                    engaged = (event[0] & 3u) == 1;
                }
            }
            /* Sample hand movement before the tick that can enable/clock the bridge. */
            int64_t scaled = (plant.spindle - encoder_origin)*17;
            int32_t reading=(int32_t)((scaled>=0 ? scaled+37 : scaled-37)/75);
            if (reading != in.encoder) ++in.encoder_activity;
            in.encoder=reading;
            bool starting = p.mode == POD_WAKING;
            enum pod_pulse pulse = pod_tick(&p, ++t, in);
            int64_t previous_engagements = plant.engagements;
            int64_t shaft_before = plant.spindle, knob_before = plant.knob;
            apply_driver(&driver, &p, &in, &plant, pulse, starting);
            if (!engaged) { plant.spindle = shaft_before; plant.knob = knob_before; }
            if (pulse == POD_DRIVE_PULSE || previous_engagements != plant.engagements) plant_write(plant_fd, &plant);
            /* The reset witness is at the middle of one equal-width encoder
             * bin. C truncation toward zero would create a double-width bin
             * across zero and erase an edge when reversing through the datum. */
            scaled = (plant.spindle - encoder_origin) * 17;
            reading = (int32_t)((scaled >= 0 ? scaled+37 : scaled-37)/75);
            if (reading != in.encoder) ++in.encoder_activity;
            in.encoder = reading;

        }
        if (!ready)
            continue;
        uint8_t bytes[128];
        ssize_t count = read(STDIN_FILENO, bytes, sizeof(bytes));
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            return count == 0 ? 0 : 2;
        if (!powered)
            continue;
        for (ssize_t i = 0; i < count; ++i) {
            pod_request q;
            if (!pod_receive(&decoder, bytes[i], &q))
                continue;
            enum pod_status status = pod_command(&p, &q, t, in);
            apply_driver(&driver, &p, &in, &plant, POD_NO_PULSE, false);
            uint8_t reply[POD_REPLY_BYTES];
            pod_reply(reply, &p, &q, status, t, in, uid);
            transmit(reply, sizeof(reply));
        }
    }
}
