---
bhmsManual: device.md/1.0
deviceId: microscope-1
title: "CANopen Optical Microscope (microscope-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [io.bhms.microscope.v1, io.bhms.camera.v1]
resources: [microscope-1/stage, microscope-1/optics]
ttlMs: 60000
cacheScope: private
---

# CANopen Optical Microscope (`microscope-1`)

## overview
`microscope-1` is a motorized 3-axis optical microscope with an environmental chamber sensor and live PNG imaging stream. Behind a multi-upstream BHMS Gateway (`autonomous-perovskite-fab` or `hifi-physical-ai-cell`), it is mounted as `lab/microscope-1`.

- **Device Kind:** `native`
- **Capabilities:** `io.bhms.microscope.v1`, `io.bhms.camera.v1`
- **Exclusive Resources:** `microscope-1/stage`, `microscope-1/optics`
- **Hardware Architecture:**
  - **CANopen CiA 301 / CiA 402 3-Axis Stage (`can0`, node ID `3`):** SDO target writes `0x607A` (X), `0x607B` (Y), `0x607C` (Z) and encoder readbacks `0x6064` (X), `0x6065` (Y), `0x6066` (Z) in signed 32-bit `0.1 um` counts; statusword `0x6041` bit `0x0400` indicates `TargetReached`. Hardware stage limits are `±5000 um` (X/Y) and `±1000 um` (Z), narrowed by action schemas per deployment.
  - **Environmental Telemetry (`i2c-1`, Sensirion SHT31 at `0x44`):** 6-byte register `0x24` reads verified by dual Sensirion CRC-8 (`0x31`) checksums for chamber temperature and relative humidity.
  - **Media Stream (`io.bhms/streams.v1`):** Source `camera_live` (`image/png`, 256×256 RGB PNG frames pushed on every `snap`).
- **Gateway Physical Topology (`exclusiveWith`):** `arm/bhms-arm/joints` is mutually exclusive with `lab/microscope-1/stage` (and `carousel/carousel-1/rotor`). Never hold an active arm joints lease while leasing the microscope stage.
- **Deployment Variants:**
  - **Autonomous Perovskite Fab (`fab_cell.py` — `CANopen Perovskite Optical Microscope`):** `evidence=measured`; `move_stage` bounds X/Y `[-2000.0, 2000.0] um`, Z `[-300.0, 300.0] um`; stage kinematics `1200 um/s`, `4800 um/s^2`; exposes `lamp_dimmer_deg` and `polarizer_engaged` (physically adjusted via `arm/bhms-arm` knobs/buttons); actions: `move_stage`, `snap`.
  - **HiFi Physical AI Lab (`hifi_cell.py` — `CANopen Optical Microscope`, tag `simulator`):** `evidence=simulated`; `move_stage` bounds X/Y `[-4500.0, 4500.0] um`, Z `[-500.0, 500.0] um`; stage kinematics `800 um/s`, `3200 um/s^2`; exposes `x_um`, `y_um`, `objective_x`, and `sharpness`; actions: `move_stage`, `set_optics`, `snap`.

### Observable Properties
All properties are `observable: true` with `readEffect: "none"` (no lease required).

- **Shared properties (Autonomous Fab & HiFi Lab):**
  - `z_um` (`um`, `evidence=measured` in Fab / `simulated` in HiFi): Stage Z-axis position from CANopen SDO `0x6066`.
  - `chamber_temp_c` (`Cel`, `evidence=measured` in Fab / `simulated` in HiFi): Chamber/glovebox temperature via I2C SHT31 + CRC-8.
  - `chamber_rh_pct` (`%`, `evidence=measured` in Fab / `simulated` in HiFi): Chamber/glovebox relative humidity via I2C SHT31 + CRC-8.
- **Autonomous Fab (`fab_cell.py`) properties:**
  - `polarizer_engaged` (`boolean`, `evidence=measured`): Cross-polarizer analyzer slider state for birefringent perovskite grain contrast.
  - `lamp_dimmer_deg` (`deg`, `evidence=measured`): Physical halogen/LED analog dimmer dial angle (`0..270 deg`; optimal imaging ~`120..190 deg`).
