#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — True Pixel-Only Eye-in-Hand Visual Servoing Verification
===========================================================================

Uses REAL `mujoco.Renderer(model, height=240, width=320)` (`MUJOCO_GL=egl`,
fallback `osmesa`) mounted on TendoBrick's distal wrist camera (`wrist_cam`)
across 20 randomized trials:
  - 10 randomized Microscope Fine-Focus Knobs shifted +/-25 mm XY & +/-20 deg yaw
  - 5 randomized Tactile Pushbuttons shifted +/-25 mm XY
  - 5 randomized USB-C Sockets shifted +/-25 mm XY & +/-15 deg yaw

STRICT ZERO-ORACLE INVARIANT (AST-AUDITED AT RUNTIME):
  `PixelVisualServoPolicy` receives ZERO knowledge of target `(x, y)` or `yaw`!
  It receives ONLY:
    1. Rendered `(240, 320, 3)` uint8 RGB image from `mujoco.Renderer`
    2. Calibrated pinhole intrinsics `(fx_px, fy_px, cx_px, cy_px)` and hand-eye `T_ee_cam_cv`
    3. Quantized 12-bit AS5600 arm joint angles `q_actual`
    4. Known workbench fixture support-plane height `z_plane_m`

Uses the exact analytical hover-plane ray projection (`Ibvs.ray_plane_contour_pose`)
from the Robotics plugin `visual-servoing` skill (`scripts/ibvs.py`), then physically
descends and operates each knob / button / USB-C socket in live MuJoCo 4.1.0 physics!

Outputs (inside universal_arm/stress_tests/gauntlet_vision/):
  - pixel_vs_results.json
  - pixel_vs_montage.png
"""

from __future__ import annotations

import os

# Configure headless OpenGL backend BEFORE importing mujoco
os.environ.setdefault("MUJOCO_GL", "egl")

import ast
import inspect
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import mujoco
import numpy as np
from scipy import ndimage

OUT_DIR = Path(__file__).resolve().parent
SIM_DIR = OUT_DIR.parent.parent / "sim"
IBVS_DIR = Path("/home/bud/.gemini/config/plugins/robotics/skills/visual-servoing/scripts")

for _p in (str(SIM_DIR), str(IBVS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ibvs import Ibvs
import run_112_devices_mujoco as r112
import verify_primitives_mujoco as vp

from run_112_devices_mujoco import (
    L1_M,
    L2_M,
    L3_M,
    Z_SH_M,
    CompliantCouplingState,
    DeviceJointPhysics,
    FastArmPlantHarness,
    HardwareSensorBus,
    RunTelemetry,
    ZeroOracleDeviceOperator,
    _adapter_physical_slip_limit_N,
    _rot_ny,
    _rot_z,
    set_arm_equilibrium,
    solve_pose_ik,
)
from verify_primitives_mujoco import (
    ArmIndex,
    ZeroOracleController,
    ZeroOracleJ6Controller,
    load_spec,
    min_jerk_scalar,
)

# =============================================================================
# 1. CAMERA EXTRINSICS & ANALYTICAL FK (T_world_ee(q) @ T_ee_cam_cv)
# =============================================================================

CAM_WIDTH = 320
CAM_HEIGHT = 240
CAM_FOVY_DEG = 52.0

# Wrist camera mounted on outer rim of K-DOCK flange (x_ee=88 mm, z_ee=+42 mm)
# tilted 12 deg inward toward TCP approach axis (+X_ee) -> ZERO self-occlusion!
CAM_POS_EE = np.array([0.088, 0.0, 0.042], dtype=float)
CAM_TILT_RAD = math.radians(12.0)


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=float)


def get_wrist_cam_extrinsics() -> Tuple[np.ndarray, np.ndarray, str]:
    """
    Returns (T_ee_cam_cv, T_ee_cam_mj, xyaxes_xml_str):
      - OpenCV camera convention: +X right, +Y down, +Z forward (optical axis).
      - MuJoCo camera convention: +X right, +Y up, -Z forward (optical axis).
      - In `wrist_roll_kdock` frame, +X_ee is TCP approach axis (straight down when pointing at bench).
    """
    ct, st = math.cos(CAM_TILT_RAD), math.sin(CAM_TILT_RAD)
    # OpenCV camera axes expressed in `wrist_roll_kdock` (EE) frame:
    #   +X_cv = +Y_ee = [0, 1, 0]
    #   +Z_cv (optical axis) tilted 12 deg from +X_ee toward -Z_ee = [cos(12), 0, -sin(12)]
    #   +Y_cv = Z_cv x X_cv = [sin(12), 0, cos(12)] (right-handed: X x Y = Z)
    x_cv = np.array([0.0, 1.0, 0.0], dtype=float)
    y_cv = np.array([st, 0.0, ct], dtype=float)
    z_cv = np.array([ct, 0.0, -st], dtype=float)

    R_ee_cv = np.column_stack([x_cv, y_cv, z_cv])
    R_ee_mj = R_ee_cv @ np.diag([1.0, -1.0, -1.0])

    T_ee_cv = np.eye(4, dtype=float)
    T_ee_cv[:3, :3] = R_ee_cv
    T_ee_cv[:3, 3] = CAM_POS_EE

    T_ee_mj = np.eye(4, dtype=float)
    T_ee_mj[:3, :3] = R_ee_mj
    T_ee_mj[:3, 3] = CAM_POS_EE

    # MuJoCo camera `xyaxes` specifies X_mj and Y_mj columns in parent body frame
    x_mj = R_ee_mj[:, 0]
    y_mj = R_ee_mj[:, 1]
    xyaxes_str = f"{x_mj[0]:.7f} {x_mj[1]:.7f} {x_mj[2]:.7f} {y_mj[0]:.7f} {y_mj[1]:.7f} {y_mj[2]:.7f}"
    return T_ee_cv, T_ee_mj, xyaxes_str


def fk_world_ee_se3(q: np.ndarray) -> np.ndarray:
    """Exact analytical 4x4 SE(3) pose of `wrist_roll_kdock` strictly from joint angles q."""
    R1 = _rot_z(float(q[0]))
    R2 = R1 @ _rot_ny(float(q[1]))
    R3 = R2 @ _rot_ny(float(q[2]))
    R4 = R3 @ _rot_ny(float(q[3]))
    R5 = R4 @ _rot_z(float(q[4]))
    R6 = R5 @ _rot_x(float(q[5]))
    p_w = np.array([0.0, 0.0, Z_SH_M]) + R2 @ np.array([L1_M, 0.0, 0.0]) + R3 @ np.array([L2_M, 0.0, 0.0])
    T = np.eye(4, dtype=float)
    T[:3, :3] = R6
    T[:3, 3] = p_w
    return T


def wrap_angle_pi(a: float) -> float:
    return (a + math.pi) % (2.0 * math.pi) - math.pi


def wrap_angle_half_pi(a: float) -> float:
    """Wrap 180-deg-symmetric orientation error into [-pi/2, +pi/2]."""
    return (a + 0.5 * math.pi) % math.pi - 0.5 * math.pi


def solve_downward_ik_with_yaw(
    x_m: float,
    y_m: float,
    z_tcp_m: float,
    l_tcp: float,
    desired_yaw_rad: float = 0.0,
    q_ref: Optional[np.ndarray] = None,
) -> Optional[np.ndarray]:
    """Solve exact 6-DOF TendoBrick IK pointing TCP straight down [0,0,-1] with local +Z_ee aligned to desired_yaw_rad."""
    a_down = np.array([0.0, 0.0, -1.0], dtype=float)
    q_base = solve_pose_ik(np.array([x_m, y_m, z_tcp_m], dtype=float), a_down, l_tcp, q6=0.0, q_ref=q_ref)
    if q_base is None:
        return None
    T_0 = fk_world_ee_se3(q_base)
    # Local +Z_ee in world XY plane at q6 = 0
    z_ee_w = T_0[:3, 2]
    psi_0 = math.atan2(float(z_ee_w[1]), float(z_ee_w[0]))
    # Increasing q6 rotates around +X_ee = -Z_world, decreasing world yaw psi
    q6 = wrap_angle_pi(psi_0 - float(desired_yaw_rad))
    q_out = q_base.copy()
    q_out[5] = q6
    return q_out


# =============================================================================
# 2. STRICT ZERO-ORACLE PIXEL VISUAL SERVOING POLICY (AST-AUDITED!)
# =============================================================================

class PixelVisualServoPolicy:
    """
    STRICT ZERO-ORACLE Eye-in-Hand Pixel Visual Servoing Policy for TendoBrick v1.3.1.

    Receives ONLY:
      - `rgb_img`: `(240, 320, 3)` uint8 numpy array rendered from `wrist_cam`
      - `q_actual`: 6-element 12-bit quantized AS5600 joint angle vector
      - Calibrated pinhole intrinsics `(fx_px, fy_px, cx_px, cy_px)` and `T_ee_cam_cv`
      - Known target support-plane height `z_plane_m`

    Structurally FORBIDDEN from accessing MjData, MjModel, target coordinates, or world ground truth!
    """

    def __init__(
        self,
        fx_px: float,
        fy_px: float,
        cx_px: float,
        cy_px: float,
        t_ee_cam_cv: np.ndarray,
        l_tcp_m: float,
    ) -> None:
        self.fx_px = float(fx_px)
        self.fy_px = float(fy_px)
        self.cx_px = float(cx_px)
        self.cy_px = float(cy_px)
        self.t_ee_cam_cv = np.array(t_ee_cam_cv, dtype=float)
        self.l_tcp_m = float(l_tcp_m)
        self.servo = Ibvs(self.fx_px, self.fy_px, self.cx_px, self.cy_px)

    @staticmethod
    def segment_target_mask(rgb_img: np.ndarray, target_kind: str) -> np.ndarray:
        """Pure RGB color-chromaticity segmentation + largest connected component (no depth/seg oracle!)."""
        r = rgb_img[:, :, 0].astype(np.int16)
        g = rgb_img[:, :, 1].astype(np.int16)
        b = rgb_img[:, :, 2].astype(np.int16)

        if target_kind == "microscope_knob":
            # High-contrast anodized cyan/teal index bar on microscope fine-focus knob
            raw = (b > 115) & (g > 110) & (r < 95) & ((g + b - 2 * r) > 130)
        elif target_kind == "pushbutton":
            # High-contrast red/orange backlit tactile pushbutton cap
            raw = (r > 135) & ((r - g) > 60) & ((r - b) > 75)
        elif target_kind == "usbc_socket":
            # High-contrast emerald-green USB-C port shroud
            raw = (g > 115) & ((g - r) > 45) & ((g - b) > 30)
        else:
            raise ValueError(f"Unknown target_kind: {target_kind}")

        # Morphological closing + largest connected component via scipy.ndimage
        cleaned = ndimage.binary_closing(raw, iterations=1)
        labeled, n_comp = ndimage.label(cleaned)
        if n_comp == 0:
            return np.zeros(rgb_img.shape[:2], dtype=np.uint8)
        counts = np.bincount(labeled.ravel())
        counts[0] = 0
        best_id = int(np.argmax(counts))
        if counts[best_id] < 25:
            return np.zeros(rgb_img.shape[:2], dtype=np.uint8)
        return ((labeled == best_id).astype(np.uint8)) * 255

    def estimate_from_pixels(
        self,
        rgb_img: np.ndarray,
        q_actual: np.ndarray,
        target_kind: str,
        z_plane_m: float,
        prev_yaw_rad: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Compute metric 3D target pose `(x_m, y_m, yaw_rad)` strictly from RGB pixels + `q_actual`
        via analytical hover-plane ray projection (`Ibvs.ray_plane_contour_pose`)!
        """
        mask_u8 = self.segment_target_mask(rgb_img, target_kind)
        area_px = int(np.count_nonzero(mask_u8))
        if area_px < 25:
            return None

        t_world_ee = fk_world_ee_se3(q_actual)
        t_world_cam_cv = t_world_ee @ self.t_ee_cam_cv

        det = Ibvs.ray_plane_contour_pose(
            mask_u8,
            self.fx_px,
            self.fy_px,
            self.cx_px,
            self.cy_px,
            t_world_cam_cv,
            z_plane_m,
            min_area_px=25.0,
            min_aspect=1.0,
            prev_yaw_rad=prev_yaw_rad,
        )
        if det is None:
            return None

        # Current TCP XY & yaw strictly from q_actual FK
        p_tcp_cur = (t_world_ee @ np.array([self.l_tcp_m, 0.0, 0.0, 1.0]))[:3]
        h_above_plane = max(0.02, float(p_tcp_cur[2]) - float(z_plane_m))
        tcp_proj = self.servo.project_ee_point(
            np.array([self.l_tcp_m + h_above_plane, 0.0, 0.0]),
            self.t_ee_cam_cv,
        )
        z_ee_w = t_world_ee[:3, 2]
        yaw_ee_cur = math.atan2(float(z_ee_w[1]), float(z_ee_w[0]))

        # Use PCA yaw only for genuinely anisotropic targets (knob index bar, USB-C socket)
        use_yaw = det["anisotropy"] >= 2.0
        yaw_est = float(det["yaw_rad"]) if use_yaw else 0.0
        if use_yaw:
            # Resolve 180-deg symmetry closest to neutral yaw 0 (keeps yaw within [-90, +90] deg)
            yaw_est = wrap_angle_half_pi(yaw_est)

        xy_err_est_m = math.hypot(float(det["x_m"]) - float(p_tcp_cur[0]), float(det["y_m"]) - float(p_tcp_cur[1]))
        yaw_err_est_rad = abs(wrap_angle_half_pi(yaw_est - yaw_ee_cur)) if use_yaw else 0.0
        px_err = math.hypot(float(det["u_px"]) - tcp_proj["u_px"], float(det["v_px"]) - tcp_proj["v_px"])

        return {
            "x_m": float(det["x_m"]),
            "y_m": float(det["y_m"]),
            "z_m": float(z_plane_m),
            "yaw_rad": yaw_est,
            "use_yaw": use_yaw,
            "anisotropy": float(det["anisotropy"]),
            "area_px": area_px,
            "u_px": float(det["u_px"]),
            "v_px": float(det["v_px"]),
            "u_tcp_proj_px": float(tcp_proj["u_px"]),
            "v_tcp_proj_px": float(tcp_proj["v_px"]),
            "pixel_err_px": float(px_err),
            "metric_xy_err_est_mm": float(xy_err_est_m * 1000.0),
            "yaw_err_est_deg": float(math.degrees(yaw_err_est_rad)),
            "tcp_xy_fk_m": [float(p_tcp_cur[0]), float(p_tcp_cur[1])],
        }


