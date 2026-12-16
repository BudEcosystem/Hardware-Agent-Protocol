/* Offline independent jig for the native-only locator. No device, hub or GPIO.
 * Give the released binary a true start displacement, read its two contact
 * signals and effective XY from external files, then perform a fresh return. */
#define _POSIX_C_SOURCE 200809L
#include "dock_fixture.h"
#include "loader.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(void) {
  double x, y;
  unsigned injection;
  while (scanf("%lf %lf %u", &x, &y, &injection) == 3) {
    FILE *f[6];
    int fd[6];
    uint8_t zero[32] = {0}, eng = 1;
    for (int i = 0; i < 6; i++) {
      f[i] = tmpfile();
      if (!f[i])
        return 1;
      fd[i] = fileno(f[i]);
      if (pwrite(fd[i], zero, 32, 0) != 32)
        return 2;
    }
    if (pwrite(fd[3], &eng, 1, 0) != 1 || pwrite(fd[4], &eng, 1, 0) != 1)
      return 3;
    dock_fixture d = {.fd = fd[0],
                      .xfd = fd[1],
                      .yfd = fd[2],
                      .exfd = fd[3],
                      .eyfd = fd[4],
                      .rails = fd[5],
                      .correction = {x, y}};
    loader l = {0};
    uint32_t parked = BIT(S_STAGE_SAFE) | BIT(S_X_CLEAR) | BIT(S_CLIP_CLOSED) |
                      BIT(S_GATE_CLOSED) | BIT(S_JAW_OPEN) | BIT(S_GRIP_EMPTY) |
                      BIT(S_INDEX_BRAKED);
    uint8_t request[2] = {1, (uint8_t)injection}, answer[24];
    dock_sample(&d, 1, &l, parked);
    if (pwrite(fd[0], request, 2, 0) != 2)
      return 4;
    unsigned sequence = 0;
    for (uint32_t t = 2; t < 220; t += 2) {
      dock_sample(&d, t, &l, parked);
      if (pread(fd[0], answer, 24, 8) != 24)
        return 5;
      sequence |= 1u << answer[1];
    }
    unsigned held = answer[0], contacts = answer[1];
    double xy[2];
    memcpy(xy, answer + 8, 16);
    request[0] = 0;
    if (pwrite(fd[0], request, 2, 0) != 2)
      return 6;
    for (uint32_t t = 220; t < 270; t += 2)
      dock_sample(&d, t, &l, parked);
    if (pread(fd[0], answer, 24, 8) != 24)
      return 7;
    printf("%.12f %.12f %u %u %u %.12f %.12f %u %u %u\n", x, y, injection, held,
           contacts, xy[0], xy[1], sequence, answer[0], answer[1]);
    for (int i = 0; i < 6; i++)
      fclose(f[i]);
  }
  return 0;
}
