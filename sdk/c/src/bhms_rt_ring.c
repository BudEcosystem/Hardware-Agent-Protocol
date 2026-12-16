/* BHMS Hard Real-Time Lock-Free SPSC Shared-Memory Ring Implementation (C11). */
#define _POSIX_C_SOURCE 200809L

#include "bhms_rt.h"

#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static bool is_power_of_two(uint32_t v) {
    return v >= 2u && (v & (v - 1u)) == 0u;
}

uint32_t bhms_rt_crc32c(const void *data, size_t len) {
    const uint8_t *p = (const uint8_t *)data;
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) {
        crc ^= (uint32_t)p[i];
        for (int b = 0; b < 8; ++b) {
            uint32_t mask = (uint32_t)-(int32_t)(crc & 1u);
            crc = (crc >> 1) ^ (0x82F63B78u & mask);
        }
    }
    return ~crc;
}

uint32_t bhms_rt_slot_crc(const bhms_rt_slot_t *slot) {
    /* Hash bytes [0..40) (seq, fence, sent_mono_ns, exec_at_ns, flags, n_vals)
     * followed by bytes [48..112) (values[0..7]). Excludes crc32c & reserved. */
    uint8_t buf[40 + sizeof(slot->values)];
    memcpy(buf, slot, 40);
    memcpy(buf + 40, slot->values, sizeof(slot->values));
    return bhms_rt_crc32c(buf, sizeof(buf));
}

uint64_t bhms_rt_monotonic_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0u;
    }
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

size_t bhms_rt_shm_bytes(uint32_t capacity) {
    return (size_t)BHMS_RT_HEADER_SIZE + (size_t)capacity * (size_t)BHMS_RT_SLOT_SIZE;
}

int bhms_rt_shm_init_region(void *mem, size_t bytes, const bhms_rt_config_t *cfg) {
    if (!mem || !cfg) {
        return -EINVAL;
    }
    if (!is_power_of_two(cfg->capacity) || cfg->n_axes == 0u || cfg->n_axes > BHMS_RT_MAX_AXES) {
        return -EINVAL;
    }
    if (cfg->period_ns == 0u || cfg->deadman_ns == 0u) {
        return -EINVAL;
    }
    size_t needed = bhms_rt_shm_bytes(cfg->capacity);
    if (bytes < needed) {
        return -ENOSPC;
    }
    memset(mem, 0, needed);
    bhms_rt_shm_header_t *hdr = (bhms_rt_shm_header_t *)mem;
    hdr->magic[0] = BHMS_RT_SHM_MAGIC_0;
    hdr->magic[1] = BHMS_RT_SHM_MAGIC_1;
    hdr->magic[2] = BHMS_RT_SHM_MAGIC_2;
    hdr->magic[3] = BHMS_RT_SHM_MAGIC_3;
    hdr->version = BHMS_RT_SHM_VERSION;
    hdr->capacity = cfg->capacity;
    hdr->slot_bytes = BHMS_RT_SLOT_SIZE;
    hdr->n_axes = cfg->n_axes;
    hdr->pre_arm_min_frames = cfg->pre_arm_min_frames;
    hdr->period_ns = cfg->period_ns;
    hdr->deadman_ns = cfg->deadman_ns;
    hdr->pre_arm_duration_ns = cfg->pre_arm_duration_ns;
    hdr->max_cmd_age_ns = cfg->max_cmd_age_ns;
    hdr->barrier_mode = cfg->barrier_mode;
    hdr->norm_axes_mask = cfg->norm_axes_mask;
    hdr->max_l2_norm = cfg->max_l2_norm;

    atomic_init(&hdr->write_idx, 0u);
    atomic_init(&hdr->producer_heartbeat_ns, 0u);
    atomic_init(&hdr->expected_fence, cfg->initial_fence);
    atomic_init(&hdr->stop_latched, 0u);
    atomic_init(&hdr->rearm_seq, 0u);
    atomic_init(&hdr->shutdown_req, 0u);

    atomic_init(&hdr->read_idx, 0u);
    atomic_init(&hdr->rt_state, (uint32_t)BHMS_RT_STATE_PRE_ARM);
    atomic_init(&hdr->last_reject_reason, (uint32_t)BHMS_RT_OK);
    atomic_init(&hdr->ticks_total, 0u);
    atomic_init(&hdr->applied_count, 0u);
    atomic_init(&hdr->clamped_count, 0u);
    atomic_init(&hdr->rejected_count, 0u);
    atomic_init(&hdr->failsafe_trips, 0u);
    atomic_init(&hdr->deadline_misses, 0u);
    atomic_init(&hdr->last_tick_ns, 0u);
    atomic_init(&hdr->last_cmd_ns, 0u);
    atomic_init(&hdr->last_applied_seq, 0u);
    atomic_init(&hdr->last_failsafe_ns, 0u);
    atomic_init(&hdr->jitter_p50_ns, 0u);
    atomic_init(&hdr->jitter_p99_ns, 0u);
    atomic_init(&hdr->jitter_max_ns, 0u);
    atomic_init(&hdr->last_rearm_seq_seen, 0u);

    for (uint32_t i = 0; i < BHMS_RT_MAX_AXES; ++i) {
        hdr->min_bounds[i] = cfg->min_bounds[i];
        hdr->max_bounds[i] = cfg->max_bounds[i];
        hdr->failsafe_values[i] = cfg->failsafe_values[i];
        hdr->last_output[i] = cfg->failsafe_values[i];
    }
    atomic_thread_fence(memory_order_release);
    return 0;
}

