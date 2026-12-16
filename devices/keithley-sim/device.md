---
bhmsManual: device.md/1.0
deviceId: keithley-sim
title: "SCPI 4-Point Solar SMU (keithley-sim) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [io.bhms.smu.v1]
resources: [keithley-sim/channel]
ttlMs: 60000
cacheScope: private
---

# SCPI 4-Point Solar SMU (`keithley-sim`)

## overview
`keithley-sim` is an IEEE-488.2 / SCPI 4-point solar source-measure unit (`deviceKind: native`, defined in `examples/bhms/autonomous_fab/fab_cell.py` and mounted as `smu/keithley-sim` behind the `autonomous-perovskite-fab` Gateway).

- **Hardware / Protocol Architecture:** `SCPIDriver` (`TCPIP::127.0.0.1::<port>::SOCKET`) communicates over `TcpByteChannel` with `PerovskiteScpiSmuServer` (`*IDN?` -> `BUD-INSTRUMENTS,SMU-SOLAR-2450,SN009912,2.1.0`) to measure Kelvin resistance (`MEAS:RES?`) and illuminated photovoltaic J-V curves (`SENS:JV:SWEEP?`) on the fab cell's currently active wafer slot (`slots 0..6`, where slot `0` is the `1000.0 Ohm` calibration standard and slots `1..6` are perovskite thin-film wafers). Full J-V curve CSVs (`voltage_v,current_density_ma_cm2`) are persisted as `text/csv` artifacts in the BHMS BlobStore (`blobId`).
- **Capabilities:** `io.bhms.smu.v1`
- **Exclusive Resource:** `keithley-sim/channel` (required for both actions).
- **Physical Coupling:** Readings depend on two manual benchtop stations manipulated by `arm/bhms-arm` (visible on `lab/cell-cam-1`):
  - Manual ND irradiance wheel (`nd_wheel`: `0 deg` = `0.1 sun`, `90 deg` = `0.5 sun`, `180 deg` = `1.0 sun`), observed via `irradiance_sun`.
  - 4-point Kelvin probe contact clamp (`probe_clamp` pushbutton): if `probe_clamped == false`, `run_jv_sweep` returns `0.0` for `pce_pct`, `voc_v`, `jsc_ma_cm2`, `ff_pct`, and all CSV currents.
- **Streams & Topology:** No binary streams are declared (J-V CSV traces use BHMS blobs). No direct `exclusiveWith` topology edges reference `keithley-sim/channel` in `fab_cell.py`.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Observable | Description |
|---|---|---|---|---|---|
| `idn` | `string` | `measured` | `none` | `true` | SCPI `*IDN?` instrument identification string (`BUD-INSTRUMENTS,SMU-SOLAR-2450,SN009912,2.1.0`). Supports challenge-response reads. |
| `resistance_ohm` | `Ohm` (`number`) | `measured` | `none` | `true` | Active wafer Kelvin/shunt resistance via SCPI `OUTP ON` + `MEAS:RES?` (`1000.0 Ohm` on slot `0`, or active wafer `r_shunt_ohm`, 3 decimals). Supports challenge-response reads. Note: this getter leaves `OUTP ON` until an action turns `OUTP OFF`; prefer `measure_resistance` for clean output bracketing. |
| `irradiance_sun` | `1` (`number`) | `measured` | `none` | `true` | Manual ND wheel irradiance in suns (`0.1` to `1.0`). Supports challenge-response reads. |

## startup
1. Inspect `enforced_constraints` via `bhms_manual(device_id="keithley-sim", sections=["enforced_constraints"])` (or `smu/keithley-sim` behind the fab Gateway) and call `bhms_describe` to verify live `digest`, scopes, and any narrowed voltage/points bounds.
2. Read baseline properties via `bhms_read(device_id="keithley-sim", properties=["idn", "irradiance_sun"])` and verify `quality == "valid"` and that `irradiance_sun` matches your test condition (e.g., `1.0` sun for standard AM1.5G characterization; if `0.1` sun, turn the `nd_wheel` station to `180 deg` with `arm/bhms-arm` before sweeping).
3. Confirm the intended wafer slot is selected (`active_slot` on `lab/cell-cam-1`) and that the 4-point Kelvin probe is clamped before running a J-V sweep.
4. Acquire an exclusive lease on `["keithley-sim/channel"]` via `bhms_lease(operation="acquire", resources=["keithley-sim/channel"], ttl_ms=15000)` if using session leases (otherwise rely on per-operation bridge leasing).
5. Optionally run `bhms_invoke(..., dry_run=true)` to confirm voltage range and lease validity before energizing the SMU channel.

## workflows
<!-- bhms:block actions=[run_jv_sweep] -->
### Photovoltaic J-V Curve Sweep
1. Verify `irradiance_sun` via `bhms_read` (typically `1.0` sun) and confirm the target wafer slot is active.
2. While holding a lease on `keithley-sim/channel`, invoke `run_jv_sweep` (`effect: none`, `idempotency: idempotent`, `requiresLease: true`, `resources: ["keithley-sim/channel"]`, `cancel: unsupported`, `onLeaseLoss: finish`, `completionEvidence: reported`, `maxDurationMs: 3000`) with optional parameters:
   - `v_start_v` *(default `-0.1`)* in `[-0.5..0.2] V`
   - `v_stop_v` *(default `1.2`)* in `[0.5..1.5] V`
   - `points` *(default `35`)* integer in `[15..80]` (UCUM `1`)
