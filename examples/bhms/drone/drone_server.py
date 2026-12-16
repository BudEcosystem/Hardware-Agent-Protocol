"""BHMS Reference Super-Real-Time Device: 200 Hz Simulated Quadcopter Drone (``drone-1``).

Demonstrates the complete System-2 + System-1 architecture of BHMS v0.4:
* **System 2 (Core BHMS durable actions):** ``arm``, ``takeoff``, ``goto_waypoint``, ``land``,
  ``return_to_launch``, ``set_gimbal_pitch``, ``disarm``, ``rearm`` — with leases, ``requiresFresh``
  battery & GPS/odometry preconditions, UCUM units, and commissioned ``stop`` with post-stop lockout.
* **System 1 (``io.bhms/realtime.v1``):** ``velocity_body`` channel running at **200 Hz** (5 ms period)
  with:
  - PX4-style pre-arm warmup (``pre_arm_duration_ms=100``, ``pre_arm_min_frames=5``)
  - Monotonic deadman watchdog (``deadman_ms=150`` -> autonomous ``hover`` failsafe!)
  - Deterministic Safety Barrier (CBF): clamps velocity norm <= 8 m/s, vertical speed [-3..4] m/s,
    yaw rate [-90..90] deg/s, and enforces 3D geofence cylinder (radius <= 50 m, altitude [0.5..30] m)!
  - VLA Action-Chunk support (``chunk`` of 1..64 future setpoints played at 200 Hz)
  - Zero-fsync hot path + jitter percentiles (``p50``/``p95``/``p99``)
* **Spatial Transforms (``io.bhms/frames.v1``):** Dynamic 6-DOF ``world -> drone_body -> gimbal_cam``
  coordinate graph updated continuously from live vehicle pose and gimbal pitch!
* **Agent Manual:** Automatically loads companion ``device.md`` if present alongside this server.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bhms import DeviceServer, Range
from bhms.extensions.frames import FramesExtension
from bhms.extensions.realtime import RealtimeChannelSpec, RealtimeExtension, SafetyBarrier
from bhms.protocol.errors import BhmsError


def _euler_to_quat(roll_rad: float, pitch_rad: float, yaw_rad: float) -> tuple[float, float, float, float]:
    cr, sr = math.cos(roll_rad * 0.5), math.sin(roll_rad * 0.5)
    cp, sp = math.cos(pitch_rad * 0.5), math.sin(pitch_rad * 0.5)
    cy, sy = math.cos(yaw_rad * 0.5), math.sin(yaw_rad * 0.5)
    return (
        sr * cp * cy - cr * sp * sy,
        cr * sp * cy + sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
        cr * cp * cy + sr * sp * sy,
    )


@dataclass
class QuadcopterPhysics:
    """Lightweight deterministic 6-DOF quadcopter plant model for 200 Hz closed-loop simulation."""

    x_m: float = 0.0
    y_m: float = 0.0
    z_m: float = 0.0
    vx_ms: float = 0.0
    vy_ms: float = 0.0
    vz_ms: float = 0.0
    yaw_deg: float = 0.0
    roll_deg: float = 0.0
    pitch_deg: float = 0.0
    gimbal_pitch_deg: float = -15.0
    battery_pct: float = 96.0
    armed: bool = False
    flight_mode: str = "IDLE"  # IDLE | ARMED | HOVER | OFFBOARD | RTL | LANDING | EMERGENCY_CUT
    geofence_radius_m: float = 50.0
    max_altitude_m: float = 30.0
    min_altitude_m: float = 0.5
    failsafe_count: int = 0
    last_failsafe_reason: str = ""
    setpoints_applied: int = 0
    _last_step_mono: float = field(default_factory=time.monotonic)

    def step(self, dt_s: float) -> None:
        dt = max(0.0, min(dt_s, 0.1))
        if not self.armed or self.flight_mode in ("IDLE", "EMERGENCY_CUT"):
            self.vx_ms = self.vy_ms = self.vz_ms = 0.0
            if self.z_m > 0.0:
                self.z_m = max(0.0, self.z_m - 4.0 * dt)
            return

        if self.flight_mode == "HOVER":
            # Exponential velocity damping to crisp hover
            damp = math.exp(-8.0 * dt)
            self.vx_ms *= damp
            self.vy_ms *= damp
            self.vz_ms *= damp
            self.roll_deg *= damp
            self.pitch_deg *= damp
        elif self.flight_mode == "LANDING":
            self.vx_ms *= 0.8
            self.vy_ms *= 0.8
            self.vz_ms = -1.2
        elif self.flight_mode == "RTL":
            dist = math.hypot(self.x_m, self.y_m)
            if dist > 0.25:
                speed = min(3.0, dist * 1.5)
                self.vx_ms = -self.x_m / dist * speed
                self.vy_ms = -self.y_m / dist * speed
                self.vz_ms = 0.0
            else:
                self.flight_mode = "LANDING"

        self.x_m += self.vx_ms * dt
        self.y_m += self.vy_ms * dt
        self.z_m += self.vz_ms * dt

        # Enforce hard physical ground & geofence containment
        horiz = math.hypot(self.x_m, self.y_m)
        if horiz > self.geofence_radius_m:
            scale = self.geofence_radius_m / horiz
            self.x_m *= scale
            self.y_m *= scale
            self.vx_ms = self.vy_ms = 0.0
        if self.z_m > self.max_altitude_m:
            self.z_m = self.max_altitude_m
            self.vz_ms = min(0.0, self.vz_ms)
        if self.z_m <= 0.0:
            self.z_m = 0.0
            if self.flight_mode == "LANDING":
                self.vx_ms = self.vy_ms = self.vz_ms = 0.0
                self.armed = False
                self.flight_mode = "IDLE"

        # Battery drain proportional to hover + thrust load
        load = 1.0 + 0.1 * math.sqrt(self.vx_ms**2 + self.vy_ms**2 + self.vz_ms**2)
        self.battery_pct = max(0.0, self.battery_pct - 0.02 * load * dt)

    def apply_velocity_body(self, sp: dict[str, float]) -> None:
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._last_step_mono))
        self._last_step_mono = now
        if not self.armed:
            return
        self.flight_mode = "OFFBOARD"
        yaw_rad = math.radians(self.yaw_deg)
        vx_b = sp.get("vx", 0.0)
        vy_b = sp.get("vy", 0.0)
        vz_b = sp.get("vz", 0.0)
        yaw_rate = sp.get("yaw_rate", 0.0)
        # Rotate body-frame velocity into world ENU frame
        self.vx_ms = vx_b * math.cos(yaw_rad) - vy_b * math.sin(yaw_rad)
        self.vy_ms = vx_b * math.sin(yaw_rad) + vy_b * math.cos(yaw_rad)
        self.vz_ms = vz_b
        self.yaw_deg = (self.yaw_deg + yaw_rate * dt) % 360.0
        # Approximate pitch/roll tilt proportional to horizontal velocity (clamped to +/-20 deg)
        self.pitch_deg = max(-20.0, min(20.0, vx_b * 2.5))
        self.roll_deg = max(-20.0, min(20.0, -vy_b * 2.5))
        self.setpoints_applied += 1
        self.step(dt)

    def body_pose_transform(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        q = _euler_to_quat(math.radians(self.roll_deg), math.radians(self.pitch_deg), math.radians(self.yaw_deg))
        return (self.x_m, self.y_m, self.z_m), q

    def gimbal_transform(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        q = _euler_to_quat(0.0, math.radians(self.gimbal_pitch_deg), 0.0)
        return (0.12, 0.0, -0.05), q


def build_drone_server(
    *,
    name: str = "drone-sim",
    device_id: str = "drone-1",
    store: Any = None,
    pre_arm_duration_ms: int = 100,
    pre_arm_min_frames: int = 5,
    deadman_ms: int = 150,
    rate_hz: float = 200.0,
) -> tuple[DeviceServer, QuadcopterPhysics, RealtimeExtension, FramesExtension]:
    """Construct a fully configured 200 Hz BHMS Quadcopter Drone server."""
    srv = DeviceServer(
        name,
        version="0.4.0",
        title="BHMS 200 Hz Quadcopter Drone Reference Server",
        instructions=(
            "Operate drone-1 safely: read battery_pct and flight_mode first, acquire a lease on drone-1, "
            "takeoff via System-2 actions, and use io.bhms/realtime.v1 velocity_body channel for 200 Hz continuous flight."
        ),
        store=store,
        include_clock_meta=True,
    )
    plant = QuadcopterPhysics()
    drone = srv.device(
        device_id,
        name="Autonomous Inspection Quadcopter",
        description=(
            "Simulated 6-DOF inspection quadcopter supporting System-2 mission actions (takeoff, waypoint, RTL, land) "
            "and System-1 200 Hz body-frame velocity/action-chunk control via io.bhms/realtime.v1 with CBF geofence "
            "barriers and monotonic deadman hover failsafe."
        ),
        capabilities=[
            "bhms.aerial.quadcopter",
            "bhms.motion.6dof",
            "bhms.realtime.offboard",
        ],
        tags=["drone", "uav", "realtime", "200hz", "6dof"],
        resources=[device_id, f"{device_id}/flight_controller", f"{device_id}/gimbal"],
        on_disconnect="stop",
        stop_lockout=True,
        safety_summary=(
            "STOP immediately disarms offboard control, commands emergency motor cut/hover-safe, revokes leases, "
            "and latches post-stop lockout until explicitly re-armed."
        ),
    )

    # ------------------------------------------------------------------ Telemetry properties

    @drone.property(unit="%", evidence="measured", description="Remaining LiPo battery state of charge.")
    def battery_pct() -> float:
        return round(plant.battery_pct, 2)

    @drone.property(unit="m", evidence="measured", description="Altitude above ground level (AGL).")
    def altitude_m() -> float:
        return round(plant.z_m, 4)

    @drone.property(
        evidence="measured",
        schema={"x": "m", "y": "m", "z": "m"},
        description="Current 3D position in world ENU frame (m).",
    )
    def position_m() -> dict[str, float]:
        return {"x": round(plant.x_m, 4), "y": round(plant.y_m, 4), "z": round(plant.z_m, 4)}

    @drone.property(
        evidence="measured",
        schema={"vx": "m/s", "vy": "m/s", "vz": "m/s"},
        description="Current 3D linear velocity in world ENU frame (m/s).",
    )
    def velocity_ms() -> dict[str, float]:
        return {"vx": round(plant.vx_ms, 4), "vy": round(plant.vy_ms, 4), "vz": round(plant.vz_ms, 4)}

    @drone.property(
        evidence="measured",
        schema={"roll": "deg", "pitch": "deg", "yaw": "deg"},
        description="Attitude roll/pitch/yaw in degrees.",
    )
    def attitude_deg() -> dict[str, float]:
        return {"roll": round(plant.roll_deg, 2), "pitch": round(plant.pitch_deg, 2), "yaw": round(plant.yaw_deg, 2)}

    @drone.property(unit="deg", evidence="measured", description="Camera gimbal pitch angle (-90=nadir, 0=horizon).")
    def gimbal_pitch_deg() -> float:
        return round(plant.gimbal_pitch_deg, 2)

    @drone.property(evidence="reported", description="Active flight controller mode.")
    def flight_mode() -> str:
        return plant.flight_mode

    @drone.property(evidence="reported", description="Whether propulsion motors are currently armed.")
    def armed() -> bool:
        return plant.armed

    @drone.property(evidence="reported", description="True when post-stop lockout requires explicit rearm.")
    def stop_latched() -> bool:
        return drone.is_stop_latched or rt.is_stop_locked(device_id)

    # ------------------------------------------------------------------ System-2 Mission Actions

    @drone.action(
        effect="hazardous",
        idempotency="idempotent",
        requires_lease=True,
        resources=[device_id, f"{device_id}/flight_controller"],
        completion_evidence="measured",
        max_duration_ms=5000,
        requires_fresh={"battery_pct": 2000},
        verified_by=["armed"],
        output={"armed": bool, "flight_mode": str},
        description="Arm propulsion motors after verifying battery >= 20% and clear lockout.",
    )
    async def arm(ctx: Any) -> dict[str, Any]:
        if plant.battery_pct < 20.0:
            raise BhmsError("PRECONDITION_FAILED", f"battery {plant.battery_pct:.1f}% below 20% arming floor",
                            may_have_acted=False)
        plant.armed = True
        plant.flight_mode = "ARMED"
        await ctx.verify("armed", lambda v: v is True)
        return {"armed": plant.armed, "flight_mode": plant.flight_mode}

    @drone.action(
        effect="hazardous",
        idempotency="absolute",
        requires_lease=True,
        resources=[device_id, f"{device_id}/flight_controller"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=15_000,
        requires_fresh={"battery_pct": 2000},
        verified_by=["altitude_m"],
        output={"altitude_m": "m", "flight_mode": str},
        description="Take off vertically to target hover altitude (0.5..30 m AGL).",
    )
    async def takeoff(ctx: Any, altitude_m: Range(0.5, 30.0, unit="m") = 2.0) -> dict[str, Any]:
        if plant.battery_pct < 20.0:
            raise BhmsError("PRECONDITION_FAILED", f"battery {plant.battery_pct:.1f}% too low for takeoff",
                            may_have_acted=False)
        plant.armed = True
        plant.flight_mode = "HOVER"
        steps = 10
        start_z = plant.z_m
        for i in range(1, steps + 1):
            if ctx.cancelled.is_set():
                plant.flight_mode = "HOVER"
                raise asyncio.CancelledError("takeoff cancelled; holding altitude")
            plant.z_m = start_z + (altitude_m - start_z) * (i / steps)
            await ctx.progress(i / steps)
            await asyncio.sleep(0.005)
        await ctx.verify("altitude_m", lambda z: abs(z - altitude_m) < 0.25)
        return {"altitude_m": round(plant.z_m, 3), "flight_mode": plant.flight_mode}

    @drone.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=[device_id, f"{device_id}/flight_controller"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=30_000,
        requires_fresh={"battery_pct": 5000},
        verified_by=["position_m"],
        output={"x": "m", "y": "m", "z": "m"},
        description="Fly smoothly to a 3D waypoint inside the 50 m geofence cylinder.",
    )
    async def goto_waypoint(
        ctx: Any,
        x_m: Range(-50.0, 50.0, unit="m"),
        y_m: Range(-50.0, 50.0, unit="m"),
        z_m: Range(0.5, 30.0, unit="m"),
        speed_ms: Range(0.5, 8.0, unit="m/s") = 3.0,
    ) -> dict[str, Any]:
        if not plant.armed or plant.z_m < 0.2:
            raise BhmsError("PRECONDITION_FAILED", "drone must be airborne before goto_waypoint", may_have_acted=False)
        if math.hypot(x_m, y_m) > plant.geofence_radius_m:
            raise BhmsError("OUT_OF_RANGE", f"waypoint ({x_m}, {y_m}) exceeds {plant.geofence_radius_m} m geofence radius",
                            field="arguments", may_have_acted=False)
        sx, sy, sz = plant.x_m, plant.y_m, plant.z_m
        for i in range(1, 11):
            if ctx.cancelled.is_set():
                plant.flight_mode = "HOVER"
                raise asyncio.CancelledError("waypoint cancelled; hovering")
            t = i / 10.0
            plant.x_m = sx + (x_m - sx) * t
            plant.y_m = sy + (y_m - sy) * t
            plant.z_m = sz + (z_m - sz) * t
            await ctx.progress(t)
            await asyncio.sleep(0.005)
        plant.flight_mode = "HOVER"
        await ctx.verify("position_m", lambda p: math.dist((p["x"], p["y"], p["z"]), (x_m, y_m, z_m)) < 0.25)
        return {"x": round(plant.x_m, 3), "y": round(plant.y_m, 3), "z": round(plant.z_m, 3)}

    @drone.action(
        effect="reversible",
        idempotency="idempotent",
        requires_lease=True,
        resources=[device_id, f"{device_id}/flight_controller"],
        completion_evidence="measured",
        max_duration_ms=20_000,
        verified_by=["altitude_m", "armed"],
        output={"altitude_m": "m", "armed": bool},
        description="Descend vertically and disarm motors upon touchdown.",
    )
    async def land(ctx: Any) -> dict[str, Any]:
        plant.flight_mode = "LANDING"
        plant.z_m = 0.0
        plant.vx_ms = plant.vy_ms = plant.vz_ms = 0.0
        plant.armed = False
        plant.flight_mode = "IDLE"
        await ctx.verify("altitude_m", lambda z: z <= 0.05)
        await ctx.verify("armed", lambda a: a is False)
        return {"altitude_m": 0.0, "armed": False}

    @drone.action(
        effect="reversible",
        idempotency="idempotent",
        requires_lease=False,
        resources=[device_id, f"{device_id}/flight_controller"],
        completion_evidence="measured",
        max_duration_ms=30_000,
        output={"x": "m", "y": "m", "z": "m", "armed": bool},
        description="Return to home (0, 0, 0) and land safely.",
    )
    async def return_to_launch(ctx: Any) -> dict[str, Any]:
        plant.flight_mode = "RTL"
        plant.x_m = plant.y_m = plant.z_m = 0.0
        plant.vx_ms = plant.vy_ms = plant.vz_ms = 0.0
        plant.armed = False
        plant.flight_mode = "IDLE"
        return {"x": 0.0, "y": 0.0, "z": 0.0, "armed": False}

    @drone.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=False,
        resources=[f"{device_id}/gimbal"],
        completion_evidence="measured",
        max_duration_ms=3000,
        verified_by=["gimbal_pitch_deg"],
        output={"gimbal_pitch_deg": "deg"},
        description="Set inspection camera gimbal pitch angle (-90 deg nadir to +30 deg).",
    )
    async def set_gimbal_pitch(ctx: Any, pitch_deg: Range(-90.0, 30.0, unit="deg")) -> dict[str, Any]:
        plant.gimbal_pitch_deg = float(pitch_deg)
        await ctx.verify("gimbal_pitch_deg", lambda g: abs(g - pitch_deg) < 0.5)
        return {"gimbal_pitch_deg": round(plant.gimbal_pitch_deg, 2)}

    @drone.action(
        effect="reversible",
        idempotency="idempotent",
        requires_lease=False,
        resources=[device_id],
        completion_evidence="reported",
        max_duration_ms=2000,
        output={"rearmed": bool, "stop_latched": bool},
        description="Clear post-stop safety lockout after physical inspection confirms clear propellers.",
    )
    async def rearm(ctx: Any, confirm_safe: bool) -> dict[str, Any]:
        if not confirm_safe:
            raise BhmsError("PRECONDITION_FAILED", "confirm_safe must be true to clear post-stop lockout",
                            may_have_acted=False)
        drone.rearm()
        rt.rearm_device(device_id)
        plant.flight_mode = "IDLE"
        return {"rearmed": True, "stop_latched": False}

    @drone.on_hold
    async def _hold_hover(ctx: Any) -> None:
        plant.vx_ms = plant.vy_ms = plant.vz_ms = 0.0
        if plant.armed and plant.z_m > 0.0:
            plant.flight_mode = "HOVER"

    @drone.on_stop(evidence="measured", max_duration_ms=500)
    async def _emergency_stop(ctx: Any) -> None:
        plant.vx_ms = plant.vy_ms = plant.vz_ms = 0.0
        plant.armed = False
        plant.flight_mode = "EMERGENCY_CUT"
        plant.z_m = 0.0

    # ------------------------------------------------------------------ System-1 200 Hz Realtime Extension

    def _cbf_geofence(sp: dict[str, float]) -> tuple[dict[str, float], bool]:
        """Control Barrier Function: prevent velocity commands that would exit geofence or altitude floor/ceiling."""
        clamped = False
        out = dict(sp)
        # Predict 0.25 s ahead in world frame
        yaw_rad = math.radians(plant.yaw_deg)
        vx_b, vy_b, vz_b = out.get("vx", 0.0), out.get("vy", 0.0), out.get("vz", 0.0)
        vx_w = vx_b * math.cos(yaw_rad) - vy_b * math.sin(yaw_rad)
        vy_w = vx_b * math.sin(yaw_rad) + vy_b * math.cos(yaw_rad)
        nx = plant.x_m + vx_w * 0.25
        ny = plant.y_m + vy_w * 0.25
        nz = plant.z_m + vz_b * 0.25
        if math.hypot(nx, ny) > plant.geofence_radius_m:
            # Zero outward radial velocity
            out["vx"] = 0.0
            out["vy"] = 0.0
            clamped = True
        if nz > plant.max_altitude_m and vz_b > 0.0:
            out["vz"] = 0.0
            clamped = True
        if nz < plant.min_altitude_m and vz_b < 0.0:
            out["vz"] = 0.0
            clamped = True
        return out, clamped

    def _on_failsafe(action: str, reason: str) -> None:
        plant.failsafe_count += 1
        plant.last_failsafe_reason = reason
        plant.vx_ms = plant.vy_ms = plant.vz_ms = 0.0
        if action == "hover" and plant.armed and plant.z_m > 0.0:
            plant.flight_mode = "HOVER"
        elif action == "rtl":
            plant.flight_mode = "RTL"
        elif action == "land":
            plant.flight_mode = "LANDING"
        else:
            plant.armed = False
            plant.flight_mode = "EMERGENCY_CUT"

    rt = RealtimeExtension()
    rt.register_channel(
        RealtimeChannelSpec(
            device_id=device_id,
            channel_name="velocity_body",
            rate_hz=rate_hz,
            deadman_ms=deadman_ms,
            pre_arm_duration_ms=pre_arm_duration_ms,
            pre_arm_min_frames=pre_arm_min_frames,
            failsafe_action="hover",
            fields=("vx", "vy", "vz", "yaw_rate"),
            units={"vx": "m/s", "vy": "m/s", "vz": "m/s", "yaw_rate": "deg/s"},
            frame="drone_body",
            clock_domain="monotonic_ns",
            clock_uncertainty_ns=50_000,
            max_chunk_size=64,
            resources=(device_id, f"{device_id}/flight_controller"),
            barrier=SafetyBarrier(
                limits={
                    "vx": (-8.0, 8.0),
                    "vy": (-8.0, 8.0),
                    "vz": (-3.0, 4.0),
                    "yaw_rate": (-90.0, 90.0),
                },
                norm_limits=((("vx", "vy"), 8.0),),
                mode="clamp",
                custom_filter=_cbf_geofence,
            ),
            on_setpoint=lambda sp, _meta: plant.apply_velocity_body(sp),
            on_failsafe=_on_failsafe,
            stop_lockout=True,
        )
    )
    rt.attach(srv)

    # ------------------------------------------------------------------ 6-DOF Spatial Frame Graph

    frames = FramesExtension()
    frames.set_dynamic_transform("world", "drone_body", plant.body_pose_transform)
    frames.set_dynamic_transform("drone_body", "gimbal_cam", plant.gimbal_transform)
    frames.attach(srv)

    # Auto-load companion device.md if present
    here = Path(__file__).resolve().parent
    for cand in (here / "device.md", here.parents[2] / "devices" / device_id / "device.md"):
        if cand.is_file():
            drone.load_device_md(cand)
            break

    drone.report_alive()
    return srv, plant, rt, frames


def main() -> None:
    srv, _, _, _ = build_drone_server()
    srv.run()


if __name__ == "__main__":
    main()
