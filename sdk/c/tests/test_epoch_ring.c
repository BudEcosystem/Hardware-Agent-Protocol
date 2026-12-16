/* Tests for portable CRC-32 wear-leveled epoch ring (sdk/c/src/bhms_epoch.c). */
#include <stdio.h>
#include <string.h>

#include "bhms_epoch.h"
#include "bhms_test.h"

#define SLOTS 4u

typedef struct {
    uint8_t mem[SLOTS][BHMS_EPOCH_SLOT_BYTES];
    uint32_t writes;
    uint32_t erases;
    int unreadable;
} mock_flash;

static int rd_slot(void *ctx, uint16_t slot, uint8_t out[BHMS_EPOCH_SLOT_BYTES]) {
    mock_flash *f = (mock_flash *)ctx;
    if (slot >= SLOTS || f->unreadable == slot) return -1;
    memcpy(out, f->mem[slot], BHMS_EPOCH_SLOT_BYTES);
    return 0;
}

static int wr_slot(void *ctx, uint16_t slot, const uint8_t in[BHMS_EPOCH_SLOT_BYTES]) {
    mock_flash *f = (mock_flash *)ctx;
    if (slot >= SLOTS) return -1;
    memcpy(f->mem[slot], in, BHMS_EPOCH_SLOT_BYTES);
    ++f->writes;
    return 0;
}

static int erase_all_cb(void *ctx) {
    mock_flash *f = (mock_flash *)ctx;
    memset(f->mem, 0xFF, sizeof f->mem);
    ++f->erases;
    return 0;
}

int main(void) {
    mock_flash flash;
    bhms_epoch_hal hal = {&flash, SLOTS, rd_slot, wr_slot, erase_all_cb};
    bhms_epoch_ring ring;
    const uint8_t vec[9] = {'1', '2', '3', '4', '5', '6', '7', '8', '9'};
    uint32_t i;

    /* Standard IEEE 802.3 CRC-32 check vector. */
    CHECK(bhms_crc32(vec, 9u) == 0xCBF43926u);

    memset(flash.mem, 0xFF, sizeof flash.mem);
    flash.writes = 0;
    flash.erases = 0;
    flash.unreadable = -1;
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(!ring.degraded);
    CHECK(bhms_epoch_ring_load(&ring) == 0u);

    /* Store epochs across full wrap-around. */
    for (i = 1u; i <= 7u; ++i) {
        CHECK(bhms_epoch_ring_store(&ring, i * 10u) == 0);
        CHECK(bhms_epoch_ring_load(&ring) == i * 10u);
    }
    CHECK(flash.writes == 7u && flash.erases >= 1u);

    /* Corrupt newest slot: init must recover prior valid CRC slot (60u) cleanly! */
    memset(flash.mem[2], 0x00, 4u); /* slot (7-1)%4 = slot 2 held epoch=70 */
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(bhms_epoch_ring_load(&ring) == 60u);
    CHECK(ring.degraded);
    /* Storing over the torn next_slot heals transient degradation instead of bricking the ring. */
    CHECK(bhms_epoch_ring_store(&ring, 80u) == 0);
    CHECK(!ring.degraded && bhms_epoch_ring_load(&ring) == 80u);
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(!ring.degraded && bhms_epoch_ring_load(&ring) == 80u);

    /* Corrupt an older non-next_slot entry: heals automatically once overwritten on wrap. */
    memset(flash.mem[0], 0x55, 4u);
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(ring.degraded && bhms_epoch_ring_load(&ring) == 80u);
    CHECK(bhms_epoch_ring_store(&ring, 90u) == 0);
    CHECK(ring.degraded); /* slot 0 not overwritten yet (wrote slot 3) */
    CHECK(bhms_epoch_ring_store(&ring, 100u) == 0); /* wraps to slot 0, erases & writes */
    CHECK(!ring.degraded && bhms_epoch_ring_load(&ring) == 100u);

    /* Corrupt all slots with erase_all present: store heals immediately. */
    memset(flash.mem, 0xAA, sizeof flash.mem);
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(ring.degraded && bhms_epoch_ring_load(&ring) == 0u);
    CHECK(bhms_epoch_ring_store(&ring, 1u) == 0);
    CHECK(!ring.degraded && bhms_epoch_ring_load(&ring) == 1u);

    flash.unreadable = 2;
    CHECK(bhms_epoch_ring_init(&ring, &hal) == -1);
    flash.unreadable = -1;

    /* Sequence and epoch 0xFFFFFFFF -> 1 wrap cleanly without erase_all (EEPROM mode). */
    memset(flash.mem, 0xFF, sizeof flash.mem);
    hal.erase_all = 0;
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    ring.seq = UINT32_MAX - 1u;
    CHECK(bhms_epoch_ring_store(&ring, 0xFFFFFFFEu) == 0);
    CHECK(bhms_epoch_ring_store(&ring, 0xFFFFFFFFu) == 0);
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(!ring.degraded && ring.epoch == 0xFFFFFFFFu && ring.seq == 1u && ring.next_slot == 2u);
    CHECK(bhms_epoch_ring_store(&ring, 1u) == 0);
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(!ring.degraded && ring.epoch == 1u && ring.seq == 2u && ring.next_slot == 3u);
    CHECK(bhms_epoch_ring_store(&ring, 0u) == -1); /* epoch 0 is always invalid */

    /* Transient degradation heals in EEPROM mode (no erase_all) once torn slot is overwritten. */
    memset(flash.mem[3], 0x00, 4u); /* corrupt next_slot (3) */
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(ring.degraded && ring.epoch == 1u);
    CHECK(bhms_epoch_ring_store(&ring, 2u) == 0);
    CHECK(!ring.degraded && ring.epoch == 2u);
    CHECK(bhms_epoch_ring_init(&ring, &hal) == 0);
    CHECK(!ring.degraded && ring.epoch == 2u);

    TEST_FINISH("test_epoch_ring");
}
