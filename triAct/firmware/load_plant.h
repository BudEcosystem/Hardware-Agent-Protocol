/* Native bench only. All torques are in mN m, referred to the indicated shaft.
 */
#ifndef TRIACT_LOAD_PLANT_H
#define TRIACT_LOAD_PLANT_H
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef struct {
  double pos, forward, reverse;
} load_knot;

typedef struct {
  double motor_start, motor_run, gear_efficiency, ratio, adapter_efficiency,
      grip;
  double breakaway[2];
  unsigned period, upstream_backlash, downstream_backlash, upstream_play,
      downstream_play, count;
  load_knot *knots;
  bool enabled, lost_sync, knob_moving;
  int64_t knob, spindle, commanded, emitted, stalled, slipped, takeup;
  int64_t rotor, upstream_takeup, downstream_takeup, engagements,
      alignment_steps, alignment_blocked;
} load_plant;

bool load_plant_read(load_plant *p, FILE *config);
void load_plant_engage(load_plant *p, unsigned translator_index);
void load_plant_step(load_plant *p, bool positive, bool first,
                     unsigned interval_ms);
#endif
