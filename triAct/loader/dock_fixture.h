/* Linux fixture only. A separate simulated self-holding locator is derived
 * from the two downstream carriage positions and both guarded hand inputs.
 * Nothing in this file drives GPIO or enrolls a physical dock. */
#include "loader.h"
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

enum {
  DOCK_CLEAR = 1,
  DOCK_MOVING = 2,
  DOCK_HELD = 3,
  DOCK_FAULT = 4,
  DOCK_WITHDRAWING = 5
};
typedef struct {
  int fd, xfd, yfd, exfd, eyfd, rails;
  uint8_t state, last_request;
  uint32_t since;
  int64_t locked[2];
  uint32_t epochs[2];
  double correction[2], origin[2], depth;
} dock_fixture;

static bool dock_read(dock_fixture *d, int64_t pose[2], uint32_t epochs[2]) {
  uint8_t mask[2];
  return pread(d->xfd, &pose[0], 8, 0) == 8 &&
         pread(d->yfd, &pose[1], 8, 0) == 8 &&
         pread(d->exfd, &epochs[0], 4, 8) == 4 &&
         pread(d->eyfd, &epochs[1], 4, 8) == 4 &&
         pread(d->exfd, &mask[0], 1, 0) == 1 &&
         pread(d->eyfd, &mask[1], 1, 0) == 1 && mask[0] == 1 && mask[1] == 1;
}
/* Positive clip-open and clip-closed proofs apply to different portions of the
 * local state machine. Moving the clip legitimately gives an intermediate code.
 */
static bool clip_permits(const loader *l, uint32_t s) {
  if (!l->mode)
    return true;
  bool load = l->mode == LD_LOAD_STAGE;
#ifdef TRIACT_RETAINED_CASSETTE
  /* Dry shelf visits straddle the stage exchange in the retained mechanism. */
  unsigned opening = load ? 7u : 8u, closing = load ? 9u : 10u;
#else
  unsigned opening = load ? 8u : 5u, closing = load ? 10u : 7u;
#endif
  if (l->phase == opening || l->phase == closing)
    return (s & (BIT(S_CLIP_OPEN) | BIT(S_CLIP_CLOSED))) !=
           (BIT(S_CLIP_OPEN) | BIT(S_CLIP_CLOSED));
  bool requires_open = l->phase > opening && l->phase < closing;
  return requires_open ? ((s & BIT(S_CLIP_OPEN)) && !(s & BIT(S_CLIP_CLOSED)))
                       : ((s & BIT(S_CLIP_CLOSED)) && !(s & BIT(S_CLIP_OPEN)));
}
static void dock_sample(dock_fixture *d, uint32_t now, const loader *l,
                        uint32_t contacts) {
  if (d->fd < 0)
    return;
  uint8_t request[2] = {0, 0};
  int64_t pos[2] = {0, 0};
  uint32_t epochs[2] = {0, 0};
  uint8_t rail = 255;
  bool valid = pread(d->rails, &rail, 1, 0) == 1 &&
               pread(d->fd, request, 2, 0) == 2 && dock_read(d, pos, epochs);
  bool pose_same = pos[0] == d->locked[0] && pos[1] == d->locked[1] &&
                   epochs[0] == d->epochs[0] && epochs[1] == d->epochs[1];
  double x = (double)pos[0] * 0.05 + d->correction[0];
  double y = (double)pos[1] * -0.0625 + d->correction[1];
  bool centered = x * x + y * y <= 0.45 * 0.45;
  uint32_t parked = BIT(S_STAGE_SAFE) | BIT(S_X_CLEAR) | BIT(S_CLIP_CLOSED) |
                    BIT(S_GATE_CLOSED) | BIT(S_JAW_OPEN) | BIT(S_GRIP_EMPTY) |
                    BIT(S_INDEX_BRAKED);
  bool clear =
      rail == 0 && !l->mode && !l->action && !l->owner &&
      !(contacts & BIT(S_MOTION)) && (contacts & parked) == parked &&
      !(contacts & (BIT(S_CLIP_OPEN) | BIT(S_X_STAGE) | BIT(S_X_SLOT)));
  if (!d->state)
    d->state = DOCK_CLEAR;
  if (d->state == DOCK_CLEAR && request[0] && !d->last_request) {
    if (valid && centered && clear && !(request[1] & 4u)) {
      d->state = DOCK_MOVING;
      d->since = now;
      d->origin[0] = x;
      d->origin[1] = y;
      memcpy(d->locked, pos, sizeof(d->locked));
      memcpy(d->epochs, epochs, sizeof(d->epochs));
    } else
      d->state = DOCK_FAULT;
  } else if (d->state == DOCK_MOVING) {
    if (!valid || !pose_same || !centered || !clear || (request[1] & 1u) ||
        !request[0])
      d->state = DOCK_FAULT;
    else {
      /* Independent kinematic test plant. A finite tapered lead draws the
       * receiver into position. Injecting a jam stops the pin short, so an
       * active drive request alone cannot produce a receiver-seated contact. */
      double advancement = (double)(uint32_t)(now - d->since) / 35.0;
      if (advancement > 1.)
        advancement = 1.;
      if ((request[1] & 2u) && advancement > .30)
        advancement = .30;
      d->depth = advancement;
      d->correction[0] =
          (d->origin[0] * (1. - advancement) + 0.0124 * advancement) -
          (double)pos[0] * 0.05;
      d->correction[1] =
          (d->origin[1] * (1. - advancement) - 0.0089 * advancement) +
          (double)pos[1] * 0.0625;
      if (advancement == 1.)
        d->state = DOCK_HELD;
      else if ((uint32_t)(now - d->since) > 180)
        d->state = DOCK_FAULT;
    }
  } else if (d->state == DOCK_HELD) {
    if (!valid || !pose_same || (rail != 0 && rail != 9) ||
        !clip_permits(l, contacts))
      d->state = DOCK_FAULT;
    else if (!request[0]) {
      d->state = clear ? DOCK_WITHDRAWING : DOCK_FAULT;
      d->since = now;
    }
  } else if (d->state == DOCK_WITHDRAWING) {
    if (!valid || !pose_same || !clear || request[0])
      d->state = DOCK_FAULT;
    else {
      double remaining = 1. - (double)(uint32_t)(now - d->since) / 35.;
      d->depth = remaining > 0. ? remaining : 0.;
      if (d->depth == 0.)
        d->state = DOCK_CLEAR;
    }
  }
  /* Read a tail at the retracted stop and a pin against the centered receiver.
   * These independent virtual contacts depend on physical depth and *actual*
   * lateral position. Fault injection can break the receiver or short both. */
  x = (double)pos[0] * 0.05 + d->correction[0];
  y = (double)pos[1] * -0.0625 + d->correction[1];
  uint8_t observed =
      (uint8_t)((d->depth <= 0.001 ? 1u : 0u) |
                ((d->depth >= 0.999 && x * x + y * y <= .040 * .040 &&
                  !(request[1] & 1u))
                     ? 2u
                     : 0u));
  if (request[1] & 4u)
    observed = 3;
  if (observed == 3 || (d->state == DOCK_HELD && observed != 2))
    d->state = DOCK_FAULT;
  d->last_request = request[0];
  uint8_t reply[24] = {0};
  reply[0] = d->state;
  reply[1] = observed;
  memcpy(reply + 4, &now, sizeof(now));
  memcpy(reply + 8, d->correction, sizeof(d->correction));
  if (pwrite(d->fd, reply, sizeof(reply), 8) != (ssize_t)sizeof(reply))
    d->state = DOCK_FAULT;
}
