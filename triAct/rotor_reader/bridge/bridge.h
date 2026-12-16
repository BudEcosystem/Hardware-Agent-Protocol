#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

typedef struct {
    const char *uid, *boot, *evidence;
    bool (*read)(unsigned bus, unsigned address, unsigned reg, uint8_t *bytes, size_t length);
    uint64_t (*now_us)(void);
    void (*wait_us)(unsigned us);
    bool (*begin)(void);
} bridge_io;
void command(const bridge_io *io, const char *line, FILE *out);
void run_bridge(const bridge_io *io);
