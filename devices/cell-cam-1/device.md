---
bhmsManual: device.md/1.0
deviceId: cell-cam-1
title: "Overhead Workspace Camera & Station Map (cell-cam-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [io.bhms.camera.v1]
resources: [cell-cam-1/sensor]
ttlMs: 60000
cacheScope: private
---

# Overhead Workspace Camera & Station Map (`cell-cam-1`)

## overview
`cell-cam-1` is the overhead workspace vision sensor and fabrication slot/recipe controller for the Autonomous Perovskite Fab Cell (`examples/bhms/autonomous_fab/fab_cell.py`). Behind the Gateway (`autonomous-perovskite-fab`), it is mounted as `lab/cell-cam-1`.

- **Device Kind:** `native`
- **Capabilities:** `io.bhms.camera.v1`
- **Exclusive Resources:** `cell-cam-1/sensor`
- **Media Stream (`io.bhms/streams.v1`):** Source `overhead_live` (`image/png`) — 512×384 RGB benchtop view showing a live status banner (`SLOT`, `TOOL`, `STATION`, `RH`, `AGE`) and 4 rotary analog gauges with red pointer needles (`0 deg` = UP clockwise):
  - `SPIN_DIAL [0-270]`: `0..270 deg` mapping linearly to `1000..6000 RPM`.
  - `N2_VALVE [0-180]`: `0..180 deg` glovebox dry-N2 purge needle valve (`0 deg` ≈ `44% RH`; `140..180 deg` ≈ `6.5..9% RH`).
  - `LAMP_DIMMER [0-270]`: `0..270 deg` microscope illumination dimmer (optimal imaging ~`120..190 deg`).
  - `ND_WHEEL [0-180]`: `0..180 deg` solar simulator neutral-density wheel (`0 deg` = `0.1 sun`, `90 deg` = `0.5 sun`, `180 deg` = `1.0 sun`).
- **Topology:** `cell-cam-1/sensor` is not listed in `exclusiveWith`, so overhead inspection can run alongside `arm/bhms-arm`, `lab/microscope-1`, and `carousel/carousel-1`.

### Observable Properties
All properties are `observable: true` with `readEffect: "none"` and require no lease.

- `station_map_json` (`string`, `evidence=reported`): Compact JSON map of the 9 physical benchtop stations (`tool_dock`, `n2_valve`, `lamp_dimmer`, `polarizer_slider`, `spin_dial`, `spin_start`, `nd_wheel`, `probe_clamp`, `wafer_transfer`), including exact 5-joint poses (`base_yaw`, `shoulder_pitch`, `elbow_pitch`, `wrist_pitch`, `wrist_roll`), required tool (`gripper`, `knob_turner`, `button_presser`, or `any`), `kind`, and dial `range_deg`.
- `active_slot` (`1`, `integer`, `evidence=measured`): Currently selected wafer slot (`0..6`). Slot `0` is the gold/1 kOhm calibration reference standard; slots `1..6` are perovskite fabrication wafer slots.

## startup
1. Call `bhms_describe` on `cell-cam-1` (or `lab/cell-cam-1` behind Gateway) to confirm live `digest`, action schemas, and parameter bounds.
2. Read `enforced_constraints` via `bhms_manual(device_id="cell-cam-1", sections=["enforced_constraints"])` to confirm principal scopes (`invoke:lab/cell-cam-1/*`).
3. Call `bhms_read` on `["station_map_json", "active_slot"]` to obtain exact arm joint coordinates for all benchtop stations and confirm the active wafer slot (`quality == "valid"`).
4. Leases are **not required** (`requiresLease: false`) for any `cell-cam-1` action, so you can invoke directly without acquiring `cell-cam-1/sensor`.
5. Capture an initial overhead image (`snap_overhead`) to observe baseline dial angles (`spin_dial_deg`, `n2_valve_deg`, `lamp_dimmer_deg`, `nd_wheel_deg`) and `docked_tool` before manipulating knobs or depositing wafers. Run `dryRun: true` preflight before invoking `deposit_recipe_wafer` to verify recipe bounds.

## workflows

### Overhead Dial & Workspace Inspection
<!-- bhms:block actions=[snap_overhead] -->
- `snap_overhead()` (`effect=none`, `idempotency=idempotent`, `requiresLease=false`, `resources=[]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=2500`).
- Takes no arguments (`{}`). Renders a 512×384 RGB PNG, stores it as a blob (`blobId`, `mediaType: "image/png"`, `byteLength` in `By`), and pushes the frame onto the `overhead_live` stream.
- Returns `{blobId, mediaType, byteLength, spin_dial_deg, n2_valve_deg, lamp_dimmer_deg, nd_wheel_deg, active_slot, docked_tool}` (all dial angles in `deg`).
- Use `snap_overhead` before and after `arm/bhms-arm/turn` operations to verify physical knob displacement and compute the next absolute spindle target (`target_angle = current_knob_angle_deg + (desired_dial_deg - current_dial_deg)`).
<!-- /bhms:block -->

