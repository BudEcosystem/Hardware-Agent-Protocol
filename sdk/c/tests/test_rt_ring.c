/* Unit & determinism tests for BHMS C11 Hard-RT SPSC Shared-Memory Ring & Inner Loop. */
#define _POSIX_C_SOURCE 200809L

#include "bhms_rt.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "CHECK failed at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        exit(1); \
    } \
} while (0)

typedef struct {
    int apply_calls;
    int failsafe_calls;
    char last_reason[64];
    double last_vals[BHMS_RT_MAX_AXES];
    bhms_rt_state_t last_state;
} spy_t;

static void spy_apply(const double *vals, uint32_t n, bhms_rt_state_t state, uint64_t now_ns, void *user) {
    (void)now_ns;
    spy_t *s = (spy_t *)user;
    s->apply_calls++;
    s->last_state = state;
    for (uint32_t i = 0; i < n; ++i) {
        s->last_vals[i] = vals[i];
    }
}

static void spy_failsafe(const double *vals, uint32_t n, bhms_rt_state_t state, const char *reason,
                         uint64_t now_ns, void *user) {
    (void)now_ns;
    spy_t *s = (spy_t *)user;
    s->failsafe_calls++;
    s->last_state = state;
    strncpy(s->last_reason, reason ? reason : "", sizeof(s->last_reason) - 1);
    for (uint32_t i = 0; i < n; ++i) {
        s->last_vals[i] = vals[i];
    }
}

static bhms_rt_config_t make_drone_cfg(void) {
    bhms_rt_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.capacity = 64;
    cfg.n_axes = 4; /* vx, vy, vz, yaw_rate */
    cfg.pre_arm_min_frames = 3;
    cfg.period_ns = 1000000ull;         /* 1 kHz */
    cfg.deadman_ns = 50000000ull;       /* 50 ms */
    cfg.pre_arm_duration_ns = 2000000ull; /* 2 ms */
    cfg.max_cmd_age_ns = 20000000ull;   /* 20 ms */
    cfg.barrier_mode = BHMS_RT_BARRIER_CLAMP;
    cfg.norm_axes_mask = 0x3u;          /* vx, vy horizontal speed norm */
    cfg.max_l2_norm = 5.0;
    cfg.initial_fence = 7u;
    double lo[4] = {-5.0, -5.0, -2.0, -90.0};
    double hi[4] = { 5.0,  5.0,  2.0,  90.0};
    double fs[4] = { 0.0,  0.0,  0.0,   0.0};
    for (int i = 0; i < 4; ++i) {
        cfg.min_bounds[i] = lo[i];
        cfg.max_bounds[i] = hi[i];
        cfg.failsafe_values[i] = fs[i];
    }
    for (uint32_t i = 4; i < BHMS_RT_MAX_AXES; ++i) {
        cfg.min_bounds[i] = NAN;
        cfg.max_bounds[i] = NAN;
    }
    return cfg;
}

static bhms_rt_slot_t make_slot(uint64_t seq, uint64_t fence, uint64_t sent_ns,
                                double vx, double vy, double vz, double yaw) {
    bhms_rt_slot_t s;
    memset(&s, 0, sizeof(s));
    s.seq = seq;
    s.fence = fence;
    s.sent_mono_ns = sent_ns;
    s.n_vals = 4;
    s.values[0] = vx;
    s.values[1] = vy;
    s.values[2] = vz;
    s.values[3] = yaw;
    return s;
}

