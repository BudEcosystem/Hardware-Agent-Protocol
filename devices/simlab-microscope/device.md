---
bhmsManual: device.md/1.0
deviceId: simlab-microscope
title: "SimLab Motorized Microscope (simlab-microscope) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.microscope, bhms.axis.linear, bhms.camera]
resources: [microscope-1/focus, microscope-1/stage, microscope-1/turret]
ttlMs: 60000
cacheScope: private
---

# SimLab Motorized Microscope (`simlab-microscope`)

## overview
`simlab-microscope` is a simulated upright optical microscope twin (`simlab/src/simlab/twins/microscope.py`) with a motorized BHMS control interface and a physically coupled manual-knob face over a single optical/imaging model (`simlab/src/simlab/imaging.py`). It positions focus Z, XY stage, and a 4-position objective turret, and captures 12-bit (`256 x 256`) frames of whatever slide is mounted on `microscope_stage`.

- **Server Name & Default Runtime `deviceId`:** Server `simlab-microscope` exposes default runtime `deviceId: "microscope-1"` (configurable via `build_server(..., device_id=...)`). Resource names use `<device_id>/focus`, `<device_id>/stage`, and `<device_id>/turret` (default `microscope-1/focus`, `microscope-1/stage`, `microscope-1/turret`).
- **Device Kind:** `native` (`tags: [simlab, microscope, simulated]`, `durability: process`, `identity: SimLab / microscope twin / fw 1`). All telemetry and images are **simulated** on a shared virtual bench.
- **Capabilities:** `bhms.microscope`, `bhms.axis.linear`, `bhms.camera`.
- **Resources:** `microscope-1/focus` (`set_z`), `microscope-1/stage` (`move_stage`), `microscope-1/turret` (`set_objective`). Note that `snap` has `effect: "none"` and claims no exclusive resources.
- **Optical, Mechanical & Sensing Model:**
  - **Focus Z:** Range `[0.0..200.0] um` (initial `20.0 um`), linear ramp speed `200.0 um/s`, encoder noise `sigma = 0.02 um`, verification tolerance `0.25 um`.
  - **XY Stage:** Range `[0.0..2047.0] um` per axis (initial `(1024.0, 1024.0) um`), linear ramp speed `2000.0 um/s`, encoder noise `sigma = 0.1 um`, verification tolerance `1.0 um` per axis.
  - **Objective Turret:** 4 discrete objectives (`index` `0..3` -> `4x`, `10x`, `20x`, `40x`; initial index `1` = `10x`); turret swap takes `1.0 s` world time (`0.0 s` if unchanged). Calling `snap` while the turret is still moving fails with `DeviceFault`.
  - **Manual Knobs & Post-Knob Encoders:** Four scene knob joints (`focus_coarse` `1000 um/rev`, `focus_fine` `100 um/rev`, `stage_x_knob` / `stage_y_knob` `500 um/rev`, backlash `0.02 rad`) drive the same physical axes. Because `z_position` and `xy_position` encoders sit *after* the knobs, any uncommanded human or retrofit actuator knob turn (`manual_move`, fault F9) is immediately visible as a shifted encoder reading.
  - **Camera & Frame Store:** Captures `256 x 256` uint16 (12-bit, `0..4095`) frames sampled at `10 / magnification` um/px with defocus blur proportional to `|z - specimen_z_um| * (magnification / 10)^2` and saves them to `FrameStore` (`<frame_id>.npy`, ring buffer of 64). With no slide on `microscope_stage`, `snap` renders an empty illuminated field (mean ~200 counts at `20 ms` exposure, no focus peak). Always compare `captured_at_s` with `device_time_s` in `snap` results to detect a frozen camera (`stale_camera`, fault F6).
- **Streams & Topology:** No BHMS binary stream sources/sinks declared (image summaries and `frame_id` are returned by `snap`). No explicit BHMS `topology` edges declared on the device; physically shares `microscope_stage` with the bench arm and knob joints with any rotary knob actuator.