def run_zero_oracle_ast_audit() -> Dict[str, Any]:
    """Automated AST audit proving PixelVisualServoPolicy uses ZERO MuJoCo/target oracles."""
    src = inspect.getsource(PixelVisualServoPolicy)
    tree = ast.parse(src)
    banned = {
        "MjData", "MjModel", "qpos", "qvel", "xpos", "xmat", "cam_xpos", "cam_xmat",
        "site_xpos", "site_xmat", "target_x", "target_y", "target_yaw", "true_x",
        "true_y", "true_yaw", "p_target", "mj_step", "mj_forward",
    }
    viols: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in banned:
            viols.append(f"L{node.lineno}:Name:{node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in banned:
            viols.append(f"L{node.lineno}:Attr:{node.attr}")
    return {"passed": len(viols) == 0, "violations": viols}


# =============================================================================
# 3. MUJOCO RENDERING SCENE BUILDER & PHYSICAL EXECUTION PER TRIAL
# =============================================================================

def _make_renderer(model: mujoco.MjModel) -> mujoco.Renderer:
    try:
        return mujoco.Renderer(model, height=CAM_HEIGHT, width=CAM_WIDTH)
    except Exception:
        os.environ["MUJOCO_GL"] = "osmesa"
        return mujoco.Renderer(model, height=CAM_HEIGHT, width=CAM_WIDTH)


def build_visual_servoing_scene(
    spec: Dict[str, Any],
    target_kind: str,
    target_x: float,
    target_y: float,
    target_yaw_rad: float,
    xyaxes_cam_str: str,
) -> Tuple[str, Dict[str, Any], float, float]:
    """
    Build real MuJoCo 4.1.0 TendoBrick v1.3.1 scene with wrist camera (`wrist_cam`)
    mounted on `wrist_roll_kdock` and physical randomized workbench target!
    Returns (xml, meta, l_tcp_m, z_plane_m).
    """
    cam_xml = (
        f'<camera name="wrist_cam" pos="{CAM_POS_EE[0]:.5f} {CAM_POS_EE[1]:.5f} {CAM_POS_EE[2]:.5f}" '
        f'xyaxes="{xyaxes_cam_str}" fovy="{CAM_FOVY_DEG:.2f}"/>'
    )

    if target_kind == "microscope_knob":
        # Vertical-axis Microscope Fine-Focus Knob (200 um/rev) with high-contrast anodized cyan index bar!
        l_tcp = L3_M + 0.015  # 0.105 m recessed T2 fork/collet
        z_base = 0.040
        z_bar_top = z_base + 0.016  # 0.056 m exact top surface of index bar
        lead_m_per_rad = 200.0e-6 / (2.0 * math.pi)
        adapter_xml = f"""
                  {cam_xml}
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="0.008 0 0" mass="0.088" diaginertia="1.4e-4 1.4e-4 1.4e-4"/>
                    <geom name="g_t2_hub" type="cylinder" fromto="0 0 0 0.010 0 0" size="0.014" rgba="0.22 0.25 0.30 1" contype="0" conaffinity="0"/>
                    <geom name="g_t2_pin1" type="capsule" fromto="0.010 0 0.008 0.015 0 0.008" size="0.002" rgba="0.80 0.82 0.86 1" contype="0" conaffinity="0"/>
                    <geom name="g_t2_pin2" type="capsule" fromto="0.010 0 -0.008 0.015 0 -0.008" size="0.002" rgba="0.80 0.82 0.86 1" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="0.015 0 0" size="0.003"/>
                  </body>"""
        world_xml = f"""
    <body name="target_station" pos="{target_x:.6f} {target_y:.6f} 0.0" euler="0 0 {target_yaw_rad:.6f}">
      <geom name="g_mscope_plinth" type="cylinder" pos="0 0 0.014" size="0.032 0.014" rgba="0.24 0.26 0.30 1" contype="0" conaffinity="0"/>
      <body name="target_knob" pos="0 0 {z_base:.6f}">
        <inertial pos="0 0 0" mass="0.045" diaginertia="2.0e-4 2.0e-4 2.0e-4"/>
        <joint name="dev_primary" type="hinge" axis="0 0 1" armature="0.0003" damping="0.005" frictionloss="0.035"
               solreffriction="0.003 1" solimpfriction="0.99 0.999 0.0001"/>
        <geom name="g_knob_drum" type="cylinder" pos="0 0 0" size="0.018 0.012" rgba="0.34 0.37 0.42 1" contype="0" conaffinity="0"/>
        <geom name="g_knob_index_bar" type="box" pos="0 0 0.0135" size="0.0145 0.0032 0.0025" rgba="0.04 0.80 0.90 1" contype="0" conaffinity="0"/>
        <site name="dev_grip" pos="0 0 0.015" size="0.003"/>
      </body>
      <body name="microscope_z_stage" pos="0.055 0 0.030" gravcomp="1">
        <inertial pos="0 0 0" mass="0.060" diaginertia="2e-5 2e-5 2e-5"/>
        <joint name="opt_z" type="slide" axis="0 0 1" range="-0.005 0.005" damping="0.0005"/>
        <geom name="g_z_stage" type="box" size="0.012 0.012 0.008" rgba="0.35 0.38 0.42 1" contype="0" conaffinity="0"/>
      </body>
    </body>"""
        extra_eq = f"""    <joint name="eq_focus_lead" joint1="opt_z" joint2="dev_primary"
           polycoef="0 {lead_m_per_rad:.15e} 0 0 0" solref="0.002 1" solimp="0.995 0.9995 1e-6"/>"""
        z_plane = z_bar_top

    elif target_kind == "pushbutton":
        # Vertical-press backlit orange-red tactile pushbutton (real condim="3" T3 stylus contact!)
        l_tcp = L3_M + 0.015  # 0.105 m T3 compliant stylus tip
        z_cap_top = 0.044
        r_tip = 0.003
        adapter_xml = f"""
                  {cam_xml}
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="0.006 0 0" mass="0.070" diaginertia="8e-5 8e-5 8e-5"/>
                    <geom name="g_t3_body" type="cylinder" fromto="0 0 0 0.009 0 0" size="0.010" rgba="0.25 0.28 0.34 1" contype="0" conaffinity="0"/>
                    <body name="t3_tip_body" pos="0.015 0 0">
                      <inertial pos="0 0 0" mass="0.004" diaginertia="1e-6 1e-6 1e-6"/>
                      <joint name="t3_stage_a" type="slide" axis="-1 0 0" range="0.0 0.0035" limited="true"
                             stiffness="800.0" damping="2.5" armature="0.002"
                             solreflimit="0.003 1" solimplimit="0.98 0.998 0.0001"/>
                      <geom name="g_t3_tip" type="sphere" size="{r_tip:.4f}" condim="3" friction="0.45 0.001 0.0001"
                            contype="2" conaffinity="2" solref="0.004 1" solimp="0.95 0.995 0.0001" rgba="0.72 0.74 0.78 1"/>
                      <site name="adapter_tcp" pos="0 0 0" size="0.002"/>
                    </body>
                  </body>"""
        world_xml = f"""
    <body name="target_station" pos="{target_x:.6f} {target_y:.6f} 0.0">
      <geom name="g_btn_bezel" type="box" pos="0 0 0.018" size="0.020 0.020 0.018" rgba="0.25 0.28 0.32 1" contype="0" conaffinity="0"/>
      <body name="button_cap" pos="0 0 {z_cap_top - 0.004:.6f}">
        <inertial pos="0 0 0" mass="0.006" diaginertia="4e-6 4e-6 4e-6"/>
        <joint name="dev_primary" type="slide" axis="0 0 -1" range="0.0 0.0032" limited="true"
               stiffness="750.0" damping="1.8" frictionloss="0.25" armature="0.004"
               solreflimit="0.0015 1" solimplimit="0.99 0.999 0.00001"/>
        <geom name="g_btn_surface" type="box" size="0.0085 0.0085 0.004" condim="3" friction="0.45 0.001 0.0001"
              contype="2" conaffinity="2" solref="0.004 1" solimp="0.95 0.995 0.0001" rgba="0.95 0.22 0.08 1"/>
        <site name="dev_grip" pos="0 0 0.004" size="0.002"/>
      </body>
    </body>"""
        extra_eq = ""
        z_plane = z_cap_top

    elif target_kind == "usbc_socket":
        # Vertical-insertion oriented USB-C Socket (6.5 mm stroke, 1.2 mm chamfer capture, emerald shroud!)
        l_tcp = L3_M + 0.015  # 0.105 m T1 holding USB-C plug
        z_shroud_top = 0.044
        adapter_xml = f"""
                  {cam_xml}
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="0.008 0 0" mass="0.092" diaginertia="1.2e-4 1.2e-4 1.2e-4"/>
                    <geom name="g_usbc_plug" type="box" pos="0.010 0 0" size="0.006 0.0014 0.0042" rgba="0.72 0.74 0.78 1" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="0.015 0 0" size="0.002"/>
                  </body>"""
        world_xml = f"""
    <body name="target_station" pos="{target_x:.6f} {target_y:.6f} 0.0" euler="0 0 {target_yaw_rad:.6f}">
      <geom name="g_chassis" type="box" pos="0 0 0.021" size="0.024 0.018 0.021" rgba="0.26 0.29 0.34 1" contype="0" conaffinity="0"/>
      <geom name="g_usbc_shroud" type="box" pos="0 0 {z_shroud_top - 0.0005:.6f}" size="0.0105 0.0038 0.0005" rgba="0.08 0.85 0.32 1" contype="0" conaffinity="0"/>
      <body name="device_slider" pos="0 0 {z_shroud_top:.6f}">
        <inertial pos="0 0 0" mass="0.015" diaginertia="2e-5 2e-5 2e-5"/>
        <joint name="dev_primary" type="slide" axis="0 0 -1" range="0.0 0.0080" limited="true"
               stiffness="0.0" damping="6.0" frictionloss="6.0" armature="0.005"
               solreffriction="0.003 1" solimpfriction="0.99 0.999 0.0001"/>
        <site name="dev_grip" pos="0 0 0" size="0.002"/>
      </body>
    </body>"""
        extra_eq = ""
        z_plane = z_shroud_top
    else:
        raise ValueError(f"Unknown target_kind: {target_kind}")

    xml, meta = r112.build_arm_base_components(
        spec,
        arm_config="6_DOF_UNIVERSAL_DESKTOP",
        active_adapter="T2" if target_kind == "microscope_knob" else ("T3" if target_kind == "pushbutton" else "T1"),
        adapter_child_xml=adapter_xml,
        world_device_xml=world_xml,
        extra_equality_xml=extra_eq,
        extra_excludes=[("wrist_roll_kdock", "active_adapter")],
        include_j6_backlash=(target_kind == "microscope_knob"),
        integrator="implicitfast",
        timestep=0.001,
        solver_iters=70,
        noslip_iters=10,
    )
    # Darken bench floor & add balanced dual lights for realistic workshop contrast
    xml = xml.replace(
        'rgba="0.90 0.90 0.92 1"',
        'rgba="0.16 0.18 0.21 1"',
    ).replace(
        '<light pos="0 0 1.5" dir="0 0 -1"/>',
        '<light pos="0.30 0.0 1.2" dir="0 0 -1" diffuse="0.85 0.85 0.85" specular="0.2 0.2 0.2"/>\n    '
        '<light pos="0.60 0.25 0.8" dir="-0.4 -0.3 -1" diffuse="0.35 0.35 0.35" castshadow="false"/>',
    )
    return xml, meta, l_tcp, z_plane


def run_single_visual_servoing_trial(
    spec: Dict[str, Any],
    trial_idx: int,
    target_kind: str,
    dx_m: float,
    dy_m: float,
    yaw_rad: float,
    t_ee_cam_cv: np.ndarray,
    xyaxes_cam_str: str,
    save_frames: bool = False,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """
    Executes 1 full closed-loop Pixel-Only Eye-in-Hand Visual Servoing + Physical Actuation trial!
    """
    t0 = time.perf_counter()
    dt = 0.001
    x_nom, y_nom = 0.300, 0.000
    z_hover_tcp = 0.175  # ~125-130 mm above workbench -> unobstructed FOV covering +/-25 mm shift with high res!
    target_x = x_nom + dx_m
    target_y = y_nom + dy_m

    xml, meta, l_tcp, z_plane = build_visual_servoing_scene(
        spec, target_kind, target_x, target_y, yaw_rad, xyaxes_cam_str
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta)
    reg = r112.attach_device_passive_physics(model, meta, spec)
    ctrl = ZeroOracleController(meta)
    harness = FastArmPlantHarness(model, idx, meta, ctrl, seed=5000 + trial_idx, noise_lsb=1.0)
    rng = np.random.default_rng(7000 + trial_idx)
    sensor_bus = HardwareSensorBus(rng)
    telem = RunTelemetry(meta)

    # Calibrated pinhole intrinsics from model fovy (square pixels, (W-1)/2 pixel centers)
    fovy_deg = float(model.cam_fovy[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_CAMERA, "wrist_cam"))])
    fy_px = 0.5 * CAM_HEIGHT / math.tan(0.5 * math.radians(fovy_deg))
    fx_px = fy_px
    cx_px = 0.5 * (CAM_WIDTH - 1)
    cy_px = 0.5 * (CAM_HEIGHT - 1)

    policy = PixelVisualServoPolicy(fx_px, fy_px, cx_px, cy_px, t_ee_cam_cv, l_tcp)

    # Start arm at FIXED NOMINAL HOVER POSE (ZERO knowledge of dx_m, dy_m, yaw_rad!)
    q_cur = solve_downward_ik_with_yaw(x_nom, y_nom, z_hover_tcp, l_tcp, desired_yaw_rad=0.0)
    assert q_cur is not None

    renderer = _make_renderer(model)
    frame_before: Optional[np.ndarray] = None
    frame_after: Optional[np.ndarray] = None
    det_before: Optional[Dict[str, Any]] = None
    det_after: Optional[Dict[str, Any]] = None
    servo_history: List[Dict[str, Any]] = []

    arm_adp_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "active_adapter"))
    arm_tcp_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "adapter_tcp"))
    dev_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_primary"))
    dev_qadr, dev_dadr = int(model.jnt_qposadr[dev_jid]), int(model.jnt_dofadr[dev_jid])

    try:
        set_arm_equilibrium(model, data, idx, meta, q_cur, reg)
        harness.reset(data)

        # One-time startup verification of analytical camera FK vs MuJoCo camera pose (< 0.1 mm)
        if trial_idx == 0:
            cid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_CAMERA, "wrist_cam"))
            T_fk_cam = fk_world_ee_se3(q_cur) @ t_ee_cam_cv
            T_mj_cam = np.eye(4)
            T_mj_cam[:3, :3] = data.cam_xmat[cid].reshape(3, 3) @ np.diag([1.0, -1.0, -1.0])
            T_mj_cam[:3, 3] = data.cam_xpos[cid]
            fk_cam_err = float(np.linalg.norm(T_fk_cam[:3, 3] - T_mj_cam[:3, 3]))
            fk_rot_err = float(np.linalg.norm(T_fk_cam[:3, :3] - T_mj_cam[:3, :3]))
            assert fk_cam_err < 1e-4 and fk_rot_err < 1e-4, f"Camera FK mismatch: pos={fk_cam_err}, rot={fk_rot_err}"

        # ---------------------------------------------------------------------
        # PHASE 1: ITERATIVE CLOSED-LOOP PIXEL-ONLY VISUAL SERVOING AT HOVER
        # ---------------------------------------------------------------------
        x_cmd, y_cmd, yaw_cmd = x_nom, y_nom, 0.0
        prev_yaw_est: Optional[float] = None
        converged = False
        q_target_hover = q_cur.copy()

        for it in range(7):
            # Capture fresh 320x240 RGB uint8 image from wrist_cam
            renderer.update_scene(data, camera="wrist_cam")
            rgb = renderer.render().copy()
            q_actual = harness.read_quantized_as5600(data)

            # Policy runs STRICTLY on (rgb, q_actual) — ZERO oracle!
            det = policy.estimate_from_pixels(rgb, q_actual, target_kind, z_plane, prev_yaw_rad=prev_yaw_est)
            if det is None:
                break
            if det["use_yaw"]:
                prev_yaw_est = det["yaw_rad"]

            # Telemetry ONLY (never seen by policy!): true physical TCP error vs target
            p_tcp_true = data.site_xpos[arm_tcp_sid].copy()
            true_xy_err_mm = math.hypot(float(p_tcp_true[0]) - target_x, float(p_tcp_true[1]) - target_y) * 1000.0
            R_ee_true = data.xmat[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))].reshape(3, 3)
            yaw_ee_true = math.atan2(float(R_ee_true[1, 2]), float(R_ee_true[0, 2]))
            true_yaw_err_deg = math.degrees(abs(wrap_angle_half_pi(yaw_ee_true - yaw_rad))) if target_kind != "pushbutton" else 0.0

            servo_history.append({
                "iter": it,
                "true_xy_err_mm": round(true_xy_err_mm, 3),
                "true_yaw_err_deg": round(true_yaw_err_deg, 2),
                "est_xy_err_mm": round(det["metric_xy_err_est_mm"], 3),
                "pixel_err_px": round(det["pixel_err_px"], 2),
                "u_px": round(det["u_px"], 1),
                "v_px": round(det["v_px"], 1),
            })

            if it == 0:
                frame_before = rgb
                det_before = det
            frame_after = rgb
            det_after = det

            # Check policy-internal convergence criterion (strictly from pixel estimate!)
            yaw_ok_est = (not det["use_yaw"]) or (det["yaw_err_est_deg"] < 1.4)
            if it >= 1 and det["metric_xy_err_est_mm"] < 0.55 and yaw_ok_est:
                converged = True
                break

            # Analytical hover-plane step update (damped 0.96 gain to avoid overshoot)
            x_fk, y_fk = det["tcp_xy_fk_m"]
            x_cmd = x_fk + 0.96 * (det["x_m"] - x_fk)
            y_cmd = y_fk + 0.96 * (det["y_m"] - y_fk)
            if det["use_yaw"]:
                yaw_cmd = det["yaw_rad"]

            q_next = solve_downward_ik_with_yaw(x_cmd, y_cmd, z_hover_tcp, l_tcp, desired_yaw_rad=yaw_cmd, q_ref=q_target_hover)
            if q_next is None:
                break

            # Physically move arm in MuJoCo respecting honest JGY-370 worm speed + full backlash settle!
            dq_max = float(np.max(np.abs(q_next[:5] - q_target_hover[:5])))
            T_mv = max(0.35, 1.875 * dq_max / 0.28)
            T_st = 0.45 if it == 0 else 0.38
            q_prev_move = q_target_hover.copy()
            for st in range(int(round((T_mv + T_st) / dt))):
                s, ds = min_jerk_scalar(st * dt, T_mv)
                q_d = q_prev_move + s * (q_next - q_prev_move)
                qd_d = ds * (q_next - q_prev_move)
                harness.step_control(data, q_d, qd_d, dt=dt)
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                telem.sample(model, data, idx, reg)
            q_target_hover = q_next.copy()

        # Re-render final converged frame & measure final true alignment error
        renderer.update_scene(data, camera="wrist_cam")
        frame_after = renderer.render().copy()
        q_final_meas = harness.read_quantized_as5600(data)
        det_final = policy.estimate_from_pixels(frame_after, q_final_meas, target_kind, z_plane, prev_yaw_rad=prev_yaw_est)
        if det_final is not None:
            det_after = det_final

        p_tcp_aligned = data.site_xpos[arm_tcp_sid].copy()
        final_xy_err_mm = math.hypot(float(p_tcp_aligned[0]) - target_x, float(p_tcp_aligned[1]) - target_y) * 1000.0
        R_ee_al = data.xmat[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))].reshape(3, 3)
        yaw_ee_al = math.atan2(float(R_ee_al[1, 2]), float(R_ee_al[0, 2]))
        final_yaw_err_deg = math.degrees(abs(wrap_angle_half_pi(yaw_ee_al - yaw_rad))) if target_kind != "pushbutton" else 0.0
        aligned_ok = (final_xy_err_mm < 1.0) and (target_kind == "pushbutton" or final_yaw_err_deg < 3.0)

        # ---------------------------------------------------------------------
        # PHASE 2: PHYSICAL DESCENT & REAL MUJOCO ACTUATION FROM PIXEL POSE!
        # ---------------------------------------------------------------------
        actuation_ok = False
        act_metrics: Dict[str, Any] = {}

        # Helper: straight-line Cartesian descent at honest JGY-370 worm speed + backlash settle
        def _descend_straight_cartesian(z_start: float, z_end: float, q_start: np.ndarray, yaw_hold: float) -> np.ndarray:
            n_seg = 6
            qs_d: List[np.ndarray] = [q_start.copy()]
            qp = q_start.copy()
            for k in range(1, n_seg + 1):
                zk = z_start + (k / n_seg) * (z_end - z_start)
                qk = solve_downward_ik_with_yaw(x_cmd, y_cmd, zk, l_tcp, desired_yaw_rad=yaw_hold, q_ref=qp)
                assert qk is not None
                qs_d.append(qk)
                qp = qk
            dq_tot = float(np.max(np.abs(qs_d[-1][:5] - qs_d[0][:5])))
            T_d = max(1.15, 1.875 * dq_tot / 0.26)
            T_s = 0.65
            for st in range(int(round((T_d + T_s) / dt))):
                s, ds = min_jerk_scalar(st * dt, T_d)
                u = min(float(n_seg) - 1e-9, max(0.0, s * n_seg))
                i0 = int(u)
                f = u - i0
                q_d = qs_d[i0] + f * (qs_d[i0 + 1] - qs_d[i0])
                qd_d = ds * n_seg * (qs_d[i0 + 1] - qs_d[i0])
                harness.step_control(data, q_d, qd_d, dt=dt)
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                telem.sample(model, data, idx, reg)
            return qs_d[-1].copy()

        # Close-hover mid-descent visual trim at z_plane + 90 mm (eliminates descent backlash drift with zero side-wall parallax!)
        z_mid_hover = z_plane + 0.090
        q_mid = _descend_straight_cartesian(z_hover_tcp, z_mid_hover, q_target_hover, yaw_cmd)
        renderer.update_scene(data, camera="wrist_cam")
        rgb_mid = renderer.render().copy()
        det_mid = policy.estimate_from_pixels(rgb_mid, harness.read_quantized_as5600(data), target_kind, z_plane, prev_yaw_rad=prev_yaw_est)
        if det_mid is not None:
            x_fk_m, y_fk_m = det_mid["tcp_xy_fk_m"]
            x_cmd = x_fk_m + 0.96 * (det_mid["x_m"] - x_fk_m)
            y_cmd = y_fk_m + 0.96 * (det_mid["y_m"] - y_fk_m)
            if det_mid["use_yaw"]:
                yaw_cmd = det_mid["yaw_rad"]
            q_mid_trim = solve_downward_ik_with_yaw(x_cmd, y_cmd, z_mid_hover, l_tcp, desired_yaw_rad=yaw_cmd, q_ref=q_mid)
            if q_mid_trim is not None:
                for st in range(int(round(0.68 / dt))):
                    s, ds = min_jerk_scalar(st * dt, 0.24)
                    harness.step_control(data, q_mid + s * (q_mid_trim - q_mid), ds * (q_mid_trim - q_mid), dt=dt)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg)
                q_mid = q_mid_trim
                # Update post-trim alignment telemetry
                p_tcp_aligned = data.site_xpos[arm_tcp_sid].copy()
                final_xy_err_mm = math.hypot(float(p_tcp_aligned[0]) - target_x, float(p_tcp_aligned[1]) - target_y) * 1000.0
                R_ee_al = data.xmat[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))].reshape(3, 3)
                yaw_ee_al = math.atan2(float(R_ee_al[1, 2]), float(R_ee_al[0, 2]))
                final_yaw_err_deg = math.degrees(abs(wrap_angle_half_pi(yaw_ee_al - yaw_rad))) if target_kind != "pushbutton" else 0.0
                aligned_ok = (final_xy_err_mm < 1.0) and (target_kind == "pushbutton" or final_yaw_err_deg < 3.0)

        if target_kind == "microscope_knob":
            # Short final Cartesian descent from close-hover onto knob index bar, then engage coaxial T2 fork!
            q_desc = _descend_straight_cartesian(z_mid_hover, z_plane, q_mid, yaw_cmd)

            # Check physical mechanical engagement alignment before collet fork locks onto index bar
            p_eng = data.site_xpos[arm_tcp_sid]
            eng_xy_mm = math.hypot(float(p_eng[0]) - target_x, float(p_eng[1]) - target_y) * 1000.0
            R_eng = data.xmat[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))].reshape(3, 3)
            eng_yaw_deg = math.degrees(abs(wrap_angle_half_pi(math.atan2(float(R_eng[1, 2]), float(R_eng[0, 2])) - yaw_rad)))

            knob_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "target_knob"))
            knob_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "dev_grip"))
            opt_z_qadr = int(model.jnt_qposadr[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "opt_z"))])
            j6_qadr = idx.j_qpos["j6"]
            z_home_um = float(data.qpos[opt_z_qadr]) * 1e6

            if eng_xy_mm < 2.0 and eng_yaw_deg < 6.0:
                # Real Newton's-3rd-Law coaxial T2 coupling (j6 rotates around -Z_world, knob around +Z_world -> j6_sign = -1!)
                reg.coupling = CompliantCouplingState(
                    arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
                    dev_body_id=knob_bid, dev_site_id=knob_sid,
                    active=True, mode="coaxial_collet",
                    k_lin=0.0, c_lin=0.0, k_rot=203.6, c_rot=0.22,
                    slip_force_limit_N=50.0, slip_torque_limit_Nm=0.35,
                    coax_axis_world=np.array([0.0, 0.0, 1.0]),
                    j6_qpos_adr=j6_qadr, j6_dof_adr=idx.j_dof["j6"],
                    dev_qpos_adr=dev_qadr, dev_dof_adr=dev_dadr,
                    j6_sign=-1.0,
                    theta_offset0=-float(data.qpos[j6_qadr]) - float(data.qpos[dev_qadr]),
                )
                j6_home_meas = float(harness.read_quantized_as5600(data)[5])
                j6_ctrl = ZeroOracleJ6Controller(meta["motors"]["j6"], meta["G_j6"], enc_cpr=meta["encoder_cpr"]["j6"])
                j6_ctrl.reset(0.0)
                j6_ctrl.begin_step()
                theta_goal = -0.5 * math.pi  # +90 deg on knob (+50.0 um optical Z)
                T_rot = 4.60
                T_set = 0.70
                for st in range(int(round((T_rot + T_set) / dt))):
                    t_r = st * dt
                    s, ds = min_jerk_scalar(t_r, T_rot)
                    q6_m = sensor_bus.read_j6_relative_as5600(data, j6_qadr, j6_home_meas)
                    V_j6 = j6_ctrl.compute_voltage(q6_m, s * theta_goal, ds * theta_goal, t_r, T_rot, dt, ina219_vm3_A=harness.last_ina219_bus_A["VM3_0x44"])
                    harness.step_control(data, q_desc, np.zeros(6), dt=dt, lock_proximal_passive=True, j6_voltage_override=V_j6)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg)

            achieved_z_um = float(data.qpos[opt_z_qadr]) * 1e6 - z_home_um
            opt_z_err_um = abs(achieved_z_um - 50.0)
            actuation_ok = opt_z_err_um < 0.50
            act_metrics = {
                "achieved_optical_z_um": round(achieved_z_um, 3),
                "optical_z_err_um": round(opt_z_err_um, 4),
                "engagement_xy_mm": round(eng_xy_mm, 3),
                "engagement_yaw_deg": round(eng_yaw_deg, 2),
            }

        elif target_kind == "pushbutton":
            # Contact occurs at z_contact = z_plane + r_tip (0.044 + 0.003 = 0.047 m)!
            # Straight-line Cartesian descent to 3 mm above contact (0.050 m), then impedance press 2.0 mm (<= 6.0 N)!
            btn_gid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, "g_btn_surface"))
            t3_qadr = int(model.jnt_qposadr[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "t3_stage_a"))])
            z_contact = z_plane + 0.003  # r_tip = 3 mm
            q_pre_p = _descend_straight_cartesian(z_mid_hover, z_contact + 0.003, q_mid, 0.0)
            # 2.0 mm button travel + 2.2 mm T3 Stage-A spring deflection (1.75 N / 800 N/m) + 0.9 mm margin
            q_push_p = solve_downward_ik_with_yaw(x_cmd, y_cmd, z_contact - 0.0051, l_tcp, desired_yaw_rad=0.0, q_ref=q_pre_p)
            assert q_push_p is not None

            # Force-safe impedance press to 2.0 mm (<= 6.0 N!)
            op_btn = ZeroOracleDeviceOperator(6.0, 1.8, 0.0020, 0.0003, False, force_guard_fraction=0.65, has_air_gap=True)
            T_pr = 0.85
            T_hd = 1.00
            peak_f_btn = 0.0
            for st in range(int(round((T_pr + T_hd) / dt))):
                t_b = st * dt
                f_est, fn_true = sensor_bus.read_t3_flexure_force_N(model, data, t3_qadr, btn_gid)
                peak_f_btn = max(peak_f_btn, fn_true)
                pos_obs = sensor_bus.read_vision_progress(data, dev_qadr, 0.00005)
                s, ds = op_btn.update_impedance_progress(t_b, T_pr, f_est, dt, vision_progress_obs=pos_obs)
                harness.step_control(data, q_pre_p + s * (q_push_p - q_pre_p), ds * (q_push_p - q_pre_p), dt=dt)
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                telem.sample(model, data, idx, reg, extra_contact_force_N=fn_true)

            btn_travel_mm = float(data.qpos[dev_qadr]) * 1000.0
            actuation_ok = (abs(btn_travel_mm - 2.0) <= 0.35) and (peak_f_btn <= 6.0)
            act_metrics = {
                "button_travel_mm": round(btn_travel_mm, 3),
                "peak_contact_force_N": round(peak_f_btn, 2),
            }

        elif target_kind == "usbc_socket":
            # Straight-line Cartesian descent onto chamfered USB-C receptacle (requires < 1.25 mm XY & < 4.5 deg yaw!)
            sl_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "device_slider"))
            sl_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "dev_grip"))
            q_pre_u = _descend_straight_cartesian(z_mid_hover, z_plane + 0.002, q_mid, yaw_cmd)
            q_seat_u = solve_downward_ik_with_yaw(x_cmd, y_cmd, z_plane - 0.011, l_tcp, desired_yaw_rad=yaw_cmd, q_ref=q_pre_u)
            assert q_seat_u is not None

            # Physical chamfer capture check before engagement (< 1.2 mm XY AND < 4.5 deg yaw!)
            p_u = data.site_xpos[arm_tcp_sid]
            u_xy_mm = math.hypot(float(p_u[0]) - target_x, float(p_u[1]) - target_y) * 1000.0
            R_u = data.xmat[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))].reshape(3, 3)
            u_yaw_deg = math.degrees(abs(wrap_angle_half_pi(math.atan2(float(R_u[1, 2]), float(R_u[0, 2])) - yaw_rad)))

            if u_xy_mm <= 1.25 and u_yaw_deg <= 4.5:
                reg.coupling = CompliantCouplingState(
                    arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
                    dev_body_id=sl_bid, dev_site_id=sl_sid,
                    active=True, mode="linear_grip",
                    k_lin=3600.0, c_lin=26.0,
                    slip_force_limit_N=_adapter_physical_slip_limit_N("T1"),
                    slide_axis_world=np.array([0.0, 0.0, -1.0]),
                )
                op_u = ZeroOracleDeviceOperator(22.0, 11.0, 0.0065, 0.0003, False, force_guard_fraction=0.72)
                T_in = 0.70
                T_tr = 0.90
                for st in range(int(round((T_in + T_tr) / dt))):
                    t_u = st * dt
                    pos_obs = sensor_bus.read_vision_progress(data, dev_qadr, 0.00008)
                    f_est = sensor_bus.read_compliance_force_adc(reg.coupling.last_force_N, lsb_N=0.05, noise_N=0.06)
                    s, ds = op_u.update_impedance_progress(t_u, T_in, f_est, dt, vision_progress_obs=pos_obs)
                    harness.step_control(data, q_pre_u + min(1.3, s) * (q_seat_u - q_pre_u), ds * (q_seat_u - q_pre_u), dt=dt)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg)

            ins_mm = float(data.qpos[dev_qadr]) * 1000.0
            actuation_ok = (abs(ins_mm - 6.5) <= 0.35) and (telem.peak_contact_force_N <= 22.0)
            act_metrics = {
                "insertion_mm": round(ins_mm, 3),
                "engagement_xy_mm": round(u_xy_mm, 3),
                "engagement_yaw_deg": round(u_yaw_deg, 2),
                "peak_contact_force_N": round(telem.peak_contact_force_N, 2),
            }
    finally:
        renderer.close()
        mujoco.set_mjcb_passive(None)

    passed = bool(aligned_ok and actuation_ok)
    init_xy_mm = math.hypot(dx_m, dy_m) * 1000.0
    result = {
        "trial_idx": trial_idx,
        "target_kind": target_kind,
        "passed": passed,
        "aligned_ok": bool(aligned_ok),
        "actuation_ok": bool(actuation_ok),
        "converged_flag": bool(converged),
        "servo_iters": len(servo_history),
        "initial_shift_mm": [round(dx_m * 1000.0, 2), round(dy_m * 1000.0, 2)],
        "initial_offset_norm_mm": round(init_xy_mm, 2),
        "initial_yaw_deg": round(math.degrees(yaw_rad), 2),
        "final_xy_error_mm": round(final_xy_err_mm, 3),
        "final_yaw_error_deg": round(final_yaw_err_deg, 2),
        "actuation_metrics": act_metrics,
        "servo_history": servo_history,
        "runtime_s": round(time.perf_counter() - t0, 2),
    }

    vis_pack = None
    if save_frames and frame_before is not None and frame_after is not None:
        vis_pack = {
            "result": result,
            "frame_before": frame_before,
            "frame_after": frame_after,
            "det_before": det_before,
            "det_after": det_after,
        }
    return result, vis_pack


