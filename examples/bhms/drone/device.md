---
bhmsManual: device.md/1.0
deviceId: drone-1
title: "Autonomous Inspection Quadcopter (drone-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
realtimeHz: 200
capabilities: [bhms.aerial.quadcopter, bhms.motion.6dof, bhms.realtime.offboard]
resources: [drone-1, drone-1/flight_controller, drone-1/gimbal]
ttlMs: 30000
cacheScope: private
---

# Autonomous Inspection Quadcopter (`drone-1`)

## overview
`drone-1` is a 6-DOF autonomous inspection quadcopter operated through BHMS's dual-plane architecture:

- **System 2 (Durable Mission Control):** Core BHMS `actions/invoke` handles discrete flight-mode transitions (`arm`, `takeoff`, `goto_waypoint`, `land`, `return_to_launch`, `set_gimbal_pitch`, `rearm`) with SQLite WAL journaling, `operationKey` idempotency, exclusive leases, and measured post-condition verification.
- **System 1 (200 Hz Continuous Offboard Control):** Opt-in extension `io.bhms/realtime.v1` exposes the zero-fsync `velocity_body` channel (`vx`, `vy`, `vz` in `m/s`; `yaw_rate` in `deg/s` in frame `drone_body`) guarded by a PX4-style pre-arm warmup handshake, a deterministic Control Barrier Function (CBF) geofence/speed filter, and a monotonic deadman watchdog (`deadmanMs <= 150 ms` → autonomous `HOVER` failsafe).
- **Dynamic 6-DOF Spatial Frames:** `io.bhms/frames.v1` publishes live transforms `world -> drone_body -> gimbal_cam` (`transform`, `transform_pose`, `transform_vector`).

### Telemetry Properties
- `battery_pct` (`%`, measured): LiPo state of charge. Takeoff/arm require `>= 20%` and freshness `<= 2000 ms`.
- `altitude_m` (`m`, measured): Altitude above ground level (AGL). Flight envelope `[0.5..30.0] m`.
- `position_m` (`{x, y, z}` in `m`, measured): 3D ENU position inside the 50 m geofence cylinder.
- `velocity_ms` (`{vx, vy, vz}` in `m/s`, measured): 3D world-frame velocity.
- `attitude_deg` (`{roll, pitch, yaw}` in `deg`, measured): Vehicle orientation.
- `gimbal_pitch_deg` (`deg`, measured): Camera gimbal pitch (`-90 deg` nadir to `+30 deg`).
- `flight_mode` (reported): `IDLE | ARMED | HOVER | OFFBOARD | RTL | LANDING | EMERGENCY_CUT`.
- `armed` / `stop_latched` (reported): Motor arming state and post-stop safety lockout flag.

## startup
1. Inspect `enforced_constraints` via `manuals/read` to verify your scopes, narrowed altitude/speed bounds, and budgets.
2. Read `battery_pct`, `flight_mode`, and `stop_latched` via `properties/read` (batch). Do NOT proceed if `battery_pct < 20%` or `stop_latched == true`.
3. Acquire an exclusive lease on `["drone-1", "drone-1/flight_controller"]` (note: `drone-1/gimbal` is a separate resource so an inspection vision agent can steer the gimbal independently).
4. Run `dryRun: true` preflight before calling hazardous actions (`arm`, `takeoff`).

## workflows
### Mission Flight (System 2)
<!-- bhms:block actions=[takeoff,goto_waypoint,land] -->
1. Call `takeoff(altitude_m=...)` with `require: {effect: "verified"}` and an explicit `operationKey`.
2. Call `goto_waypoint(x_m=..., y_m=..., z_m=..., speed_ms=...)` inside `hypot(x, y) <= 50 m` and `0.5 <= z <= 30 m`.
3. Call `land()` or `return_to_launch()` to descend and disarm cleanly before releasing the lease.
<!-- /bhms:block -->

### Gimbal Control (Independent Resource)
<!-- bhms:block actions=[set_gimbal_pitch] -->
- Call `set_gimbal_pitch(pitch_deg=...)` within `[-90..30] deg` (does not require the flight controller lease).
<!-- /bhms:block -->

### 200 Hz Continuous Offboard Control (System 1 — `io.bhms/realtime.v1`)
1. After `takeoff` establishes `HOVER`, call `io.bhms.realtime.v1/channels/open` with `deviceId: "drone-1"`, `channel: "velocity_body"`, and your active `leaseId`.
2. Stream neutral warmup setpoints (`vx=0, vy=0, vz=0, yaw_rate=0`) at >= 50 Hz until `state` transitions from `pre_arm` to `armed` (requires `>= 5` frames over `preArmDurationMs`).
3. Stream single setpoints (`setpoint`) or 1..64-step VLA action chunks (`chunk`, `chunkHz: 200`) continuously without pausing more than `deadmanMs` (150 ms).
4. Out-of-envelope commands (horizontal speed > 8 m/s, vertical speed outside `[-3..4] m/s`, yaw rate outside `[-90..90] deg/s`, or trajectories breaching the 50 m radius / `[0.5..30] m` altitude geofence) are smoothly clamped by the deterministic CBF barrier (`clamped: true`).
5. Call `io.bhms.realtime.v1/channels/close` to return cleanly to `HOVER` before calling `land()`.

## troubleshooting
- **Deadman Failsafe (`PRECONDITION_FAILED` on `channels/setpoint`):** Policy stalled > `deadmanMs`. The vehicle autonomously entered `HOVER`. Inspect `position_m`, `battery_pct`, and `flight_mode`, close the failed channel, and re-open only once your control loop is healthy.
- **Geofence / Speed Clamping (`clamped: true`):** Reduce commanded velocity or steer inward from the 50 m geofence cylinder / `[0.5..30] m` altitude limits.
- **`FENCE_STALE` / `LEASE_EXPIRED`:** Your lease expired or was preempted. Never ignore fence errors — re-read telemetry before re-acquiring authority.
- **Low Battery (`battery_pct < 20%`):** Immediately command `return_to_launch()` or `land()`.

## shutdown_and_stop
- **Normal Shutdown:** Close any open `velocity_body` channel, invoke `land()`, verify `armed == false` and `altitude_m <= 0.05 m`, then release leases.
- **Emergency Stop (`stop`):** `stop` immediately cuts offboard channels, commands emergency stop (`EMERGENCY_CUT`, `evidence: measured`, `stopMaxDurationMs: 500`), cancels in-flight operations, revokes all leases, and **latches post-stop safety lockout (`stopLockout: true`)**.
- **On Disconnect:** `onDisconnect: stop` — losing the control link halts the vehicle safely.

## recovery_and_rearm
<!-- bhms:block actions=[rearm] -->
After any emergency `stop`:
1. Visually/physically confirm propellers are clear, battery is intact, and the flight area is safe.
2. Call `rearm(confirm_safe=true)` (or `io.bhms.realtime.v1/rearm` with `confirmSafe: true`) to clear `stop_latched`.
3. Re-verify `battery_pct`, `flight_mode == "IDLE"`, and `stop_latched == false` before acquiring a new lease.
<!-- /bhms:block -->
