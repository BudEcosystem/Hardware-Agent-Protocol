---
bhmsManual: device.md/1.0
deviceId: laser-1
title: "UV Edge-Isolation Scribing Laser (laser-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
capabilities: [io.bhms.laser.v1]
resources: [laser-1/emitter]
ttlMs: 60000
cacheScope: private
---

# UV Edge-Isolation Scribing Laser (`laser-1`)

## overview
`laser-1` is a **hazardous** pulsed UV laser hardware-interlocked through the cell's I2C MCP23017 safety loop (`examples/bhms/autonomous_fab/fab_cell.py`, with a thick-film resistor ablation trim variant in `examples/bhms/hifi_lab/hifi_cell.py`). Behind the Gateway (`autonomous-perovskite-fab` or `hifi-physical-ai-cell`), it is mounted as `lab/laser-1`.

- **Device Kind:** `native`
- **Capabilities:** `io.bhms.laser.v1`
- **Exclusive Resources:** `laser-1/emitter`
- **Safety Classification:** `hazardous` — `fire_trim_pulse` has `effect="hazardous"` and `idempotency="relative"`, permanently delivering optical energy that irreversibly modifies the active wafer or DUT.
- **Gateway Physical Topology (`exclusiveWith`):** `lab/laser-1/emitter` is mutually exclusive with `arm/bhms-arm/joints` in both Autonomous Fab and HiFi Lab cells. Never hold an arm joints lease while leasing or firing `laser-1`.
- **Hardware Interlock Gate (MCP23017 `0x20` on `i2c-1`):** Every `fire_trim_pulse` call reads live `GPIOA` directly from the MCP23017 expander before emission. If `door_closed`, `keyswitch_armed`, `estop_healthy` (or `extractor_ok` on HiFi Lab) is `false`, or `leak_fault` is `true`, firing is aborted prior to emission with `DEVICE_FAULT` (`effect="none"` / `mayHaveActed=false`).
- **Gateway Policy Scopes & Bounds:** Requires explicit hazardous action scope `invoke:lab/laser-1/fire_trim_pulse`. Gateway policy enforces `energy_mj.maximum = 25.0 mJ` in Autonomous Fab (`40.0 mJ` in HiFi Lab).
- **Deployment Variants:**
  - **Autonomous Perovskite Fab (`fab_cell.py` — `UV Edge-Isolation Scribing Laser`):** Declares **no direct properties** (`properties: {}`); `energy_mj` range `[1.0, 25.0] mJ`; scribes the active wafer slot (`lab/cell-cam-1/active_slot`) to boost shunt resistance `R_shunt` (optimal cumulative scribed dose ~`6..18 mJ`, peak around `11.0 mJ`; total dose `> 20 mJ` causes irreversible over-laser damage increasing series resistance and lowering `J_sc`).
  - **HiFi Lab (`hifi_cell.py` — `UV Ablation Trim Laser`, tag `simulator`):** Declares `pulses_fired`, `total_energy_mj`, and `shutter_open` (`evidence=simulated`); `energy_mj` range `[0.2, 40.0] mJ`; irreversibly increases thick-film resistor DUT resistance (~`5.6 Ohm/mJ` near `microscope-1` focal plane `best_z_um`, coupling `[0.22..1.0]`).

### Observable Properties
- **Autonomous Fab (`fab_cell.py`):** No properties declared directly on `laser-1`. Observe interlock status on `lab/interlock-1` (`safe_for_laser`, `door_closed`), active slot on `lab/cell-cam-1` (`active_slot`), focus Z on `lab/microscope-1` (`z_um`), and electrical state on `smu/keithley-sim` (`resistance_ohm`, `run_jv_sweep`).
- **HiFi Lab (`hifi_cell.py` variant, `evidence=simulated`, `readEffect=none`, `observable=true`):**
  - `pulses_fired` (`1`, `integer`): Cumulative number of UV pulses emitted.
  - `total_energy_mj` (`mJ`, `number`): Cumulative pulse energy delivered.
  - `shutter_open` (`boolean`): Live laser shutter relay state read from MCP23017 `OLATB` bit 0 (`OUT_LASER_SHUTTER`).

## startup
1. Call `bhms_describe` on `laser-1` (or `lab/laser-1` behind Gateway) to confirm live `digest`, exact `energy_mj` bounds (`[1.0..25.0] mJ` in Fab vs `[0.2..40.0] mJ` in HiFi Lab), and whether HiFi Lab properties exist.
2. Read `enforced_constraints` via `bhms_manual(device_id="laser-1", sections=["enforced_constraints"])` to verify you hold `invoke:lab/laser-1/fire_trim_pulse`, check narrowed policy `bounds`, and confirm `exclusiveWith` against `arm/bhms-arm/joints`.
3. Read baseline safety telemetry on `lab/interlock-1` (`safe_for_laser`, `door_closed`) via `bhms_read` and verify both are `true` (`quality == "valid"`). Also verify the target wafer (`lab/cell-cam-1/active_slot`) or baseline DUT resistance (`smu/keithley-sim`) and `lab/microscope-1` Z focus before firing.
4. Release any held session lease on `arm/bhms-arm/joints` before acquiring `laser-1/emitter` (or use per-operation leases).
5. Always run a `dryRun: true` preflight on `fire_trim_pulse` before the first live pulse to confirm bounds, scope, and lease availability with zero emission (`mayHaveActed=false`).