### Active Wafer Slot Selection
<!-- bhms:block actions=[select_active_slot] -->
- `select_active_slot(slot=...)` (`effect=reversible`, `idempotency=idempotent`, `requiresLease=false`, `resources=["cell-cam-1/sensor"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=1000`).
- Selects `slot` (`integer`, `x-bhms-unit: "1"`, range `[0..6]`). Returns `{active_slot}`.
- Use `slot=0` for the gold/1 kOhm calibration standard and `slot=1..6` for coated perovskite test wafers prior to `lab/microscope-1/snap`, `smu/keithley-sim/run_jv_sweep`, or `lab/laser-1/fire_trim_pulse`.
<!-- /bhms:block -->

### Perovskite Recipe Deposition & Annealing
<!-- bhms:block actions=[deposit_recipe_wafer] -->
- `deposit_recipe_wafer(slot=..., precursor_ratio=..., precursor_ul=..., antisolvent_ul=..., anneal_temp_c=...)` (`effect=reversible`, `idempotency=idempotent`, `requiresLease=false`, `resources=["cell-cam-1/sensor"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=2500`).
- Required parameters:
  - `slot`: `integer` in `[1..6]` (`x-bhms-unit: "1"`; slot `0` calibration reference is excluded).
  - `precursor_ratio`: `number` in `[0.85..1.25]` (`x-bhms-unit: "1"`).
  - `precursor_ul`: `number` in `[20.0..120.0]` (`x-bhms-unit: "uL"`).
  - `antisolvent_ul`: `number` in `[10.0..120.0]` (`x-bhms-unit: "uL"`).
  - `anneal_temp_c`: `number` in `[60.0..140.0]` (`x-bhms-unit: "Cel"`).
- Pre-condition best practice: Condition glovebox humidity (`n2_valve` opened so `lab/microscope-1/chamber_rh_pct < 14%`), dial `spin_dial_deg` to the target spin speed (~`167 deg` ≈ `4100 RPM`), and heat `thermal/reactor-1` to `anneal_temp_c` before calling `deposit_recipe_wafer`.
- Updates `active_slot` to `slot`, computes coupled thin-film morphology using live `spin_dial_deg` and glovebox RH%, and returns `{slot, pce_pct (%), grain_um (um), pinhole_pct (%), r_shunt_ohm (Ohm)}`.
<!-- /bhms:block -->

## troubleshooting
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Verify `slot` is `[1..6]` for `deposit_recipe_wafer` (slot `0` is only valid for `select_active_slot`), `precursor_ratio` is `[0.85..1.25]`, `precursor_ul` is `[20.0..120.0] uL`, `antisolvent_ul` is `[10.0..120.0] uL`, and `anneal_temp_c` is `[60.0..140.0] Cel`.
- **Poor Film Quality (High `pinhole_pct`, Small `grain_um`):** Inspect `n2_valve_deg` and `spin_dial_deg` via `snap_overhead` and `chamber_rh_pct` on `lab/microscope-1`. High humidity (`> 14% RH`), off-target spin speed, or excessive `anneal_temp_c` (`> 114 Cel`, causing PbI2 phase segregation) degrades film quality.
- **Dial Angles Unchanged After Arm Move:** Verify `docked_tool == "knob_turner"` in `snap_overhead`, verify arm joints match the exact pose in `station_map_json` within `±5 deg`, and ensure `arm/bhms-arm/turn` commanded a non-zero delta from `knob_angle_deg`.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe via `bhms_describe`, check `lab-srv` upstream health, and re-read `active_slot` via `bhms_read`.
- **`LEASE_CONFLICT`:** Although `cell-cam-1` actions set `requiresLease=false`, if another principal holds an explicit session lease on `cell-cam-1/sensor`, wait for release or coordinate leases.
- **Unknown Operation Outcome (`state == "unknown"`):** Query `bhms_operation(operation_key=...)` and read `active_slot` (or inspect via `snap_overhead`) before retrying with a new key.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence: "none"`, `stopMaxDurationMs: n/a`) — calling `bhms_stop` cancels in-flight operations and revokes any active leases on `cell-cam-1/sensor`.
- **On Disconnect:** `unknown` — disconnecting leaves `active_slot` and wafer state in their last committed state.
- **Stop Lockout:** `false` — no protocol-level lockout latch is set on stop.
- **Safe Shutdown Sequence:**
  1. Close any active `overhead_live` stream subscriptions.
  2. Capture a final `snap_overhead` image if an audit snapshot of final dial angles and `active_slot` is required.
  3. Release any manually acquired leases on `cell-cam-1/sensor`.
