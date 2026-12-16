#include "policy.h"
#include <stdlib.h>
/* Source 10k; the remote resistor is bonded to the detector emitter. */
static const uint16_t eol[NOPT] = {4700,  5600,  6800,  8200,  10000,
                                   12100, 14700, 17800, 22100, 27400};
cw_result cw_evaluate(const cw_sample *s, const cw_profile *p) {
  cw_result bad = {0, false};
  bool mark[NOPT] = {false};
  if (!p->commissioned || !s->force_ack || s->elapsed_us == 0 ||
      s->elapsed_us > 7500 || s->idle_shunt > 24 || (s->force_word >> 14) ||
      p->force_lo >= p->force_hi || s->force_word < p->force_lo ||
      s->force_word > p->force_hi)
    return bad;
  if (s->carrier < 1800 || s->carrier > 2300)
    return bad;
  for (unsigned i = 0; i < 4; i++) {
    unsigned mv = s->readback[i] * 100u;
    if (s->previous_command & (1u << i)) {
      if (mv < 82u * s->carrier || mv > 110u * s->carrier)
        return bad;
    } else if (mv > 15u * s->carrier)
      return bad;
  }
  for (unsigned i = 0; i < NOPT; i++) {
    int base = (int)(4095u * eol[i] / (10000u + eol[i]));
    if (abs((int)s->dark[i] - base) > 55 || s->shunt[i] < 265 ||
        s->shunt[i] > 625 || p->dark_max[i] < 40 ||
        p->bright_min[i] < p->dark_max[i] + 90 ||
        p->bright_min[i] > s->dark[i] - 100)
      return bad;
    for (unsigned j = 0; j < NOPT; j++) {
      int delta = (int)s->dark[j] - (int)s->active[i][j];
      if (i != j && abs(delta) > 40)
        return bad;
      if (i == j) {
        if (delta < -40 || s->active[i][i] < 100)
          return bad;
        mark[i] = delta >= (int)p->bright_min[i];
        /* A gray optical edge can move within the mechanical transition.
         * No endpoint is asserted until it reaches the calibrated bright band.
         */
      }
    }
  }
  if ((mark[NEAR_OPEN] && mark[NEAR_GRIP]) ||
      (mark[FAR_OPEN] && mark[FAR_GRIP]) || (mark[G_OPEN] && mark[G_CLOSED]))
    return bad;
  /* Each opposed endpoint also requires a positively measured dark response.
   * The matched key and the bolt have an acceptance overlap at the crossover.
   */
  bool dark[NOPT];
  for (unsigned i = 0; i < NOPT; i++)
    dark[i] = ((int)s->dark[i] - (int)s->active[i][i]) <= p->dark_max[i];
  bool jo =
      mark[NEAR_OPEN] && mark[FAR_OPEN] && dark[NEAR_GRIP] && dark[FAR_GRIP];
  bool jg =
      mark[NEAR_GRIP] && mark[FAR_GRIP] && dark[NEAR_OPEN] && dark[FAR_OPEN];
  bool go = mark[G_OPEN] && dark[G_CLOSED], gc = mark[G_CLOSED] && dark[G_OPEN];
  /* A healthy intermediate gives 00 on that mechanism. TL owns transition
   * authorization. Loss of the load proof or electrical health drops RACK.
   */
  uint8_t bits = 0;
  if (mark[J_BOLT] || mark[J_KEY])
    bits = (uint8_t)(jo + 2 * jg);
  if (mark[G_BOLT] || mark[G_KEY])
    bits |= (uint8_t)(4 * go + 8 * gc);
  return (cw_result){bits, true};
}

cw_result cw_publish(cw_filter *history, cw_result frame) {
  /* Drop on the first bad observation. Promotion requires the same witness
   * in two complete scans. TL additionally requires its own measured dwell. */
  cw_result result = {0, false};
  if (history->healthy && frame.valid) {
    result.valid = true;
    result.bits = frame.bits & history->previous;
  }
  history->previous = frame.bits;
  history->healthy = frame.valid;
  return result;
}