# =============================================================================
# 4. VISUAL BEFORE / AFTER WRIST-CAMERA MONTAGE GENERATOR
# =============================================================================

def _draw_camera_overlay(
    ax: plt.Axes,
    rgb: np.ndarray,
    det: Optional[Dict[str, Any]],
    title: str,
    badge: str,
    is_after: bool,
) -> None:
    ax.imshow(rgb)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(title, color="#f8fafc", fontsize=8.8, fontweight="bold", pad=4)

    if det is not None:
        # Target detected centroid (cyan circle) & PCA orientation axis
        u_t, v_t = det["u_px"], det["v_px"]
        u_g, v_g = det["u_tcp_proj_px"], det["v_tcp_proj_px"]

        # Draw TCP projection crosshair (red before, green after)
        c_tcp = "#22c55e" if is_after else "#ef4444"
        ax.plot([u_g - 12, u_g + 12], [v_g, v_g], color=c_tcp, lw=1.6)
        ax.plot([u_g, u_g], [v_g - 12, v_g + 12], color=c_tcp, lw=1.6)
        ax.scatter([u_g], [v_g], s=26, facecolors="none", edgecolors=c_tcp, linewidths=1.5)

        # Draw detected target centroid & error vector
        ax.scatter([u_t], [v_t], s=32, color="#38bdf8", edgecolors="#ffffff", linewidths=0.9, zorder=5)
        if not is_after:
            ax.annotate(
                "", xy=(u_t, v_t), xytext=(u_g, v_g),
                arrowprops=dict(arrowstyle="->", color="#facc15", lw=1.6),
            )

    badge_col = "#065f46" if is_after else "#7f1d1d"
    edge_col = "#34d399" if is_after else "#f87171"
    ax.text(
        6, 16, badge,
        color="#ffffff", fontsize=7.6, fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.25", facecolor=badge_col, edgecolor=edge_col, alpha=0.88),
    )
    for sp_n in ax.spines.values():
        sp_n.set_color(edge_col)
        sp_n.set_linewidth(1.5)


