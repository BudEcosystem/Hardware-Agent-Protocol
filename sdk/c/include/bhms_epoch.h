/* Portable CRC-32 wear-leveled epoch ring for flash / EEPROM pages (C99). */
#ifndef BHMS_EPOCH_H
#define BHMS_EPOCH_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define BHMS_EPOCH_MAGIC 0x42484D33u /* "BHM3" */
#define BHMS_EPOCH_SLOT_BYTES 16u

typedef struct {
    void *ctx;
    uint16_t n_slots; /* at least 2 slots recommended for torn-write safety */
    int (*read_slot)(void *ctx, uint16_t slot, uint8_t out[BHMS_EPOCH_SLOT_BYTES]);
    int (*write_slot)(void *ctx, uint16_t slot, const uint8_t in[BHMS_EPOCH_SLOT_BYTES]);
    int (*erase_all)(void *ctx); /* optional: called when ring wraps if non-NULL */
} bhms_epoch_hal;

typedef struct {
    const bhms_epoch_hal *hal;
    uint32_t epoch;
    uint32_t seq;
    uint16_t next_slot;
    uint8_t degraded; /* non-erased invalid slot: recovered epoch may be stale */
} bhms_epoch_ring;

/* Standard IEEE 802.3 CRC-32 (0xEDB88320). */
uint32_t bhms_crc32(const uint8_t *data, size_t len);

/* Recover the newest CRC-verified epoch/seq. Returns -1 on bad arguments or an unreadable slot.
 * If degraded is set, the recovered value alone cannot establish persistent session continuity. */
int bhms_epoch_ring_init(bhms_epoch_ring *ring, const bhms_epoch_hal *hal);

/* Return current recovered/stored epoch (0 if never written). */
uint32_t bhms_epoch_ring_load(const bhms_epoch_ring *ring);

/* Persist next epoch at the next wear-leveled slot; returns 0 on success, -1 on write error. */
int bhms_epoch_ring_store(bhms_epoch_ring *ring, uint32_t epoch);

#ifdef __cplusplus
}
#endif
#endif
