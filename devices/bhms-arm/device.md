---
bhmsManual: device.md/1.0
deviceId: bhms-arm
title: "BHMS Arm (bhms-arm) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
capabilities: [bhms.arm.joints, bhms.arm.tool]
resources: [bhms-arm/joints, bhms-arm/power, bhms-arm/tool]
ttlMs: 60000
cacheScope: private
---

# BHMS Arm (`bhms-arm`)

## overview
`bhms-arm` is a 5-axis desktop robotic arm driven by five STS3215 serial-bus servos with a quick-change tool flange (`gripper`, `knob_turner`, `button_presser`, `slider_pusher`), controlled by an RP2040 microcontroller speaking BHMS-Compact over USB CDC (`Bud Labs`, `BHMS Arm`, firmware `1.0.0`).

- **Device Kind:** `native`
- **Capabilities:** `bhms.arm.joints`, `bhms.arm.tool`
- **Exclusive Resources:** `bhms-arm/joints`, `bhms-arm/power`, `bhms-arm/tool`
- **On-Device Safety Enforcement:** Individual joint limits, three coupled pitch limits (`forearm_pitch`: `shoulder + elbow <= 175 deg`, `hairpin`: `elbow + wrist_pitch <= 165 deg`, `tool_pitch`: `shoulder + elbow + wrist_pitch <= 183 deg`), the shoulder torque cap (`78%`), 15 deg following-error supervision, 70 Cel thermal cutoff, and the hardware E-stop restart inhibit (`estop_latched`) are enforced locally on the RP2040.
- **Important Mechanical Fact:** The servo gear trains are **not self-locking** and the arm has **no mechanical brakes**. Cutting the servo rail (hardware E-stop, power loss, watchdog reset, or `release_torque` during a fault) causes the arm to drop under gravity.

### Properties Summary (46 Properties, `readEffect=none`, `observable=false`)
- **Joint Angles (`measured`, `deg`, cached ~25 ms):** `base_yaw_position_deg` (`[-155..155]`), `shoulder_pitch_position_deg` (`[-25..100]`), `elbow_pitch_position_deg` (`[-10..130]`), `wrist_pitch_position_deg` (`[-105..105]`), `wrist_roll_position_deg` (`[-155..155]`).
- **Joint Loads (`measured`, `%`, `[-100..100]`, step `0.1`):** `base_yaw_load_pct`, `shoulder_pitch_load_pct`, `elbow_pitch_load_pct`, `wrist_pitch_load_pct`, `wrist_roll_load_pct`.
- **Joint Currents (`measured`, `mA`, `[0..65535]`):** `base_yaw_current_ma`, `shoulder_pitch_current_ma`, `elbow_pitch_current_ma`, `wrist_pitch_current_ma`, `wrist_roll_current_ma`.
- **Joint Temperatures (`measured`, `Cel`, `[0..255]`; warning `>= 60 Cel`, self-protection/refusal at `70 Cel`):** `base_yaw_temperature_c`, `shoulder_pitch_temperature_c`, `elbow_pitch_temperature_c`, `wrist_pitch_temperature_c`, `wrist_roll_temperature_c`.
- **Joint Angular Speeds (`measured`, `deg/s`, `[-2000..2000]`):** `base_yaw_speed_dps`, `shoulder_pitch_speed_dps`, `elbow_pitch_speed_dps`, `wrist_pitch_speed_dps`, `wrist_roll_speed_dps`.
- **Power & Rail (`measured`):** `vin_mv` (`mV`, must be `>= 9000 mV` for actuator power), `servo_rail_mv` (`mV`, INA219 4 mV LSB), `servo_rail_ma` (`mA`, INA219 signed).
- **Safety, State & Diagnostics:** `estop_contact_open` (`boolean`, `measured`), `estop_state` (`1`, `measured`: `0`=released, `1`=pressed, `2`=contact A welded / Q2 shorted fault latched until power-cycle), `estop_latched` (`boolean`, `reported`), `arm_state` (`1`, `reported`: `0`=boot, `1`=no actuator power, `2`=disabled, `3`=enabling, `4`=ready, `5`=moving, `6`=parked, `7`=estop, `8`=fault), `fault_code` (`1`, `reported`, `0..22`), `torque_enabled` (`boolean`, `measured`), `pose_unknown` (`boolean`, `reported`), `calibrated` (`boolean`, `measured`), `watchdog_reset` (`boolean`, `reported`), `temperature_warning` (`boolean`, `measured`), `servo_error` (`1`, `measured`: high byte servo ID, low byte error bits `1`=voltage, `2`=sensor, `4`=temp, `8`=current, `0x20`=overload), `move_error_deg` (`deg`, `measured`, `[0..720]`).
- **Quick-Change Tool Telemetry (`measured`):** `tool_id` (`1`: `0`=none, `1`=gripper, `2`=knob_turner, `3`=button_presser, `4`=slider_pusher, `5..8`=reserved, `254`=short circuit), `tool_state` (`1`: `0`=none, `1`=detected/unpowered, `2`=powering, `3`=ready, `4`=lost/hot unplug, `5`=unmounting), `gripper_opening_mm` (`mm`, `[0..61]`), `knob_angle_deg` (`deg`, `[-1100..1100]`), `knob_sensor_deg` (`deg`, `[0..360]`), `presser_force_pct` (`%`, `[0..100]`, uncalibrated FSR).