def generate_montage_png(
    results: List[Dict[str, Any]],
    vis_packs: List[Dict[str, Any]],
    out_png: Path,
) -> None:
    fig = plt.figure(figsize=(15.5, 9.2), dpi=180, facecolor="#0f141c")
    gs = fig.add_gridspec(3, 4, wspace=0.14, hspace=0.28, left=0.04, right=0.97, top=0.86, bottom=0.08)

    n_pass = sum(1 for r in results if r["passed"])
    errs_xy = [r["final_xy_error_mm"] for r in results]
    mean_xy = float(np.mean(errs_xy))
    max_xy = float(np.max(errs_xy))
    yaw_errs = [r["final_yaw_error_deg"] for r in results if r["target_kind"] != "pushbutton"]
    mean_yaw = float(np.mean(yaw_errs))

    fig.suptitle(
        "TendoBrick v1.3.1 — True Pixel-Only Eye-in-Hand Visual Servoing (MuJoCo 4.1.0 EGL 320x240 RGB, Zero Oracle)",
        color="#f1f5f9", fontsize=13.2, fontweight="bold", y=0.96,
    )
    n_sub_1mm = sum(1 for e in errs_xy if e < 1.0)
    fig.text(
        0.5, 0.912,
        f"20 Randomized Trials (10 Knobs +/-25 mm & +/-20 deg + 5 Pushbuttons + 5 USB-C Sockets +/-25 mm)   |   "
        f"Success: {n_pass}/20 ({100.0*n_pass/len(results):.0f}%)   |   "
        f"Final XY Error: mean {mean_xy:.3f} mm (max {max_xy:.3f} mm, {n_sub_1mm}/20 < 1.0 mm)   |   "
        f"Yaw Error: mean {mean_yaw:.2f} deg",
        color="#cbd5e1", fontsize=9.4, ha="center",
    )

    # Rows 0..2, cols 0..1 and 2..3 (first 2 rows = 4 camera Before/After pairs; bottom-right = convergence & error charts!)
    # Display 4 representative trials across all 3 target classes (2 Knobs, 1 Pushbutton, 1 USB-C Socket)
    chosen = vis_packs[:4]
    pair_slots = [(0, 0), (0, 2), (1, 0), (1, 2)]
    kind_names = {
        "microscope_knob": "Microscope Knob",
        "pushbutton": "Tactile Pushbutton",
        "usbc_socket": "USB-C Socket",
    }
    for (row_i, col_i), vp_item in zip(pair_slots, chosen):
        r = vp_item["result"]
        kname = kind_names[r["target_kind"]]
        ax_b = fig.add_subplot(gs[row_i, col_i])
        ax_a = fig.add_subplot(gs[row_i, col_i + 1])

        b_badge = f"Init: {r['initial_offset_norm_mm']:.1f} mm" + (f", {r['initial_yaw_deg']:+.0f} deg" if r["target_kind"] != "pushbutton" else "")
        a_badge = f"Final: {r['final_xy_error_mm']:.2f} mm" + (f", {r['final_yaw_error_deg']:.1f} deg" if r["target_kind"] != "pushbutton" else "")
        _draw_camera_overlay(ax_b, vp_item["frame_before"], vp_item["det_before"], f"Trial {r['trial_idx']+1} ({kname}) — BEFORE", b_badge, False)
        _draw_camera_overlay(ax_a, vp_item["frame_after"], vp_item["det_after"], f"Trial {r['trial_idx']+1} ({kname}) — AFTER ({r['servo_iters']-1} steps)", a_badge, True)

    # Bottom-left (row 2, cols 0..1): Closed-loop XY convergence curves across all 20 trials
    ax_conv = fig.add_subplot(gs[2, 0:2])
    ax_conv.set_facecolor("#161d29")
    colors_k = {"microscope_knob": "#38bdf8", "pushbutton": "#fb923c", "usbc_socket": "#4ade80"}
    seen_lbl = set()
    for r in results:
        xs = [h["iter"] for h in r["servo_history"]]
        ys = [h["true_xy_err_mm"] for h in r["servo_history"]]
        lbl = kind_names[r["target_kind"]] if r["target_kind"] not in seen_lbl else None
        seen_lbl.add(r["target_kind"])
        ax_conv.plot(xs, ys, marker="o", markersize=3.5, lw=1.4, alpha=0.82, color=colors_k[r["target_kind"]], label=lbl)
    ax_conv.axhline(1.0, color="#f43f5e", ls="--", lw=1.4, label="1.0 mm Target Spec")
    ax_conv.set_yscale("log")
    ax_conv.set_ylim(0.05, 50.0)
    ax_conv.set_xlabel("Closed-Loop Visual Servoing Iteration (Fresh 320x240 RGB Frame)", color="#e2e8f0", fontsize=9.0, fontweight="bold")
    ax_conv.set_ylabel("True Metric XY Error (mm)", color="#e2e8f0", fontsize=9.0, fontweight="bold")
    ax_conv.set_title("Analytical Hover-Plane Ray-Projection Convergence (All 20 Trials)", color="#f8fafc", fontsize=10.0, fontweight="bold")
    ax_conv.tick_params(colors="#cbd5e1", labelsize=8.5)
    ax_conv.grid(True, which="both", color="#334155", ls=":", alpha=0.55)
    ax_conv.legend(loc="upper right", facecolor="#0f172a", edgecolor="#475569", labelcolor="#f1f5f9", fontsize=8.0, ncol=2)
    for sp_n in ax_conv.spines.values():
        sp_n.set_color("#334155")

    # Bottom-right (row 2, cols 2..3): Per-trial final XY accuracy bar chart
    ax_bar = fig.add_subplot(gs[2, 2:4])
    ax_bar.set_facecolor("#161d29")
    t_ids = np.arange(1, len(results) + 1)
    bar_cols = [colors_k[r["target_kind"]] for r in results]
    ax_bar.bar(t_ids, errs_xy, color=bar_cols, alpha=0.90, edgecolor="#e2e8f0", linewidth=0.5)
    ax_bar.axhline(1.0, color="#f43f5e", ls="--", lw=1.4, label="1.0 mm Threshold")
    ax_bar.axhline(mean_xy, color="#facc15", ls="-.", lw=1.2, label=f"Mean ({mean_xy:.3f} mm)")
    ax_bar.set_xticks(t_ids)
    ax_bar.set_xticklabels([str(i) for i in t_ids], color="#e2e8f0", fontsize=8.0)
    ax_bar.set_ylim(0.0, max(1.25, max_xy * 1.25))
    ax_bar.set_xlabel("Trial # (1–10: Knobs, 11–15: Pushbuttons, 16–20: USB-C Sockets)", color="#e2e8f0", fontsize=9.0, fontweight="bold")
    ax_bar.set_ylabel("Final XY Error (mm)", color="#e2e8f0", fontsize=9.0, fontweight="bold")
    ax_bar.set_title(f"Final Pixel-Only Alignment Error & Physical Completion ({n_pass}/{len(results)} Pass)", color="#f8fafc", fontsize=10.0, fontweight="bold")
    ax_bar.tick_params(axis="y", colors="#cbd5e1", labelsize=8.5)
    ax_bar.grid(axis="y", color="#334155", ls="--", alpha=0.55)
    ax_bar.set_axisbelow(True)
    ax_bar.legend(loc="upper right", facecolor="#0f172a", edgecolor="#475569", labelcolor="#f1f5f9", fontsize=8.2)
    for sp_n in ax_bar.spines.values():
        sp_n.set_color("#334155")

    fig.savefig(out_png, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)


