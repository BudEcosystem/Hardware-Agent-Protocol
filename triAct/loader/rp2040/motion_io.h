/* Shared by the RP2040 target and its GPIO-order test. The including unit
 * supplies GPIO/timer primitives and the state held on core 0. */
#ifndef TRIACT_LOADER_MOTION_IO_H
#define TRIACT_LOADER_MOTION_IO_H
static void stop_steps(void) {
  step_axis = -1;
  for (unsigned i = 0; i < 3; i++) {
    gpio_put(step[i], 0);
    gpio_put(wake[i], 0);
  }
  pulse_hi = false;
  gpio_put(BRAKE_RELEASE, 0);
}
static bool pulse_tick(repeating_timer_t *timer) {
  (void)timer;
  int axis = step_axis;
  uint32_t now = time_us_32();
  /* Hardware AND gates cut independently. Also fence a transient/stale input
   * while the Z axis is holding without STEP enabled. Restoration needs a new
   * claim. */
#ifdef TRIACT_SPLIT_SUPPLY
  bool running = gpio_get(RUN_REQUEST), auxiliary = gpio_get(AUX_REQUEST);
  if ((running && !physical_permit()) || (auxiliary && !physical_aux_permit()) ||
      ((running || auxiliary) && now - refreshed_us > 15000u)) {
#else
  if ((gpio_get(RUN_REQUEST) || gpio_get(AUX_REQUEST)) &&
      (!physical_permit() || now - refreshed_us > 15000u)) {
#endif
    irq_inhibit = true;
    stop_steps();
    gpio_put(RUN_REQUEST, 0);
    gpio_put(AUX_REQUEST, 0);
    return true;
  }
  if (axis < 0)
    return true;
  if (pulse_hi && (int32_t)(now - low_at) >= 0) {
    gpio_put(step[axis], 0);
    pulse_hi = false;
  }
  if (!pulse_hi && (int32_t)(now - next_step) >= 0) {
    gpio_put(step[axis], 1);
    pulse_hi = true;
    low_at = now + 45u;
    next_step = now + period_us[axis];
  }
  return true;
}
static void index_pins(void *ctx, uint8_t outputs) {
  (void)ctx;
  /* Called under the sample loop's interrupt exclusion or the STOP path.
   * Disable STEP before dropping J15, maintain Z WAKE until LOCK qualifies. */
  uint32_t irq = save_and_disable_interrupts();
  if (!physical_permit() || irq_inhibit)
    outputs = 0;
  if (!(outputs & IZ_STEP)) {
    if (step_axis == 2)
      step_axis = -1;
    gpio_put(step[2], 0);
    if (step_axis < 0)
      pulse_hi = false;
  }
  if (!(outputs & IZ_RELEASE))
    gpio_put(BRAKE_RELEASE, 0);
  gpio_put(wake[2], (outputs & IZ_WAKE) != 0);
  if (outputs & IZ_RELEASE)
    gpio_put(BRAKE_RELEASE, 1);
  if (outputs & IZ_STEP) {
    next_step = time_us_32() + 100;
    step_axis = 2;
  }
  restore_interrupts(irq);
}
#endif