3. Internally, the server issues SCPI `OUTP ON`, queries `SENS:JV:SWEEP?`, issues `OUTP OFF`, and stores the full `text/csv` sweep in the BHMS BlobStore.
4. Inspect the returned summary (`slot`, `irradiance_sun`, `probe_clamped`, `pce_pct` `%`, `voc_v` `V`, `jsc_ma_cm2` `mA` schema unit representing mA/cm², `ff_pct` `%`, `blobId`, `mediaType`, `byteLength` `By`, `csv_preview`). If `probe_clamped == false`, the measurement is open-circuit — engage the `probe_clamp` station with `arm/bhms-arm` and repeat `run_jv_sweep`. Fetch the full curve via `blobs/get` (or the gateway HTTP octet endpoint) using `blobId` when full curve fitting is needed.
<!-- /bhms:block -->

<!-- bhms:block actions=[measure_resistance] -->
### Bracketed Kelvin Resistance Measurement
1. While holding a lease on `keithley-sim/channel`, invoke `measure_resistance()` (`effect: none`, `idempotency: idempotent`, `requiresLease: true`, `resources: ["keithley-sim/channel"]`, `cancel: unsupported`, `onLeaseLoss: finish`, `completionEvidence: reported`, `maxDurationMs: 2000`, arguments `{}`).
2. Internally, the server issues SCPI `OUTP ON`, queries `MEAS:RES?`, and cleanly issues `OUTP OFF`, returning `{"resistance_ohm": <Ohm>}`.
3. On calibration slot `0`, expect `1000.0 Ohm` (verify instrument health); on coated slots `1..6`, this returns the wafer's shunt resistance (`r_shunt_ohm`, e.g., before and after UV edge-isolation scribing).
<!-- /bhms:block -->

## troubleshooting
- **`STALE` (`retry: after-reconcile`):** Call `bhms_describe` to refresh the device digest and re-read `["idn", "irradiance_sun"]` via `bhms_read` before retrying.
- **`OUT_OF_RANGE` (`retry: never`):** Verify exact sweep bounds and UCUM units: `v_start_v` in `[-0.5..0.2] V`, `v_stop_v` in `[0.5..1.5] V`, and integer `points` in `[15..80]` (`unit: "1"`).
- **`LEASE_REQUIRED` / `LEASE_CONFLICT` / `LEASE_EXPIRED` / `FENCED`:** Both actions require an exclusive lease on `keithley-sim/channel`. Back off on `LEASE_CONFLICT`, check ownership via `bhms_lease`, and re-acquire cleanly.
- **`DEVICE_UNAVAILABLE` (`retry: backoff`):** The `smu-srv` upstream or TCP SCPI socket is unreachable. Wait with backoff and verify `status == "online"` and `idn` via `bhms_describe` / `bhms_read` before retrying.
- **Zeroed J-V Curve (`probe_clamped == false` or `pce_pct == 0.0`):** Check `probe_clamped` in the sweep result and confirm the active wafer slot is coated (`slot != 0`; slot `0` is the calibration resistor). Toggle the `probe_clamp` station with `arm/bhms-arm` if unclamped, and confirm `irradiance_sun` (`~1.0`) before repeating.
- **Low Photocurrent / Low PCE:** Check `irradiance_sun` — the manual ND wheel starts at `0 deg` (`0.1 sun`) on cell startup and must be rotated to `180 deg` (`1.0 sun`) for full-sun J-V characterization.
- **`unknown` Outcome / `DEADLINE_EXCEEDED`:** Query `bhms_operation(operation_key=...)` first and check `idn` via `bhms_read` to confirm the SCPI link is responsive. Although both SMU actions are `effect: none` and `idempotency: idempotent`, always resolve or verify the prior operation before issuing a new `operation_key` (if an operation stays `unknown`, it inhibits `keithley-sim/channel` under BHMS-OPS-042 until operator `bhms_resolve`).

## shutdown_and_stop
- **Stop Support:** `stop: unsupported`, `stopEvidence: none`, `stopMaxDurationMs: n/a`. Calling `bhms_stop(device_ids=["keithley-sim"], reason="...")` executes no hardware stop hook, revokes all leases on `keithley-sim/channel`, and cancels any cancelable operations (note both actions have `cancel: unsupported` and bracket their SCPI sweeps with `OUTP ON` -> `OUTP OFF`).
- **On Disconnect:** `onDisconnect: unknown`. If disconnected immediately after reading `resistance_ohm` (which sends `OUTP ON` without `OUTP OFF`), invoke `measure_resistance()` upon reconnect to ensure the SMU channel returns cleanly to `OUTP OFF`.
- **Stop Lockout:** `stopLockout: false`.
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight SMU action to complete so `OUTP OFF` is issued cleanly (or run one `measure_resistance()` if `resistance_ohm` was polled directly).
  2. Retrieve any needed CSV `blobId` artifacts before closing the session.
  3. Release the session lease on `keithley-sim/channel` via `bhms_lease(operation="release", ...)`.
