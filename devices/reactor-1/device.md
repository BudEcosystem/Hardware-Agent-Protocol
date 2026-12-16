---
bhmsManual: device.md/1.0
deviceId: reactor-1
title: "Modbus Anneal & Soak Reactor (reactor-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: irreversible
capabilities: [io.bhms.thermal.v1]
resources: [reactor-1/heater]
ttlMs: 60000
cacheScope: private
---

# Modbus Anneal & Soak Reactor (`reactor-1`)

## overview
`reactor-1` is a Modbus TCP PID thermal annealing and accelerated aging soak reactor (`deviceKind: native`, defined in `examples/bhms/autonomous_fab/fab_cell.py` and mounted as `thermal/reactor-1` behind the `autonomous-perovskite-fab` Gateway).

- **Hardware / Protocol Architecture:** `ModbusTcpClient` drives `ModbusThermalServer` (binary MBAP Modbus TCP, unit ID 1) modeling a 2-node coupled PID thermal plant (`t_block_c` heater cartridge + `t_sample_c` sample vessel, `p_max_w: 190 W`, automatic fan assist, hardware overtemperature trip at `t_block_c >= 175.0 Cel`, reset permitted once `t_block_c < 95.0 Cel`, and INA219 24 V rail current coupling).
  - Holding Registers: `HR 0` setpoint (`Cel * 100`, `[10..150] Cel`), `HR 1` mode (`0=OFF`, `1=PID_AUTO`, `2=COOL_BOOST` full fan + heater off).
  - Coils: `Coil 0` heater enable (`True`/`False`; rejected with Modbus exception `fc=0x05, code=0x04` while `overtemp_trip` is latched), `Coil 1` overtemp trip reset.
  - Input Registers: `IR 0` sample temperature (`signed int16 / 100.0 Cel`), `IR 5` status flags bitmask (`bit 0`: heater enabled / ramping, `bit 1`: `overtemp_trip`, `bit 2`: `settled` within `<= 0.4 Cel`).
- **Capabilities:** `io.bhms.thermal.v1`
- **Exclusive Resource:** `reactor-1/heater` (required for all three actions).
- **Process Coupling:** Synchronizes `reactor_temp_c` and irreversible `aging_hours` with the fab cell wafer cohort (`slots 1..6`; slot `0` is the calibration standard). For perovskite thin-film annealing, the optimal anneal setpoint is near `102 Cel`; exceeding `114 Cel` accelerates `PbI2` phase segregation.
- **Streams & Topology:** No binary streams declared. No direct `exclusiveWith` topology edges reference `reactor-1/heater` in `fab_cell.py`.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Observable | Description |
|---|---|---|---|---|---|
| `temperature_c` | `Cel` (`number`) | `measured` | `none` | `true` | Live sample temperature from Modbus `IR 0` (`Cel`, 0.01 resolution). Supports challenge-response reads. |
| `setpoint_c` | `Cel` (`number`) | `reported` | `none` | `true` | Active PID setpoint from Modbus `HR 0` (`Cel`, 0.01 resolution). Supports challenge-response reads. |
| `aging_hours` | `h` (`number`) | `measured` | `none` | `true` | Cumulative accelerated aging soak hours across coated fab wafers. Supports challenge-response reads. |
| `status` | `string` | `measured` | `none` | `true` | Decoded Modbus `IR 5` state: `"overtemp_trip"`, `"settled"`, `"ramping"`, or `"idle"`. Supports challenge-response reads. |

