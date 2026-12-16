/* Separate, unpowered software metrology jig for the compiled transmission.
 * Only its registrar sees the dial equivalent at the distal shaft. The live
 * agent has no access to this executable, plant state, or a preview command. */
#include "load_plant.h"
#include <inttypes.h>
#include <stdlib.h>

int main(int argc, char **argv) {
  load_plant plant = {0};
  if (argc != 3 || !load_plant_read(&plant, stdin))
    return 1;
  int lower = atoi(argv[1]), upper = atoi(argv[2]), direction;
  while (scanf("%d", &direction) == 1) {
    if (direction != -1 && direction != 1)
      return 2;
    load_plant next = plant;
    load_plant_engage(&next, (unsigned)((plant.commanded % 32 + 32) % 32));
    load_plant_step(&next, direction > 0, true, next.period);
    if (next.knob < lower || next.knob > upper || next.stalled || next.slipped)
      return 3;
    plant = next;
    printf("%" PRId64 " %" PRId64 " %" PRId64 "\n", plant.commanded,
           plant.spindle, plant.knob);
    fflush(stdout);
  }
  free(plant.knots);
  return 0;
}