- **HiFi Lab (`hifi_cell.py`) properties:**
  - `x_um` (`um`, `evidence=simulated`): Stage X-axis position from CANopen SDO `0x6064`.
  - `y_um` (`um`, `evidence=simulated`): Stage Y-axis position from CANopen SDO `0x6065`.
  - `objective_x` (`1`, `evidence=simulated`): Active objective magnification (`4`, `10`, `20`, or `40`; default `20`).
  - `sharpness` (`1`, `evidence=simulated`): Squared-gradient sharpness score from the last captured frame.

## startup
1. Call `bhms_describe` on `microscope-1` (or `lab/microscope-1` behind Gateway) to confirm the active deployment variant, live schema `digest`, exact axis bounds, and whether `set_optics` is declared.
2. Read `enforced_constraints` via `bhms_manual(device_id="microscope-1", sections=["enforced_constraints"])` to inspect scopes, narrowed bounds, and `exclusiveWith` coupling against `arm/bhms-arm/joints`.
3. Call `bhms_read` for baseline properties (`z_um`, `chamber_temp_c`, `chamber_rh_pct`, plus `lamp_dimmer_deg` / `polarizer_engaged` on Fab or `x_um`, `y_um`, `objective_x`, `sharpness` on HiFi) and confirm `quality == "valid"` and acceptable `ageMs`.
4. Ensure no persistent session lease is held on `arm/bhms-arm/joints` before acquiring `microscope-1/stage`. Acquire leases on `["microscope-1/stage"]` (and `["microscope-1/optics"]` when calling `set_optics`), or rely on per-operation leases.
5. Run a `dryRun: true` preflight before the first stage move to confirm bounds, lease availability, and digest freshness with zero physical motion.

## workflows

### 3-Axis Stage Positioning
<!-- bhms:block actions=[move_stage] -->
- `move_stage(x_um=..., y_um=..., z_um=...)` (`effect=reversible`, `idempotency=idempotent`, `requiresLease=true`, `resources=["microscope-1/stage"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=4000`).
- All three coordinates are optional and nullable (`default: null`); omitted or `null` axes remain unchanged.
- Respect deployment bounds: X/Y `[-2000.0, 2000.0] um`, Z `[-300.0, 300.0] um` (Autonomous Fab) or X/Y `[-4500.0, 4500.0] um`, Z `[-500.0, 500.0] um` (HiFi Lab).
- The handler polls CANopen statusword `0x6041` bit `0x0400` (`TargetReached`) up to `1.5 s` (Fab) or `1.8 s` (HiFi) and returns `{x_um, y_um, z_um}` (Fab) or `{x_um, y_um, z_um, target_reached}` (HiFi). Because `completionEvidence` is `reported`, verify final Z via `bhms_read` (`z_um`) when tight focus tolerances (e.g., `<= 0.15 um`) are required.
<!-- /bhms:block -->

### Frame Capture & Live Stream
<!-- bhms:block actions=[snap] -->
- `snap()` (`effect=none`, `idempotency=idempotent`, `requiresLease=false`, `resources=[]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=3000`).
- Takes no arguments (`{}`). Captures a 256×256 RGB PNG, stores it as a blob (`blobId`, `mediaType: "image/png"`, `byteLength` in `By`), and pushes the frame to the `camera_live` stream (`io.bhms/streams.v1`).
- Returns `{blobId, mediaType, byteLength, slot, sharpness, mean_brightness_u8, lamp_dimmer_deg, polarizer_engaged, stage_z_um}` in Autonomous Fab, or `{blobId, mediaType, byteLength, width_px, height_px, sharpness, mean_counts, objective_x, stage_z_um}` in HiFi Lab.
- In Autonomous Fab, if `mean_brightness_u8` is dark/underexposed, verify `lamp_dimmer_deg` and use `arm/bhms-arm` with `knob_turner` at station `lamp_dimmer` to tune the dimmer toward `120..190 deg` (release the arm lease before moving the microscope stage again).
<!-- /bhms:block -->

