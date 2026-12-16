---
bhmsManual: device.md/1.0
deviceId: simlab-thermal
title: "SimLab Thermal Block (simlab-thermal) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.thermal]
resources: [thermal-1/heater, thermal-m1/registers]
ttlMs: 60000
cacheScope: private
---

# SimLab Thermal Block (`simlab-thermal`)

## overview
`simlab-thermal` is a simulated heated and Peltier-cooled thermal block twin (`simlab/src/simlab/twins/thermal.py`) with a shared first-order thermal physics model (`ThermalModel`) reachable through **two BHMS interfaces**:
1. **Native BHMS Twin (`thermal.py`):** Server `simlab-thermal`, default runtime `deviceId: "thermal-1"`, resource `thermal-1/heater`. Exposes closed-loop `set_temperature` (waits for measured thermistor convergence) and `disable`, plus a commissioned `on_stop` procedure that cuts heater power.
2. **Bridged Modbus TCP Instrument (`simlab/src/simlab/instruments/modbus_thermal.py` + `THERMAL_MODBUS` in `simlab/src/simlab/profiles.py` via `simlab/src/simlab/adapters/modbus.py`):** Real `pymodbus` TCP slave (`unitId: 1`) exposed as default runtime `deviceId: "thermal-m1"`, resource `thermal-m1/registers`, extension `io.bhms/modbus-tcp.v1` (`reconcileSetpoints: true`). Exposes raw register writes (`set_setpoint`, `set_enabled`) that return immediately on register readback without waiting for thermal settling.

- **Device Kind:** `native` (`tags: [simlab, thermal, simulated]` on `thermal-1`; `[simlab, simulated, adapter, modbus]` on `thermal-m1`; `durability: process`). All readings are **simulated** on a shared virtual bench.
- **Capabilities:** `bhms.thermal`.
- **Resources:** `thermal-1/heater` (native twin) or `thermal-m1/registers` (Modbus TCP adapter).
- **Thermal Dynamics & Hardware Protections (`ThermalModel`):**
  - Ambient temperature: `22.0 Cel` (`AMBIENT_C`, initial temperature and setpoint, `enabled: false`).
  - Controller setpoint envelope: `[4.0..99.0] Cel` (`SETPOINT_RANGE_C`); over-temperature protection refuses any setpoint outside `4..99 Cel`.
  - Slew-limited first-order response: linear ramp capped at `MAX_SLEW_C_S = 2.0 Cel/s` when `|T_target - T| > 80.0 Cel`, followed by exponential relaxation with time constant `TAU_S = 40.0 s` ($T(t) = T_{\text{target}} + (T_0 - T_{\text{target}}) e^{-(t - t_0)/40}$). When disabled, $T_{\text{target}} = 22.0\text{ Cel}$.
  - Thermistor noise: `SENSOR_SIGMA_C = 0.02 Cel` Gaussian noise.
- **Modbus TCP Register Map (`modbus_thermal.py`, slave `1`, zero-based):**
  - `holding 0` (`setpoint`, R/W): `0.1 Cel` units (`40..990` -> `4.0..99.0 Cel`, `multipleOf: 0.1`); out-of-range writes raise a Modbus exception.
  - `holding 1` (`enabled`, R/W): boolean `0` or `1`.
  - `holding 2` (command tag): adapter writes token `1..65535` (FC06) immediately before each register write for oracle command journaling; reads echo the last tag.
  - `input 0` (`temperature`, R/O): signed 16-bit, `0.01 Cel` units (`-50.0..327.0 Cel`); returns sentinel `0x7FFF` (`SENSOR_OPEN`) on `sensor_disconnect` (decoded as `quality: "invalid"`, `value: null`).
  - `input 1` (`status`, R/O): unsigned `0..3` (`bit0 = enabled`, `bit1 = enabled && |T - setpoint| <= 0.5 Cel`).
- **Safety Summary:** `"Surface up to 99 C; the controller refuses setpoints outside 4 to 99 C."`
- **Streams & Topology:** No binary streams and no explicit BHMS `topology` edges declared on the device.

### Properties — Native Twin (`thermal-1`)
| Property | Unit / Schema | Evidence | Read Effect | Max Rate | Description |
|---|---|---|---|---|---|
| `temperature` | `Cel` (`number`) | `measured` | `none` | `10 Hz` | Block temperature (`Cel`) from the thermistor (`sigma = 0.02 Cel`). |
| `setpoint` | `Cel` (`number`) | `reported` | `none` | — | Controller target setpoint (`Cel`). |
| `enabled` | `boolean` | `reported` | `none` | — | Whether the heater/Peltier controller is actively driving the block. |

