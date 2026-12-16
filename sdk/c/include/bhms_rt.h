/* BHMS Hard Real-Time Lock-Free SPSC Shared-Memory Ring & Inner Control Loop (C11).
 *
 * Implements the BHMS_RT_SHM_V1 zero-copy binary contract shared between a high-level
 * AI/agent process (Python / TypeScript) and a GC-immune, lock-free native C11 real-time
 * inner loop (200-1000+ Hz) enforcing:
 *   - Monotonic CLOCK_MONOTONIC deadman watchdog failsafe
 *   - Atomic stop_latched & lease-fence verification every tick
 *   - Deterministic axis & L2-norm Safety Barrier (CBF) clamping/rejection
 *   - PX4-style pre-arm warmup (min frames + duration)
 *   - CRC32C integrity and strict monotonic sequence validation
 *   - Exact wake-up jitter statistics (p50, p99, max ns) and deadline-miss tracking
 */
#ifndef BHMS_RT_H
#define BHMS_RT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L && !defined(__STDC_NO_ATOMICS__)
#include <stdatomic.h>
#include <stdalign.h>
#define BHMS_RT_ATOMIC(T) _Atomic T
#define BHMS_RT_ALIGN64   alignas(64)
#else
#error "bhms_rt.h requires C11 atomics (<stdatomic.h>)"
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define BHMS_RT_SHM_MAGIC_0 'B'
#define BHMS_RT_SHM_MAGIC_1 'R'
#define BHMS_RT_SHM_MAGIC_2 'S'
#define BHMS_RT_SHM_MAGIC_3 'H'
#define BHMS_RT_SHM_VERSION 1u
#define BHMS_RT_MAX_AXES    8u
#define BHMS_RT_HEADER_SIZE 512u
#define BHMS_RT_SLOT_SIZE   128u

typedef enum {
    BHMS_RT_STATE_IDLE         = 0u,
    BHMS_RT_STATE_PRE_ARM      = 1u,
    BHMS_RT_STATE_ARMED        = 2u,
    BHMS_RT_STATE_FAILSAFE     = 3u,
    BHMS_RT_STATE_STOP_LATCHED = 4u
} bhms_rt_state_t;

typedef enum {
    BHMS_RT_OK              = 0u,
    BHMS_RT_REJ_BAD_CRC     = 1u,
    BHMS_RT_REJ_STALE_FENCE = 2u,
    BHMS_RT_REJ_BAD_SEQ     = 3u,
    BHMS_RT_REJ_NON_FINITE  = 4u,
    BHMS_RT_REJ_OUT_OF_RANGE= 5u,
    BHMS_RT_REJ_STOP_LATCHED= 6u,
    BHMS_RT_REJ_EXPIRED_AGE = 7u,
    BHMS_RT_REJ_BAD_AXES    = 8u
} bhms_rt_reject_t;

typedef enum {
    BHMS_RT_BARRIER_CLAMP  = 0u,
    BHMS_RT_BARRIER_REJECT = 1u
} bhms_rt_barrier_mode_t;