int bhms_rt_shm_attach_mem(bhms_rt_shm_t *shm, void *mem, size_t bytes) {
    if (!shm || !mem || bytes < BHMS_RT_HEADER_SIZE) {
        return -EINVAL;
    }
    bhms_rt_shm_header_t *hdr = (bhms_rt_shm_header_t *)mem;
    if (hdr->magic[0] != BHMS_RT_SHM_MAGIC_0 || hdr->magic[1] != BHMS_RT_SHM_MAGIC_1 ||
        hdr->magic[2] != BHMS_RT_SHM_MAGIC_2 || hdr->magic[3] != BHMS_RT_SHM_MAGIC_3 ||
        hdr->version != BHMS_RT_SHM_VERSION || hdr->slot_bytes != BHMS_RT_SLOT_SIZE ||
        !is_power_of_two(hdr->capacity) || hdr->n_axes == 0u || hdr->n_axes > BHMS_RT_MAX_AXES) {
        return -EPROTO;
    }
    if (bytes < bhms_rt_shm_bytes(hdr->capacity)) {
        return -EINVAL;
    }
    shm->fd = -1;
    shm->map_bytes = bhms_rt_shm_bytes(hdr->capacity);
    shm->base = mem;
    shm->hdr = hdr;
    shm->slots = (bhms_rt_slot_t *)((uint8_t *)mem + BHMS_RT_HEADER_SIZE);
    shm->owns_fd = false;
    return 0;
}

