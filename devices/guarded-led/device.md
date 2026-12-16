---
bhmsManual: device.md/1.0
deviceId: guarded-led
title: "Guarded LED (guarded-led) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.io.gpio]
resources: [guarded-led/led]
ttlMs: 60000
cacheScope: private
---

# Guarded LED (`guarded-led`)

## overview
`guarded-led` is an Arduino indicator speaking BHMS-Compact over 115200 baud Serial (`GuardedLed.ino`) with a leased, cancellable timed LED pulse guarded by a local **750 ms run-permit watchdog** (`runGuardMs=750`) and monotonic fencing (`BHMS_DEV_FENCING`). Four CRC-verified EEPROM boot-counter slots (bytes `0..63`) persist the boot epoch across resets.

- **Device Kind:** `native`
- **Capabilities:** `bhms.io.gpio`
- **Exclusive Resources:** `guarded-led/led`
- **Tags:** `indicator`
- **Properties:** None declared (`properties: {}`). State is tracked through operation lifecycle (`bhms_operation`), lease status, and explicit cancellation/stop acknowledgments.

## startup
1. Inspect live `enforced_constraints` via `bhms_manual(device_id="guarded-led", sections=["enforced_constraints"])` and `bhms_describe(device_id="guarded-led")` to verify scopes, `runGuardMs=750`, and duration bounds (`100..5000 ms`).
2. Note there are no readable properties (`properties: {}`), so baseline readiness is confirmed by `bhms_describe` reachability and checking active leases (`bhms_lease(operation="list")`).
3. Acquire an exclusive lease on `["guarded-led/led"]` (if managing session leases manually; the UART gateway must continuously answer board-issued run-guard challenges within `750 ms` while the lease is active).
4. Optionally run `bhms_invoke(device_id="guarded-led", action="pulse", arguments={"duration_ms": 500}, dry_run=true)` to preflight bounds and lease state with zero physical effect.

## workflows
### Bounded Run-Guarded LED Pulse
<!-- bhms:block actions=[pulse] -->
1. Acquire or let the BHMS bridge acquire an exclusive lease on `guarded-led/led` (`requiresLease=true`, `onLeaseLoss=hold`).
2. Invoke `pulse(duration_ms=...)` with `duration_ms` in `[100..5000] ms` (`maxDurationMs=6000`, `effect=reversible`, `idempotency=relative`, `cancel=supported`, `completionEvidence=reported`) and a deterministic `operation_key`.
3. While active, the UART gateway answers board-issued run-permit challenges within `750 ms` (`compact.runGuardMs=750`). If permits stop arriving or the lease is lost, the board triggers `HOLD`, immediately turns `LED_BUILTIN` off, and settles the operation as `canceled`.
4. To shorten an active pulse early, call `bhms_cancel` on the operation — firmware turns `LED_BUILTIN` off and confirms cancellation immediately (`BHMS_CANCEL_CONFIRMED`).
5. Because `idempotency=relative`, each distinct `operation_key` executes a fresh pulse interval; do not re-issue under a new key unless another pulse is explicitly intended.
<!-- /bhms:block -->

## troubleshooting
- **`OUT_OF_RANGE`:** `duration_ms` must be an integer in `[100..5000] ms`.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED` / `FENCE_STALE`:** Another client holds `guarded-led/led` or the fencing epoch advanced. Inspect leases via `bhms_lease(operation="list")`, wait for release or re-acquire a fresh lease, and never ignore fence errors.
- **Unexpected early `canceled` outcome (HOLD tripped):** The UART gateway missed the `750 ms` run-guard permit challenge window (`runGuardMs=750`), or the lease expired/dropped (`onLeaseLoss=hold`). Check gateway/serial latency and lease TTL before retrying.
- **`INHIBITED`:** If the board fails to send `bhms_op_finish` when ending or holding a pulse, `GuardedLed.ino` latches endpoint inhibit (`bhms_set_inhibit(..., 1)`) for safety and refuses new pulses. Verify serial link health and reset/reinitialize the board if inhibit persists.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe (`bhms_describe(device_id="guarded-led")`) on `STALE`. On `DEVICE_UNAVAILABLE`, check the 115200 baud Serial link; note that if `bhms.begin()` fails on boot, `GuardedLed.ino` keeps the LED off and `poll()` stays inert.
- **`unknown` operation outcome:** Because `pulse` has `idempotency=relative`, NEVER blindly re-invoke with a new `operation_key`. First query `bhms_operation(operation_key=...)` and wait at least `maxDurationMs` (`6000 ms`) or issue `bhms_stop` to ensure the LED is off before starting a new pulse.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence=reported`, `stopMaxDurationMs=100`). Calling `stop` immediately turns `LED_BUILTIN` off and confirms (`BHMS_STOPACK_CONFIRMED`).
- **On Disconnect:** `hold` — loss of the serial link or run-guard permits (`> 750 ms`) triggers `HOLD`, turning the built-in LED off while the board clock and polling loop remain operational.
- **Stop Lockout:** `false`.
- **Safe Shutdown Sequence:**
  1. Wait for any active `pulse` to complete or cancel it cleanly via `bhms_cancel` (or call `bhms_stop` to immediately turn the LED off).
  2. Release any session lease held on `guarded-led/led`.