### Properties
| Property | Unit / Schema | Evidence | Read Effect | Max Rate | Description |
|---|---|---|---|---|---|
| `z_position` | `um` (`number`) | `measured` | `none` | `20 Hz` | Focus axis position (`um`) from encoder, including manual knob offsets (`sigma = 0.02 um`). |
| `xy_position` | `{x: um, y: um}` (`object`) | `measured` | `none` | `20 Hz` | XY stage position (`um`) from stage encoders, including manual knob offsets (`sigma = 0.1 um`). |
| `objective_magnification` | `1` (`number`) | `reported` | `none` | — | Magnification of the objective currently in the optical path (`4`, `10`, `20`, or `40`). |

## startup
1. Discover the live runtime `deviceId` (default `microscope-1`) via `devices/list` / `bhms_find` and call `devices/describe` to pin the live `digest`.
2. Read `enforced_constraints` via `manuals/read` (`sections: ["enforced_constraints"]`) to confirm allowed actions, narrowed Z/XY/exposure bounds, and whether `requiresLease` is enabled (default `false`; `Lab.start(..., require_leases=True)` sets `requiresLease: true` on `set_z`, `move_stage` with `onLeaseLoss: "cancel"` and on `set_objective` with `onLeaseLoss: "finish"`).
3. Perform a baseline batch `properties/read` (`bhms_read`) for `["z_position", "xy_position", "objective_magnification"]` and confirm `quality == "valid"` on both measured encoders.
4. If the bench enforces leases or shares axes with another agent/actuator, acquire a lease on the needed subset of `["microscope-1/focus", "microscope-1/stage", "microscope-1/turret"]`.
5. Take a diagnostic `snap(exposure_ms=20)` to verify the camera is live (`device_time_s - captured_at_s` near `0`, not frozen) and whether a specimen slide is present on `microscope_stage`.

## workflows
### Focus Positioning & Autofocus Sweep
<!-- bhms:block actions=[set_z,snap] -->
1. Call `set_z(z=...)` within `[0..200] um` (`effect: reversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["z_position"]`, `cancel: supported`, `maxDurationMs: 10000`, `typicalDurationMs: 500`, `resources: ["microscope-1/focus"]`) with `require: {effect: "verified"}` and an explicit `operationKey`.
2. Call `snap(exposure_ms=20)` (`exposure_ms` in `[1..500] ms`, default `20`; `effect: none`, `idempotency: relative`, `completionEvidence: reported`, `cancel: unsupported`, `maxDurationMs: 5000`, `typicalDurationMs: 100`, `resources: []`).
3. Confirm `captured_at_s` matches `device_time_s` (reject stale frames) and maximize `focus_score` across a coarse-to-fine Z sweep (higher `magnification` narrows depth of field quadratically).
4. Re-read `z_position` after imaging if external manual knob disturbance (`manual_move`) is suspected.
<!-- /bhms:block -->

### XY Stage Navigation
<!-- bhms:block actions=[move_stage] -->
- Call `move_stage(x=..., y=...)` with `x` and `y` in `[0..2047] um` (`effect: reversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["xy_position"]`, `cancel: supported`, `maxDurationMs: 10000`, `typicalDurationMs: 500`, `resources: ["microscope-1/stage"]`) with `require: {effect: "verified"}`.
- Note: `x` and `y` are independent of `focus` and `turret` resources, allowing fine-grained leasing when only the stage is actuated.
<!-- /bhms:block -->

### Objective Turret Switching
<!-- bhms:block actions=[set_objective] -->
- Call `set_objective(index=...)` with integer `index` in `[0..3]` (`0 = 4x`, `1 = 10x`, `2 = 20x`, `3 = 40x`; `effect: reversible`, `idempotency: absolute`, `completionEvidence: reported`, `cancel: unsupported`, `maxDurationMs: 5000`, `typicalDurationMs: 1000`, `resources: ["microscope-1/turret"]`).
- Wait for `set_objective` to complete (`~1.0 s` when changing objectives) before calling `snap`, and re-focus if switching to higher magnification (`20x`/`40x`).
<!-- /bhms:block -->

