/* Standalone BHMS C11 Hard-Real-Time Inner-Loop Daemon (`bhms_rt_daemon`).
 *
 * Attaches to an existing BHMS_RT_SHM_V1 file created by Python/TypeScript (or creates one),
 * optionally locks memory and requests SCHED_FIFO, and runs the GC-immune periodic control
 * loop at the header's configured `period_ns` until `shutdown_req` or SIGTERM/SIGINT.
 */
#define _POSIX_C_SOURCE 200809L

#include "bhms_rt.h"

#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static bhms_rt_shm_header_t *g_hdr = NULL;

static void on_signal(int sig) {
    (void)sig;
    if (g_hdr) {
        bhms_rt_request_shutdown(g_hdr);
    }
}

int main(int argc, char **argv) {
    const char *shm_path = NULL;
    int sched_prio = 0;
    uint64_t max_ticks = 0u;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--shm") == 0 && i + 1 < argc) {
            shm_path = argv[++i];
        } else if (strcmp(argv[i], "--priority") == 0 && i + 1 < argc) {
            sched_prio = atoi(argv[++i]);
        } else if (strcmp(argv[i], "--max-ticks") == 0 && i + 1 < argc) {
            max_ticks = strtoull(argv[++i], NULL, 10);
        }
    }
    if (!shm_path) {
        fprintf(stderr, "usage: bhms_rt_daemon --shm <path> [--priority <1..99>] [--max-ticks <N>]\n");
        return 2;
    }

    bhms_rt_shm_t shm;
    int rc = bhms_rt_shm_open_file(&shm, shm_path, NULL);
    if (rc != 0) {
        fprintf(stderr, "bhms_rt_daemon: failed to attach %s: %d\n", shm_path, rc);
        return 1;
    }
    g_hdr = shm.hdr;
    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);

    unsigned hardened = bhms_rt_harden_process(sched_prio);
    bhms_rt_loop_t loop;
    bhms_rt_loop_init(&loop, shm.hdr, shm.slots, NULL, NULL, NULL);

    /* Signal readiness on stdout (single JSON line, flushed immediately). */
    fprintf(stdout, "{\"ready\":true,\"mlocked\":%s,\"schedFifo\":%s,\"periodNs\":%llu,\"deadmanNs\":%llu}\n",
            (hardened & 1u) ? "true" : "false",
            (hardened & 2u) ? "true" : "false",
            (unsigned long long)shm.hdr->period_ns,
            (unsigned long long)shm.hdr->deadman_ns);
    fflush(stdout);

    rc = bhms_rt_loop_run(&loop, max_ticks);
    bhms_rt_shm_close(&shm);
    return rc == 0 ? 0 : 1;
}
