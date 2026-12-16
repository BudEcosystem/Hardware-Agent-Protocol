---
bhmsManual: device.md/1.0
deviceId: simlab-knob-actuator
title: "SimLab Knob Actuator Node (simlab-knob-actuator) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.actuator.rotary]
resources: [knob-1/focus_coarse, knob-1/focus_fine, knob-1/stage_x_knob, knob-1/stage_y_knob]
ttlMs: 60000
cacheScope: private
---

# SimLab Knob Actuator Node (`simlab-knob-actuator`)

## overview
`simlab-knob-actuator` is a simulated retrofit rotary actuator node (`simlab/src/simlab/twins/knob_actuator.py`) that turns any of the four manual knobs on the SimLab upright microscope (`focus_coarse`, `focus_fine`, `stage_x_knob`, `stage_y_knob`) through a mechanical coupler. It exercises BHMS's **honest-evidence loop** (UC3 and UC10): the actuator knows only what it commanded, **never** what the driven microscope axis actually moved.

- **Default Runtime `deviceId`:** `knob-1` on BHMS server `simlab-knob-actuator` (title `"SimLab Actuator Node (knob turner)"`, `durability="process"`, started when `"knob"` is included in `Lab.start(devices=...)`). Always confirm the live `deviceId` via `bhms_find` / `bhms_describe`.
- **Device Kind:** `native`
- **Identity:** `SimLab` · `actuator node twin` · firmware `1`
- **Capabilities:** `bhms.actuator.rotary`
- **Tags:** `simlab`, `actuator`, `simulated` (Ruling R16: simulated device; readings are not evidence about physical hardware)
- **Exclusive Resources:** `knob-1/focus_coarse`, `knob-1/focus_fine`, `knob-1/stage_x_knob`, `knob-1/stage_y_knob` (one resource declared per knob; note that `turn` claims **all four** resources on the device).
- **Streams & Topology:** No binary streams (`streams/*`) and no declared BHMS `topology` edges on `knob-1`. Physically coupled through SimLab's `World` knob trains (`KnobTrain`) to `microscope-1`, which independently measures axis travel via `z_position` (`um`) and `xy_position` (`{x, y}` in `um`).
- **Mechanical Coupling, Backlash & Slip (`simlab/src/simlab/world.py`):**
  - Nominal travel per revolution (`SceneParams` defaults): `focus_coarse = 1000.0 um/rev` (Z), `focus_fine = 100.0 um/rev` (Z), `stage_x_knob = 500.0 um/rev` (X), `stage_y_knob = 500.0 um/rev` (Y).
  - Turn duration: `TURN_S_PER_REV = 0.5 s/rev` (a `20.0 rev` turn takes `10.0 s`).
  - **Backlash:** Every knob gear train has a `backlash_rad = 0.02 rad` (`~0.00318 rev`) dead-band (initially engaged on the forward flank). Reversing turn direction loses `0.02 rad` of motion at the axis (`~0.32 um` on `focus_fine`, `~3.18 um` on `focus_coarse`, `~1.59 um` on stage X/Y) — invisible to `knob-1`.
  - **Coupler Slip (`knob_slip`) & Manual Turns (`manual_move`):** A slipping coupler permanently loses rotation (`slip_rad`) and human knob turns move the axis directly (`cause=None`). Neither is visible to `knob-1`; only the microscope's measured encoders (`microscope-1` `z_position` / `xy_position`) expose the true axis position.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `commanded_revolutions_focus_fine` | `1` (`number`) | `reported` | `none` | Net revolutions commanded on the `focus_fine` knob since server start (the node's own open-loop counter — **NOT** the physical focus axis position; does not track other knobs or reflect backlash, slip, or manual human turns). |

## startup
1. Call `bhms_describe(device_id="knob-1")` and `bhms_manual(device_id="knob-1", sections=["enforced_constraints"])` to confirm reachability, live `digest`, allowed `knob` values, narrowed `revolutions` limits, and whether `requiresLease` is enabled (`false` by default; `true` with `onLeaseLoss: "finish"` when `Lab.start(..., require_leases=True)` applies `demand_leases`).
2. Read the open-loop baseline counter via `bhms_read(device_id="knob-1", properties=["commanded_revolutions_focus_fine"])`.
3. **Establish closed-loop sensing on the coupled microscope:** Before commanding any turn, read baseline measured axis positions from `microscope-1` (`bhms_read(device_id="microscope-1", properties=["z_position", "xy_position"])`) and verify `quality == "valid"`. Never rely on `knob-1` alone to judge physical position!
4. If `enforced_constraints` requires leases or multiple principals share the bench, acquire leases on all four knob resources (`["knob-1/focus_coarse", "knob-1/focus_fine", "knob-1/stage_x_knob", "knob-1/stage_y_knob"]`) since `turn` declares all four.
5. Optionally run `bhms_invoke(..., dry_run=true)` before `turn` to validate knob name, revolution bounds (`[-20.0..20.0]`), and lease/policy compliance with `mayHaveActed=false`.