## workflows

### Interlocked Laser Edge-Isolation / Ablation Trimming
<!-- bhms:block actions=[fire_trim_pulse] -->
- `fire_trim_pulse(energy_mj=...)` (`effect=hazardous`, `idempotency=relative`, `requiresLease=true`, `resources=["laser-1/emitter"]`, `cancel=unsupported`, `completionEvidence=reported`, `maxDurationMs=3000`).
- Required parameter: `energy_mj` (`number`, `x-bhms-unit: "mJ"`, `[1.0..25.0] mJ` in Autonomous Fab or `[0.2..40.0] mJ` in HiFi Lab).
- Returns `{slot (1), energy_mj (mJ), total_scribed_mj (mJ), r_shunt_before_ohm (Ohm), r_shunt_after_ohm (Ohm)}` (Autonomous Fab) or `{pulse_index (1), energy_mj (mJ), coupling (1), delta_ohm (Ohm), post_ohm (Ohm)}` (HiFi Lab).
- **Mandatory operating sequence:**
  1. Confirm `arm/bhms-arm/joints` has no active lease and the arm is clear.
  2. Read `lab/interlock-1` (`safe_for_laser == true`, `door_closed == true`), then open the shutter via `lab/interlock-1/arm_laser_shutter(open_shutter=true)`.
  3. Preflight with `dryRun: true` and a unique deterministic `operation_key`.
  4. Fire conservative energy:
     - **Autonomous Fab:** Fire edge-isolation dose targeting ~`11.0 mJ` total cumulative dose (`6..18 mJ` optimal window; never exceed `20 mJ` total per wafer).
     - **HiFi Lab:** Start conservatively (~70% of estimated required `mJ` at ~`5.6 Ohm/mJ` when focused), alternate with `smu/keithley-sim/measure_resistance`, and trim down with smaller pulses to land inside `[990.0, 1010.0] Ohm` without overshooting.
  5. Immediately close the beam shutter via `lab/interlock-1/arm_laser_shutter(open_shutter=false)` as soon as pulsing finishes (or on any error), then measure post-scribe J-V / resistance on `smu/keithley-sim`.
<!-- /bhms:block -->

## troubleshooting
- **`DEVICE_FAULT` (`effect="none"` / `mayHaveActed=false`) — Interlock Blocked:** MCP23017 `GPIOA` blocked firing before emission (`"MCP23017 GPIOA hardware safety interlock blocked laser pulse"`). Do NOT retry blindly or attempt to bypass safety lines. Read `door_closed` and `safe_for_laser` on `lab/interlock-1`, close the shutter (`arm_laser_shutter(open_shutter=false)`), and escalate to a human operator.
- **`UNAUTHORIZED`:** Missing explicit hazardous scope `invoke:lab/laser-1/fire_trim_pulse`. Inspect `enforced_constraints`.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Requested `energy_mj` exceeds schema or policy bounds (`[1.0..25.0] mJ` in Fab; `[0.2..40.0] mJ` in HiFi Lab). Re-describe via `bhms_describe` and clamp within bounds.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED`:** Another client holds `laser-1/emitter` or the mutually exclusive `arm/bhms-arm/joints` resource. Release any arm lease first before re-acquiring `laser-1/emitter`.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe via `bhms_describe`, verify `lab-srv` availability, and re-check `lab/interlock-1` before attempting any emission.
- **CRITICAL — Unknown Operation Outcome (`state == "unknown"`):** Because `fire_trim_pulse` is `effect=hazardous` and `idempotency=relative`, NEVER blindly re-invoke with a new `operation_key` (double-pulsing permanently damages wafers or overshoots DUT resistance). First close the shutter on `lab/interlock-1`, inspect `bhms_operation(operation_key=...)`, check `pulses_fired` / `total_energy_mj` (if HiFi Lab) and measure actual resistance/J-V on `smu/keithley-sim` before deciding whether any residual energy is needed.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence: "none"`, `stopMaxDurationMs: n/a`) — calling `bhms_stop` cancels queued/in-flight operations and revokes leases on `laser-1/emitter`, but does **not** run a hardware shutter-close routine on `lab/interlock-1`.
- **On Disconnect:** `unknown` — client disconnect does not guarantee shutter closure; always close the shutter explicitly on `lab/interlock-1`.
- **Stop Lockout:** `false` — no protocol-level stop latch on `laser-1` (hardware interlock gating remains continuously enforced by MCP23017 `GPIOA`).
- **Safe Shutdown Sequence:**
  1. Immediately close the laser shutter via `lab/interlock-1/arm_laser_shutter(open_shutter=false)` and confirm `shutter_open == false`.
  2. Call `bhms_stop(device_ids=["laser-1"], reason="...")` if cancelling any pending queued operation.
  3. Release any held leases on `laser-1/emitter` (unblocking `arm/bhms-arm/joints`).
  4. Record final post-scribe/post-trim metrology on `smu/keithley-sim` (and `pulses_fired` / `total_energy_mj` on HiFi Lab).