## startup
1. Inspect live `enforced_constraints` via `bhms_manual(device_id="bhms-arm", sections=["enforced_constraints"])` and `bhms_describe(device_id="bhms-arm")` to confirm scopes and narrowed bounds.
2. Read baseline power, safety, and calibration state via `bhms_read`: `["arm_state", "vin_mv", "estop_state", "estop_contact_open", "estop_latched", "calibrated", "pose_unknown", "fault_code", "temperature_warning"]`.
3. Verify `vin_mv >= 9000 mV`, `estop_state == 0`, `estop_contact_open == false`, and `temperature_warning == false`.
   - If `calibrated == false`, the arm must be physically placed on its rest support `(0, 30, 90, 45, 0) deg` with the rail off (`arm_state == 2`) before running `calibrate` (once per assembly); `enable` is refused until calibrated.
4. Acquire leases on the required resources (`bhms-arm/power` for `enable`; `bhms-arm/joints` for `move_joints`, `home`, `release_torque`; `bhms-arm/tool` for tool actions; `bhms-arm/joints` + `bhms-arm/power` for `calibrate`).
5. Run `dry_run: true` preflight before calling hazardous/irreversible actions (`enable`, `release_torque`, `grip`, `turn`, `press`, `calibrate`).
6. If `arm_state` is `2` (disabled), `6` (parked), or `estop_latched == true` with the E-stop contact released, invoke `enable`. If `pose_unknown == true` (after E-stop or power loss), call `home(speed_pct=20)` before other motions.

## workflows
### Power & Calibration
<!-- bhms:block actions=[calibrate,enable] -->
- **First-time assembly calibration (`calibrate`):** Confirm `arm_state == 2` (rail off), E-stop released, `vin_mv >= 9000 mV`, and the arm is resting physically on its support at `(0, 30, 90, 45, 0) deg`. Call `calibrate()` (irreversible flash write, `verifiedBy=[calibrated]`). Nothing moves during calibration.
- **Energise arm (`enable`):** Acquire `bhms-arm/power` and call `enable()` (`effect=hazardous`, `verifiedBy=[servo_rail_mv, torque_enabled]`). Performs first-boot rail self-test, enables servo rail, verifies and programs every servo's angle window, shoulder torque cap (`78%`), and return delay, verifies the measured pose is inside joint/coupled limits with a `3 deg` margin, sets goal=present, and enables torque.
<!-- /bhms:block -->

### Joint Motion & Homing
<!-- bhms:block actions=[home,move_joints,hold] -->
- **Home to rest pose (`home`):** Call `home(speed_pct=20)` (clamped internally to at most `30%` speed) to move smoothly to the rest pose `(base_yaw=0, shoulder_pitch=30, elbow_pitch=90, wrist_pitch=45, wrist_roll=0) deg` with forearm on the support.
- **Joint-space move (`move_joints`):** Call `move_joints(base_yaw, shoulder_pitch, elbow_pitch, wrist_pitch, wrist_roll, speed_pct)` with all angles inside:
  - `base_yaw`: `[-150..150] deg`, `shoulder_pitch`: `[-20..95] deg`, `elbow_pitch`: `[-5..125] deg`, `wrist_pitch`: `[-100..100] deg`, `wrist_roll`: `[-150..150] deg`, `speed_pct`: `[5..100] %`.
  - Coupled limits: `shoulder_pitch + elbow_pitch <= 175 deg`, `elbow_pitch + wrist_pitch <= 165 deg`, `shoulder_pitch + elbow_pitch + wrist_pitch <= 183 deg`.
  - Use `require_verified=true` (`verifiedBy` checks all 5 joint encoders) and start at conservative speeds (`15..30%`).
