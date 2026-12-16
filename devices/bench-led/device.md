---
bhmsManual: device.md/1.0
deviceId: bench-led
title: "Bench LED board (bench-led) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.io.gpio]
resources: [bench-led/led]
ttlMs: 60000
cacheScope: private
---

# Bench LED board (`bench-led`)

## overview
`bench-led` is an Arduino board with a built-in status LED (`LED_BUILTIN`) and one 10-bit analog input on pin `A0`, speaking BHMS-Compact over 115200 baud Serial (`Bud Labs`, `LedAnalog`, firmware `1.0.0`). Four CRC-verified boot-counter slots in EEPROM (bytes `0..63`) persist the boot epoch across resets.

- **Device Kind:** `native`
- **Capabilities:** `bhms.io.gpio`
- **Exclusive Resources:** `bench-led/led`
- **Tags:** `bench-a`

### Properties
- `analog0` (`1`, integer `[0..1023]`, `evidence=measured`, `readEffect=none`, `observable=false`): Raw 10-bit ADC reading of pin `A0`.

## startup
1. Inspect live `enforced_constraints` via `bhms_manual(device_id="bench-led", sections=["enforced_constraints"])` and `bhms_describe(device_id="bench-led")` to verify scopes and device digest.
2. Read baseline `analog0` via `bhms_read(device_id="bench-led", property="analog0")` and verify `quality == "valid"`.
3. Note that `led_set` has `requiresLease=false`, so no explicit lease is required unless coordinating `bench-led/led` across multiple agents.
4. Optionally run `bhms_invoke(..., dry_run=true)` to validate arguments before toggling the LED.

## workflows
### Toggle Built-In Status LED
<!-- bhms:block actions=[led_set] -->
- Call `led_set(on=true)` or `led_set(on=false)` with a deterministic `operation_key`.
- Execution is synchronous (`typicalDurationMs=5`, `maxDurationMs=100`, `effect=reversible`, `idempotency=idempotent`, `completionEvidence=reported`, `cancel=unsupported`).
- Result returns `{writes: 0..255}` — the cumulative `uint8` count of LED writes since boot (wraps modulo 256).
- Because `completionEvidence=reported` and there is no LED readback property, rely on `writes` and external observation (or `analog0` if optically/electrically coupled on the bench) to verify physical state.
<!-- /bhms:block -->

### Read Analog Input `A0`
- Poll `analog0` via `bhms_read(device_id="bench-led", property="analog0")` (`observable=false`, so subscriptions are not supported; use on-demand reads).

## troubleshooting
- **`STALE`:** Re-describe the device (`bhms_describe(device_id="bench-led")`) to refresh the cached description digest after firmware updates or gateway reconnects.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Confirm `on` is a JSON boolean (`true` or `false`) with no extra fields (`additionalProperties: false`).
- **`LEASE_CONFLICT`:** Although `led_set` does not require a lease, if another caller holds a session lease on `bench-led/led`, wait or inspect leases via `bhms_lease(operation="list")`.
- **`DEVICE_UNAVAILABLE` / Fast-Blinking LED (100 ms period):** In `LedAnalog.ino`, a failed `bhms.begin()` (capability table error) halts the sketch in an infinite 100 ms blink loop. Verify serial connection (115200 baud), digest header match, and power-cycle/reflash the board.
- **`unknown` operation outcome:** Call `bhms_operation(operation_key=...)` to check settlement. Since `led_set` is `idempotent`, once reachability is restored you may safely set the desired target state (`on=true` or `on=false`) with a fresh key if the prior key is unresolved.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence=none`, `stopMaxDurationMs=n/a`). The board has no stop handler or stop input.
- **On Disconnect:** `unknown` — **the LED remains in its last commanded state** if serial communication drops.
- **Stop Lockout:** `false`.
- **Safe Shutdown Sequence:**
<!-- bhms:block actions=[led_set] -->
  1. Explicitly invoke `led_set(on=false)` before closing the session so the status LED is left off.
  2. Release any optional session lease held on `bench-led/led`.
<!-- /bhms:block -->