/* Fixed 512-byte (8 cache line) shared-memory control header (little-endian). */
typedef struct {
    /* Cache line 0 (offset 0..63): immutable channel configuration */
    uint8_t  magic[4];
    uint32_t version;
    uint32_t capacity;            /* Power of 2 */
    uint32_t slot_bytes;          /* Always 128 */
    uint32_t n_axes;              /* 1..8 */
    uint32_t pre_arm_min_frames;
    uint64_t period_ns;           /* e.g., 1000000 ns for 1 kHz */
    uint64_t deadman_ns;          /* e.g., 50000000 ns for 50 ms */
    uint64_t pre_arm_duration_ns;
    uint64_t max_cmd_age_ns;      /* 0 disables command age check */
    uint32_t barrier_mode;        /* 0=clamp, 1=reject */
    uint32_t reserved0;

    /* Cache line 1 (offset 64..127): producer & authority control line */
    BHMS_RT_ALIGN64 BHMS_RT_ATOMIC(uint64_t) write_idx;
    BHMS_RT_ATOMIC(uint64_t) producer_heartbeat_ns;
    BHMS_RT_ATOMIC(uint64_t) expected_fence;
    BHMS_RT_ATOMIC(uint32_t) stop_latched;
    BHMS_RT_ATOMIC(uint32_t) rearm_seq;
    BHMS_RT_ATOMIC(uint32_t) shutdown_req;
    uint32_t norm_axes_mask;      /* Bitmask of axes subject to max_l2_norm */
    double   max_l2_norm;         /* <= 0 or NaN disables L2 norm barrier */
    uint8_t  pad1[16];

    /* Cache line 2 (offset 128..191): consumer / RT loop status counters */
    BHMS_RT_ALIGN64 BHMS_RT_ATOMIC(uint64_t) read_idx;
    BHMS_RT_ATOMIC(uint32_t) rt_state;
    BHMS_RT_ATOMIC(uint32_t) last_reject_reason;
    BHMS_RT_ATOMIC(uint64_t) ticks_total;
    BHMS_RT_ATOMIC(uint64_t) applied_count;
    BHMS_RT_ATOMIC(uint64_t) clamped_count;
    BHMS_RT_ATOMIC(uint64_t) rejected_count;
    BHMS_RT_ATOMIC(uint64_t) failsafe_trips;
    BHMS_RT_ATOMIC(uint64_t) deadline_misses;

    /* Cache line 3 (offset 192..255): consumer timestamps & wake-up jitter */
    BHMS_RT_ALIGN64 BHMS_RT_ATOMIC(uint64_t) last_tick_ns;
    BHMS_RT_ATOMIC(uint64_t) last_cmd_ns;
    BHMS_RT_ATOMIC(uint64_t) last_applied_seq;
    BHMS_RT_ATOMIC(uint64_t) last_failsafe_ns;
    BHMS_RT_ATOMIC(uint64_t) jitter_p50_ns;
    BHMS_RT_ATOMIC(uint64_t) jitter_p99_ns;
    BHMS_RT_ATOMIC(uint64_t) jitter_max_ns;
    BHMS_RT_ATOMIC(uint64_t) last_rearm_seq_seen;

    /* Cache lines 4..7 (offset 256..511): safety envelope & last actuator output */
    BHMS_RT_ALIGN64 double min_bounds[BHMS_RT_MAX_AXES];
    double max_bounds[BHMS_RT_MAX_AXES];
    double failsafe_values[BHMS_RT_MAX_AXES];
    double last_output[BHMS_RT_MAX_AXES];
} bhms_rt_shm_header_t;

/* Fixed 128-byte (2 cache line) setpoint slot. */
typedef struct {
    uint64_t seq;
    uint64_t fence;
    uint64_t sent_mono_ns;
    uint64_t exec_at_ns;
    uint32_t flags;
    uint32_t n_vals;
    uint32_t crc32c;
    uint32_t reserved;
    double   values[BHMS_RT_MAX_AXES];
    uint8_t  pad[16];
} bhms_rt_slot_t;

_Static_assert(sizeof(bhms_rt_shm_header_t) == BHMS_RT_HEADER_SIZE, "header must be 512 bytes");
_Static_assert(sizeof(bhms_rt_slot_t) == BHMS_RT_SLOT_SIZE, "slot must be 128 bytes");

typedef struct {
    uint32_t capacity;
    uint32_t n_axes;
    uint32_t pre_arm_min_frames;
    uint64_t period_ns;
    uint64_t deadman_ns;
    uint64_t pre_arm_duration_ns;
    uint64_t max_cmd_age_ns;
    uint32_t barrier_mode;
    uint32_t norm_axes_mask;
    double   max_l2_norm;
    uint64_t initial_fence;
    double   min_bounds[BHMS_RT_MAX_AXES];
    double   max_bounds[BHMS_RT_MAX_AXES];
    double   failsafe_values[BHMS_RT_MAX_AXES];
} bhms_rt_config_t;

typedef struct {
    int fd;
    size_t map_bytes;
    void *base;
    bhms_rt_shm_header_t *hdr;
    bhms_rt_slot_t *slots;
    bool owns_fd;
} bhms_rt_shm_t;