- **Immediate motion freeze (`hold`):** Call `hold()` (no lease required) to cancel an active motion while keeping holding torque energized.
<!-- /bhms:block -->

### Quick-Change Tool Mounting & Unmounting
<!-- bhms:block actions=[tool_mount,tool_unmount,move_joints] -->
- **Mount:** Confirm `arm_state == 4` (ready), `tool_id` in `1..4`, and `tool_state == 1` (detected, unpowered). Call `tool_mount()` (powers `TOOL_EN`, waits `50 ms`, pings tool servo, programs limits, enables torque; `verifiedBy=[tool_state]`).
- **Unmount:** Confirm `tool_state == 3` (ready) and E-stop released. Call `tool_unmount()` (disables tool torque, clears `TOOL_EN`, waits `60 ms` V_TOOL discharge; `verifiedBy=[tool_state]`), then roll `wrist_roll` by `-30 deg` and retract using `move_joints`. Never hot-unplug a powered tool (`tool_state == 4`, fault 7 `tool_lost`).
<!-- /bhms:block -->

### End-Effector Operations
<!-- bhms:block actions=[grip,turn,press] -->
- **Gripper (`tool_id == 1`, `grip`):** Call `grip(width_mm=[0..60], force_pct=[1..15])`. Returns measured `width_mm` and `grasped` (`true` if fingers stop short of target for `250 ms`). `verifiedBy=[gripper_opening_mm]`.
- **Knob Turner (`tool_id == 2`, `turn`):** Call `turn(angle_deg=[-1000..1000], torque_pct=[0.1..2.5])` (2.5% cap protects the spiral flexure within `+/- 25 deg`). A mechanical stop/stall fails with fault `21`; read `knob_angle_deg` and `knob_sensor_deg` to inspect final angle. `verifiedBy=[knob_angle_deg]`.
- **Button Presser (`tool_id == 3`, `press`):** Call `press(depth_mm=[0..7.8], force_limit_pct=[1..100])`. Extends cam toward `depth_mm`, stops at `force_limit_pct` of the uncalibrated FSR scale above mount reading, and retracts. Returns `peak_force_pct` and `depth_mm`. `verifiedBy=[presser_force_pct]`.
<!-- /bhms:block -->

