---
bhmsManual: device.md/1.0
deviceId: simlab-arm
title: "SimLab Bench Arm (simlab-arm) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: irreversible
capabilities: [bhms.arm.manipulator, bhms.gripper]
resources: [arm-1/motion, arm-1/gripper]
ttlMs: 60000
cacheScope: private
---

# SimLab Bench Arm (`simlab-arm`)

## overview
`simlab-arm` is a simulated 5-axis desktop manipulator with a jaw gripper (`simlab/src/simlab/twins/arm.py`, modeled on the Menagerie SO-ARM100) operating over SimLab's shared MuJoCo bench (`simlab/src/simlab/scene/bench.xml`) and material `Ledger`. It moves labware (microplates, glass slides) between six taught bench sites using real joint dynamics and a kinematic grasp rule.

- **Default Runtime `deviceId`:** `arm-1` on BHMS server `simlab-arm` (title `"SimLab arm (SO-ARM100)"`, `durability="process"`, also mountable on a shared `cell` server via `into=srv`). Always confirm the active `deviceId` (and any Gateway namespace prefix) via `bhms_find` / `bhms_describe`.
- **Device Kind:** `native`
- **Identity:** `SimLab` · `SO-ARM100 twin` · firmware `1`
- **Capabilities:** `bhms.arm.manipulator`, `bhms.gripper`
- **Tags:** `simlab`, `arm`, `simulated` (Ruling R16: simulated device; readings are not evidence about physical hardware)
- **Exclusive Resources:** `arm-1/motion` (5 arm joints), `arm-1/gripper` (jaw actuator) — parameterized by `<device_id>/motion` and `<device_id>/gripper`.
- **Streams & Topology:** No binary streams (`streams/*`) and no declared BHMS `topology` edges. Physically shares bench sites with other SimLab twins (`hotel`, `slide_rack`, `lh_deck`, `microscope_stage`, `reader`, `balance`).
- **Kinematics & Grasp Mechanics:**
  - Five revolute joints (`Rotation`, `Pitch`, `Elbow`, `Wrist_Pitch`, `Wrist_Roll`) plus `Jaw`, starting at `HOME = [0.0, -1.57, 1.57, 1.57, -1.57] rad` with jaw open (`1.7 rad`).
  - Moves follow a minimum-jerk joint-space profile (max joint speed `1.5 rad/s`, minimum `0.3 s` per segment) through a `0.05 m` (`50 mm`) hover waypoint above the target site, followed by `1.2 s` PI settling (`gravcomp = 1.0`, integral trim clamped to `±0.05 rad`).
  - Taught bench sites in bench coordinates (`m`): `hotel` `(-0.24, -0.12, 0.02)`, `slide_rack` `(-0.12, -0.12, 0.02)`, `lh_deck` `(-0.18, -0.28, 0.02)`, `microscope_stage` `(0.04, -0.26, 0.02)`, `reader` `(0.22, -0.18, 0.02)`, `balance` `(0.25, -0.05, 0.02)`.
  - Grasp rule (`0.4 s` jaw stroke): closing attaches the nearest available container within `3 mm` (`0.003 m`) of `tcp_position`; opening places a held container on the first site within `6 mm` (`0.006 m`) of `tcp_position`, or permanently drops it (`lost`, floor `z = -0.69 m`, unrecoverable).

### Properties
| Property | Unit / Type | Evidence | Read Effect | Max Rate | Description |
|---|---|---|---|---|---|
| `tcp_position` | `{x, y, z}` in `m` (`object`, closed) | `measured` | `none` | `20 Hz` | Tool tip position in the bench frame (`m`) from joint encoders and forward kinematics (Gaussian noise `sigma = 5e-5 m` = `0.05 mm` per axis). Returns `quality: "invalid"` (`value: null`) on `sensor_disconnect` or `power_loss`. |
| `gripper_width` | `mm` (`number`) | `measured` | `none` | `20 Hz` | Jaw opening (`mm`) from jaw encoder (`sigma = 0.1 mm`): `~100.0 mm` open; held object width when holding (`~85.0 mm` `microplate_96`, `~25.0 mm` `slide`, `~40.0 mm` other); `~0.0 mm` closed on nothing. Drops to `~0.0 mm` if carried labware is dropped mid-move. |