static void test_prearm_cbf_deadman_stop_rearm(void) {
    bhms_rt_config_t cfg = make_drone_cfg();
    size_t sz = bhms_rt_shm_bytes(cfg.capacity);
    void *mem = aligned_alloc(64, (sz + 63u) & ~63u);
    CHECK(mem != NULL);
    CHECK(bhms_rt_shm_init_region(mem, sz, &cfg) == 0);

    bhms_rt_shm_t shm;
    CHECK(bhms_rt_shm_attach_mem(&shm, mem, sz) == 0);

    spy_t spy;
    memset(&spy, 0, sizeof(spy));
    bhms_rt_loop_t loop;
    bhms_rt_loop_init(&loop, shm.hdr, shm.slots, spy_apply, spy_failsafe, &spy);

    uint64_t t = 1000000000ull;

    /* 1. Pre-arm warmup: need 3 frames AND >= 2 ms elapsed */
    bhms_rt_slot_t s1 = make_slot(1, 7, t, 0, 0, 0, 0);
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &s1));
    CHECK(bhms_rt_loop_tick(&loop, t, 1000) == BHMS_RT_STATE_PRE_ARM);

    t += 1000000ull;
    bhms_rt_slot_t s2 = make_slot(2, 7, t, 0, 0, 0, 0);
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &s2));
    CHECK(bhms_rt_loop_tick(&loop, t, 1500) == BHMS_RT_STATE_PRE_ARM);

    t += 1500000ull;
    bhms_rt_slot_t s3 = make_slot(3, 7, t, 0, 0, 0, 0);
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &s3));
    CHECK(bhms_rt_loop_tick(&loop, t, 1200) == BHMS_RT_STATE_ARMED);

    /* 2. CBF Barrier: vx=4, vy=4 -> L2 norm = sqrt(32) > 5.0 -> clamped to norm 5.0; vz=10 -> clamped to 2.0 */
    t += 1000000ull;
    bhms_rt_slot_t s4 = make_slot(4, 7, t, 4.0, 4.0, 10.0, 15.0);
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &s4));
    CHECK(bhms_rt_loop_tick(&loop, t, 900) == BHMS_RT_STATE_ARMED);
    CHECK(fabs(hypot(spy.last_vals[0], spy.last_vals[1]) - 5.0) < 1e-9);
    CHECK(fabs(spy.last_vals[2] - 2.0) < 1e-9);
    CHECK(atomic_load(&shm.hdr->clamped_count) == 1u);

    /* 3. Stale fence and non-finite commands rejected without changing output */
    t += 1000000ull;
    bhms_rt_slot_t bad_fence = make_slot(5, 6, t, 1.0, 0.0, 0.0, 0.0);
    bhms_rt_slot_t bad_nan   = make_slot(6, 7, t, NAN, 0.0, 0.0, 0.0);
    bhms_rt_slot_t stale_age = make_slot(7, 7, t - 30000000ull, 1.0, 0.0, 0.0, 0.0);
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &bad_fence));
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &bad_nan));
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &stale_age));
    CHECK(bhms_rt_loop_tick(&loop, t, 800) == BHMS_RT_STATE_ARMED);
    CHECK(atomic_load(&shm.hdr->rejected_count) == 3u);

    /* 4. Monotonic Deadman Watchdog: jump +60ms with no new commands -> FAILSAFE */
    t += 60000000ull;
    CHECK(bhms_rt_loop_tick(&loop, t, 500) == BHMS_RT_STATE_FAILSAFE);
    CHECK(spy.failsafe_calls == 1);
    CHECK(strcmp(spy.last_reason, "deadman_timeout") == 0);
    CHECK(fabs(spy.last_vals[0]) < 1e-9 && fabs(spy.last_vals[2]) < 1e-9);

    /* 5. Stop latch & lockout: latch stop, push command, verify rejected until explicit rearm */
    bhms_rt_latch_stop(shm.hdr);
    t += 1000000ull;
    bhms_rt_slot_t post_stop = make_slot(8, 7, t, 1.0, 0.0, 0.0, 0.0);
    CHECK(bhms_rt_ring_push(shm.hdr, shm.slots, &post_stop));
    CHECK(bhms_rt_loop_tick(&loop, t, 500) == BHMS_RT_STATE_STOP_LATCHED);
    CHECK(strcmp(spy.last_reason, "stop_latched") == 0);

    /* Clearing stop_latched alone WITHOUT rearm_seq must NOT unlock STOP_LATCHED */
    atomic_store(&shm.hdr->stop_latched, 0u);
    t += 1000000ull;
    CHECK(bhms_rt_loop_tick(&loop, t, 500) == BHMS_RT_STATE_STOP_LATCHED);

    /* Explicit rearm returns to PRE_ARM (requires warmup again!) */
    bhms_rt_rearm(shm.hdr);
    t += 1000000ull;
    CHECK(bhms_rt_loop_tick(&loop, t, 500) == BHMS_RT_STATE_PRE_ARM);

    free(mem);
}

static void test_file_backed_shm_and_periodic_runner(void) {
    char path[] = "/tmp/bhms_rt_test_XXXXXX";
    int tmpfd = mkstemp(path);
    CHECK(tmpfd >= 0);
    close(tmpfd);

    bhms_rt_config_t cfg = make_drone_cfg();
    cfg.period_ns = 1000000ull; /* 1 kHz */
    bhms_rt_shm_t producer, consumer;
    CHECK(bhms_rt_shm_open_file(&producer, path, &cfg) == 0);
    CHECK(bhms_rt_shm_open_file(&consumer, path, NULL) == 0);

    bhms_rt_loop_t loop;
    bhms_rt_loop_init(&loop, consumer.hdr, consumer.slots, NULL, NULL, NULL);
    /* Run 25 ticks at 1 kHz (~25 ms) */
    CHECK(bhms_rt_loop_run(&loop, 25u) == 0);
    CHECK(atomic_load(&producer.hdr->ticks_total) == 25u);
    CHECK(atomic_load(&producer.hdr->jitter_p50_ns) < 5000000ull);

    bhms_rt_shm_close(&consumer);
    bhms_rt_shm_close(&producer);
    unlink(path);
}

int main(void) {
    test_prearm_cbf_deadman_stop_rearm();
    test_file_backed_shm_and_periodic_runner();
    printf("test_rt_ring: all checks passed\n");
    return 0;
}