int bhms_rt_shm_open_file(bhms_rt_shm_t *shm, const char *path, const bhms_rt_config_t *create_cfg) {
    if (!shm || !path) {
        return -EINVAL;
    }
    memset(shm, 0, sizeof(*shm));
    shm->fd = -1;

    int flags = create_cfg ? (O_RDWR | O_CREAT | O_TRUNC) : O_RDWR;
    int fd = open(path, flags, 0600);
    if (fd < 0) {
        return -errno;
    }
    size_t map_bytes = 0;
    if (create_cfg) {
        if (!is_power_of_two(create_cfg->capacity)) {
            close(fd);
            return -EINVAL;
        }
        map_bytes = bhms_rt_shm_bytes(create_cfg->capacity);
        if (ftruncate(fd, (off_t)map_bytes) != 0) {
            int err = -errno;
            close(fd);
            return err;
        }
    } else {
        struct stat st;
        if (fstat(fd, &st) != 0 || st.st_size < (off_t)BHMS_RT_HEADER_SIZE) {
            int err = (st.st_size < (off_t)BHMS_RT_HEADER_SIZE) ? -EPROTO : -errno;
            close(fd);
            return err;
        }
        map_bytes = (size_t)st.st_size;
    }

    void *base = mmap(NULL, map_bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (base == MAP_FAILED) {
        int err = -errno;
        close(fd);
        return err;
    }

    int rc;
    if (create_cfg) {
        rc = bhms_rt_shm_init_region(base, map_bytes, create_cfg);
        if (rc == 0) {
            rc = bhms_rt_shm_attach_mem(shm, base, map_bytes);
        }
    } else {
        rc = bhms_rt_shm_attach_mem(shm, base, map_bytes);
    }
    if (rc != 0) {
        munmap(base, map_bytes);
        close(fd);
        return rc;
    }
    shm->fd = fd;
    shm->map_bytes = map_bytes;
    shm->owns_fd = true;
    return 0;
}

void bhms_rt_shm_close(bhms_rt_shm_t *shm) {
    if (!shm) {
        return;
    }
    if (shm->owns_fd) {
        if (shm->base && shm->base != MAP_FAILED && shm->map_bytes > 0) {
            munmap(shm->base, shm->map_bytes);
        }
        if (shm->fd >= 0) {
            close(shm->fd);
        }
    }
    memset(shm, 0, sizeof(*shm));
    shm->fd = -1;
}

bool bhms_rt_ring_push(bhms_rt_shm_header_t *hdr, bhms_rt_slot_t *slots, const bhms_rt_slot_t *in_slot) {
    uint64_t w = atomic_load_explicit(&hdr->write_idx, memory_order_relaxed);
    uint64_t r = atomic_load_explicit(&hdr->read_idx, memory_order_acquire);
    if ((w - r) >= (uint64_t)hdr->capacity) {
        return false;
    }
    bhms_rt_slot_t tmp = *in_slot;
    tmp.crc32c = bhms_rt_slot_crc(&tmp);
    uint32_t idx = (uint32_t)(w & (uint64_t)(hdr->capacity - 1u));
    slots[idx] = tmp;
    atomic_store_explicit(&hdr->producer_heartbeat_ns, tmp.sent_mono_ns, memory_order_relaxed);
    atomic_store_explicit(&hdr->write_idx, w + 1u, memory_order_release);
    return true;
}

bool bhms_rt_ring_pop(bhms_rt_shm_header_t *hdr, const bhms_rt_slot_t *slots, bhms_rt_slot_t *out_slot) {
    uint64_t r = atomic_load_explicit(&hdr->read_idx, memory_order_relaxed);
    uint64_t w = atomic_load_explicit(&hdr->write_idx, memory_order_acquire);
    if (r == w) {
        return false;
    }
    uint32_t idx = (uint32_t)(r & (uint64_t)(hdr->capacity - 1u));
    *out_slot = slots[idx];
    atomic_store_explicit(&hdr->read_idx, r + 1u, memory_order_release);
    return true;
}

void bhms_rt_latch_stop(bhms_rt_shm_header_t *hdr) {
    atomic_store_explicit(&hdr->stop_latched, 1u, memory_order_release);
}

void bhms_rt_set_fence(bhms_rt_shm_header_t *hdr, uint64_t fence) {
    atomic_store_explicit(&hdr->expected_fence, fence, memory_order_release);
}

void bhms_rt_rearm(bhms_rt_shm_header_t *hdr) {
    atomic_store_explicit(&hdr->stop_latched, 0u, memory_order_release);
    atomic_fetch_add_explicit(&hdr->rearm_seq, 1u, memory_order_acq_rel);
}

void bhms_rt_request_shutdown(bhms_rt_shm_header_t *hdr) {
    atomic_store_explicit(&hdr->shutdown_req, 1u, memory_order_release);
}