## startup
1. Call `bhms_describe(device_id="arm-1")` and `bhms_manual(device_id="arm-1", sections=["enforced_constraints"])` to pin the live `digest` and inspect scopes, narrowed site enums, budgets, and whether `requiresLease` is enabled (`false` by default; `true` when `Lab.start(..., require_leases=True)` applies `demand_leases`).
2. Read baseline telemetry via `bhms_read(device_id="arm-1", properties=["tcp_position", "gripper_width"])`. Confirm both observations return `quality == "valid"` and note whether the jaw is open (`~100 mm`), closed empty (`~0 mm`), or already holding labware (`~85 mm` plate, `~25 mm` slide).
3. If `enforced_constraints` requires leases or multiple principals share the bench, acquire leases on `["arm-1/motion", "arm-1/gripper"]` via `bhms_lease(operation="acquire", resources=["arm-1/motion", "arm-1/gripper"], ttl_ms=30000)`. Note that under BHMS-LSE-014, while any lease is held on a resource, requests without that lease are refused.
4. Before invoking `open_gripper` (which has `effect: irreversible`), run `bhms_invoke(..., dry_run=true)` and confirm `tcp_position` is within `6 mm` of the intended destination site so held labware is never dropped off-site.

## workflows
### Move to a Taught Bench Site
<!-- bhms:block actions=[move_to_site] -->
- **Contract:** `move_to_site(site)` — `effect: reversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["tcp_position"]`, `cancel: supported`, `maxDurationMs: 30000`, `typicalDurationMs: 4000`, `requiresLease: false` (default; `true` with `onLeaseLoss: cancel` when lab demands leases), `resources: ["arm-1/motion"]`.
- **Allowed `site` values:** `"hotel"`, `"slide_rack"`, `"lh_deck"`, `"microscope_stage"`, `"reader"`, `"balance"`.
- **Execution:** Invoke with a deterministic `operation_key` and `require_verified: true`. The arm lifts to `50 mm` above the destination, descends, settles (`1.2 s`), and verifies `tcp_position` is within `3.0 mm` of the site. Returns `{"error_mm": <mm|null>, "duration_s": <s>}`.
- **Mid-carry drop check:** After arriving at a destination while carrying labware, read `gripper_width` before calling `open_gripper`: if `gripper_width` dropped to `~0 mm`, the container was dropped in transit (`drop_object`).
<!-- /bhms:block -->

### Pick Up Labware (Close Gripper)
<!-- bhms:block actions=[move_to_site,close_gripper] -->
1. Confirm jaw is open (`gripper_width > 90 mm`) or not already holding another object.
2. Move to the source site with `move_to_site(site=...)` and verify `error_mm <= 3.0 mm`.
3. Call `close_gripper()` (`effect: reversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["gripper_width"]`, `cancel: unsupported`, `maxDurationMs: 5000`, `typicalDurationMs: 400`, `resources: ["arm-1/gripper"]`).
4. Inspect `{"width_mm": <mm|null>, "holding": <bool|null>}`: `holding == true` (`width_mm > 1.0 mm`) confirms an object was grasped (`~85 mm` for `microplate_96`, `~25 mm` for `slide`). If `holding == false` (`width_mm <= 1.0 mm`), no container was within `3 mm` of the tool tip and completion remains unverified.
<!-- /bhms:block -->

### Place / Release Labware (Open Gripper — Irreversible)
<!-- bhms:block actions=[move_to_site,open_gripper] -->
1. **Never** call `open_gripper()` while holding labware unless `move_to_site(site=...)` just succeeded (`error_mm <= 3.0 mm`) and `tcp_position` is confirmed within `6 mm` of the target site — opening away from a site permanently drops the container to `"lost"`.
2. Preflight `open_gripper()` with `dry_run: true`, then invoke with a deterministic `operation_key` (`effect: irreversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["gripper_width"]`, `cancel: unsupported`, `maxDurationMs: 5000`, `typicalDurationMs: 400`, `resources: ["arm-1/gripper"]`).
3. Verify `width_mm > 90.0 mm` (`~100 mm`) in the response (`{"width_mm": <mm|null>}`). If releasing onto `balance`, allow `~9 s` for the balance load cell to settle before weighing or taring.
<!-- /bhms:block -->