## startup
1. Inspect `enforced_constraints` via `bhms_manual(device_id="reactor-1", sections=["enforced_constraints"])` (or `thermal/reactor-1` behind the fab Gateway) and call `bhms_describe` to verify live `digest`, scopes, and any narrowed temperature or aging-hour bounds.
2. Read baseline thermal state via `bhms_read(device_id="reactor-1", properties=["temperature_c", "setpoint_c", "status", "aging_hours"])` and verify `quality == "valid"` on all four properties.
3. Check `status`: if `status == "overtemp_trip"`, do NOT attempt to enable the heater until the block cools below `95.0 Cel` and the trip is cleared.
4. Acquire an exclusive lease on `["reactor-1/heater"]` via `bhms_lease(operation="acquire", resources=["reactor-1/heater"], ttl_ms=15000)` if using session leases (otherwise rely on per-operation bridge leasing).
5. Run `bhms_invoke(..., dry_run=true)` before invoking irreversible aging steps to verify bounds, lease ownership, and zero physical side effect (`mayHaveActed=false`).

## workflows
<!-- bhms:block actions=[set_temperature] -->
### Temperature Control & Anneal Soak
1. Confirm `status != "overtemp_trip"` via `bhms_read`.
2. Call `set_temperature` (`effect: reversible`, `idempotency: idempotent`, `requiresLease: true`, `resources: ["reactor-1/heater"]`, `cancel: unsupported`, `onLeaseLoss: finish`, `completionEvidence: reported`, `maxDurationMs: 10000`) with:
   - `target_c` *(required)* in `[20.0..140.0] Cel` (prefer `~100–105 Cel` for perovskite anneal; avoid `> 114 Cel` unless deliberately testing thermal degradation).
   - `enable` *(optional, default `true`)*: writes Modbus `Coil 0` (`HR 1` is set to `1` = `PID_AUTO`). Set `enable: false` to idle the heater at a safe target.
   - `wait_settled` *(optional, default `true`)*: polls Modbus `IR 0` every `40 ms` until `abs(sample_c - target_c) <= 0.6 Cel` or `timeout_s` expires.
   - `timeout_s` *(optional, default `3.5`)* in `[0.1..6.0] s`.
3. Inspect the return payload `{"setpoint_c": <Cel>, "sample_c": <Cel>, "settled": <bool>}` (`settled` is `true` when `abs(sample_c - target_c) <= 0.8 Cel`). If `settled == false`, poll `temperature_c` and `status` via `bhms_read` or re-invoke `set_temperature` (safe because `idempotency: idempotent`) until settled.
<!-- /bhms:block -->

<!-- bhms:block actions=[advance_aging_hours] -->
### Accelerated Aging Soak (Irreversible)
1. Read `aging_hours` and `temperature_c` via `bhms_read` to record the pre-soak baseline and confirm the reactor is at the intended soak temperature.
2. Preflight `advance_aging_hours` with `dry_run: true`, because it has `effect: irreversible`, `idempotency: relative`, `requiresLease: true`, `resources: ["reactor-1/heater"]`, `cancel: unsupported`, `completionEvidence: reported`, `maxDurationMs: 3000`.
3. Invoke `advance_aging_hours(hours=...)` with `hours` in `[1.0..48.0] h` and a unique deterministic `operation_key`.
4. Verify the returned `{"total_aging_hours": <h>, "reactor_temp_c": <Cel>}` and confirm the expected increment against your baseline `aging_hours`. Because `idempotency: relative` and aging permanently degrades all coated wafers (`slots 1..6`), never retry with a new `operation_key` without first reconciling `aging_hours`.
<!-- /bhms:block -->

<!-- bhms:block actions=[clear_overtemp_trip] -->
### Overtemperature Trip Reset
1. If `status == "overtemp_trip"`, call `bhms_stop` (if not already cooling) to engage `COOL_BOOST` (`HR 1 = 2`, 100% fan, heater off) and monitor `temperature_c` via `bhms_read` until cooled below `95.0 Cel`.
2. Re-acquire a lease on `reactor-1/heater` and invoke `clear_overtemp_trip()` (`effect: reversible`, `idempotency: idempotent`, `requiresLease: true`, `cancel: unsupported`, `maxDurationMs: 2500`).
3. Check the return payload `{"cleared": <bool>, "status": "<idle|overtemp_trip>"}`. If `cleared == false`, the heater cartridge block (`t_block_c`) is still `>= 95.0 Cel` — wait for further cooling before retrying.
<!-- /bhms:block -->