/* Callback invoked on every RT tick (zero-allocation, non-blocking). */
typedef void (*bhms_rt_apply_fn)(const double *values, uint32_t n_axes, bhms_rt_state_t state,
                                 uint64_t now_ns, void *user);

/* Callback invoked on failsafe / stop transition. */
typedef void (*bhms_rt_failsafe_fn)(const double *failsafe_values, uint32_t n_axes,
                                    bhms_rt_state_t new_state, const char *reason,
                                    uint64_t now_ns, void *user);

/* --- CRC32C & clock helpers --- */
uint32_t bhms_rt_crc32c(const void *data, size_t len);
uint32_t bhms_rt_slot_crc(const bhms_rt_slot_t *slot);
uint64_t bhms_rt_monotonic_ns(void);
size_t   bhms_rt_shm_bytes(uint32_t capacity);

/* --- Shared-memory lifecycle --- */
int  bhms_rt_shm_init_region(void *mem, size_t bytes, const bhms_rt_config_t *cfg);
int  bhms_rt_shm_attach_mem(bhms_rt_shm_t *shm, void *mem, size_t bytes);
int  bhms_rt_shm_open_file(bhms_rt_shm_t *shm, const char *path, const bhms_rt_config_t *create_cfg);
void bhms_rt_shm_close(bhms_rt_shm_t *shm);

/* --- Lock-free SPSC ring operations --- */
bool bhms_rt_ring_push(bhms_rt_shm_header_t *hdr, bhms_rt_slot_t *slots, const bhms_rt_slot_t *in_slot);
bool bhms_rt_ring_pop(bhms_rt_shm_header_t *hdr, const bhms_rt_slot_t *slots, bhms_rt_slot_t *out_slot);

/* --- Authority & stop controls (lock-free, callable from any thread/process) --- */
void bhms_rt_latch_stop(bhms_rt_shm_header_t *hdr);
void bhms_rt_set_fence(bhms_rt_shm_header_t *hdr, uint64_t fence);
void bhms_rt_rearm(bhms_rt_shm_header_t *hdr);
void bhms_rt_request_shutdown(bhms_rt_shm_header_t *hdr);

/* --- Hard-RT inner loop state machine & periodic runner --- */
typedef struct {
    bhms_rt_shm_header_t *hdr;
    bhms_rt_slot_t *slots;
    bhms_rt_apply_fn on_apply;
    bhms_rt_failsafe_fn on_failsafe;
    void *user;

    /* Internal loop state (consumer-only, never touched by producer) */
    uint64_t last_seq;
    uint64_t pre_arm_start_ns;
    uint32_t pre_arm_frames;
    uint64_t last_valid_cmd_ns;
    uint32_t last_rearm_seen;
    double   current_output[BHMS_RT_MAX_AXES];

    /* Bounded ring of recent wake-up jitter samples for lock-free p50/p99 computation */
    uint64_t jitter_ring[256];
    uint32_t jitter_count;
    uint32_t jitter_pos;
    uint64_t jitter_max;
} bhms_rt_loop_t;

void bhms_rt_loop_init(bhms_rt_loop_t *loop, bhms_rt_shm_header_t *hdr, bhms_rt_slot_t *slots,
                       bhms_rt_apply_fn on_apply, bhms_rt_failsafe_fn on_failsafe, void *user);

/* Execute exactly one deterministic RT tick at monotonic timestamp `now_ns` (and optional wake jitter). */
bhms_rt_state_t bhms_rt_loop_tick(bhms_rt_loop_t *loop, uint64_t now_ns, uint64_t wakeup_jitter_ns);

/* Optional OS hardening: mlockall + SCHED_FIFO (returns bitmask: bit0=mlocked, bit1=sched_fifo). */
unsigned bhms_rt_harden_process(int sched_priority);

/* Blocking periodic runner using clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME).
 * Runs until hdr->shutdown_req != 0 or max_ticks reached (0 = unlimited). */
int bhms_rt_loop_run(bhms_rt_loop_t *loop, uint64_t max_ticks);

#ifdef __cplusplus
}
#endif

#endif /* BHMS_RT_H */