## workflows
### Closed-Loop Knob Turn (Open-Loop Actuation + Independent Encoder Verification)
<!-- bhms:block actions=[turn] -->
- **Contract:** `turn(knob, revolutions)` — `effect: reversible`, `idempotency: relative`, `completionEvidence: reported`, `verifiedBy: none`, `cancel: unsupported`, `maxDurationMs: 60000`, `typicalDurationMs: 2000`, `requiresLease: false` (default; `true` with `onLeaseLoss: finish` when lab demands leases), `resources: ["knob-1/focus_coarse", "knob-1/focus_fine", "knob-1/stage_x_knob", "knob-1/stage_y_knob"]`.
- **Parameters:**
  - `knob` *(required)*: `"focus_coarse"`, `"focus_fine"`, `"stage_x_knob"`, or `"stage_y_knob"`.
  - `revolutions` *(required)*: `[-20.0..20.0]`, UCUM unit `"1"` (positive = clockwise, negative = counter-clockwise).
- **Recommended Operating Loop (UC3 / UC10):**
  1. Read pre-move measured position on `microscope-1` (`z_position` for `focus_coarse`/`focus_fine`, or `xy_position` for `stage_x_knob`/`stage_y_knob`).
  2. Compute incremental revolutions from nominal gain (`focus_fine`: `100 um/rev`, `focus_coarse`: `1000 um/rev`, stage X/Y: `500 um/rev`). Prefer small, bounded turns when approaching focus or stage limits (`z` in `0..200 um`, `x/y` in `0..2047 um`), and approach from one consistent direction when precision is needed to avoid `0.02 rad` reversal backlash.
  3. Invoke `turn(knob=..., revolutions=...)` with a unique deterministic `operation_key`. `turn` elapses `abs(revolutions) * 0.5 s` and returns `{"commanded": <revolutions>}` (`completionEvidence: reported` — effect is **unverified**!).
  4. Immediately re-read `microscope-1` (`z_position` or `xy_position`) via `bhms_read` to measure actual displacement. Compare actual travel against nominal travel to detect backlash or coupler slip (`knob_slip`), and iterate with a new `operation_key` if corrective travel is needed.
<!-- /bhms:block -->

## troubleshooting
- **Axis moved less than commanded (or zero) despite `turn` returning `{"commanded": ...}`:** Expected under reversal **backlash** (`0.02 rad`) or a **slipping coupler** (`knob_slip` fault). Never assume `commanded` equals physical displacement! Measure the shortfall via `microscope-1`'s `z_position` / `xy_position` and apply a measured corrective turn (or report a persistent coupler slip if repeated turns produce no axis change).
- **Unexpected axis drift between turns (`manual_move` fault):** A human turned a manual knob (`cause=None`), which does not update `commanded_revolutions_focus_fine`. Always re-read `microscope-1` encoders immediately before computing your next relative `turn`.
- **`turn` returned `{"commanded": 0.0}`:** The turn was interrupted during `elapse` before `world.turn_joint` ran (e.g., cancelled during stop); the joint was not turned. Verify `microscope-1` encoders before deciding whether to retry.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** `knob` must be one of `focus_coarse`, `focus_fine`, `stage_x_knob`, `stage_y_knob`, and `revolutions` must lie in `[-20.0..20.0]` (`unit: "1"`) and within any tighter Gateway narrowed bounds. Split larger moves into smaller verified steps.
- **`STALE` / `LEASE_CONFLICT` / `LEASE_REQUIRED`:** Refresh via `bhms_describe` on `STALE`. Because `turn` declares all four knob resources, ensure you hold leases on all four if `requiresLease` is active or another principal holds any of them.
- **`DEVICE_UNAVAILABLE` / `power_loss` / `unknown` Outcome:** Under `power_loss`, status turns `offline` and new commands fail with `DeviceFault(effect="none")`. If power drops mid-turn, `PowerLost` leaves the operation `unknown` and post-power-up reconciliation marks `started` as `failed` with `mayHaveActed=true`. Because `turn` has `idempotency: relative`, **NEVER** blindly re-invoke with a new `operation_key` — inspect `bhms_operation(operation_key=...)`, check `commanded_revolutions_focus_fine`, and read `microscope-1` (`z_position` / `xy_position`) to verify whether the joint actually turned!

## shutdown_and_stop
- **Stop Support:** `stop: supported`, `stopEvidence: reported`, `stopMaxDurationMs: 100`, `onDisconnect: unknown`, `stopLockout: false`. Calling `bhms_stop(device_ids=["knob-1"], reason="...")` executes `halt`, interrupts any in-flight `elapse` (returning `{"commanded": 0.0}` before `world.turn_joint` applies), and revokes all leases on `knob-1/focus_coarse`, `knob-1/focus_fine`, `knob-1/stage_x_knob`, and `knob-1/stage_y_knob`.
- **On Disconnect:** `onDisconnect: unknown` (always verify `microscope-1` encoders after reconnect before commanding relative turns).
- **Stop Lockout:** `stopLockout: false` (no protocol-level lockout latch; still verify `microscope-1` `z_position` / `xy_position` via `bhms_read` before resuming).
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight `turn` to finish (or call `bhms_stop` immediately on unexpected axis travel).
  2. Read final `commanded_revolutions_focus_fine` on `knob-1` and final `z_position` / `xy_position` on `microscope-1`.
  3. Release any held leases on `knob-1/focus_coarse`, `knob-1/focus_fine`, `knob-1/stage_x_knob`, and `knob-1/stage_y_knob`.
