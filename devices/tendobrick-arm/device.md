---
bhmsManual: device.md/1.0
deviceId: tendobrick-arm
title: "TendoBrick v1.4.0 Stress-Hardened Universal Modular Arm (tendobrick-arm) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
realtimeHz: 250
capabilities: [bhms.arm.6dof, bhms.motion.6dof, bhms.tool.atc, bhms.realtime.impedance, bhms.vision.camera]
resources: [tendobrick-arm, tendobrick-arm/arm, tendobrick-arm/kdock, tendobrick-arm/tsa]
ttlMs: 30000
cacheScope: private
---

# TendoBrick v1.4.0 Stress-Hardened Universal Modular Arm (`tendobrick-arm`)

## overview
`tendobrick-arm` is the canonical **TendoBrick v1.4.0 Stress-Hardened Universal Modular Manipulation Arm** (500 mm reach: `L1=205 mm`, `L2=205 mm`, `L3=90 mm`; 520 g desktop moving mass rated to 500 g continuous / 3 kg on 2x-parallel industrial stack; ₹9,943 Indian BOM) operated through BHMS v0.4's dual-plane architecture and backed by live MuJoCo 4.1.0 rigid-body physics across **112 real-world physical devices** and **12 cascaded hand/power tools**:

- **Mechanical & Mechatronic Architecture (v1.4.0 Stress-Hardened):** Open-top ventilated JGY-370 self-locking worm muscle pods (`61.19 °C < 75 °C` PETG Tg @ `40 °C` ambient; `2.5 mm` conical root fillet + `45°` chamfer capstan `SF_delam = 3.131 ≥ 3.0`) with non-crossing Barrett-WAM flanged 688ZZ rolling-idler tendon routing (`35 N` Desktop / `55 N` Industrial wrist pretension), a zero-Bowden local L3 N20 4:1 capstan coaxial roll axis (`J6`, `48.83 nm` Z-step / `< 0.5 um` closed-loop optical microscope focusing), a proximal forearm P2 Twisted-String Actuator (TSA) booster (`5..50 N` closed-loop via high-side INA219 #3 + 4-magnet A3144E Hall sensor with `TB_FAULT_TSA_STALL = 10` watchdog @ `260 ms`), a zero-actuator passive 6-DOF Maxwell 3-ball / 6-pin V-groove **K-DOCK** auto-tool-changer (`T1..T5`, 24-bin E24 `R_id` ladder in `[0.1675..2.3860 V]` with mandatory `100 nF` GPIO36 EMC cap -> `0.41 mV p-p` crosstalk), and direct joint-shaft 12-bit AS5600 absolute encoders with 1-rev first-harmonic eccentricity LUT calibration (`< 0.08°`) and `60 Hz` digital derivative LPF (`alpha_d = 0.60` vs `222.7 Hz` L1 bending mode).
- **ISO/TS 15066 Dual Operating Profiles:**
  - **`collaborative` (Default at Boot):** Caps TCP speed `<= 0.25 m/s` and TSA force `<= 15.0 N` (`T1` `1.5 cm²` silicone Fin-Ray pads, `<= 500 g` desktop -> `26.25 N` padded transient hand impact = `10.67×` below `280 N` ISO limit; `15.09 N` pinch = `8.94×` below `135 N` quasi-static limit). Blocks `set_tsa_force > 15 N` and `run_cascaded_tool` with `PRECONDITION_FAILED` / `effect="none"`.
  - **`workshop` (Explicit Guarded Cell Only):** Unlocks `<= 0.65 m/s` TCP, `<= 50.0 N` TSA, and `T4`/cascaded tools ONLY via `set_safety_mode(mode="workshop", interlock_confirmed=true)` after verifying an optical safety light curtain NC contact wired in series with the IEC Cat-0 E-stop chain (`SW1 -> Light Curtain -> K1`).
- **System 2 (Durable Core Actions):** Core BHMS `actions/invoke` handles `home`, `move_pose`, `swap_tool`, `operate_device` (all 112 devices in `DEVICES_BY_ID`), `run_cascaded_tool` (hazardous tier, requires `safety_mode == "workshop"` + `light_curtain_interlock_ok`), `set_tsa_force`, `set_safety_mode`, and `rearm` with SQLite WAL journaling, `operationKey` idempotency, exclusive leases, `requiresFresh` rail/tool preconditions, and measured post-condition verification.
- **System 1 (250 Hz Continuous Impedance Control — `io.bhms/realtime.v1`):** Zero-fsync `joint_impedance` channel at **250 Hz** (`j1_deg..j6_deg`, `force_limit_n`) guarded by pre-arm warmup (`preArmDurationMs=80`, `preArmMinFrames=5`), a deterministic CBF `SafetyBarrier` (`|j2..j5| <= 110 deg`, reach `<= 500 mm`, floor clearance `z >= 55 mm`, worm current `<= 1.0 A`, fragile force ceiling), a monotonic deadman watchdog (`deadmanMs=150` -> `HOLD_WORM_LOCK` 0.0 W passive self-locking hold), and 1..64-step VLA action-chunk playback.
- **Dynamic 6-DOF Spatial Frames (`io.bhms/frames.v1`):** Live kinematic chain `world -> base_pedestal -> carousel_j1 -> shoulder_j2 -> elbow_j3 -> wrist_j45 -> kdock_flange -> active_tool_tcp -> cascaded_tool_tip`.
- **Live Wrist Camera Stream (`streams/open` + `streams/pull`):** `wrist_camera` (`image/jpeg`, 320x240) streaming live inspection frames with K-DOCK/TCP/INA219 HUD telemetry and `ClockMonitor` timestamps.

### Telemetry Properties
- `vm_motor_v` (`V`, measured): Post-relay `VM_MOTOR` supply rail via GPIO34 `ESTOP_SENSE` (`11.8 V` nominal; `0.0 V` under IEC Cat-0 E-stop; actions require `>= 9.0 V`).
- `active_adapter` (`string`, measured): Currently docked K-DOCK adapter (`T1`, `T2`, `T3`, `T4`, `T5`, or `NONE`).
- `kdock_rid_v` (`V`, measured): K-DOCK Pin 3 `R_id` 12-bit ADC1 voltage (`[0.1675..2.3860 V]` docked via 3.3 V 74HC4053 LOW; `3.30 V` undocked).
- `kdock_seated` (`boolean`, measured): True when all 6 Maxwell 3-ball / 6-pin V-groove contacts are verified seated (`<= 15 um`).
- `tsa_force_n` (`N`, measured): Forearm P2 TSA booster force (`[0.0..50.0] N`).
- `tcp_force_n` (`N`, measured): Measured TCP contact/coupling force.
- `bus_current_a` (`A`, measured): Peak high-side INA219 motor bus rail current (`VM1_0x40`, `VM2_0x41`, `VM3_0x44`).
- `passive_sag_mm` (`mm`, measured): Gravity-seated worm-lock sag under 0.0 W passive hold (`<= 0.50 mm` spec).
- `joint_angles_deg` (`{j1..j6}` in `deg`, measured): Direct output-shaft AS5600 joint angles (`J1: ±170 deg`, `J2..J5: ±110 deg`, `J6: ±180 deg`).
- `tcp_pose_mm` (`{x, y, z}` in `mm`, `{roll, pitch, yaw}` in `deg`, measured): Active tool TCP 6-DOF world pose.
- `arm_mode` (`string`, reported): `IDLE | MOVING | OPERATING | RT_IMPEDANCE | HOLD_WORM_LOCK | ESTOPPED`.
- `active_cascaded_tool` (`string`, reported): Active held cascaded tool ID (empty when no cascaded tool is held).
- `last_device_id` (`string`, measured), `last_device_passed` (`boolean`, measured), `last_precision_err` (`1`, measured): Outcome of the most recently executed MuJoCo 4.1.0 device operation.
- `stop_latched` (`boolean`, measured): True when post-stop IEC Cat-0 lockout is active and requires `rearm(confirm_safe=true)`.
- `safety_mode` (`string`, measured): ISO/TS 15066 operating profile: `"collaborative"` (default: `<= 0.25 m/s` TCP, `<= 15.0 N` TSA) or `"workshop"` (`<= 0.65 m/s` TCP, `<= 50.0 N` TSA, `T4`/cascaded tools; requires light-curtain interlock).
- `light_curtain_interlock_ok` (`boolean`, measured): True when optical safety light curtain NC contact wired in series with Cat-0 E-stop chain (`SW1 -> Light Curtain -> K1`) is verified closed.

## startup
1. Inspect live `enforced_constraints` via `manuals/read(device_id="tendobrick-arm", sections=["enforced_constraints"])` and `devices/describe(device_id="tendobrick-arm")` to verify scopes, bounds, and schema digest.
2. Batch-read baseline telemetry: `vm_motor_v`, `stop_latched`, `safety_mode`, `light_curtain_interlock_ok`, `active_adapter`, `kdock_rid_v`, `kdock_seated`, `arm_mode`, `joint_angles_deg`, `tcp_pose_mm`. Confirm `vm_motor_v >= 9.0 V` and `stop_latched == false`.
3. Acquire exclusive leases on the exact resources needed:
   - Motion only: `["tendobrick-arm", "tendobrick-arm/arm"]`
   - K-DOCK tool swap: `["tendobrick-arm", "tendobrick-arm/arm", "tendobrick-arm/kdock"]`
   - TSA booster only: `["tendobrick-arm/tsa"]`
   - Full device / cascaded tool operation: `["tendobrick-arm", "tendobrick-arm/arm", "tendobrick-arm/kdock", "tendobrick-arm/tsa"]`
4. Keep `safety_mode == "collaborative"` (`<= 15 N` TSA, `<= 0.25 m/s`) for unguarded benchtop/human-adjacent work. For `set_tsa_force > 15 N` or hazardous `run_cascaded_tool`, verify the optical light curtain interlock first, invoke `set_safety_mode(mode="workshop", interlock_confirmed=true)`, and preflight `run_cascaded_tool` with `dryRun: true`.

## workflows
### Homing & Cartesian Motion
<!-- bhms:block actions=[home,move_pose] -->
1. Call `home()` with an explicit `operationKey` and `require: {effect: "verified"}` to establish the canonical safe rest pose `(0, 45, -90, 45, 0, 0) deg` (`z = 175 mm`, well inside the 500 mm workspace).
2. Call `move_pose(x_mm=..., y_mm=..., z_mm=..., roll_deg=..., pitch_deg=..., yaw_deg=...)` inside `<= 500 mm` shoulder reach and `z_mm >= 55 mm` bench clearance.
<!-- /bhms:block -->

### Passive Maxwell K-DOCK Auto-Tool-Change & Forearm TSA Booster
<!-- bhms:block actions=[swap_tool,set_tsa_force] -->
1. Call `swap_tool(adapter_id="T1"|"T2"|"T3"|"T4"|"T5"|"NONE")` to dock/undock via the rear/side 5-bay 6.0-deg cam rack. Every dock verifies 6/6 Maxwell contacts (`<= 15 um`) and 24-bin E24 `R_id` voltage in `[0.1675..2.3860 V]`:
   - `T1`: Soft Gripper / Trigger (`1.2 kOhm`, Bin 1, TCP `+45 mm`)
   - `T2`: Compliant Rotary Driver / ER Drawbar Collet (`1.8 kOhm`, Bin 2, TCP `+10 mm`)
   - `T3`: Dual-Regime Tactile Stylus / Pusher (`2.4 kOhm`, Bin 3, TCP `+12 mm`)
   - `T4`: High-Torque Wrench Jaw / Recoil Cradle (`3.3 kOhm`, Bin 4, TCP `+25 mm`)
   - `T5`: Universal Blank Plate & 20 mL Syringe-Vacuum Picker (`4.3 kOhm`, Bin 5, TCP `+22 mm`)
2. Call `set_tsa_force(target_force_n=...)` within `[0..50] N` to regulate grip/collet/trigger/vacuum tension via closed-loop INA219 #3 + A3144E Hall feedback.
<!-- /bhms:block -->

### Operating Any of the 112 Real-World Devices & Optical Microscope 6-Axis Workflow
<!-- bhms:block actions=[operate_device,swap_tool] -->
1. Call `operate_device(device_id=...)` with any of the 112 device IDs in `DEVICES_BY_ID` (7 domains: `scientific_lab`, `cascaded_tools`, `home_appliances`, `industrial_workshop`, `medical_assistive`, `office_electronics`, `agriculture_utility`). The server automatically swaps to the device's required K-DOCK adapter if needed, steps live MuJoCo 4.1.0 physics, and verifies `last_device_id`, `last_device_passed == true`, and `active_adapter`.
2. **Optical Microscope 6-Axis Sequence:** Dock `T2` (`swap_tool("T2")`), then sequentially run `sci_microscope_coarse_focus`, `sci_microscope_xy_stage_x`, `sci_microscope_xy_stage_y`, `sci_microscope_objective_turret`, `sci_microscope_illumination_dimmer`, and `sci_microscope_fine_focus` (achieving `< 0.50 um` optical Z focus error via zero-Bowden local L3 J6).
<!-- /bhms:block -->

### Hazardous Cascaded Power/Hand Tools (12 Tools — Guarded Workshop Profile)
<!-- bhms:block actions=[set_safety_mode,run_cascaded_tool,swap_tool] -->
1. Confirm the optical safety light curtain NC contact is wired in series with Cat-0 E-stop (`SW1 -> K1`) and call `set_safety_mode(mode="workshop", interlock_confirmed=true)`.
2. Confirm `vm_motor_v` (`<= 2000 ms` fresh) and `kdock_rid_v` (`<= 5000 ms` fresh). Run `dryRun: true` preflight first.
3. Call `run_cascaded_tool(device_id=...)` for any of the 12 cascaded tools (e.g., `cas_nail_gun_into_machine_frame`, `cas_cordless_drill_drive_screw`, `cas_micropipette_aspirate_dispense`, `cas_adjustable_wrench_hex_nut`, `cas_multimeter_probe_pcb`, `cas_medical_syringe_vial_inject`, `cas_soldering_iron_pcb_joint`, `cas_vernier_caliper_measure_part`, `cas_trigger_spray_bottle_clean`, `cas_torque_screwdriver_trimpot`, `cas_heat_gun_shrink_tubing`, `cas_staple_gun_fasten_tag`).
4. Query `io.bhms.frames.v1/transform` from `cascaded_tool_tip` to `world` to inspect the live nozzle/chuck/bit/needle tip coordinates. Verify recoil settling and contact force remain within the device safety envelope, then return to `set_safety_mode(mode="collaborative")` when human access resumes.
<!-- /bhms:block -->

### 250 Hz Continuous Impedance Control (System 1 — `io.bhms/realtime.v1`)
1. Hold an active lease on `["tendobrick-arm", "tendobrick-arm/arm"]` and call `io.bhms.realtime.v1/channels/open` with `deviceId: "tendobrick-arm"`, `channel: "joint_impedance"`, and `leaseId`.
2. Stream safe warmup frames (`>= 5` frames over `>= 80 ms`) until `state == "armed"`.
3. Stream single setpoints (`setpoint`) or 1..64-step VLA action chunks (`chunk`, `chunkHz: 250`) without pausing `> 150 ms`. Out-of-envelope angles (`|j2..j5| > 110 deg`), reach `> 500 mm`, floor clearance `< 55 mm`, slew current `> 1.0 A`, or excessive fragile force are clamped deterministically by the CBF (`clamped: true`).
4. Close cleanly via `io.bhms.realtime.v1/channels/close` before running System-2 actions.

## troubleshooting
- **Deadman Failsafe (`PRECONDITION_FAILED` on `channels/setpoint`):** Policy stalled `> 150 ms`. The arm autonomously entered `HOLD_WORM_LOCK` (0.0 W passive self-locking worm hold, `passive_sag_mm <= 0.50 mm`). Inspect `joint_angles_deg`, `tcp_pose_mm`, and `arm_mode`, close the channel, and re-open once the control loop is healthy.
- **CBF Clamping (`clamped: true`):** Command exceeded `|j2..j5| <= 110 deg`, 500 mm reach, 55 mm floor clearance, 1.0 A slew limit, or fragile force ceiling (`5.0 N` for optical/fragile tools). Reduce commanded excursion or force limit.
- **`PRECONDITION_FAILED` (`stop_latched == true` or `vm_motor_v < 9.0 V`):** IEC Cat-0 stop is latched. Inspect the physical workspace and run `rearm(confirm_safe=true)`.
- **`FENCED` / `LEASE_EXPIRED` / `LEASE_CONFLICT`:** Lease expired or was preempted. Re-read `arm_mode`, `active_adapter`, and `tcp_pose_mm` before re-acquiring a lease.
- **`PRECONDITION_FAILED` (`safety_mode == "collaborative"`):** Commanded `set_tsa_force > 15.0 N` or `run_cascaded_tool` while in default ISO/TS 15066 collaborative mode. Keep TSA `<= 15.0 N` for human-adjacent work, OR verify the optical light curtain NC interlock in series with Cat-0 E-stop and invoke `set_safety_mode(mode="workshop", interlock_confirmed=true)`.
- **v1.4.0 Embedded C99 Firmware Fault Codes (`tendobrick_ctrl.h`):** `0: NONE` · `1: BOOT_LOCKOUT` · `2: HW_ESTOP` (`VM < 8.0 V`) · `3: SW_ESTOP` · `4: DEADMAN_TIMEOUT` (`150 ms`) · `5: OVERCURRENT` · `6: SENSOR_LOSS` (`AS5600`/`INA219` I2C NACK) · `7: ENCODER_STALL` (frozen `AS5600`) · `8: FOLLOWING_ERROR` (tendon snap / gravity collapse) · `9: UVLO` (`VM < 9.8 V` SMPS brownout) · **`10: TSA_STALL`** (A3144E 4-magnet Hall watchdog: `|V_tsa| >= 4.5 V` for `>= 260 ms` with `< 2` pulses). All faults latch Cat-0 lockout until physical inspection and explicit `rearm(confirm_safe=true)`.
- **`OUT_OF_RANGE` on `move_pose`:** Requested XYZ exceeds 500 mm shoulder reach, breaches `z >= 55 mm` bench clearance, or requires condyle angles outside `±110 deg`. Adjust target pose and retry with a new `operationKey`.

## shutdown_and_stop
- **Normal Shutdown:** Close any open `joint_impedance` channel, release TSA tension (`set_tsa_force(0.0)`), call `home()`, verify `arm_mode == "IDLE"`, and release leases.
- **IEC 60204-1 Stop Cat-0 (`stop`):** Immediately cuts `vm_motor_v` to `0.0 V`, drops `bus_current_a` to `0.0 A`, engages **0.0 W passive self-locking worm hold** (`passive_sag_mm <= 0.50 mm`), halts all System-2 operations and 250 Hz RT channels (`stopEvidence: measured`, `stopMaxDurationMs: 500`), revokes all leases, and **latches `stop_latched = true` (`stopLockout: true`)**.
- **On Disconnect:** `onDisconnect: stop` — losing the control link halts motion and engages passive worm lock.

## recovery_and_rearm
<!-- bhms:block actions=[rearm] -->
After any IEC Cat-0 emergency `stop`:
1. Visually/physically confirm the workspace is clear, K-DOCK adapter is secure (`kdock_seated`), no cascaded tool trigger is jammed, and the hardware E-stop mushroom is released.
2. Call `rearm(confirm_safe=true)` (or `io.bhms.realtime.v1/rearm` with `confirmSafe: true`) to re-energize the `11.8 V` `VM_MOTOR` rail and clear `stop_latched`.
3. Re-verify `vm_motor_v >= 11.0 V`, `stop_latched == false`, and `arm_mode == "IDLE"`, then acquire a fresh lease and run `home()` if needed.
<!-- /bhms:block -->