### Coarse-to-Fine Optical Autofocus
<!-- bhms:block actions=[move_stage,snap] -->
1. Release any lease on `arm/bhms-arm/joints` before starting focus sweeps.
2. Perform a coarse Z-sweep with `move_stage(z_um=...)` followed by `snap()` at 3–5 spaced heights across the expected focal window (e.g., `-20`, `30`, `80 um` in HiFi Lab, or `40`, `50`, `55`, `65 um` after thermal drift in Autonomous Fab).
3. Bracket the highest `sharpness` reading with 2–4 fine Z probes (`±2..5 um`) and confirm visually by fetching the PNG blob (`blobId`) or subscribing to `camera_live`.
4. Command `move_stage(z_um=<peak_z>)`, verify `z_um` via `bhms_read`, and take a final confirmation `snap()` before handing off to laser scribing/trimming or metrology.
<!-- /bhms:block -->

### Optics & Illumination Configuration (HiFi Lab Variant)
<!-- bhms:block actions=[set_optics] -->
- `set_optics(objective_x=..., exposure_ms=..., led_pct=...)` (`effect=reversible`, `idempotency=idempotent`, `requiresLease=true`, `resources=["microscope-1/optics"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=2000`).
- Available on the HiFi Lab cell (`hifi_cell.py`); omitted on the Autonomous Fab cell where illumination and polarization are physically adjusted via benchtop controls.
- Parameters (all optional/nullable): `objective_x` in `[4, 10, 20, 40]` (`x-bhms-unit: "1"`), `exposure_ms` in `[1.0, 2000.0] ms`, `led_pct` in `[0.0, 100.0] %`.
- Uses the independent `microscope-1/optics` resource so optical settings can be tuned separately from stage motion.
<!-- /bhms:block -->

## troubleshooting
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Check deployment bounds via `bhms_describe` (`±2000 / ±300 um` in Fab vs `±4500 / ±500 um` in HiFi; `objective_x` must be one of `4, 10, 20, 40`). Never exceed hardware CANopen limits (`±5000 um` XY, `±1000 um` Z).
- **`LEASE_CONFLICT` / `LEASE_REQUIRED`:** Another client holds `microscope-1/stage`, `microscope-1/optics`, or the mutually exclusive `arm/bhms-arm/joints` resource. Release any held arm lease cleanly before acquiring `microscope-1/stage`.
- **Stage did not finish moving (`target_reached == false` or `z_um` lags target):** Large moves at `800–1200 um/s` can exceed the `1.5–1.8 s` SDO poll window. Wait briefly, read `z_um` (and `x_um`/`y_um` on HiFi) via `bhms_read`, and re-issue the idempotent target position if needed.
- **`STALE` (digest or reading):** Re-call `bhms_describe` to refresh the schema digest and re-read baseline properties with `bhms_read`.
- **`DEVICE_UNAVAILABLE` / I2C SHT31 CRC-8 or CANopen SDO Fault:** Confirm `lab-srv` upstream availability and retry read-only `bhms_read` before attempting further stage moves. Do not invoke `snap()` on uncertain stage position after a motion error; reconcile encoder position first.
- **Unknown Operation Outcome (`state == "unknown"`):** Do NOT blindly issue a new `operation_key`. Query `bhms_operation(operation_key=...)` and read `z_um` (and `x_um`, `y_um`, `objective_x` if available) via `bhms_read` to reconcile physical state before retrying.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence: "none"`, `stopMaxDurationMs: n/a`) — this device has no commissioned hardware stop procedure; calling `bhms_stop` cancels queued/in-flight operations at the server/gateway layer and revokes active leases.
- **On Disconnect:** `unknown` — loss of client connection does not guarantee automatic stage braking or optics safe-parking.
- **Stop Lockout:** `false` — no protocol-level post-stop latch is enforced; nevertheless, always re-read `z_um` (and `x_um`/`y_um` on HiFi) via `bhms_read` to verify stage position before resuming motion after any stop or fault.
- **Safe Shutdown Sequence:**
  1. Complete or cancel any active autofocus sweep and close active `camera_live` stream subscriptions.
  2. Read `z_um` via `bhms_read` to record the final stage position.
  3. On HiFi Lab, optionally lower illumination (`led_pct: 0.0`) via `set_optics` if parking long-term.
  4. Release any held leases on `microscope-1/stage` and `microscope-1/optics` so mutually exclusive devices (`arm/bhms-arm/joints`) are unblocked.
