#ifndef STAGE_CLIP_WITNESS_H
#define STAGE_CLIP_WITNESS_H
#include <stdbool.h>
#include <stdint.h>
enum { CHANNELS=4 };
enum { CAM_CLOSED=0, CAM_OPEN=1, SHOE_CLOSED=2, SHOE_OPEN=3 };
enum { CLIP_OPEN=1, CLIP_CLOSED=2 };
typedef struct {
    uint16_t dark[4], lit[4][4], current[4], idle, supply, received[2], elapsed_us;
    uint8_t previous;
} sample_t;
typedef struct {
    uint16_t black_max, edge_lo, edge_hi, white_min;
} contrast_t;
typedef struct { bool enrolled; contrast_t ch[4]; } profile_t;
typedef struct { uint8_t bits; bool healthy; } proof_t;
proof_t evaluate(const sample_t *,const profile_t *);
proof_t publish(proof_t previous,proof_t next);
#endif