## troubleshooting
- **`STALE`:** Re-describe (`bhms_describe`) to refresh the `digest` and re-read `z_position`, `xy_position`, and `objective_magnification`.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Verify `z` in `[0..200] um`, `x`/`y` in `[0..2047] um`, `index` integer in `[0..3]`, and `exposure_ms` in `[1..500] ms`.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED` / `FENCE_STALE`:** Check active leases on `microscope-1/focus`, `microscope-1/stage`, and `microscope-1/turret`. Re-read encoder positions before re-acquiring a lost lease.
- **`DEVICE_UNAVAILABLE` / `power_loss`:** Under `power_loss`, the device transitions `offline` and refuses new actions with `DeviceFault(..., effect="none")`. If power cuts mid-move, `MicroscopeTwin.freeze()` stops all axes where they are, records achieved positions, and raises `PowerLost` (`unknown` outcome). Wait for power restoration and reconciliation, then read `z_position` and `xy_position`.
- **Frozen Camera (`stale_camera` fault F6):** `snap` succeeds without error but returns an older frame (`captured_at_s < device_time_s - 0.001` or identical `captured_at_s` across successive snaps). Do NOT trust `focus_score` or `mean_counts` from stale frames; flag the camera fault and halt autofocus sweeps.
- **Camera Disconnected or Turret Moving (`DeviceFault`, `effect="none"`):** `snap` fails with `"the camera is disconnected"` (`sensor_disconnect` on `"scope"`) or `"the objective turret is still moving"` (`proof: "the camera produced no frame"`). Wait for turret completion or clear the camera sensor fault before retrying.
- **Encoder Disconnected (`sensor_disconnect` on device):** `z_position` / `xy_position` report `quality: "invalid"`, `value: null`. `set_z` returns `{"z_um": null}` and `move_stage` returns `{"x_um": null, "y_um": null}` with effect unverified (never fabricated). Do not treat null outputs as verified positioning.
- **Unexpected Position Drift (`manual_move` fault F9):** Because encoders are downstream of manual knobs, `z_position` or `xy_position` may change between operations. Because `set_z` and `move_stage` are `idempotency: "absolute"` and servo to the absolute post-knob target, re-issuing `set_z`/`move_stage` recovers the intended position once the disturbance stops.
- **`unknown` Operation Outcome:** Check `operations/get` (`bhms_operation`) with the original `operationKey` (reconciled via device `CommandLog`) and inspect `z_position`, `xy_position`, and `objective_magnification` via `bhms_read`. Since `set_z`, `move_stage`, and `set_objective` are `idempotency: "absolute"`, re-issuing the target after verifying live state is safe; do not blindly duplicate `snap` if unique frame accounting matters.

## shutdown_and_stop
- **Stop Support:** `stop: "supported"`, `stopEvidence: "reported"`, `stopMaxDurationMs: 100`.
- **Stop Behavior:** `halt` calls `scope.freeze()`, immediately arresting all Z, X, and Y motion ramps at their current positions, cancelling cancelable moves (`set_z`, `move_stage` -> `Canceled(effect="unverified")`), and revoking all active leases. (`set_objective` and `snap` declare `cancel: "unsupported"` and finish/return within their short bounds.)
- **On Disconnect:** `onDisconnect: "unknown"`.
- **Stop Lockout:** `stopLockout: false` (no protocol lockout latch; always re-read `z_position`, `xy_position`, and `objective_magnification` before resuming).
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight `set_z`, `move_stage`, `set_objective`, or `snap` operation to settle (or invoke `bhms_stop` immediately on anomaly).
  2. Optionally retract focus or switch to a low-magnification working objective (e.g., `set_objective(index=0)` for `4x` or `index=1` for `10x`) before slide removal by the bench arm.
  3. Confirm live `z_position`, `xy_position`, and `objective_magnification` via `bhms_read`, then release any leases on `microscope-1/focus`, `microscope-1/stage`, and `microscope-1/turret`.