## troubleshooting
- **`STALE` (`retry: after-reconcile`):** Call `bhms_describe` to refresh the device digest and re-read `["temperature_c", "setpoint_c", "status", "aging_hours"]` via `bhms_read` before retrying.
- **`OUT_OF_RANGE` (`retry: never`):** Verify exact bounds and UCUM units: `target_c` in `[20.0..140.0] Cel`, `timeout_s` in `[0.1..6.0] s`, and `hours` in `[1.0..48.0] h`, plus any tighter Gateway policy bounds in `enforced_constraints`.
- **`LEASE_REQUIRED` / `LEASE_CONFLICT` / `LEASE_EXPIRED` / `FENCED`:** All actions require `reactor-1/heater`. Back off on `LEASE_CONFLICT`, check lease ownership via `bhms_lease`, re-read `temperature_c` and `status`, and acquire a fresh lease before acting.
- **`DEVICE_UNAVAILABLE` (`retry: backoff`):** The `thermal-srv` upstream or underlying Modbus TCP server is unreachable. Wait with backoff, verify `status == "online"` via `bhms_describe`, and inspect `temperature_c` / `aging_hours` before resuming.
- **`DEVICE_FAULT` (`overtemp_trip` active — Modbus `fc=0x05 code=0x04`):** Enabling the heater fails with `effect="none"` while `overtemp_trip` is latched (`t_block_c >= 175.0 Cel`). Engage cooling (`bhms_stop` sets `Coil 0 = False` and `HR 1 = 2` `COOL_BOOST`), wait until the block cools below `95.0 Cel`, then clear the latch once authorized.
- **Unsettled Ramp (`settled: false`):** A large temperature step may take longer than `timeout_s`. Poll `temperature_c` and `status` via `bhms_read`; wait until `status == "settled"` rather than issuing uncontrolled retries.
- **`unknown` Outcome / `DEADLINE_EXCEEDED`:** Query `bhms_operation(operation_key=...)` and read `["temperature_c", "setpoint_c", "status", "aging_hours"]` via `bhms_read`. While idempotent thermal writes can be re-evaluated after reading state, **NEVER** blindly re-invoke irreversible relative aging increments with a new `operation_key` until `aging_hours` is reconciled against your baseline (escalate to operator `bhms_resolve` if the operation stays `unknown` and inhibits `reactor-1/heater`).

## shutdown_and_stop
- **Stop Support:** `stop: supported`, `stopEvidence: measured`, `stopMaxDurationMs`: not declared (`n/a`).
- **Commissioned Stop Procedure (`stop_reactor`):** Calling `bhms_stop(device_ids=["reactor-1"], reason="...")` writes Modbus `Coil 0 = False` (cuts heater power) and `HR 1 = 2` (`COOL_BOOST` mode: forces cooling fan to 100% / `1000` permille), cancels any cancelable operations, and revokes all leases on `reactor-1/heater`.
- **On Disconnect:** `onDisconnect: unknown`. On link drop, do not assume the heater shut off automatically — immediately verify `status` and `temperature_c` upon reconnect and invoke `bhms_stop` if the reactor is still heating unexpectedly.
- **Stop Lockout:** `stopLockout: false` (no protocol-layer post-stop latch; however, a hardware `overtemp_trip` latched at `>= 175.0 Cel` still blocks heater re-enable until cooled `< 95.0 Cel` and reset).
- **Safe Shutdown Sequence:**
  1. Call `bhms_stop(device_ids=["reactor-1"], reason="end of anneal/soak run")` to turn off the heater and engage `COOL_BOOST` active cooling (or command `enable: false` at ambient `target_c` when cooling gently).
  2. Monitor `temperature_c` and `status` via `bhms_read` until the reactor is safely cooling/idle.
  3. Confirm no lease remains held on `reactor-1/heater` (`bhms_stop` revokes active leases automatically).