### Properties — Modbus TCP Bridged (`thermal-m1`)
| Property | Unit / Schema | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `temperature` | `Cel` (`[-50.0..327.0]`, step `0.01`) | `measured` | `none` | Thermistor input register `0` (`0.01 Cel/LSB`; `0x7FFF` -> `quality: "invalid"`). |
| `setpoint` | `Cel` (`[4.0..99.0]`, step `0.1`) | `reported` | `none` | Holding register `0` (`0.1 Cel/LSB`). |
| `enabled` | `boolean` | `reported` | `none` | Holding register `1` (`0` or `1`). |
| `status` | `1` (`[0..3]`, step `1.0`) | `reported` | `none` | Input register `1`: `bit0 = enabled`, `bit1 = enabled && within 0.5 Cel of setpoint`. |

## startup
1. Discover whether the bench exposes the native twin (`thermal-1`) or the Modbus TCP adapter (`thermal-m1`) via `devices/list` / `bhms_find`, then call `devices/describe` to inspect available actions and pin the live `digest`.
2. Read `enforced_constraints` via `manuals/read` (`sections: ["enforced_constraints"]`) to verify scopes, narrowed temperature bounds, and lease requirements (`requiresLease: false` by default on both `thermal-1` and SimLab `thermal-m1`; `Lab.start(..., require_leases=True)` enforces `requiresLease: true` with `onLeaseLoss: "cancel"` on `set_temperature` and `onLeaseLoss: "finish"` on `disable` / Modbus writes).
3. Perform a baseline batch `properties/read` (`bhms_read`) for `["temperature", "setpoint", "enabled"]` (plus `"status"` on `thermal-m1`). Confirm `temperature` reports `quality == "valid"` (not `null` / `0x7FFF` sensor open).
4. If leases are enforced or multiple agents share the thermal block, acquire a lease on `["thermal-1/heater"]` (native) or `["thermal-m1/registers"]` (Modbus).
5. Optionally run `dryRun: true` preflight before commanding elevated temperatures (surface can reach `99 Cel`).

## workflows
### Native Closed-Loop Temperature Control (`thermal-1`)
<!-- bhms:block actions=[set_temperature,disable] -->
1. Call `set_temperature(target=..., tolerance=0.5)` with `target` in `[4..99] Cel` and optional `tolerance` in `[0.1..5] Cel` (default `0.5 Cel`) (`effect: reversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["temperature"]`, `cancel: supported`, `maxDurationMs: 900000`, `typicalDurationMs: 60000`, `resources: ["thermal-1/heater"]`).
   - Pass `require: {effect: "verified"}` and an explicit `operationKey`.
   - The controller enables heating/cooling, waits for the first-order response (`tau = 40 s`), and verifies `|temperature - target| <= tolerance`, returning `{"temperature": Cel | null}` (schema range `[-50..150] Cel`).
2. When incubation/heating completes, call `disable()` (`effect: reversible`, `idempotency: absolute`, `completionEvidence: reported`, `cancel: unsupported`, `maxDurationMs: 5000`, `resources: ["thermal-1/heater"]`) to turn off the heater/Peltier and let the block relax passively to ambient (`22.0 Cel`).
<!-- /bhms:block -->

### Modbus TCP Register Control (`thermal-m1`)
<!-- bhms:block actions=[set_setpoint,set_enabled] -->
1. Call `set_setpoint(value=...)` with `value` in `[4.0..99.0] Cel` (`multipleOf: 0.1`; `effect: reversible`, `idempotency: absolute`, `completionEvidence: reported`, `cancel: unsupported`, `maxDurationMs: 10000`, `resources: ["thermal-m1/registers"]`). Returns `{"value": Cel}` after FC06 write + FC03 readback.
2. Call `set_enabled(value=true)` (`effect: reversible`, `idempotency: absolute`, `completionEvidence: reported`, `cancel: unsupported`, `maxDurationMs: 10000`, `resources: ["thermal-m1/registers"]`) to engage heating/cooling.
3. Because Modbus register writes return immediately (`completionEvidence: "reported"`) and do **not** wait for thermal equilibration, poll `temperature` and `status` via `bhms_read` until `|temperature - target| <= tolerance` (and `status == 3` for `enabled` + within `0.5 Cel`).
4. When finished, call `set_enabled(value=false)` to turn off the heater/cooler and allow passive return to ambient (`22.0 Cel`).
<!-- /bhms:block -->

