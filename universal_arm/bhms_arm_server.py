#!/usr/bin/env python3
"""BHMS v0.4 DeviceServer for the TendoBrick v1.4.0 Stress-Hardened Universal Modular Arm (``tendobrick-arm``).

Complete dual-plane System-2 + System-1 + Spatial-Frames + Multimodal-Stream integration
backed by the real MuJoCo 4.1.0 112-device & 12-cascaded-tool physics simulator
(``universal_arm/sim/run_112_devices_mujoco.py``):

* **System 2 (Durable Core Actions):** ``home``, ``move_pose``, ``swap_tool``, ``operate_device``,
  ``run_cascaded_tool`` (hazardous tier, guarded by ISO/TS 15066 ``workshop`` light-curtain interlock),
  ``set_tsa_force`` (``<= 15 N`` collaborative / ``<= 50 N`` guarded workshop), ``set_safety_mode``,
  and ``rearm`` — with exclusive
  leases across ``["tendobrick-arm", "tendobrick-arm/arm", "tendobrick-arm/kdock",
  "tendobrick-arm/tsa"]``, ``operationKey`` idempotency, ``dryRun: true`` preflight,
  ``requiresFresh`` telemetry preconditions, and measured post-condition verification.
* **System 1 (``io.bhms/realtime.v1``):** ``joint_impedance`` channel at **250 Hz** with
  pre-arm warmup (``pre_arm_duration_ms=80``, ``pre_arm_min_frames=5``), deterministic CBF
  ``SafetyBarrier`` (``|j2..j5| <= 110 deg``, reach ``<= 500 mm``, floor clearance ``z >= 55 mm``,
  motor current ``<= 1.0 A``, fragile force ceiling), monotonic deadman watchdog
  (``deadman_ms=150`` -> ``HOLD_WORM_LOCK`` 0.0 W passive self-locking worm hold), and
  VLA action-chunk playback (1..64 steps).
* **Dynamic 6-DOF Spatial Frames (``io.bhms/frames.v1``):** Live kinematic chain
  ``world -> base_pedestal -> carousel_j1 -> shoulder_j2 -> elbow_j3 -> wrist_j45 ->
  kdock_flange -> active_tool_tcp -> cascaded_tool_tip``.
* **Live Wrist Camera Stream (``streams/open`` + ``streams/pull``):** Continuous valid JPEG
  frames rendered via Pillow with live TCP/K-DOCK/INA219 HUD telemetry and ``ClockMonitor``
  timestamps.
* **IEC 60204-1 Stop Cat-0 Emergency ``stop``:** Cuts ``vm_motor_v`` to ``0.0 V``, drops motor
  current to ``0.0 A`` with 0 W passive worm hold (``passive_sag_mm <= 0.50``), cancels
  operations and RT channels, revokes leases, and latches ``stop_latched = True`` until
  explicit ``rearm(confirm_safe=True)``.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import contextlib
import io
import math
import multiprocessing
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

# Wire universal_arm/sim onto sys.path before importing the MuJoCo 4.1.0 simulator
_THIS_DIR = Path(__file__).resolve().parent
_SIM_DIR = _THIS_DIR / "sim"
if str(_SIM_DIR) not in sys.path:
    sys.path.insert(0, str(_SIM_DIR))

import device_zoo_112 as dz  # noqa: E402
import run_112_devices_mujoco as sim112  # noqa: E402

from bhms import DeviceServer, OneOf, Range  # noqa: E402
from bhms.extensions.frames import FramesExtension  # noqa: E402
from bhms.extensions.realtime import RealtimeChannelSpec, RealtimeExtension, SafetyBarrier  # noqa: E402
from bhms.protocol.errors import BhmsError  # noqa: E402
from bhms.runtime.clock import ClockMonitor  # noqa: E402
from bhms.server.context import Canceled, DeviceFault  # noqa: E402

# =============================================================================
# CANONICAL TENDOBRICK v1.4.0 CONSTANTS & DEVICE CATALOG
# =============================================================================

ALL_112_DEVICE_IDS: tuple[str, ...] = tuple(d.device_id for d in dz.DEVICES)
CASCADED_12_DEVICE_IDS: tuple[str, ...] = tuple(
    d.device_id for d in dz.DEVICES if d.domain == "cascaded_tools"
)
ADAPTER_IDS: tuple[str, ...] = ("T1", "T2", "T3", "T4", "T5", "NONE")
SAFETY_MODES: tuple[str, ...] = ("collaborative", "workshop")
COLLABORATIVE_TSA_MAX_N: float = 15.0
WORKSHOP_TSA_MAX_N: float = 50.0
COLLABORATIVE_TCP_SPEED_M_S: float = 0.25
WORKSHOP_TCP_SPEED_M_S: float = 0.65

HOME_JOINTS_DEG: tuple[float, float, float, float, float, float] = (0.0, 45.0, -90.0, 45.0, 0.0, 0.0)
Z_CAROUSEL_M: float = 0.060
Z_SHOULDER_REL_M: float = 0.115  # 0.060 + 0.115 = 0.175 m = Z_SH_M
L1_M: float = sim112.L1_M        # 0.205 m
L2_M: float = sim112.L2_M        # 0.205 m
L3_M: float = sim112.L3_M        # 0.090 m
REACH_LIMIT_M: float = 0.500
MIN_FLOOR_Z_M: float = 0.055

# Physical tip offsets (in active_tool_tcp frame, meters) for all 12 cascaded tools
CASCADED_TOOL_TIP_OFFSETS_M: dict[str, tuple[float, float, float]] = {
    "cas_nail_gun_into_machine_frame": (0.145, 0.0, -0.025),
    "cas_cordless_drill_drive_screw": (0.130, 0.0, 0.0),
    "cas_micropipette_aspirate_dispense": (0.0, 0.0, -0.145),
    "cas_adjustable_wrench_hex_nut": (0.155, 0.0, 0.0),
    "cas_multimeter_probe_pcb": (0.115, 0.0, -0.020),
    "cas_medical_syringe_vial_inject": (0.0, 0.0, -0.110),
    "cas_soldering_iron_pcb_joint": (0.140, 0.0, -0.015),
    "cas_vernier_caliper_measure_part": (0.085, 0.0, -0.035),
    "cas_trigger_spray_bottle_clean": (0.120, 0.0, 0.030),
    "cas_torque_screwdriver_trimpot": (0.110, 0.0, 0.0),
    "cas_heat_gun_shrink_tubing": (0.135, 0.0, 0.0),
    "cas_staple_gun_fasten_tag": (0.115, 0.0, -0.020),
}

# Precomputed deterministic seeds per device matching run_112_devices_mujoco.py
DEVICE_SEEDS: dict[str, int] = {d.device_id: 1000 + i for i, d in enumerate(dz.DEVICES)}


# =============================================================================
# QUATERNION & KINEMATIC HELPERS (EXACT MATCH TO run_112_devices_mujoco.py)
# =============================================================================

def _quat_mul(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def _quat_axis_angle(axis: tuple[float, float, float], rad: float) -> tuple[float, float, float, float]:
    half = 0.5 * rad
    s = math.sin(half)
    return (axis[0] * s, axis[1] * s, axis[2] * s, math.cos(half))


def _quat_z(rad: float) -> tuple[float, float, float, float]:
    return _quat_axis_angle((0.0, 0.0, 1.0), rad)


def _quat_ny(rad: float) -> tuple[float, float, float, float]:
    """Quaternion matching ``sim112._rot_ny(rad)`` (rotation about -Y)."""
    return _quat_axis_angle((0.0, -1.0, 0.0), rad)


def _quat_x(rad: float) -> tuple[float, float, float, float]:
    return _quat_axis_angle((1.0, 0.0, 0.0), rad)


def _adapter_tcp_offset_m(adapter_id: str) -> float:
    if adapter_id in sim112.ADAPTER_SPECS:
        return float(sim112.ADAPTER_SPECS[adapter_id]["tcp_offset_m"])
    return 0.0


# =============================================================================
# TOP-LEVEL PROCESS POOL WORKER FUNCTIONS (PICKLABLE FOR SPAWN CONTEXT)
# =============================================================================

def _sim_device_worker(device_id: str, seed: int) -> dict[str, Any]:
    """Run one isolated real MuJoCo 4.1.0 device simulation in a dedicated worker process."""
    return sim112.simulate_single_device(device_id, seed)


def _maxwell_dock_sync(adapter_id: str, seed: int) -> dict[str, Any]:
    """Run real MuJoCo 4.1.0 6-contact Maxwell seating + 24-bin E24 R_id ADC decode."""
    spec = sim112.load_spec(sim112.SPEC_PATH)
    maxwell = sim112._run_maxwell_single_dock_physics(spec, seed=seed)
    rng = np.random.default_rng(seed + 17)
    rid = sim112.decode_kdock_rid_adc(adapter_id, spec, rng)
    return {"maxwell": maxwell, "rid": rid}


# =============================================================================
# TENDOBRICK v1.4.0 LIVE PLANT MODEL
# =============================================================================

@dataclass
class TendoBrickPlant:
    """Live telemetry, kinematic state, ISO/TS 15066 safety limits, and HUD renderer for TendoBrick v1.4.0."""

    q_rad: np.ndarray = field(
        default_factory=lambda: np.array([math.radians(a) for a in HOME_JOINTS_DEG], dtype=float)
    )
    safety_mode: str = "collaborative"  # ISO/TS 15066 safe default: "collaborative" | "workshop"
    light_curtain_interlock_ok: bool = False  # Optical light curtain NC series interlock with Cat-0 SW1->K1
    active_adapter: str = "T1"
    kdock_rid_v: float = 0.1869  # Nominal T1 Bin 1 (1.2 kOhm + 120 Ohm R_ON w/ 22 kOhm pull-up @ 3.3 V)
    kdock_rid_bin: int = 1
    kdock_seated: bool = True
    kdock_contacts: int = 6
    kdock_seating_err_um: float = 4.2
    active_cascaded_tool: str = ""
    vm_motor_v: float = 11.8
    tsa_force_n: float = 0.0
    tcp_force_n: float = 0.0
    bus_current_a: float = 0.08
    peak_motor_current_a: float = 0.08
    passive_sag_mm: float = 0.0
    arm_mode: str = "IDLE"  # IDLE | MOVING | OPERATING | RT_IMPEDANCE | HOLD_WORM_LOCK | ESTOPPED
    last_device_id: str = ""
    last_device_passed: bool = False
    last_precision_err: float = 0.0
    last_precision_unit: str = "rad"
    last_sim_steps: int = 0
    fragile_force_limit_n: float = 50.0
    failsafe_count: int = 0
    last_failsafe_reason: str = ""
    rt_setpoints_applied: int = 0
    stop_count: int = 0
    camera_frame_seq: int = 0
    _last_rt_mono: float = field(default_factory=time.monotonic)
    _swap_counter: int = 0

    def tcp_offset_m(self) -> float:
        return _adapter_tcp_offset_m(self.active_adapter)

    def joint_angles_deg_dict(self) -> dict[str, float]:
        return {
            f"j{i + 1}": round(math.degrees(float(self.q_rad[i])), 3)
            for i in range(6)
        }

    def tcp_pose_mm_dict(self) -> dict[str, float]:
        l_tcp = L3_M + self.tcp_offset_m()
        _, _, p_tcp, a_x = sim112.fk_arm_joints_xyz(self.q_rad, l_tcp)
        pitch_deg = math.degrees(math.asin(max(-1.0, min(1.0, float(a_x[2])))))
        yaw_deg = math.degrees(math.atan2(float(a_x[1]), float(a_x[0])))
        roll_deg = math.degrees(float(self.q_rad[5]))
        return {
            "x": round(float(p_tcp[0]) * 1000.0, 3),
            "y": round(float(p_tcp[1]) * 1000.0, 3),
            "z": round(float(p_tcp[2]) * 1000.0, 3),
            "roll": round(roll_deg, 2),
            "pitch": round(pitch_deg, 2),
            "yaw": round(yaw_deg, 2),
        }

    # --- Dynamic 6-DOF Frame Providers (world -> ... -> cascaded_tool_tip) ---

    def tf_base_to_carousel(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        return (0.0, 0.0, Z_CAROUSEL_M), _quat_z(float(self.q_rad[0]))

    def tf_carousel_to_shoulder(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        return (0.0, 0.0, Z_SHOULDER_REL_M), _quat_ny(float(self.q_rad[1]))

    def tf_shoulder_to_elbow(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        return (L1_M, 0.0, 0.0), _quat_ny(float(self.q_rad[2]))

    def tf_elbow_to_wrist(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        q45 = _quat_mul(_quat_ny(float(self.q_rad[3])), _quat_z(float(self.q_rad[4])))
        return (L2_M, 0.0, 0.0), q45

    def tf_wrist_to_kdock(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        return (L3_M, 0.0, 0.0), _quat_x(float(self.q_rad[5]))

    def tf_kdock_to_tcp(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        return (self.tcp_offset_m(), 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)

    def tf_tcp_to_cascaded_tip(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        off = CASCADED_TOOL_TIP_OFFSETS_M.get(self.active_cascaded_tool, (0.0, 0.0, 0.0))
        return off, (0.0, 0.0, 0.0, 1.0)

    # --- Realtime 250 Hz Setpoint Application ---

    def apply_rt_setpoint(self, sp: dict[str, float]) -> None:
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._last_rt_mono))
        self._last_rt_mono = now
        if self.vm_motor_v < 6.0 or self.arm_mode == "ESTOPPED":
            return
        self.arm_mode = "RT_IMPEDANCE"
        q_target = np.array(
            [
                math.radians(sp.get("j1_deg", math.degrees(float(self.q_rad[0])))),
                math.radians(sp.get("j2_deg", math.degrees(float(self.q_rad[1])))),
                math.radians(sp.get("j3_deg", math.degrees(float(self.q_rad[2])))),
                math.radians(sp.get("j4_deg", math.degrees(float(self.q_rad[3])))),
                math.radians(sp.get("j5_deg", math.degrees(float(self.q_rad[4])))),
                math.radians(sp.get("j6_deg", math.degrees(float(self.q_rad[5])))),
            ],
            dtype=float,
        )
        # First-order physical worm tracking step with realistic slew
        alpha = min(1.0, dt * 25.0)
        dq = q_target - self.q_rad
        self.q_rad = self.q_rad + alpha * dq
        # Estimate bus current strictly bounded <= 1.0 A by CBF
        max_rate = float(np.max(np.abs(dq)) / max(dt, 0.004))
        est_i = min(1.0, 0.08 + 0.12 * max_rate)
        self.peak_motor_current_a = round(est_i, 4)
        self.bus_current_a = round(est_i, 4)
        f_lim = float(sp.get("force_limit_n", 0.0))
        if f_lim > 0.0:
            self.tcp_force_n = round(min(self.tcp_force_n, f_lim), 3)
        self.passive_sag_mm = 0.0
        self.rt_setpoints_applied += 1

    # --- Wrist Camera Live JPEG Frame Renderer ---

    def render_wrist_camera_jpeg(self, width: int = 320, height: int = 240) -> bytes:
        """Render a valid Pillow JPEG wrist-camera frame with live TendoBrick telemetry HUD."""
        self.camera_frame_seq += 1
        estop = self.arm_mode == "ESTOPPED" or self.vm_motor_v < 1.0
        bg = (36, 14, 16) if estop else (14, 22, 30)
        img = Image.new("RGB", (width, height), bg)
        draw = ImageDraw.Draw(img)

        # Simulated optical reticle & workspace grid
        cx, cy = width // 2, height // 2 + 10
        grid_col = (60, 28, 30) if estop else (26, 46, 62)
        for gx in range(0, width, 32):
            draw.line([(gx, 30), (gx, height - 24)], fill=grid_col, width=1)
        for gy in range(30, height - 24, 32):
            draw.line([(0, gy), (width, gy)], fill=grid_col, width=1)

        # Adapter target ring color
        adp_colors = {
            "T1": (46, 174, 108),
            "T2": (38, 184, 217),
            "T3": (235, 148, 36),
            "T4": (140, 152, 176),
            "T5": (199, 92, 189),
            "NONE": (120, 120, 120),
        }
        ring_col = (230, 50, 50) if estop else adp_colors.get(self.active_adapter, (90, 200, 140))
        r = 42 if not self.active_cascaded_tool else 54
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=ring_col, width=2)
        draw.line([(cx - 14, cy), (cx + 14, cy)], fill=ring_col, width=1)
        draw.line([(cx, cy - 14), (cx, cy + 14)], fill=ring_col, width=1)

        # Top status bar
        bar_col = (155, 24, 24) if estop else (22, 54, 80)
        draw.rectangle((0, 0, width, 26), fill=bar_col)
        draw.text(
            (6, 7),
            f"TENDOBRICK v1.4.0 | {self.arm_mode} | {self.safety_mode[:6].upper()} | #{self.camera_frame_seq:05d}",
            fill=(245, 248, 250),
        )

        # Telemetry HUD lines
        pose = self.tcp_pose_mm_dict()
        draw.text(
            (8, 34),
            f"K-DOCK: {self.active_adapter} (R_id={self.kdock_rid_v:.4f}V, {self.kdock_contacts}/6)",
            fill=(210, 240, 255),
        )
        draw.text(
            (8, 50),
            f"TCP: ({pose['x']:.1f}, {pose['y']:.1f}, {pose['z']:.1f}) mm",
            fill=(200, 235, 220),
        )
        draw.text(
            (8, 66),
            f"VM: {self.vm_motor_v:.1f}V | I: {self.bus_current_a:.3f}A | TSA: {self.tsa_force_n:.1f}N",
            fill=(235, 225, 175),
        )
        if self.active_cascaded_tool:
            draw.text(
                (8, height - 42),
                f"CASCADED: {self.active_cascaded_tool[:34]}",
                fill=(255, 195, 90),
            )
        if self.last_device_id:
            status_tag = "PASS" if self.last_device_passed else "FAIL"
            draw.text(
                (8, height - 20),
                f"LAST: {self.last_device_id[:28]} [{status_tag}]",
                fill=(130, 240, 150) if self.last_device_passed else (255, 120, 120),
            )
        else:
            draw.text((8, height - 20), "READY | 112-DEVICE MUJOCO 4.1.0", fill=(150, 200, 220))

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82)
        return buf.getvalue()


# =============================================================================
# SHARED WORKER POOL FACTORY
# =============================================================================

def create_sim_pool(max_workers: int | None = None) -> concurrent.futures.ProcessPoolExecutor:
    """Create a deadlock-free ``spawn`` ProcessPoolExecutor for isolated MuJoCo 4.1.0 runs."""
    workers = max_workers or min(8, os.cpu_count() or 4)
    return concurrent.futures.ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
    )


# =============================================================================
# BHMS v0.4 SERVER BUILDER
# =============================================================================

_UNSET = object()


def build_tendobrick_server(
    *,
    name: str = "tendobrick-arm-server",
    device_id: str = "tendobrick-arm",
    state_dir: str | Path | None = None,
    store: Any = _UNSET,
    policy: Any = None,
    token: str | None = None,
    sim_executor: concurrent.futures.Executor | None = None,
    sim_workers: int = 4,
    pre_arm_duration_ms: int = 80,
    pre_arm_min_frames: int = 5,
    deadman_ms: int = 150,
    rate_hz: float = 250.0,
    camera_fps: float = 10.0,
    safety_mode: str = "collaborative",
    light_curtain_interlock_ok: bool = False,
) -> tuple[DeviceServer, TendoBrickPlant, RealtimeExtension, FramesExtension]:
    """Construct a complete BHMS v0.4 TendoBrick v1.4.0 Universal Modular Arm server."""

    if safety_mode not in SAFETY_MODES:
        raise ValueError(f"safety_mode must be one of {SAFETY_MODES}, got {safety_mode!r}")
    if safety_mode == "workshop" and not light_curtain_interlock_ok:
        raise ValueError("ISO/TS 15066 workshop mode requires light_curtain_interlock_ok=True")

    srv_kwargs: dict[str, Any] = {
        "version": "0.4.0",
        "title": "BHMS TendoBrick v1.4.0 Stress-Hardened Universal Modular Arm Server",
        "instructions": (
            "Operate tendobrick-arm safely: read vm_motor_v, safety_mode, light_curtain_interlock_ok, "
            "active_adapter, kdock_rid_v, and stop_latched first; acquire leases on required resources; "
            "default ISO/TS 15066 collaborative mode caps TSA <= 15 N and TCP <= 0.25 m/s; call "
            "set_safety_mode(mode='workshop', interlock_confirmed=true) only inside a light-curtain-guarded cell "
            "before set_tsa_force > 15 N or hazardous run_cascaded_tool (preflight with dryRun: true); "
            "use io.bhms/realtime.v1 joint_impedance at 250 Hz for continuous control; and invoke rearm(confirm_safe=true) "
            "after any IEC Cat-0 stop."
        ),
        "include_clock_meta": True,
        "max_wait_ms": 90_000,
    }
    if state_dir is not None:
        srv_kwargs["state_dir"] = state_dir
    if store is not _UNSET:
        srv_kwargs["store"] = store
    elif state_dir is None:
        srv_kwargs["store"] = None
    if policy is not None:
        srv_kwargs["policy"] = policy
    if token is not None:
        srv_kwargs["token"] = token

    srv = DeviceServer(name, **srv_kwargs)
    plant = TendoBrickPlant(
        safety_mode=safety_mode,
        light_curtain_interlock_ok=bool(light_curtain_interlock_ok),
    )
    clock_mon = ClockMonitor()
    owns_pool = sim_executor is None
    pool_ref: list[concurrent.futures.Executor | None] = [sim_executor]

    def _get_sim_pool() -> concurrent.futures.Executor:
        if pool_ref[0] is None:
            pool_ref[0] = create_sim_pool(sim_workers)
        return pool_ref[0]

    arm = srv.device(
        device_id,
        name="TendoBrick v1.4.0 Stress-Hardened Universal Modular Arm",
        description=(
            "6-DOF tendon-driven self-locking modular universal manipulation arm (500 mm reach, 500 g desktop / "
            "3 kg 2x-parallel industrial, zero-Bowden local L3 J6 <50 nm microscope focus, passive Maxwell K-DOCK "
            "auto-tool-changer T1-T5, forearm P2 TSA booster 5-50 N, ISO/TS 15066 collaborative/workshop profiles, "
            "IEC Cat-0 0 W worm hold) backed by live MuJoCo 4.1.0 physics across all 112 real-world devices and "
            "12 cascaded tools."
        ),
        capabilities=[
            "bhms.arm.6dof",
            "bhms.motion.6dof",
            "bhms.tool.atc",
            "bhms.realtime.impedance",
            "bhms.vision.camera",
        ],
        tags=["arm", "6dof", "tendobrick", "kdock", "mujoco", "realtime", "250hz", "112-devices"],
        resources=[device_id, f"{device_id}/arm", f"{device_id}/kdock", f"{device_id}/tsa"],
        on_disconnect="stop",
        stop_lockout=True,
        safety_summary=(
            "IEC 60204-1 Stop Cat-0 immediately cuts vm_motor_v to 0.0 V, holds 0.0 W passive self-locking worm "
            "pose (<=0.50 mm sag), halts active actions and 250 Hz RT channels, revokes leases, and latches "
            "stop_latched=true until explicit rearm(confirm_safe=true)."
        ),
    )

    # Declare live wrist camera JPEG source stream
    arm.stream(
        "wrist_camera",
        media_type="image/jpeg",
        direction="source",
        description="Live wrist-mounted inspection camera JPEG feed (320x240) with TCP/K-DOCK telemetry overlay.",
    )

    # ------------------------------------------------------------------ Telemetry Properties

    @arm.property(evidence="measured", description="Currently docked K-DOCK adapter ID (T1..T5 or NONE).")
    def active_adapter() -> str:
        return plant.active_adapter

    @arm.property(
        unit="V",
        evidence="measured",
        description="K-DOCK Pin 3 R_id 12-bit ADC1 voltage ([0.1675..2.3860 V] docked, 3.30 V undocked).",
    )
    def kdock_rid_v() -> float:
        return round(plant.kdock_rid_v, 4)

    @arm.property(evidence="measured", description="True when all 6 Maxwell 3-ball / 6-pin V-groove contacts are seated.")
    def kdock_seated() -> bool:
        return plant.kdock_seated

    @arm.property(
        unit="V",
        evidence="measured",
        description="Post-relay motor supply rail VM_MOTOR measured via GPIO34 ESTOP_SENSE (11.8 V nominal, 0.0 V Cat-0 E-stop).",
    )
    def vm_motor_v() -> float:
        return round(plant.vm_motor_v, 3)

    @arm.property(unit="N", evidence="measured", description="Forearm P2 Twisted-String Actuator booster force (0..50 N).")
    def tsa_force_n() -> float:
        return round(plant.tsa_force_n, 3)

    @arm.property(unit="N", evidence="measured", description="Measured TCP contact/coupling force.")
    def tcp_force_n() -> float:
        return round(plant.tcp_force_n, 3)

    @arm.property(unit="A", evidence="measured", description="Peak high-side INA219 motor bus rail current.")
    def bus_current_a() -> float:
        return round(plant.bus_current_a, 4)

    @arm.property(
        unit="mm",
        evidence="measured",
        description="Passive gravity-seated self-locking worm sag under 0 W hold (<=0.50 mm spec).",
    )
    def passive_sag_mm() -> float:
        return round(plant.passive_sag_mm, 4)

    @arm.property(
        evidence="measured",
        schema={"j1": "deg", "j2": "deg", "j3": "deg", "j4": "deg", "j5": "deg", "j6": "deg"},
        description="12-bit AS5600 direct output-shaft joint angles J1..J6 in degrees.",
    )
    def joint_angles_deg() -> dict[str, float]:
        return plant.joint_angles_deg_dict()

    @arm.property(
        evidence="measured",
        schema={"x": "mm", "y": "mm", "z": "mm", "roll": "deg", "pitch": "deg", "yaw": "deg"},
        description="Active tool TCP 6-DOF pose in world frame (position mm, Euler deg).",
    )
    def tcp_pose_mm() -> dict[str, float]:
        return plant.tcp_pose_mm_dict()

    @arm.property(evidence="reported", description="Current controller mode (IDLE|MOVING|OPERATING|RT_IMPEDANCE|HOLD_WORM_LOCK|ESTOPPED).")
    def arm_mode() -> str:
        return plant.arm_mode

    @arm.property(evidence="reported", description="Active held cascaded tool ID (empty string when none held).")
    def active_cascaded_tool() -> str:
        return plant.active_cascaded_tool

    @arm.property(evidence="measured", description="Device ID of the most recently operated target device.")
    def last_device_id() -> str:
        return plant.last_device_id

    @arm.property(evidence="measured", description="True when the most recent MuJoCo 4.1.0 device operation met all pass criteria.")
    def last_device_passed() -> bool:
        return plant.last_device_passed

    @arm.property(
        unit="1",
        evidence="measured",
        description="Final primary precision error of the most recently operated device (in that device's setpoint unit).",
    )
    def last_precision_err() -> float:
        return round(plant.last_precision_err, 6)

    @arm.property(
        evidence="measured",
        description="True when IEC Cat-0 post-stop safety lockout is latched and requires explicit rearm(confirm_safe=true).",
    )
    def stop_latched() -> bool:
        return arm.is_stop_latched or rt.is_stop_locked(device_id) or (plant.vm_motor_v < 1.0)

    @arm.property(
        evidence="measured",
        description=(
            "ISO/TS 15066 operating profile reported/read back from controller safety state: 'collaborative' "
            "(default: <=0.25 m/s TCP, <=15 N TSA, desktop <=500 g) or 'workshop' (<=0.65 m/s TCP, <=50 N TSA, "
            "T4/cascaded tools; requires optical light curtain interlock)."
        ),
    )
    def safety_mode() -> str:
        return plant.safety_mode

    @arm.property(
        evidence="measured",
        description=(
            "True when the optical safety light curtain NC contact wired in series with the IEC Cat-0 E-stop chain "
            "(SW1 -> Light Curtain -> K1) is confirmed closed (required for safety_mode='workshop')."
        ),
    )
    def light_curtain_interlock_ok() -> bool:
        return plant.light_curtain_interlock_ok

    # ------------------------------------------------------------------ Helpers for Device Actions

    def _require_motor_rail() -> None:
        if plant.vm_motor_v < 9.0:
            raise DeviceFault(
                f"VM_MOTOR rail is {plant.vm_motor_v:.2f} V (< 9.0 V); clear Cat-0 E-stop via rearm(confirm_safe=true)",
                code="PRECONDITION_FAILED",
                effect="none",
                proof="VM_MOTOR relay open (< 9.0 V); zero motor command issued",
            )

    def _require_workshop_interlock(action_desc: str) -> None:
        if plant.safety_mode != "workshop" or not plant.light_curtain_interlock_ok:
            raise DeviceFault(
                f"{action_desc} requires safety_mode=='workshop' with light_curtain_interlock_ok==True "
                f"(current safety_mode={plant.safety_mode!r}, light_curtain_interlock_ok={plant.light_curtain_interlock_ok}); "
                "confirm optical light curtain in series with Cat-0 E-stop SW1->K1 and call "
                "set_safety_mode(mode='workshop', interlock_confirmed=true)",
                code="PRECONDITION_FAILED",
                effect="none",
                proof="ISO/TS 15066 collaborative guard blocked unguarded workshop actuation; zero motor command issued",
            )

    async def _perform_kdock_swap(adapter_id: str, ctx: Any) -> dict[str, Any]:
        """Execute real MuJoCo 4.1.0 Maxwell 6-contact docking & 24-bin E24 R_id verification."""
        if adapter_id == "NONE":
            plant.active_adapter = "NONE"
            plant.kdock_rid_v = 3.30
            plant.kdock_rid_bin = 0
            plant.kdock_seated = False
            plant.kdock_contacts = 0
            plant.kdock_seating_err_um = 0.0
            plant.active_cascaded_tool = ""
            plant.fragile_force_limit_n = 50.0
            return {
                "active_adapter": "NONE",
                "adapter_full_id": "NONE",
                "kdock_seated": False,
                "maxwell_contacts": 0,
                "seating_xy_error_um": 0.0,
                "kdock_rid_bin": 0,
                "kdock_rid_v": 3.30,
                "passive_mode_confirmed": False,
            }

        plant._swap_counter += 1
        seed = 9200 + plant._swap_counter
        res = await asyncio.to_thread(_maxwell_dock_sync, adapter_id, seed)
        if ctx.cancelled.is_set():
            raise Canceled(effect="unverified", detail="swap_tool cancelled during K-DOCK seating")

        maxwell = res["maxwell"]
        rid = res["rid"]
        if not maxwell["maxwell_ok"] or not rid["bin_match_ok"]:
            raise DeviceFault(
                f"K-DOCK swap to {adapter_id} failed verification: maxwell={maxwell}, rid={rid}",
                partial="adapter seating incomplete",
            )
        rid_v = float(rid["rid_voltage_V"])
        if not (0.1675 <= rid_v <= 2.3860):
            raise DeviceFault(
                f"K-DOCK R_id voltage {rid_v:.4f} V out of verified 24-bin band [0.1675..2.3860 V]",
                partial="R_id out of range",
            )

        plant.active_adapter = adapter_id
        plant.kdock_rid_v = rid_v
        plant.kdock_rid_bin = int(rid["decoded_bin"])
        plant.kdock_seated = True
        plant.kdock_contacts = int(maxwell["contacts_min"])
        plant.kdock_seating_err_um = float(maxwell["seating_xy_error_um"])
        plant.active_cascaded_tool = ""
        plant.fragile_force_limit_n = 5.0 if adapter_id == "T2" else 50.0
        return {
            "active_adapter": adapter_id,
            "adapter_full_id": str(sim112.ADAPTER_SPECS[adapter_id]["full_id"]),
            "kdock_seated": True,
            "maxwell_contacts": int(maxwell["contacts_min"]),
            "seating_xy_error_um": round(float(maxwell["seating_xy_error_um"]), 3),
            "kdock_rid_bin": int(rid["decoded_bin"]),
            "kdock_rid_v": round(rid_v, 4),
            "passive_mode_confirmed": bool(rid["passive_mode_confirmed"]),
        }

    def _update_pose_for_device(dev: dz.DeviceSpec) -> None:
        p_tgt = np.array(dev.target_pos_xyz_m, dtype=float)
        l_tcp = L3_M + _adapter_tcp_offset_m(dev.required_adapter)
        r_xy = math.hypot(float(p_tgt[0]), float(p_tgt[1]))
        pref = np.array([p_tgt[0] / r_xy, p_tgt[1] / r_xy, 0.0], dtype=float) if r_xy > 1e-4 else np.array([1.0, 0.0, 0.0])
        q_sol = sim112.solve_position_ik_flexible(p_tgt, l_tcp, preferred_axis=pref, q_ref=plant.q_rad)
        if q_sol is not None:
            plant.q_rad = q_sol

    async def _execute_mujoco_device(
        ctx: Any,
        device_target_id: str,
        *,
        is_cascaded_action: bool,
    ) -> dict[str, Any]:
        _require_motor_rail()
        dev = dz.DEVICES_BY_ID[device_target_id]
        if is_cascaded_action and dev.domain != "cascaded_tools":
            raise DeviceFault(
                f"{device_target_id} is in domain {dev.domain!r}, not 'cascaded_tools'",
                code="INVALID_ARGUMENT",
                effect="none",
                proof="device domain rejected before actuation",
            )
        if is_cascaded_action:
            _require_workshop_interlock(f"run_cascaded_tool({device_target_id})")

        await ctx.running()
        plant.arm_mode = "OPERATING"
        try:
            # Auto-swap K-DOCK adapter if needed
            if plant.active_adapter != dev.required_adapter:
                await ctx.progress(0.15)
                await _perform_kdock_swap(dev.required_adapter, ctx)

            if dev.domain == "cascaded_tools":
                plant.active_cascaded_tool = dev.device_id
            else:
                plant.active_cascaded_tool = ""

            if dev.mechanism_type == "rotary_fine_optical" or dev.max_safe_contact_force_n <= 5.0:
                plant.fragile_force_limit_n = float(dev.max_safe_contact_force_n)
            else:
                plant.fragile_force_limit_n = 50.0

            await ctx.progress(0.30)
            loop = asyncio.get_running_loop()
            seed = DEVICE_SEEDS.get(dev.device_id, 1000)
            res = await loop.run_in_executor(_get_sim_pool(), _sim_device_worker, dev.device_id, seed)

            if ctx.cancelled.is_set():
                plant.arm_mode = "HOLD_WORM_LOCK"
                plant.bus_current_a = 0.0
                raise Canceled(effect="unverified", detail=f"{dev.device_id} cancelled during MuJoCo execution")

            await ctx.progress(0.90)

            # Update live measured state from real MuJoCo 4.1.0 telemetry
            _update_pose_for_device(dev)
            plant.active_adapter = dev.required_adapter
            plant.kdock_rid_v = float(res.get("kdock_rid_voltage_V", plant.kdock_rid_v))
            plant.kdock_rid_bin = int(res.get("kdock_rid_bin", plant.kdock_rid_bin))
            plant.kdock_seated = bool(res.get("kdock_swap_ok", True))
            plant.tcp_force_n = round(float(res.get("peak_contact_force_n", 0.0)), 3)
            plant.tsa_force_n = round(float(res.get("peak_tsa_force_n", 0.0)), 3)
            motor_i = res.get("peak_motor_currents_A") or {}
            ina_i = res.get("peak_ina219_bus_A") or {}
            peak_mot_a = round(max([float(v) for v in motor_i.values()] or [0.0]), 4)
            peak_bus_a = round(max([float(v) for v in ina_i.values()] or [peak_mot_a]), 4)
            plant.peak_motor_current_a = peak_mot_a
            plant.bus_current_a = peak_bus_a
            plant.last_device_id = dev.device_id
            plant.last_device_passed = bool(res.get("passed", False))
            plant.last_precision_err = round(float(res.get("primary_error", 0.0)), 6)
            plant.last_precision_unit = str(res.get("setpoint_unit", dev.setpoint_unit))
            plant.last_sim_steps = int(res.get("sim_steps", 0))
            plant.passive_sag_mm = 0.0
            plant.arm_mode = "IDLE"

            if not plant.last_device_passed:
                reasons = "; ".join(res.get("failure_reasons", ["unknown failure"]))
                raise DeviceFault(
                    f"MuJoCo 4.1.0 execution of {dev.device_id} failed: {reasons}",
                    partial=f"sim_steps={plant.last_sim_steps}, err={plant.last_precision_err}",
                )

            # Measured post-condition verification (BHMS-OPS-006 -> effect == "verified")
            await ctx.verify("last_device_id", lambda v: v == dev.device_id)
            await ctx.verify("last_device_passed", lambda v: v is True)
            await ctx.verify("active_adapter", lambda v: v == dev.required_adapter)
            if is_cascaded_action:
                await ctx.verify("tcp_force_n", lambda f: f <= dev.max_safe_contact_force_n + 1e-3)

            special = res.get("special_metrics") or {}
            optical_err_um = (
                round(float(special["optical_z_error_um"]), 4)
                if "optical_z_error_um" in special
                else None
            )

            out: dict[str, Any] = {
                "device_id": dev.device_id,
                "domain": dev.domain,
                "mechanism_type": dev.mechanism_type,
                "required_adapter": dev.required_adapter,
                "arm_tier": str(res.get("arm_tier", dev.arm_tier)),
                "passed": True,
                "target_reached": bool(res.get("target_reached", True)),
                "force_safe": bool(res.get("force_safe", True)),
                "torque_within_envelope": bool(res.get("torque_within_envelope", True)),
                "kdock_swap_ok": bool(res.get("kdock_swap_ok", True)),
                "sim_steps": int(res.get("sim_steps", 0)),
                "setpoint_unit": str(res.get("setpoint_unit", dev.setpoint_unit)),
                "primary_error": round(float(res.get("primary_error", 0.0)), 6),
                "tolerance": round(float(res.get("tolerance", dev.tolerance)), 6),
                "optical_z_error_um": optical_err_um,
                "peak_contact_force_n": round(float(res.get("peak_contact_force_n", 0.0)), 3),
                "peak_tsa_force_n": round(float(res.get("peak_tsa_force_n", 0.0)), 3),
                "min_tendon_tension_n": round(float(res.get("min_tendon_tension_n", 0.0)), 3),
                "peak_motor_current_a": peak_mot_a,
                "peak_ina219_bus_a": peak_bus_a,
                "kdock_rid_bin": int(res.get("kdock_rid_bin", plant.kdock_rid_bin)),
                "kdock_rid_voltage_v": round(float(res.get("kdock_rid_voltage_V", plant.kdock_rid_v)), 4),
                "runtime_s": round(float(res.get("runtime_s", 0.0)), 3),
            }
            if is_cascaded_action:
                out["cascaded_tool_tip_frame"] = "cascaded_tool_tip"
                out["peak_arm_deflection_mm"] = (
                    round(float(special["peak_arm_deflection_mm"]), 3)
                    if "peak_arm_deflection_mm" in special
                    else None
                )
                out["arm_settling_time_ms"] = (
                    round(float(special["arm_settling_time_ms"]), 2)
                    if "arm_settling_time_ms" in special
                    else None
                )
                out["recoil_peak_force_n"] = (
                    round(float(special["recoil_peak_force_N"]), 2)
                    if "recoil_peak_force_N" in special
                    else None
                )
            return out
        finally:
            if plant.arm_mode == "OPERATING":
                plant.arm_mode = "IDLE"

    # ------------------------------------------------------------------ System-2 Durable Actions

    @arm.action(
        effect="reversible",
        idempotency="idempotent",
        requires_lease=True,
        resources=[device_id, f"{device_id}/arm"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=10_000,
        requires_fresh={"vm_motor_v": 5000},
        verified_by=["joint_angles_deg", "tcp_pose_mm"],
        output={
            "homed": bool,
            "x_mm": "mm",
            "y_mm": "mm",
            "z_mm": "mm",
        },
        description="Move TendoBrick arm smoothly to canonical safe home pose (0, 45, -90, 45, 0, 0) deg.",
    )
    async def home(ctx: Any) -> dict[str, Any]:
        _require_motor_rail()
        plant.arm_mode = "MOVING"
        q_start = plant.q_rad.copy()
        q_goal = np.array([math.radians(a) for a in HOME_JOINTS_DEG], dtype=float)
        steps = 8
        for i in range(1, steps + 1):
            if ctx.cancelled.is_set():
                plant.arm_mode = "HOLD_WORM_LOCK"
                raise Canceled(effect="unverified", detail="home cancelled; worm lock engaged")
            t = i / steps
            plant.q_rad = q_start + (q_goal - q_start) * t
            plant.bus_current_a = 0.28
            await ctx.progress(t)
            await asyncio.sleep(0.005)
        plant.arm_mode = "IDLE"
        plant.bus_current_a = 0.08
        plant.passive_sag_mm = 0.0
        await ctx.verify(
            "joint_angles_deg",
            lambda j: all(abs(j[f"j{k + 1}"] - HOME_JOINTS_DEG[k]) < 0.5 for k in range(6)),
        )
        pose = await ctx.verify("tcp_pose_mm", lambda p: p["z"] >= 55.0)
        assert pose is not None
        return {"homed": True, "x_mm": pose["x"], "y_mm": pose["y"], "z_mm": pose["z"]}

    @arm.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=[device_id, f"{device_id}/arm"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=15_000,
        requires_fresh={"vm_motor_v": 5000},
        verified_by=["tcp_pose_mm"],
        output={
            "x_mm": "mm",
            "y_mm": "mm",
            "z_mm": "mm",
            "roll_deg": "deg",
            "pitch_deg": "deg",
            "yaw_deg": "deg",
        },
        description="Move active TCP to a 6-DOF Cartesian pose inside the 500 mm reach and z >= 55 mm bench envelope.",
    )
    async def move_pose(
        ctx: Any,
        x_mm: Range(-500.0, 500.0, unit="mm"),
        y_mm: Range(-500.0, 500.0, unit="mm"),
        z_mm: Range(55.0, 675.0, unit="mm"),
        roll_deg: Range(-180.0, 180.0, unit="deg") = 0.0,
        pitch_deg: Range(-90.0, 90.0, unit="deg") = 0.0,
        yaw_deg: Range(-170.0, 170.0, unit="deg") = 0.0,
    ) -> dict[str, Any]:
        _require_motor_rail()
        p_tgt = np.array([x_mm / 1000.0, y_mm / 1000.0, z_mm / 1000.0], dtype=float)
        sh_dist = float(np.linalg.norm(p_tgt - np.array([0.0, 0.0, sim112.Z_SH_M])))
        l_tcp = L3_M + plant.tcp_offset_m()
        max_tcp_reach = REACH_LIMIT_M + plant.tcp_offset_m()
        if sh_dist > max_tcp_reach + 1e-4:
            raise DeviceFault(
                f"target distance {sh_dist * 1000.0:.1f} mm from shoulder exceeds {max_tcp_reach * 1000.0:.1f} mm reach",
                code="OUT_OF_RANGE",
                effect="none",
                proof="reach check failed before motion",
            )

        q6_rad = math.radians(roll_deg)
        if abs(pitch_deg) > 1e-6 or abs(yaw_deg) > 1e-6:
            a_req = sim112._rot_z(math.radians(yaw_deg)) @ sim112._rot_ny(math.radians(pitch_deg)) @ np.array([1.0, 0.0, 0.0])
            q_sol = sim112.solve_pose_ik(p_tgt, a_req, l_tcp, q6=q6_rad, q_ref=plant.q_rad)
            if q_sol is None:
                q_sol = sim112.solve_position_ik_flexible(p_tgt, l_tcp, preferred_axis=a_req, q_ref=plant.q_rad, q6=q6_rad)
        else:
            r_xy = math.hypot(float(p_tgt[0]), float(p_tgt[1]))
            pref = np.array([p_tgt[0] / r_xy, p_tgt[1] / r_xy, 0.0]) if r_xy > 1e-4 else np.array([1.0, 0.0, 0.0])
            q_sol = sim112.solve_pose_ik(p_tgt, pref, l_tcp, q6=q6_rad, q_ref=plant.q_rad)
            if q_sol is None:
                q_sol = sim112.solve_position_ik_flexible(p_tgt, l_tcp, preferred_axis=pref, q_ref=plant.q_rad, q6=q6_rad)

        if q_sol is None:
            raise DeviceFault(
                f"no collision-free IK solution inside ±110 deg condyle ROM for ({x_mm}, {y_mm}, {z_mm}) mm",
                code="OUT_OF_RANGE",
                effect="none",
                proof="IK solver rejected target before motion",
            )

        plant.arm_mode = "MOVING"
        q_start = plant.q_rad.copy()
        steps = 10
        for i in range(1, steps + 1):
            if ctx.cancelled.is_set():
                plant.arm_mode = "HOLD_WORM_LOCK"
                raise Canceled(effect="unverified", detail="move_pose cancelled; holding worm lock")
            t = i / steps
            plant.q_rad = q_start + (q_sol - q_start) * t
            plant.bus_current_a = 0.36
            await ctx.progress(t)
            await asyncio.sleep(0.004)
        plant.arm_mode = "IDLE"
        plant.bus_current_a = 0.08
        plant.passive_sag_mm = 0.0

        pose = await ctx.verify(
            "tcp_pose_mm",
            lambda p: math.dist((p["x"], p["y"], p["z"]), (x_mm, y_mm, z_mm)) < 1.5,
        )
        assert pose is not None
        return {
            "x_mm": pose["x"],
            "y_mm": pose["y"],
            "z_mm": pose["z"],
            "roll_deg": pose["roll"],
            "pitch_deg": pose["pitch"],
            "yaw_deg": pose["yaw"],
        }

    @arm.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=[device_id, f"{device_id}/arm", f"{device_id}/kdock"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=20_000,
        requires_fresh={"vm_motor_v": 5000},
        verified_by=["active_adapter", "kdock_rid_v"],
        output={
            "active_adapter": str,
            "adapter_full_id": str,
            "kdock_seated": bool,
            "maxwell_contacts": Range(0, 6, unit="1", integer=True),
            "seating_xy_error_um": "um",
            "kdock_rid_bin": Range(0, 24, unit="1", integer=True),
            "kdock_rid_v": "V",
            "passive_mode_confirmed": bool,
        },
        description=(
            "Auto-swap passive Maxwell K-DOCK adapter (T1..T5 or NONE), running real MuJoCo 4.1.0 "
            "6-contact Maxwell seating and 24-bin E24 R_id ADC verification ([0.1675..2.3860 V])."
        ),
    )
    async def swap_tool(ctx: Any, adapter_id: OneOf(*ADAPTER_IDS)) -> dict[str, Any]:
        _require_motor_rail()
        await ctx.running()
        plant.arm_mode = "MOVING"
        try:
            res = await _perform_kdock_swap(adapter_id, ctx)
            await ctx.verify("active_adapter", lambda v: v == adapter_id)
            if adapter_id == "NONE":
                await ctx.verify("kdock_rid_v", lambda v: v >= 3.0)
            else:
                await ctx.verify("kdock_rid_v", lambda v: 0.1675 <= v <= 2.3860)
            return res
        finally:
            if plant.arm_mode == "MOVING":
                plant.arm_mode = "IDLE"

    _OPERATE_OUTPUT: dict[str, Any] = {
        "device_id": str,
        "domain": str,
        "mechanism_type": str,
        "required_adapter": str,
        "arm_tier": str,
        "passed": bool,
        "target_reached": bool,
        "force_safe": bool,
        "torque_within_envelope": bool,
        "kdock_swap_ok": bool,
        "sim_steps": Range(0, None, unit="1", integer=True),
        "setpoint_unit": str,
        "primary_error": "1",
        "tolerance": "1",
        "optical_z_error_um": Range(0.0, None, unit="um", nullable=True),
        "peak_contact_force_n": "N",
        "peak_tsa_force_n": "N",
        "min_tendon_tension_n": "N",
        "peak_motor_current_a": "A",
        "peak_ina219_bus_a": "A",
        "kdock_rid_bin": Range(0, 24, unit="1", integer=True),
        "kdock_rid_voltage_v": "V",
        "runtime_s": "s",
    }

    @arm.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=[device_id, f"{device_id}/arm", f"{device_id}/kdock", f"{device_id}/tsa"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=90_000,
        requires_fresh={"vm_motor_v": 5000},
        verified_by=["last_device_id", "last_device_passed", "active_adapter"],
        output=_OPERATE_OUTPUT,
        description=(
            "Operate any of the 112 real-world physical devices in DEVICES_BY_ID using live MuJoCo 4.1.0 physics, "
            "auto-swapping the required K-DOCK adapter (T1..T5) and verifying target accuracy, force safety, and motor envelopes."
        ),
    )
    async def operate_device(ctx: Any, device_id: OneOf(*ALL_112_DEVICE_IDS)) -> dict[str, Any]:
        return await _execute_mujoco_device(ctx, device_id, is_cascaded_action=False)

    @arm.action(
        effect="hazardous",
        idempotency="relative",
        requires_lease=True,
        resources=[device_id, f"{device_id}/arm", f"{device_id}/kdock", f"{device_id}/tsa"],
        completion_evidence="measured",
        cancel="supported",
        on_lease_loss="hold",
        max_duration_ms=90_000,
        requires_fresh={"vm_motor_v": 2000, "kdock_rid_v": 5000},
        verified_by=["last_device_id", "last_device_passed", "tcp_force_n"],
        output={
            **_OPERATE_OUTPUT,
            "cascaded_tool_tip_frame": str,
            "peak_arm_deflection_mm": Range(0.0, None, unit="mm", nullable=True),
            "arm_settling_time_ms": Range(0.0, None, unit="ms", nullable=True),
            "recoil_peak_force_n": Range(0.0, None, unit="N", nullable=True),
        },
        description=(
            "Hazardous tier action operating any of the 12 cascaded power/hand tools (nail gun, drill, micropipette, "
            "wrench, multimeter, syringe, soldering iron, caliper, sprayer, torque screwdriver, heat gun, staple gun) "
            "in live MuJoCo 4.1.0 with requiresFresh telemetry, recoil/settlement verification, and dynamic cascaded_tool_tip frame."
        ),
    )
    async def run_cascaded_tool(ctx: Any, device_id: OneOf(*CASCADED_12_DEVICE_IDS)) -> dict[str, Any]:
        return await _execute_mujoco_device(ctx, device_id, is_cascaded_action=True)

    @arm.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=[device_id],
        completion_evidence="measured",
        max_duration_ms=2_000,
        verified_by=["safety_mode", "light_curtain_interlock_ok"],
        output={
            "safety_mode": str,
            "light_curtain_interlock_ok": bool,
            "tsa_force_limit_n": "N",
            "tcp_speed_limit_m_s": "m/s",
        },
        description=(
            "Switch ISO/TS 15066 operating profile between 'collaborative' (<=0.25 m/s TCP, <=15 N TSA, default) "
            "and 'workshop' (<=0.65 m/s TCP, <=50 N TSA, T4/cascaded tools; requires interlock_confirmed=true "
            "verifying optical light curtain wired in series with Cat-0 E-stop SW1->K1)."
        ),
    )
    async def set_safety_mode(
        ctx: Any,
        mode: OneOf(*SAFETY_MODES),
        interlock_confirmed: bool = False,
    ) -> dict[str, Any]:
        if mode == "workshop":
            if not interlock_confirmed:
                raise DeviceFault(
                    "ISO/TS 15066 workshop mode requires interlock_confirmed=true confirming optical safety "
                    "light curtain NC contact wired in series with IEC Cat-0 E-stop chain (SW1 -> K1)",
                    code="PRECONDITION_FAILED",
                    effect="none",
                    proof="workshop mode refused before state change; arm remains in collaborative mode",
                )
            plant.light_curtain_interlock_ok = True
            plant.safety_mode = "workshop"
        else:
            plant.safety_mode = "collaborative"
            plant.light_curtain_interlock_ok = bool(interlock_confirmed)
            if plant.tsa_force_n > COLLABORATIVE_TSA_MAX_N:
                plant.tsa_force_n = COLLABORATIVE_TSA_MAX_N

        await ctx.verify("safety_mode", lambda m: m == mode)
        await ctx.verify(
            "light_curtain_interlock_ok",
            lambda ok: (ok is True) if mode == "workshop" else (ok == bool(interlock_confirmed)),
        )
        return {
            "safety_mode": plant.safety_mode,
            "light_curtain_interlock_ok": plant.light_curtain_interlock_ok,
            "tsa_force_limit_n": WORKSHOP_TSA_MAX_N if mode == "workshop" else COLLABORATIVE_TSA_MAX_N,
            "tcp_speed_limit_m_s": WORKSHOP_TCP_SPEED_M_S if mode == "workshop" else COLLABORATIVE_TCP_SPEED_M_S,
        }

    @arm.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=[f"{device_id}/tsa"],
        completion_evidence="measured",
        max_duration_ms=5_000,
        requires_fresh={"vm_motor_v": 5000},
        verified_by=["tsa_force_n"],
        output={
            "tsa_force_n": "N",
            "tsa_stroke_mm": "mm",
            "tsa_current_a": "A",
        },
        description=(
            "Regulate closed-loop forearm P2 Twisted-String Actuator (TSA) booster force via INA219 #3 + A3144E Hall "
            "(<=15.0 N in default ISO/TS 15066 collaborative mode; up to 50.0 N in guarded workshop mode)."
        ),
    )
    async def set_tsa_force(ctx: Any, target_force_n: Range(0.0, 50.0, unit="N")) -> dict[str, Any]:
        _require_motor_rail()
        f_val = float(target_force_n)
        if f_val > COLLABORATIVE_TSA_MAX_N:
            _require_workshop_interlock(
                f"set_tsa_force({f_val:.1f} N > {COLLABORATIVE_TSA_MAX_N:.1f} N ISO/TS 15066 collaborative cap)"
            )
        # Nonlinear TSA mapping from architecture.json (0..15 mm nominal stroke, 0.25..0.40 A loaded)
        stroke_mm = round(15.0 * math.sqrt(f_val / 50.0), 3) if f_val > 0.0 else 0.0
        tsa_i = round(0.06 + (0.34 * (f_val / 50.0)), 4) if f_val > 0.0 else 0.0
        plant.tsa_force_n = round(f_val, 3)
        plant.bus_current_a = max(0.08, tsa_i)
        await ctx.verify("tsa_force_n", lambda v: abs(v - f_val) <= 0.5)
        return {"tsa_force_n": plant.tsa_force_n, "tsa_stroke_mm": stroke_mm, "tsa_current_a": tsa_i}

    @arm.action(
        effect="reversible",
        idempotency="idempotent",
        requires_lease=False,
        resources=[device_id],
        completion_evidence="measured",
        max_duration_ms=2_000,
        verified_by=["stop_latched", "vm_motor_v"],
        output={"rearmed": bool, "stop_latched": bool, "vm_motor_v": "V"},
        description="Clear post-stop IEC Cat-0 safety lockout and re-energize 11.8 V VM_MOTOR rail after physical workspace inspection.",
    )
    async def rearm(ctx: Any, confirm_safe: bool) -> dict[str, Any]:
        if not confirm_safe:
            raise DeviceFault(
                "confirm_safe must be true after physical inspection to clear Cat-0 lockout",
                code="PRECONDITION_FAILED",
                effect="none",
                proof="confirm_safe was false; post-stop safety lockout remains latched",
            )
        arm.rearm()
        rt.rearm_device(device_id)
        plant.vm_motor_v = 11.8
        plant.bus_current_a = 0.08
        plant.passive_sag_mm = 0.0
        plant.arm_mode = "IDLE"
        await ctx.verify("stop_latched", lambda s: s is False)
        await ctx.verify("vm_motor_v", lambda v: v >= 11.0)
        return {"rearmed": True, "stop_latched": False, "vm_motor_v": plant.vm_motor_v}

    @arm.on_hold
    async def _hold_worm_lock(ctx: Any) -> None:
        plant.arm_mode = "HOLD_WORM_LOCK"
        plant.bus_current_a = 0.0
        plant.passive_sag_mm = 0.25

    @arm.on_stop(evidence="measured", max_duration_ms=500)
    async def _emergency_stop_cat0(ctx: Any) -> None:
        # IEC 60204-1 Stop Category 0: immediately cut motor power rail -> 0 W passive worm hold!
        plant.vm_motor_v = 0.0
        plant.bus_current_a = 0.0
        plant.peak_motor_current_a = 0.0
        plant.tsa_force_n = 0.0
        plant.arm_mode = "ESTOPPED"
        plant.passive_sag_mm = 0.32  # Strictly <= 0.50 mm gravity-seated worm hold spec
        plant.stop_count += 1

    # ------------------------------------------------------------------ System-1 250 Hz Realtime Extension

    def _cbf_arm_safety(sp: dict[str, float]) -> tuple[dict[str, float], bool]:
        """Deterministic Control Barrier Function for TendoBrick v1.4.0:
        - |j1| <= 170 deg, |j2..j5| <= 110 deg, |j6| <= 180 deg (already enforced by SafetyBarrier.limits)
        - ISO/TS 15066 force cap (<= 15.0 N collaborative / <= 50.0 N workshop) & fragile force ceiling
        - Motor current envelope <= 1.0 A & ISO/TS 15066 TCP speed cap (tighter slew in collaborative mode)
        - Workspace reach <= 500 mm from shoulder & bench floor clearance z >= 55 mm
        """
        clamped = False
        out = dict(sp)

        # 1. ISO/TS 15066 mode & fragile force limit enforcement
        mode_force_cap = (
            COLLABORATIVE_TSA_MAX_N if plant.safety_mode == "collaborative" else WORKSHOP_TSA_MAX_N
        )
        eff_force_cap = min(plant.fragile_force_limit_n, mode_force_cap)
        f_lim = out.get("force_limit_n", 0.0)
        if f_lim > eff_force_cap:
            out["force_limit_n"] = eff_force_cap
            clamped = True

        # 2. Worm current <= 1.0 A & ISO/TS 15066 slew limiter
        cur_deg = [math.degrees(float(plant.q_rad[i])) for i in range(6)]
        slew_scale = 0.5 if plant.safety_mode == "collaborative" else 1.0
        max_step_deg = tuple(v * slew_scale for v in (45.0, 25.0, 25.0, 35.0, 35.0, 60.0))
        for i in range(6):
            k = f"j{i + 1}_deg"
            if k in out:
                diff = out[k] - cur_deg[i]
                if abs(diff) > max_step_deg[i]:
                    out[k] = cur_deg[i] + math.copysign(max_step_deg[i], diff)
                    clamped = True

        # 3. 3D shoulder reach <= 500 mm and bench floor clearance z >= 55 mm
        q_cand = np.array(
            [math.radians(out.get(f"j{i + 1}_deg", cur_deg[i])) for i in range(6)],
            dtype=float,
        )
        p_el, p_wr, p_flange, _ = sim112.fk_arm_joints_xyz(q_cand, L3_M)
        sh_dist = float(np.linalg.norm(p_flange - np.array([0.0, 0.0, sim112.Z_SH_M])))
        floor_viol = (
            float(p_el[2]) < MIN_FLOOR_Z_M
            or float(p_wr[2]) < MIN_FLOOR_Z_M
            or float(p_flange[2]) < MIN_FLOOR_Z_M
        )
        if sh_dist > REACH_LIMIT_M + 1e-4 or floor_viol:
            # Project smoothly toward safe current pose / safe upward shoulder pitch
            if floor_viol:
                out["j2_deg"] = max(cur_deg[1], 15.0)
                out["j3_deg"] = min(max(out.get("j3_deg", cur_deg[2]), -95.0), 0.0)
                out["j4_deg"] = max(out.get("j4_deg", cur_deg[3]), 0.0)
            else:
                # Fold elbow slightly inward to stay inside 500 mm sphere
                j3_val = out.get("j3_deg", cur_deg[2])
                out["j3_deg"] = -15.0 if abs(j3_val) < 15.0 else j3_val
            clamped = True

        return out, clamped

    def _on_rt_failsafe(action: str, reason: str) -> None:
        plant.failsafe_count += 1
        plant.last_failsafe_reason = reason
        plant.bus_current_a = 0.0
        plant.peak_motor_current_a = 0.0
        if "stop:" in reason.lower():
            plant.vm_motor_v = 0.0
            plant.arm_mode = "ESTOPPED"
            plant.passive_sag_mm = 0.32
        else:
            # 0.0 W passive self-locking worm hold!
            plant.arm_mode = "HOLD_WORM_LOCK"
            plant.passive_sag_mm = 0.28

    def _on_rt_rearm() -> None:
        plant.vm_motor_v = 11.8
        plant.bus_current_a = 0.08
        plant.passive_sag_mm = 0.0
        plant.arm_mode = "IDLE"

    rt = RealtimeExtension()
    rt.register_channel(
        RealtimeChannelSpec(
            device_id=device_id,
            channel_name="joint_impedance",
            rate_hz=rate_hz,
            deadman_ms=deadman_ms,
            pre_arm_duration_ms=pre_arm_duration_ms,
            pre_arm_min_frames=pre_arm_min_frames,
            failsafe_action="hold",
            fields=("j1_deg", "j2_deg", "j3_deg", "j4_deg", "j5_deg", "j6_deg", "force_limit_n"),
            units={
                "j1_deg": "deg",
                "j2_deg": "deg",
                "j3_deg": "deg",
                "j4_deg": "deg",
                "j5_deg": "deg",
                "j6_deg": "deg",
                "force_limit_n": "N",
            },
            frame="base_pedestal",
            clock_domain="monotonic_ns",
            clock_uncertainty_ns=50_000,
            max_chunk_size=64,
            resources=(device_id, f"{device_id}/arm"),
            barrier=SafetyBarrier(
                limits={
                    "j1_deg": (-170.0, 170.0),
                    "j2_deg": (-110.0, 110.0),
                    "j3_deg": (-110.0, 110.0),
                    "j4_deg": (-110.0, 110.0),
                    "j5_deg": (-110.0, 110.0),
                    "j6_deg": (-180.0, 180.0),
                    "force_limit_n": (0.0, 50.0),
                },
                mode="clamp",
                custom_filter=_cbf_arm_safety,
            ),
            on_setpoint=lambda sp, _meta: plant.apply_rt_setpoint(sp),
            on_failsafe=_on_rt_failsafe,
            on_rearm=_on_rt_rearm,
            stop_lockout=True,
        )
    )
    rt.attach(srv)

    # ------------------------------------------------------------------ Dynamic 6-DOF Spatial Frames

    frames = FramesExtension()
    frames.set_transform("world", "base_pedestal", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), unit="m")
    frames.set_dynamic_transform("base_pedestal", "carousel_j1", plant.tf_base_to_carousel)
    frames.set_dynamic_transform("carousel_j1", "shoulder_j2", plant.tf_carousel_to_shoulder)
    frames.set_dynamic_transform("shoulder_j2", "elbow_j3", plant.tf_shoulder_to_elbow)
    frames.set_dynamic_transform("elbow_j3", "wrist_j45", plant.tf_elbow_to_wrist)
    frames.set_dynamic_transform("wrist_j45", "kdock_flange", plant.tf_wrist_to_kdock)
    frames.set_dynamic_transform("kdock_flange", "active_tool_tcp", plant.tf_kdock_to_tcp)
    frames.set_dynamic_transform("active_tool_tcp", "cascaded_tool_tip", plant.tf_tcp_to_cascaded_tip)
    frames.attach(srv)

    # ------------------------------------------------------------------ Standardized Live Agent Manual

    repo_root = _THIS_DIR.parent
    for cand in (
        repo_root / "devices" / device_id / "device.md",
        repo_root / "devices" / "tendobrick-arm" / "device.md",
        _THIS_DIR / "device.md",
    ):
        if cand.is_file():
            arm.load_device_md(cand)
            break

    # ------------------------------------------------------------------ Wrist Camera Background Loop

    cam_task_ref: list[asyncio.Task[None] | None] = [None]
    period_s = 1.0 / max(1.0, float(camera_fps))

    async def _wrist_camera_loop() -> None:
        try:
            while True:
                streams_mgr = getattr(srv, "streams", None)
                has_subs = False
                if streams_mgr is not None:
                    active_streams = getattr(streams_mgr, "_streams", {})
                    active_pipes = getattr(streams_mgr, "_pipes", {})
                    has_subs = any(
                        (not st.closed) and st.device_id == device_id and st.source == "wrist_camera"
                        for st in active_streams.values()
                    ) or bool(active_pipes)
                if has_subs:
                    jpeg = plant.render_wrist_camera_jpeg(320, 240)
                    clk = clock_mon.snapshot().observation_fields()
                    await arm.push_frame(
                        "wrist_camera",
                        jpeg,
                        media_type="image/jpeg",
                        width=320,
                        height=240,
                        metadata={
                            **clk,
                            "activeAdapter": plant.active_adapter,
                            "armMode": plant.arm_mode,
                            "vmMotorV": round(plant.vm_motor_v, 3),
                            "frameSeq": plant.camera_frame_seq,
                        },
                    )
                    await asyncio.sleep(period_s)
                else:
                    await asyncio.sleep(0.04)
        except asyncio.CancelledError:
            return

    orig_start = srv.start
    orig_close = srv.close

    async def _wrapped_start() -> None:
        await orig_start()
        if cam_task_ref[0] is None or cam_task_ref[0].done():
            cam_task_ref[0] = asyncio.get_running_loop().create_task(
                _wrist_camera_loop(), name=f"bhms-wrist-cam-{device_id}"
            )

    async def _wrapped_close() -> None:
        if cam_task_ref[0] is not None and not cam_task_ref[0].done():
            cam_task_ref[0].cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await cam_task_ref[0]
            cam_task_ref[0] = None
        rt.close()
        await orig_close()
        if owns_pool and pool_ref[0] is not None:
            pool_ref[0].shutdown(wait=False, cancel_futures=True)
            pool_ref[0] = None

    srv.start = _wrapped_start  # type: ignore[method-assign]
    srv.close = _wrapped_close  # type: ignore[method-assign]

    arm.report_alive()
    return srv, plant, rt, frames


# =============================================================================
# CLI ENTRYPOINT
# =============================================================================

def main() -> int:
    parser = argparse.ArgumentParser(
        description="BHMS v0.4 DeviceServer for the TendoBrick v1.4.0 Stress-Hardened Universal Modular Arm (112 MuJoCo devices)"
    )
    parser.add_argument("--ws", type=str, default=None, help="Serve over WebSocket URL, e.g. ws://127.0.0.1:8765")
    parser.add_argument("--http", type=str, default=None, help="Serve over Streamable HTTP URL, e.g. http://127.0.0.1:8765/bhms")
    parser.add_argument("--unix", type=str, default=None, help="Serve over Unix domain socket, e.g. unix:/tmp/tendobrick.sock")
    parser.add_argument("--stdio", action="store_true", help="Serve over stdio (default when no transport flag is passed)")
    parser.add_argument("--token", type=str, default=None, help="Bearer token for admin WebSocket/HTTP access (or BHMS_TOKEN)")
    parser.add_argument("--state-dir", type=str, default=None, help="Durable SQLite WAL state directory")
    parser.add_argument("--in-memory", action="store_true", help="Use non-durable in-memory SQLite store")
    parser.add_argument("--workers", type=int, default=4, help="MuJoCo ProcessPoolExecutor worker count")
    parser.add_argument("--camera-fps", type=float, default=10.0, help="Wrist camera JPEG stream frame rate (Hz)")
    parser.add_argument("--safety-mode", type=str, choices=SAFETY_MODES, default="collaborative", help="ISO/TS 15066 initial profile")
    parser.add_argument("--light-curtain-ok", action="store_true", help="Confirm optical safety light curtain NC series interlock")
    args = parser.parse_args()

    url: str | None = None
    if args.ws:
        url = args.ws
    elif args.http:
        url = args.http
    elif args.unix:
        url = args.unix
    elif args.stdio:
        url = "stdio"

    srv, _, _, _ = build_tendobrick_server(
        state_dir=args.state_dir,
        store=None if args.in_memory else _UNSET,
        token=args.token,
        sim_workers=max(1, args.workers),
        camera_fps=args.camera_fps,
        safety_mode=args.safety_mode,
        light_curtain_interlock_ok=args.light_curtain_ok,
    )
    srv.run(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