## troubleshooting
- **`DEVICE_FAULT` on `move_to_site` ("the tool tip is X mm from <site>", `partial: "moved but did not arrive"`):** A joint likely stalled (`joint_stall` fault) or motion could not settle within `3.0 mm`. Read `tcp_position` and `gripper_width` via `bhms_read`. Do **NOT** call `open_gripper` while holding labware off-site; report the fault or wait until the stalled joint is cleared before retrying `move_to_site`.
- **Unverified `close_gripper` (`holding: false`, `width_mm <= 1.0 mm`) or unexpected `gripper_width ~ 0 mm` after a move:** Either no container was at the site within `3 mm`, or a carried container was dropped during transit (`drop_object` fault). Do not assume labware arrived at the destination; inspect bench devices (e.g., `balance-1` `mass`, `reader-1` `plate_present`, `microscope-1` frame) and report the loss.
- **Null verification fields (`error_mm: null`, `width_mm: null`, `holding: null`) / `quality: "invalid"` readings:** Triggered by `sensor_disconnect` (encoder disconnected) or `power_loss`. Wait until `bhms_read` returns `quality == "valid"` before issuing further irreversible actions (`open_gripper`).
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** `site` is not one of the six taught sites (`hotel`, `slide_rack`, `lh_deck`, `microscope_stage`, `reader`, `balance`), or Gateway policy narrowed the allowed `site` enum. Check `enforced_constraints`.
- **`STALE`:** Device `digest` changed (e.g., policy or capability change). Call `bhms_describe` to refresh before retrying.
- **`LEASE_CONFLICT` / `LEASE_REQUIRED` / `LEASE_EXPIRED`:** Another principal holds `arm-1/motion` or `arm-1/gripper`, or `require_leases=True` is active. Back off, inspect active leases, re-read `tcp_position` and `gripper_width`, and acquire a fresh lease.
- **`DEVICE_UNAVAILABLE` / `power_loss` / `unknown` Outcome / `reply_loss`:** When power is lost, status turns `offline` and new actions fail with `DeviceFault(effect="none")`. If power drops mid-move, the arm aborts and the operation becomes `unknown`; on power restoration `TwinHost` automatically reconciles from the device command log (`done` -> `completed` with cached result; `started` -> `failed` with `mayHaveActed=true`; `none` -> `failed` with `effect="none"`). On a lost reply (`reply_loss`) or timeout, query `bhms_operation(operation_key=...)` or retry with the **same** `operation_key` (never invent a new key blindly), and verify `tcp_position` and `gripper_width` via `bhms_read`.

## shutdown_and_stop
- **Stop Support:** `stop: supported`, `stopEvidence: reported`, `stopMaxDurationMs: 200`. Calling `bhms_stop(device_ids=["arm-1"], reason="...")` invokes `halt` -> `arm.abort(None)`, immediately holding the current joint angles, cancelling any in-flight `move_to_site` (`Canceled(effect="unverified")`), and revoking active leases on `arm-1/motion` and `arm-1/gripper`. Note: `close_gripper` and `open_gripper` have `cancel: unsupported` (`0.4 s` stroke).
- **On Disconnect:** `onDisconnect: unknown` (no automatic disconnect-halt behavior is guaranteed at the protocol layer; verify `tcp_position` and `gripper_width` on reconnect).
- **Stop Lockout:** `stopLockout: false` (no protocol-level lockout latch; still verify `tcp_position` and `gripper_width` before resuming motion or opening the gripper).
- **Safe Shutdown Sequence:**
  1. If holding labware, move to a safe resting site (`hotel` for plates, `slide_rack` for slides), verify `error_mm <= 3.0 mm`, and call `open_gripper()` to place it safely.
  2. Read `tcp_position` and `gripper_width` to confirm idle, unloaded state (`gripper_width ~ 100 mm`).
  3. Release any held leases on `arm-1/motion` and `arm-1/gripper`.
