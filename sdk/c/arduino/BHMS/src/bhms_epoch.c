/* Portable CRC-32 wear-leveled epoch ring implementation (C99, zero heap). */
#include "bhms_epoch.h"

static void ep_put32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t ep_get32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

uint32_t bhms_crc32(const uint8_t *data, size_t len) {
    uint32_t crc = 0xFFFFFFFFu;
    size_t i;
    uint8_t b;
    for (i = 0; i < len; ++i) {
        crc ^= (uint32_t)data[i];
        for (b = 0; b < 8u; ++b) {
            uint32_t mask = (crc & 1u) != 0u ? 0xEDB88320u : 0u;
            crc = (crc >> 1) ^ mask;
        }
    }
    return ~crc;
}

static int slot_is_clean(const uint8_t buf[BHMS_EPOCH_SLOT_BYTES]) {
    uint32_t magic = ep_get32(buf);
    if (magic != BHMS_EPOCH_MAGIC) {
        uint8_t k;
        for (k = 0; k < BHMS_EPOCH_SLOT_BYTES; ++k)
            if (buf[k] != 0xFFu) return 0;
        return 1;
    }
    {
        uint32_t ep = ep_get32(buf + 4);
        uint32_t sq = ep_get32(buf + 8);
        uint32_t crc = ep_get32(buf + 12);
        return crc == bhms_crc32(buf, 12u) && ep != 0u && sq != 0u;
    }
}

int bhms_epoch_ring_init(bhms_epoch_ring *ring, const bhms_epoch_hal *hal) {
    uint16_t slot;
    uint32_t best_seq = 0u, best_epoch = 0u;
    uint16_t best_slot = 0u;
    int found = 0;

    if (ring == 0 || hal == 0 || hal->n_slots == 0u || hal->read_slot == 0 || hal->write_slot == 0)
        return -1;
    ring->hal = hal;
    ring->epoch = 0u;
    ring->seq = 0u;
    ring->next_slot = 0u;
    ring->degraded = 0u;

    for (slot = 0u; slot < hal->n_slots; ++slot) {
        uint8_t buf[BHMS_EPOCH_SLOT_BYTES];
        uint32_t magic, ep, sq, crc, expect;
        if (hal->read_slot(hal->ctx, slot, buf) != 0) return -1;
        magic = ep_get32(buf);
        if (magic != BHMS_EPOCH_MAGIC) {
            uint8_t k;
            for (k = 0; k < BHMS_EPOCH_SLOT_BYTES; ++k)
                if (buf[k] != 0xFFu) ring->degraded = 1u;
            continue;
        }
        ep = ep_get32(buf + 4);
        sq = ep_get32(buf + 8);
        crc = ep_get32(buf + 12);
        expect = bhms_crc32(buf, 12u);
        if (crc != expect || ep == 0u || sq == 0u) {
            ring->degraded = 1u;
            continue;
        }
        /* Sequence numbers wrap 0xFFFFFFFF -> 1. The 16-bit slot count keeps the live window below half a cycle. */
        if (!found || (sq != best_seq && (uint32_t)(sq - best_seq) < UINT32_C(0x80000000))) {
            found = 1;
            best_seq = sq;
            best_epoch = ep;
            best_slot = slot;
        }
    }
    if (found) {
        ring->epoch = best_epoch;
        ring->seq = best_seq;
        ring->next_slot = (uint16_t)((best_slot + 1u) % hal->n_slots);
    }
    return 0;
}

uint32_t bhms_epoch_ring_load(const bhms_epoch_ring *ring) {
    return ring != 0 ? ring->epoch : 0u;
}

int bhms_epoch_ring_store(bhms_epoch_ring *ring, uint32_t epoch) {
    uint8_t buf[BHMS_EPOCH_SLOT_BYTES];
    uint32_t next_seq;
    uint32_t crc;
    uint16_t target;
    int erased = 0;

    if (ring == 0 || ring->hal == 0 || epoch == 0u) return -1;
    target = ring->next_slot;
    if (target == 0u && (ring->seq != 0u || ring->degraded != 0u) && ring->hal->erase_all != 0) {
        if (ring->hal->erase_all(ring->hal->ctx) != 0) return -1;
        erased = 1;
    }
    next_seq = ring->seq + 1u;
    if (next_seq == 0u) next_seq = 1u;
    ep_put32(buf, BHMS_EPOCH_MAGIC);
    ep_put32(buf + 4, epoch);
    ep_put32(buf + 8, next_seq);
    crc = bhms_crc32(buf, 12u);
    ep_put32(buf + 12, crc);
    if (ring->hal->write_slot(ring->hal->ctx, target, buf) != 0) return -1;
    {
        uint8_t verify[BHMS_EPOCH_SLOT_BYTES];
        uint8_t k;
        if (ring->hal->read_slot(ring->hal->ctx, target, verify) != 0) return -1;
        for (k = 0; k < BHMS_EPOCH_SLOT_BYTES; ++k) {
            if (verify[k] != buf[k]) return -1;
        }
    }
    ring->epoch = epoch;
    ring->seq = next_seq;
    ring->next_slot = (uint16_t)((target + 1u) % ring->hal->n_slots);
    /* Re-evaluate transient degradation once a corrupted slot is repaired or wiped. */
    if (ring->degraded != 0u) {
        if (erased) {
            ring->degraded = 0u;
        } else {
            uint16_t s;
            uint8_t still_bad = 0u;
            for (s = 0u; s < ring->hal->n_slots; ++s) {
                uint8_t sbuf[BHMS_EPOCH_SLOT_BYTES];
                if (s == target) continue;
                if (ring->hal->read_slot(ring->hal->ctx, s, sbuf) != 0 || !slot_is_clean(sbuf)) {
                    still_bad = 1u;
                    break;
                }
            }
            ring->degraded = still_bad;
        }
    }
    return 0;
}
