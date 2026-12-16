#ifndef TRIACT_DOCK_STROKE_H
#define TRIACT_DOCK_STROKE_H
#include <stdbool.h>
#include <stdint.h>

enum state { COOL, READY, QUALIFY, SETUP, FIRE, RUNNING, LOCKED };
enum gpio {
  RUN_OK = 2,
  SEAT_REQ,
  HOME_REQ,
  MORE_SEAT,
  MORE_HOME,
  VM_OK,
  DRV_OK,
  WINDOW,
  ACTIVE,
  FIRE_SEAT,
  FIRE_HOME,
  Q_SEAT,
  Q_HOME
};
#define BIT(pin) (1u << (pin))
struct stroke {
  enum state state;
  uint32_t off_at, since, request_at, neutral_since, origin_since;
  unsigned origin;
  bool neutral, home, departed;
};
void stroke_init(struct stroke *s, uint32_t now);
uint32_t stroke_tick(struct stroke *s, uint32_t now, uint32_t inputs);
#endif