## troubleshooting
- **`STALE`:** Description digest changed; call `bhms_describe` to refresh the `digest` (especially important for Modbus TCP reconciliation, which uses the pinned `descriptionDigest` across restarts) and re-read `temperature`, `setpoint`, and `enabled`.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Verify `target` / `setpoint` is within `[4..99] Cel`, `tolerance` within `[0.1..5] Cel`, and for Modbus `set_setpoint` that `value` is a multiple of `0.1 Cel`.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED` / `FENCE_STALE`:** Another holder owns `thermal-1/heater` or `thermal-m1/registers`. Re-read `temperature`, `setpoint`, and `enabled` before re-acquiring the lease.
- **`DEVICE_UNAVAILABLE` / `power_loss`:**
  - Native `thermal-1`: `TwinHost` marks the device `offline` and refuses new commands with `DeviceFault(..., effect="none")`. Mid-heating power loss raises `PowerLost` (`unknown` outcome); power restoration triggers automatic `CommandLog` reconciliation.
  - Modbus `thermal-m1`: `ModbusThermalInstrument` answers every register read/write with Modbus `SERVER_DEVICE_FAILURE` (`_PowerFault`); reads fail and writes raise `DeviceLost` (`unknown` outcome) or `DeviceFault` (`proof: "no write sent"`, `effect: "none"`) if TCP connect fails.
- **Thermistor Disconnected (`sensor_disconnect` fault):**
  - Native `thermal-1`: `temperature` returns `quality: "invalid"`, `value: null`; `set_temperature` returns `{"temperature": null}` with effect unverified. Disable heating (`disable()`) rather than heating blind.
  - Modbus `thermal-m1`: Input register `0` reads sentinel `0x7FFF` (`SENSOR_OPEN`), which the adapter rejects as `quality: "invalid"`, `value: null`. Call `set_enabled(value=false)` immediately so the block does not run open-loop.
- **Convergence Shortfall (`DeviceFault` with `partial: "heating in progress"`):** On `thermal-1`, if `temperature` after the estimated ramp wait is still outside `tolerance`, wait and read `temperature` before retrying `set_temperature`.
- **Modbus Readback Mismatch / Refused Write:** Modbus exceptions `1`, `2`, `3` prove the write was refused (`DeviceFault`, `effect="none"`). If FC03 readback differs from the written word, `DeviceFault` reports `partial: "setpoint write acknowledged but readback differs"`; inspect `setpoint`, `enabled`, and `temperature` before issuing another write.
- **`unknown` Operation Outcome:** Query `operations/get` (`bhms_operation`) with the original `operationKey` and inspect `temperature`, `setpoint`, and `enabled` via `bhms_read`. On `thermal-1`, `CommandLog` reconciles finished/interrupted commands; on `thermal-m1`, `reconcileSetpoints: true` confirms uncertain writes by reading back the holding register (effect stays `unverified`). Because all thermal actions are `idempotency: "absolute"`, re-issuing `disable()` / `set_enabled(value=false)` is always safe to guarantee a cold state.

## shutdown_and_stop
- **Stop Support (Native `thermal-1`):** `stop: "supported"`, `stopEvidence: "reported"`, `stopMaxDurationMs: 100`. Calling `stop` runs `halt`, which executes `thermal.command(None, False, None)` to **immediately switch the heater/cooler off** (block relaxes to `22.0 Cel`), cancels any in-flight `set_temperature`, and revokes active leases.
- **Stop Support (Modbus TCP `thermal-m1`):** `stop: "unsupported"`, `stopEvidence: "none"`. Calling `bhms_stop` on `thermal-m1` only cancels queued operations and revokes leases — **it does NOT write `enabled = 0` to Modbus!** You MUST explicitly invoke `set_enabled(value=false)` and verify `enabled == false` via `bhms_read` to shut off the heater!
- **On Disconnect:** `onDisconnect: "unknown"` on both faces.
- **Stop Lockout:** `stopLockout: false` on both faces (no protocol lockout latch; always inspect `temperature` and `enabled` before resuming).
- **Safe Shutdown Sequence:**
  1. On `thermal-1`, invoke `disable()` (or `bhms_stop` for immediate halt); on `thermal-m1`, invoke `set_enabled(value=false)`.
  2. Confirm via `bhms_read` that `enabled == false` and monitor `temperature` cooling toward ambient (`22.0 Cel`, `tau = 40 s`) before handling hot labware (surface may remain hot up to `99 Cel` immediately after disabling).
  3. Release any active leases on `thermal-1/heater` or `thermal-m1/registers`.