## troubleshooting
- **`OUT_OF_RANGE` on `move_joints`:** Inspect `detail`: `0..4` = joint range (`base_yaw`, `shoulder_pitch`, `elbow_pitch`, `wrist_pitch`, `wrist_roll`); `16` (`0x10`) = `forearm_pitch` (`shoulder+elbow <= 175 deg`); `17` (`0x11`) = `hairpin` (`elbow+wrist_pitch <= 165 deg`); `18` (`0x12`) = `tool_pitch` (`shoulder+elbow+wrist_pitch <= 183 deg`); `240` = `speed_pct`. Recompute a valid joint target and retry with a new `operation_key`.
- **`INHIBITED` / `estop_latched == true`:** Hardware E-stop was pressed (`fault_code == 1`) or contact is still open. Inspect `estop_state` and `estop_contact_open`. If `estop_state == 2` (`fault_code == 2`, contact A welded or Q2 shorted), power-cycle and inspect hardware — `enable` is permanently refused until power-cycle. Otherwise, release the E-stop mushroom, ensure the workspace is clear, call `enable()`, then `home()`.
- **Fault `12` (`limit`), `18` (`following_error`, >15 deg lag), or `22` (`displaced`):** The controller froze the arm at its measured pose. Only a move back inside limits, `enable`, or `hold` is accepted (retries cannot ratchet outward beyond 3 deg). Read all 5 joint positions and `move_error_deg`, clear obstructions, and command a move inward. Do NOT call `release_torque` unless someone is physically supporting the arm (the park move is skipped during these faults and the arm will drop).
- **Fault `9` (`overtemp`) / `temperature_warning == true`:** Servo at `>= 60 Cel` (motion refused at `70 Cel`). Read all five `*_temperature_c` properties, park safely via `release_torque` once on support, and let servos cool.
- **Fault `14` (`no_actuator_power`) / `vin_mv < 9000 mV`:** External power supply disconnected or brownout (USB-only mode, `arm_state == 1`). Restore `>= 9 V` supply before calling `enable`.
- **Fault `6` (`servo_error`):** Read `servo_error` (`id = value >> 8`, `bits = value & 0xFF`: `1`=voltage, `2`=sensor, `4`=temperature, `8`=current, `0x20`=overload).
- **Fault `7` (`tool_lost`) or `tool_id == 254`:** Hot-unplug or short circuit on TOOL_ID divider (`TOOL_EN` cleared immediately). Inspect flange wiring/seating before remounting.
- **Fault `20` (`calibration`):** `calibrated == false`; rest arm on support and run `calibrate`.
- **Fault `21` (`stall` on `turn`):** Knob hit mechanical stop or torque cap; read `knob_angle_deg` and `knob_sensor_deg` and back off.
- **Fault `19` (`watchdog_reset`):** Controller reset itself and dropped servo rail; arm may have fallen (`pose_unknown == true`). Inspect physically, call `enable`, then `home`.
- **Complete Fault Code Reference (`fault_code`):** `0` none, `1` estop, `2` estop_fault_contact_A_or_Q2, `3` servo_rail_fault, `4` overcurrent, `5` servo_comm, `6` servo_error, `7` tool_lost, `8` timeout, `9` overtemp, `10` stopped, `11` bus_collision, `12` limit, `13` selftest, `14` no_actuator_power, `15` power_sense, `16` servo_config, `17` tool, `18` following_error, `19` watchdog_reset, `20` calibration, `21` stall, `22` displaced.
- **`STALE` / `LEASE_CONFLICT` / `DEVICE_UNAVAILABLE` / `unknown` outcome:** Re-describe (`bhms_describe`) on `STALE`; inspect leases (`bhms_lease(operation="list")`) on `LEASE_CONFLICT`; check USB CDC link on `DEVICE_UNAVAILABLE`. On `unknown` operation outcome, NEVER re-invoke blindly — call `bhms_operation(operation_key=...)` and read joint positions, `arm_state`, `torque_enabled`, and `fault_code` to reconcile physical state first.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence=measured`, `stopMaxDurationMs=3000`). BHMS `stop` freezes all motion and **keeps holding torque** (confirmed from servo moving flags or dead rail measurement).
- **Hardware E-Stop vs BHMS `stop`:** Pressing the physical E-stop mushroom cuts the servo rail in hardware. Because the arm has no brakes, it falls under gravity, sets `pose_unknown=true`, and latches `estop_latched=true` until an explicit `enable` with the contact released.
- **On Disconnect:** `unknown` — **link loss does not stop the arm**; an in-flight move may continue or hold depending on lease/fence state.
- **Stop Lockout:** Protocol `stopLockout=false` for BHMS `stop`, while hardware E-stop latches firmware restart inhibit (`estop_latched=true`).
- **Safe Shutdown Sequence:**
<!-- bhms:block actions=[tool_unmount,release_torque] -->
  1. If a tool is mounted and ready (`tool_state == 3`), release any held object and call `tool_unmount()` if removing the tool.
  2. Ensure no limit/following/displacement fault is latched (read `fault_code` and `arm_state == 4`).
  3. Call `release_torque()` (`effect=hazardous`, `maxDurationMs=90000`). The arm automatically moves to the rest pose `(0, 30, 90, 45, 0) deg` at `25%` speed so the forearm settles onto its support, then disables torque (`arm_state == 6` parked, `torque_enabled == false`).
  4. Verify `torque_enabled == false` and `arm_state == 6`, then release all leases.
<!-- /bhms:block -->

## recovery_and_rearm
<!-- bhms:block actions=[enable,home] -->
After a hardware E-stop, power loss, or watchdog reset (`estop_latched == true`, `pose_unknown == true`, or `watchdog_reset == true`):
1. Confirm physically that the workspace is clear, the arm is undamaged, and the E-stop mushroom is released (`estop_contact_open == false`, `estop_state == 0`, `vin_mv >= 9000 mV`).
2. Acquire lease on `["bhms-arm/power", "bhms-arm/joints"]`.
3. Call `enable()` to clear the E-stop latch and re-energise holding torque at the current measured pose.
4. Immediately call `home(speed_pct=20)` to return the arm to the known rest pose before resuming task motions.
<!-- /bhms:block -->
