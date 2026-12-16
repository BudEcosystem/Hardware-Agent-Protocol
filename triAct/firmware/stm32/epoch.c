#include "board.h"
#include "epoch_flash.h"
#include <string.h>

/* Pages 28..31 are excluded from the load image. This firmware never erases
 * application, option bytes, or the sector containing the latest valid record. */
#define PAGE_BYTES 2048u
#define FLASH_ERRORS (FLASH_SR_OPERR | FLASH_SR_PROGERR | FLASH_SR_WRPERR | FLASH_SR_PGAERR | \
                      FLASH_SR_SIZERR | FLASH_SR_PGSERR | FLASH_SR_MISERR | FLASH_SR_FASTERR | FLASH_SR_RDERR)

static void read_record(void *ctx, uint32_t offset, uint8_t *out, size_t size) {
    (void)ctx;
    memcpy(out, (const void *)(uintptr_t)(EPOCH_BASE + offset), size);
}

static bool ready(void) {
    uint32_t start = TIM2->CNT;
    while (FLASH->SR & (FLASH_SR_BSY1 | FLASH_SR_CFGBSY)) {
        if (TIM2->CNT - start > 100000u) return false;
    }
    return (FLASH->SR & FLASH_ERRORS) == 0;
}

static bool begin_flash(void) {
    if (FLASH->CR & FLASH_CR_LOCK) {
        FLASH->KEYR = 0x45670123u;
        FLASH->KEYR = 0xcdef89abu;
    }
    FLASH->SR = FLASH_ERRORS | FLASH_SR_OPTVERR | FLASH_SR_EOP;
    return !(FLASH->CR & FLASH_CR_LOCK) && ready();
}

static int erase_sector(void *ctx, unsigned sector) {
    (void)ctx;
    if (sector > 1u || !begin_flash()) return -1;
    bool ok = true;
    for (unsigned i = 0; i < EPOCH_SECTOR_BYTES / PAGE_BYTES && ok; ++i) {
        unsigned page = (EPOCH_BASE - FLASH_BASE + sector * EPOCH_SECTOR_BYTES) / PAGE_BYTES + i;
        FLASH->CR = FLASH_CR_PER | (page << FLASH_CR_PNB_Pos);
        FLASH->CR |= FLASH_CR_STRT;
        ok = ready();
        FLASH->CR = 0;
    }
    FLASH->CR |= FLASH_CR_LOCK;
    if (!ok) return -1;
    const volatile uint32_t *data = (const volatile uint32_t *)(uintptr_t)(EPOCH_BASE + sector * EPOCH_SECTOR_BYTES);
    for (unsigned i = 0; i < EPOCH_SECTOR_BYTES / sizeof(*data); ++i)
        if (data[i] != UINT32_MAX) return -1;
    return 0;
}

static int write_page(void *ctx, unsigned sector, unsigned page, const uint8_t *bytes) {
    (void)ctx;
    if (sector > 1u || page >= EPOCH_PAGES_PER_SECTOR || !begin_flash()) return -1;
    uintptr_t addr = EPOCH_BASE + sector * EPOCH_SECTOR_BYTES + page * EPOCH_PAGE_BYTES;
    bool ok = true;
    for (unsigned i = 0; i < EPOCH_PAGE_BYTES && ok; i += 8u) {
        uint32_t words[2];
        memcpy(words, bytes + i, sizeof(words));
        if (words[0] == UINT32_MAX && words[1] == UINT32_MAX) continue;
        /* G0 ECC doubleword programming requires consecutive aligned word writes.
         * Startup keeps interrupts disabled through the verified epoch commit. */
        FLASH->CR = FLASH_CR_PG;
        volatile uint32_t *dst = (volatile uint32_t *)(addr + i);
        dst[0] = words[0];
        __ISB();
        dst[1] = words[1];
        ok = ready();
        FLASH->CR = 0;
    }
    FLASH->CR |= FLASH_CR_LOCK;
    return ok && memcmp((const void *)addr, bytes, EPOCH_PAGE_BYTES) == 0 ? 0 : -1;
}

uint32_t board_new_epoch(void) {
    const epoch_flash_ops ops = {.read = read_record, .erase_sector = erase_sector, .program_page = write_page};
    epoch_flash journal;
    epoch_flash_init(&journal, &ops);
    uint32_t previous = epoch_flash_latest(&journal);
    if (!previous) {
        /* A nonblank region with no valid record has uncertain history. */
        const volatile uint32_t *p = (const volatile uint32_t *)EPOCH_BASE;
        for (unsigned i = 0; i < 2u * EPOCH_SECTOR_BYTES / sizeof(*p); ++i)
            if (p[i] != UINT32_MAX) return 0;
    }
    if (previous >= UINT32_MAX - 1u) return 0;
    uint32_t epoch = previous + 1u;
    if (epoch_flash_store(&journal, epoch) != 0 || epoch_flash_latest(&journal) != epoch) return 0;
    return epoch;
}
