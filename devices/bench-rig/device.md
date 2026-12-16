---
bhmsManual: device.md/1.0
deviceId: bench-rig
title: "Compact bench rig (bench-rig) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.test.compact]
resources: [bench-rig/axis, bench-rig/io]
ttlMs: 60000
cacheScope: private
---

# Compact bench rig (`bench-rig`)

## overview
`bench-rig` is a native BHMS-Compact reference/test endpoint (`Bud Labs`, `sim_bench`, firmware `1.0.0`) with monotonic fencing (`BHMS_DEV_FENCING`) that exercises synchronous setpoints, asynchronous progress-reporting leased moves with two-phase cancellation, non-cancellable timed locks, selectable fault/precondition probes, disconnectable sensor invalidation, and asynchronous measured stops.

- **Device Kind:** `native`
- **Capabilities:** `bhms.test.compact`
- **Exclusive Resources:** `bench-rig/axis` (axis moves and locks), `bench-rig/io` (level, probe, sensor control)
- **Tags:** `bench-a`

### Properties (All `observable=false`, `readEffect=none`)
- `level` (`1`, integer `[0..65535]`, `evidence=reported`): Last level written by `set_level`, stored in `0.1%` steps as a raw count (e.g., `value=50.0%` reads back as `500`).
- `temp` (`Cel`, `number`, `evidence=measured`): Simulated temperature sensor (`21.5 Cel` when connected); returns `quality="invalid"` while disconnected via `sensor(connected=false)`.
- `offset` (`%`, `number`, `[-3276.8..3276.7]`, step `0.1`, `evidence=reported`): Scaled signed property (`0.1%` per count) that reads `-12.3`.

## startup
1. Inspect live `enforced_constraints` via `bhms_manual(device_id="bench-rig", sections=["enforced_constraints"])` and `bhms_describe(device_id="bench-rig")` to confirm active scopes, resource names, and parameter bounds.
2. Read baseline properties via `bhms_read(device_id="bench-rig", properties=["level", "temp", "offset"])`. Verify `quality == "valid"` on `level` and `offset`; if `temp` reports `quality == "invalid"`, the simulated sensor is currently disconnected.
3. Acquire an exclusive lease on `["bench-rig/axis"]` before invoking `move` (`requiresLease=true`, `onLeaseLoss=cancel`). Actions on `bench-rig/io` (`set_level`, `probe`, `sensor`) and `lock` do not require a lease (`requiresLease=false`).
4. Optionally run `bhms_invoke(..., dry_run=true)` to validate parameter bounds and lease status before executing timed axis actions (`move`, `lock`).

## workflows
### Synchronous I/O Setpoint & Sensor Control (`bench-rig/io`)
<!-- bhms:block actions=[set_level,sensor] -->
- **Set level (`set_level`):** Call `set_level(value=...)` with `value` in `[0..100] %` (step `0.1`). Synchronous (`maxDurationMs=3000`, `idempotency=idempotent`, `completionEvidence=reported`), returns `{writes: 0..255}` and updates raw count `level = round(value * 10)`.
- **Toggle simulated sensor (`sensor`):** Call `sensor(connected=true|false)` to connect or disconnect the `temp` sensor (`quality="valid"` vs `quality="invalid"`).
<!-- /bhms:block -->

### Leased Asynchronous Axis Move (`bench-rig/axis`)
<!-- bhms:block actions=[move] -->
1. Acquire a lease on `["bench-rig/axis"]` (or let the bridge acquire a per-operation lease).
2. Call `move(duration_ms=[1..5000], target=[-180..180])` (`duration_ms` in `ms`, `target` in `deg` with step `0.01`, `typicalDurationMs=500`, `maxDurationMs=8000`, `idempotency=absolute`, `cancel=supported`, `onLeaseLoss=cancel`).
3. The move runs asynchronously, publishes progress updates roughly every `25%`, and settles with `{reached: deg}`.
4. To abort early, call `bhms_cancel` — the device acknowledges cancellation immediately (`BHMS_CANCEL_ACK`) and then finishes the operation as `canceled` on the next service tick. Note: losing the lease on `bench-rig/axis` cancels the active move (`onLeaseLoss=cancel`).
<!-- /bhms:block -->

### Non-Cancellable Axis Lock & Diagnostic Probe
<!-- bhms:block actions=[lock,probe] -->
- **Timed axis lock (`lock`):** Call `lock(duration_ms=[1..5000])` (`requiresLease=false`, `cancel=unsupported`, `maxDurationMs=8000`). Occupies the lock slot until `duration_ms` elapses; `bhms_cancel` will be refused — only completion or `bhms_stop` terminates it early.
- **Diagnostic outcome probe (`probe`):** Call `probe(mode=0|1|2)`:
  - `mode=0`: completes and increments counter `n` (`0..255`).
  - `mode=1`: intentionally fails with `DEVICE_FAULT` (fault code `7`).
  - `mode=2`: intentionally rejected by local precondition (`PRECONDITION`, detail `9`).
<!-- /bhms:block -->

## troubleshooting
- **`BUSY` on `move` or `lock`:** A timed `move` or `lock` is already active on that slot. Poll `bhms_operation`, wait for completion, cancel (`move` only), or call `bhms_stop`.
- **`OUT_OF_RANGE`:** Check bounds: `set_level.value` `[0..100] %` (step `0.1`), `move.duration_ms` `[1..5000] ms`, `move.target` `[-180..180] deg` (step `0.01`), `probe.mode` `[0..2]`, `lock.duration_ms` `[1..5000] ms`.
- **`DEVICE_FAULT` (fault `7`) or `PRECONDITION` (detail `9`) on `probe`:** Expected fault-injection modes (`mode=1` and `mode=2`); use `mode=0` for normal completion.
- **`temp` returns `quality="invalid"`:** The simulated sensor is disconnected; call `sensor(connected=true)` and re-read `temp`.
- **`STALE` / `LEASE_CONFLICT` / `FENCE_STALE` / `DEVICE_UNAVAILABLE`:** Re-describe (`bhms_describe`) on `STALE`; inspect leases on `bench-rig/axis` on `LEASE_CONFLICT` or `FENCE_STALE`; verify the host endpoint/bridge process on `DEVICE_UNAVAILABLE`.
- **`unknown` operation outcome:** Call `bhms_operation(operation_key=...)` and read `level` / `temp` before retrying. Remember `move` is `absolute` and `set_level`/`sensor`/`lock` are `idempotent`, so reconciling status first avoids colliding with an in-flight `BUSY` timed operation.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence=measured`, `stopMaxDurationMs=2000`). Calling `stop` immediately aborts every active operation (`move` and `lock`), holds the simulated axis at its last position, and confirms with `measured` evidence (asynchronously after `--stop-ms`, default `100 ms`, unless started with `--stop-immediate`).
- **On Disconnect:** `unknown` (transport disconnect does not guarantee an active timed operation is stopped).
- **Stop Lockout:** `false`.
- **Safe Shutdown Sequence:**
  1. Cancel any active `move` via `bhms_cancel`, wait for any `lock` to finish (or call `bhms_stop` to end all active operations immediately).
  2. Release any session leases held on `bench-rig/axis` and `bench-rig/io`.