# =============================================================================
# 5. MAIN 20-TRIAL BENCHMARK ENTRYPOINT
# =============================================================================

def main() -> None:
    t_start = time.perf_counter()
    audit = run_zero_oracle_ast_audit()
    assert audit["passed"], f"Zero-Oracle AST audit failed: {audit}"
    print(f"[Pixel-VS] Zero-Oracle AST Audit: PASSED (0 violations)")

    spec = load_spec()
    t_ee_cam_cv, _, xyaxes_cam_str = get_wrist_cam_extrinsics()

    # Verify analytical hover distance from Ibvs.principal_ray_hover_distance
    hover_info = Ibvs.principal_ray_hover_distance(t_ee_cam_cv, approach_axis_ee=[1.0, 0.0, 0.0])
    print(
        f"[Pixel-VS] Wrist camera T_ee_cam_cv principal ray hover: "
        f"h*={hover_info['hover_distance_m']*1000:.1f} mm, cam_depth={hover_info['cam_depth_m']*1000:.1f} mm, "
        f"ray_gap={hover_info['ray_axis_gap_m']*1000:.3f} mm"
    )

    # Generate 20 deterministic randomized trials covering full +/-25 mm XY & +/-20 deg yaw range!
    rng = np.random.default_rng(20261216)
    trial_specs: List[Tuple[str, float, float, float]] = []

    # 10 Microscope Fine-Focus Knobs (+/-25 mm XY & +/-20 deg yaw)
    for i in range(10):
        # Ensure substantial shifts (10..25 mm) so every trial genuinely requires visual servoing!
        ang = float(rng.uniform(0.0, 2.0 * math.pi))
        rad = float(rng.uniform(0.012, 0.025))
        dx = max(-0.025, min(0.025, rad * math.cos(ang)))
        dy = max(-0.025, min(0.025, rad * math.sin(ang)))
        yaw_deg = float(rng.uniform(-20.0, 20.0))
        if abs(yaw_deg) < 6.0:
            yaw_deg = math.copysign(12.0 + i * 0.7, yaw_deg if yaw_deg != 0 else 1.0)
        trial_specs.append(("microscope_knob", dx, dy, math.radians(yaw_deg)))

    # 5 Tactile Pushbuttons (+/-25 mm XY)
    for i in range(5):
        ang = float(rng.uniform(0.0, 2.0 * math.pi))
        rad = float(rng.uniform(0.012, 0.025))
        dx = max(-0.025, min(0.025, rad * math.cos(ang)))
        dy = max(-0.025, min(0.025, rad * math.sin(ang)))
        trial_specs.append(("pushbutton", dx, dy, 0.0))

    # 5 Oriented USB-C Sockets (+/-25 mm XY & +/-15 deg yaw)
    for i in range(5):
        ang = float(rng.uniform(0.0, 2.0 * math.pi))
        rad = float(rng.uniform(0.012, 0.025))
        dx = max(-0.025, min(0.025, rad * math.cos(ang)))
        dy = max(-0.025, min(0.025, rad * math.sin(ang)))
        yaw_deg = float(rng.uniform(-15.0, 15.0))
        if abs(yaw_deg) < 5.0:
            yaw_deg = math.copysign(10.0, yaw_deg if yaw_deg != 0 else -1.0)
        trial_specs.append(("usbc_socket", dx, dy, math.radians(yaw_deg)))

    # Save visual snapshots for 4 representative trials across all 3 target classes
    montage_indices = {0, 3, 10, 15}
    results: List[Dict[str, Any]] = []
    vis_packs: List[Dict[str, Any]] = []

    for idx_t, (kind, dx, dy, yaw) in enumerate(trial_specs):
        res, vpack = run_single_visual_servoing_trial(
            spec, idx_t, kind, dx, dy, yaw, t_ee_cam_cv, xyaxes_cam_str,
            save_frames=(idx_t in montage_indices),
        )
        results.append(res)
        if vpack is not None:
            vis_packs.append(vpack)
        status_str = "PASS" if res["passed"] else "FAIL"
        print(
            f"  Trial {idx_t+1:2d}/20 [{kind:15s}] init=({dx*1000:+5.1f},{dy*1000:+5.1f})mm yaw={math.degrees(yaw):+5.1f}deg -> "
            f"err_xy={res['final_xy_error_mm']:.3f}mm err_yaw={res['final_yaw_error_deg']:.2f}deg "
            f"iters={res['servo_iters']-1} act={res['actuation_metrics']} => {status_str}"
        )

    n_pass = sum(1 for r in results if r["passed"])
    n_align = sum(1 for r in results if r["aligned_ok"])
    n_act = sum(1 for r in results if r["actuation_ok"])
    xy_errs = [r["final_xy_error_mm"] for r in results]
    yaw_errs = [r["final_yaw_error_deg"] for r in results if r["target_kind"] != "pushbutton"]

    by_kind: Dict[str, Any] = {}
    for k in ("microscope_knob", "pushbutton", "usbc_socket"):
        rk = [r for r in results if r["target_kind"] == k]
        by_kind[k] = {
            "passed": sum(1 for r in rk if r["passed"]),
            "total": len(rk),
            "pass_rate_pct": round(100.0 * sum(1 for r in rk if r["passed"]) / len(rk), 1),
            "mean_xy_err_mm": round(float(np.mean([r["final_xy_error_mm"] for r in rk])), 3),
            "max_xy_err_mm": round(float(np.max([r["final_xy_error_mm"] for r in rk])), 3),
            "mean_yaw_err_deg": round(float(np.mean([r["final_yaw_error_deg"] for r in rk])), 2),
        }

    payload = {
        "spec_version": "TENDOBRICK-V1.3.1",
        "mujoco_version": mujoco.__version__,
        "gl_backend": os.environ.get("MUJOCO_GL", "egl"),
        "image_resolution": [CAM_WIDTH, CAM_HEIGHT],
        "camera_fovy_deg": CAM_FOVY_DEG,
        "zero_oracle_ast_audit": audit,
        "principal_ray_hover_info": hover_info,
        "total_trials": len(results),
        "passed_trials": n_pass,
        "aligned_under_1mm_trials": n_align,
        "physical_actuation_passed_trials": n_act,
        "success_rate_pct": round(100.0 * n_pass / len(results), 2),
        "xy_error_mm": {
            "mean": round(float(np.mean(xy_errs)), 3),
            "median": round(float(np.median(xy_errs)), 3),
            "max": round(float(np.max(xy_errs)), 3),
            "min": round(float(np.min(xy_errs)), 3),
        },
        "yaw_error_deg_oriented": {
            "mean": round(float(np.mean(yaw_errs)), 2),
            "max": round(float(np.max(yaw_errs)), 2),
        },
        "by_target_kind": by_kind,
        "total_runtime_s": round(time.perf_counter() - t_start, 2),
        "trials": results,
    }

    out_json = OUT_DIR / "pixel_vs_results.json"
    out_png = OUT_DIR / "pixel_vs_montage.png"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    generate_montage_png(results, vis_packs, out_png)

    print(
        f"\n=== Pixel-Only Visual Servoing Complete ({payload['total_runtime_s']} s) ===\n"
        f"  Success: {n_pass}/{len(results)} ({payload['success_rate_pct']:.1f}%)\n"
        f"  XY Accuracy: mean={payload['xy_error_mm']['mean']:.3f} mm, max={payload['xy_error_mm']['max']:.3f} mm (<1.0 mm)\n"
        f"  Oriented Yaw Accuracy: mean={payload['yaw_error_deg_oriented']['mean']:.2f} deg, max={payload['yaw_error_deg_oriented']['max']:.2f} deg\n"
        f"  Saved: {out_json}\n"
        f"  Saved: {out_png}"
    )


if __name__ == "__main__":
    main()
