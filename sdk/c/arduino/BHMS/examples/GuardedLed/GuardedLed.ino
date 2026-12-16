// A bounded status-light pulse. The UART gateway must keep answering
// board-issued challenges while it owns the lease. No blocking delay().
#include <BHMSDevice.h>
#include "guarded_led_digest.h"

#if BHMS_RUN_GUARD_MS != 750
#error "The GuardedLed sidecar requires a 750 ms window"
#endif

static uint16_t active;
static uint32_t untilMs;

static uint8_t pulse(void *, const bhms_value *args, bhms_call *call) {
  active = call->handle;
  untilMs = millis() + args[0].u;
  digitalWrite(LED_BUILTIN, HIGH);
  return BHMS_RUN_STARTED;
}

static void off() {
  digitalWrite(LED_BUILTIN, LOW);
  active = 0;
}

static uint8_t cancelPulse(void *, uint16_t handle) {
  if (handle != active) return BHMS_CANCEL_REFUSED;
  off();
  return BHMS_CANCEL_CONFIRMED;
}

static uint8_t stopPulse(void *, uint8_t, uint8_t *evidence) {
  off();
  *evidence = BHMS_EV_REPORTED;
  return BHMS_STOPACK_CONFIRMED;
}

BHMS_FIELDS(pulseArguments) = {BHMS_U16_RANGE(100, 5000)};
static const bhms_action actions[] BHMS_PROGMEM = {
    BHMS_ACTION(pulse, cancelPulse, BHMS_ACT_REQUIRES_LEASE | BHMS_ACT_RUN_GUARD,
                BHMS_FIELDS_REF(pulseArguments), BHMS_NO_FIELDS)};
static const bhms_device dev = {
    BHMS_DIGEST8, BHMS_DEV_FENCING, actions, 1, 0, 0, stopPulse, 0};
// Four boot counter slots, EEPROM bytes 0..63.
BHMSDevice bhms(Serial, dev, -1, true, 0, 0, 4);

static void finishPulse(uint8_t state) {
  uint16_t handle = active;
  off();
  if (handle && bhms_op_finish(&bhms.endpoint(), handle, state, BHMS_EV_REPORTED, 0, 0) != BHMS_OK)
    bhms_set_inhibit(&bhms.endpoint(), 1);
}

static uint8_t holdPulse(void *, uint8_t mask, uint32_t) {
  if (mask != 1) return BHMS_HOLD_UNCONFIRMED;
  finishPulse(BHMS_ST_CANCELED);
  return BHMS_HOLD_REPORTED;
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  off();
  Serial.begin(115200);
  bhms.onHold(holdPulse);
  if (bhms.begin() != BHMS_OK) off();  // poll() stays inert after a failed begin()
}

void loop() {
  bhms.poll();
  if (active && (int32_t)(millis() - untilMs) >= 0) finishPulse(BHMS_ST_COMPLETED);
}
