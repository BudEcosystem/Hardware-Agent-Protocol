"""Simulation-side MuJoCo Studio plugin for TendoBrick v1.3.1 6-DOF Universal Arm.

Builds a visually crisp, physically grounded MjSpec scene of the canonical
TendoBrick v1.3.1 desktop workstation:
  - Weighted 220x220x18 mm MDF base + IEC 60204-1 Cat-0 red mushroom E-stop + green reset
  - Stationary pedestal turret + 6061-T6 hollow aluminum J1 shaft + parallel AS5600 encoder
  - Rotating Ø190 mm J1 carousel with 4x JGY-370 worm muscle pods (brass hex hubs,
    orange/teal two-zone capstan drums), rear P6 ESP32/TB6612/INA219 controller saddle,
    and twin J2 shoulder towers
  - Orange R=64 mm J2 / R=48 mm J3 spoked pulleys, anthracite/CFRP L1 (205 mm) & L2 (205 mm)
    open Warren trusses, and forearm P2 TSA booster pod with animated pushrod
  - J4/J5 split-axle differential wrist + L3 (90 mm) hollow 6061-T6 J6 roll bay with local
    N20 4:1 capstan + parallel AS5600 counter-shaft
  - P5 K-DOCK Master Flange with live switchable T1-T5 tool adapters (T1 attaches our
    SimReady audited Fin-Ray gripper; T4 includes live preloaded nailgun recoil slide)
  - 5-Bay closed-loop dual-rail 6-deg ATC cam rack at R=260 mm holding parked adapters
  - Optical Microscope Fine-Focus Station (interactive knob + Z-stage) & Target Machine Panel

Hot-reloads cleanly on save (`HotReloadEvent -> self.handle.reload()`).
"""

from __future__ import annotations

import math
import os
import pathlib

import messages as user_messages
import mujoco
from mujoco.studio import messages
from mujoco.studio import plugin
import numpy as np

STUDIO_DIR = pathlib.Path(os.path.abspath(__file__)).parent
T1_ASSET_XML = STUDIO_DIR / "assets" / "tendobrick_kdock_gripper" / "model.xml"
SCENE_XML = STUDIO_DIR / "scene.xml"

# Canonical TendoBrick v1.3.1 physical constants (from spec/architecture.json)
V_BUS_NOMINAL = 11.8  # V (12V 5A SMPS trimmed to 11.8 V)
L1_M = 0.205
L2_M = 0.205
L3_M = 0.090
Z_MDF_M = 0.018
Z_PED_M = 0.054
Z_DECK_M = Z_MDF_M + Z_PED_M  # 0.072 m
Z_SH_REL_M = 0.115            # 0.187 m world Z for J2 shoulder axle
R_RACK_M = 0.260

HOME_Q_DEG = (0.0, 52.0, -76.0, -18.0, 0.0, 0.0)
JOINT_NAMES = (
    "j1_yaw",
    "j2_shoulder",
    "j3_elbow",
    "j4_wrist_pitch",
    "j5_wrist_yaw",
    "j6_roll",
)
# Clamped actuator torque limits (N*m) matching v1.3.1 continuous/clamped specs
JOINT_TAU_LIMITS = (3.6, 12.0, 8.5, 3.2, 3.2, 0.85)
# Passive single-start all-metal worm self-lock axes (J2, J3, J4, J5)
WORM_LOCK_INDICES = (1, 2, 3, 4)
WORM_STALL_CAPS = (0.0, 19.6, 14.7, 3.6, 3.6, 0.0)

BAY_ANGLES_DEG = (-50.0, -25.0, 0.0, 25.0, 50.0)
ADAPTER_BAY_INDEX = {"T1": 0, "T2": 1, "T3": 2, "T4": 3, "T5": 4}

# Microscope station at R=429 mm, angle=-83 deg (generous clearance past -50 deg rack Bay 1)
MICROSCOPE_POS = (0.055, -0.425, 0.0)
# Target industrial machine panel at R=455 mm, angle=+75 deg (flush in front of T4 nailgun nose)
PANEL_POS = (0.115, 0.440, 0.0)


def _add_materials(spec: mujoco.MjSpec) -> None:
  """Register TendoBrick v1.3.1 Filament PBR materials & workbench textures."""
  spec.add_texture(
      type=mujoco.mjtTexture.mjTEXTURE_SKYBOX,
      builtin=mujoco.mjtBuiltin.mjBUILTIN_GRADIENT,
      rgb1=[0.78, 0.84, 0.91],
      rgb2=[0.18, 0.22, 0.28],
      width=512,
      height=3072,
  )
  spec.add_texture(
      name="bench_grid",
      type=mujoco.mjtTexture.mjTEXTURE_2D,
      builtin=mujoco.mjtBuiltin.mjBUILTIN_CHECKER,
      mark=mujoco.mjtMark.mjMARK_EDGE,
      rgb1=[0.24, 0.27, 0.31],
      rgb2=[0.20, 0.23, 0.27],
      markrgb=[0.36, 0.40, 0.46],
      width=300,
      height=300,
  )
  floor_mat = spec.add_material(
      name="bench_floor",
      texrepeat=[8, 8],
      texuniform=True,
      reflectance=0.08,
      roughness=0.68,
  )
  floor_mat.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = "bench_grid"

  mats = {
      "petg_dark": ([0.14, 0.16, 0.19, 1.0], 0.02, 0.42),
      "petg_slate": ([0.34, 0.37, 0.41, 1.0], 0.02, 0.38),
      "petg_light": ([0.72, 0.75, 0.78, 1.0], 0.02, 0.44),
      "petg_orange": ([0.90, 0.32, 0.05, 1.0], 0.02, 0.28),
      "petg_teal": ([0.06, 0.56, 0.62, 1.0], 0.02, 0.30),
      "cfrp": ([0.07, 0.08, 0.09, 1.0], 0.20, 0.24),
      "aluminum": ([0.78, 0.81, 0.85, 1.0], 0.92, 0.20),
      "brass": ([0.84, 0.60, 0.16, 1.0], 0.94, 0.22),
      "chrome": ([0.88, 0.90, 0.94, 1.0], 0.98, 0.10),
      "steel_dark": ([0.22, 0.25, 0.30, 1.0], 0.88, 0.28),
      "motor_can": ([0.64, 0.67, 0.71, 1.0], 0.90, 0.26),
      "gold": ([0.95, 0.74, 0.16, 1.0], 0.98, 0.14),
      "pcb_green": ([0.06, 0.36, 0.14, 1.0], 0.04, 0.30),
      "pcb_blue": ([0.06, 0.20, 0.62, 1.0], 0.04, 0.28),
      "pcb_purple": ([0.34, 0.10, 0.48, 1.0], 0.04, 0.28),
      "ic_black": ([0.07, 0.07, 0.09, 1.0], 0.05, 0.34),
      "estop_red": ([0.86, 0.06, 0.06, 1.0], 0.05, 0.18),
      "estop_yellow": ([0.94, 0.72, 0.04, 1.0], 0.04, 0.26),
      "green_btn": ([0.08, 0.68, 0.20, 1.0], 0.04, 0.22),
      "mdf_wood": ([0.62, 0.48, 0.32, 1.0], 0.0, 0.74),
      "dyneema": ([0.94, 0.97, 1.00, 1.0], 0.0, 0.34),
      "epdm_rubber": ([0.08, 0.09, 0.10, 1.0], 0.0, 0.80),
      "silicone_teal": ([0.08, 0.66, 0.70, 1.0], 0.0, 0.34),
      "silicone_orange": ([0.92, 0.34, 0.08, 1.0], 0.0, 0.34),
      "syringe_clear": ([0.86, 0.93, 0.98, 0.55], 0.05, 0.10),
      "screen_glow": ([0.10, 0.34, 0.52, 1.0], 0.05, 0.18),
      "nailgun_yellow": ([0.95, 0.75, 0.08, 1.0], 0.04, 0.30),
  }
  for name, (rgba, metallic, roughness) in mats.items():
    spec.add_material(
        name=name, rgba=rgba, metallic=metallic, roughness=roughness
    )


def _add_vis_box(parent, name, pos, size, mat, euler=(0, 0, 0)):
  return parent.add_geom(
      name=name,
      type=mujoco.mjtGeom.mjGEOM_BOX,
      pos=pos,
      size=size,
      euler=euler,
      material=mat,
      contype=0,
      conaffinity=0,
      mass=0,
      density=0,
  )


def _add_vis_cyl(parent, name, pos, radius, half_len, mat, euler=(0, 0, 0)):
  return parent.add_geom(
      name=name,
      type=mujoco.mjtGeom.mjGEOM_CYLINDER,
      pos=pos,
      size=[radius, half_len, 0],
      euler=euler,
      material=mat,
      contype=0,
      conaffinity=0,
      mass=0,
      density=0,
  )


def _add_vis_capsule(parent, name, p1, p2, radius, mat):
  return parent.add_geom(
      name=name,
      type=mujoco.mjtGeom.mjGEOM_CAPSULE,
      fromto=[*p1, *p2],
      size=[radius, 0, 0],
      material=mat,
      contype=0,
      conaffinity=0,
      mass=0,
      density=0,
  )


def _add_vis_sphere(parent, name, pos, radius, mat):
  return parent.add_geom(
      name=name,
      type=mujoco.mjtGeom.mjGEOM_SPHERE,
      pos=pos,
      size=[radius, 0, 0],
      material=mat,
      contype=0,
      conaffinity=0,
      mass=0,
      density=0,
  )


def _add_spoked_pulley(parent, prefix, radius, width, y_offset, n_spokes=5, mat="petg_orange"):
  """Build a crisp spoked pulley rim (outer ring segments + spokes + hub)."""
  n_rim = 20
  r_mid = radius - 0.0025
  seg_half = math.pi * r_mid / n_rim + 0.0008
  for i in range(n_rim):
    ang = 2.0 * math.pi * i / n_rim
    x = r_mid * math.cos(ang)
    z = r_mid * math.sin(ang)
    _add_vis_box(
        parent,
        f"{prefix}_rim_{i}",
        [x, y_offset, z],
        [0.0028, width * 0.5, seg_half],
        mat,
        euler=[0, -ang, 0],
    )
  for k in range(n_spokes):
    ang = 2.0 * math.pi * k / n_spokes
    p1 = [0.008 * math.cos(ang), y_offset, 0.008 * math.sin(ang)]
    p2 = [(radius - 0.004) * math.cos(ang), y_offset, (radius - 0.004) * math.sin(ang)]
    _add_vis_capsule(parent, f"{prefix}_spoke_{k}", p1, p2, 0.0028, mat)
  _add_vis_cyl(
      parent,
      f"{prefix}_hub",
      [0, y_offset, 0],
      0.011,
      width * 0.6,
      mat,
      euler=[math.pi / 2, 0, 0],
  )


def _add_warren_truss(parent, prefix, length, width, depth, rod_y, n_bays=5):
  """Build signature TendoBrick anthracite/CFRP twin-rod open Warren truss."""
  # Twin black pultruded Ø4 mm CFRP rods
  for s_name, sy in (("L", +rod_y), ("R", -rod_y)):
    _add_vis_cyl(
        parent,
        f"{prefix}_cfrp_{s_name}",
        [length * 0.5, sy, 0.0],
        0.0020,
        length * 0.47,
        "cfrp",
        euler=[0, math.pi / 2, 0],
    )
    # Upper & lower PETG truss chords flanking CFRP rods
    for cz_name, cz in (("top", +depth * 0.42), ("bot", -depth * 0.42)):
      _add_vis_box(
          parent,
          f"{prefix}_chord_{s_name}_{cz_name}",
          [length * 0.5, sy, cz],
          [length * 0.44, 0.0024, 0.0022],
          "petg_dark",
      )
    # Diagonal Warren struts
    x0 = 0.015
    x1 = length - 0.015
    dx = (x1 - x0) / n_bays
    for b in range(n_bays):
      xa = x0 + b * dx
      xb = xa + dx
      za = +depth * 0.38 if (b % 2 == 0) else -depth * 0.38
      zb = -za
      _add_vis_capsule(
          parent,
          f"{prefix}_diag_{s_name}_{b}",
          [xa, sy, za],
          [xb, sy, zb],
          0.0018,
          "petg_dark",
      )
  # End bayonet collar bulkheads
  for e_name, ex in (("prox", 0.016), ("dist", length - 0.016)):
    _add_vis_box(
        parent,
        f"{prefix}_collar_{e_name}_top",
        [ex, 0.0, +depth * 0.42],
        [0.006, width * 0.5, 0.0025],
        "petg_slate",
    )
    _add_vis_box(
        parent,
        f"{prefix}_collar_{e_name}_bot",
        [ex, 0.0, -depth * 0.42],
        [0.006, width * 0.5, 0.0025],
        "petg_slate",
    )


def _add_parked_adapter_visuals(parent, prefix, adapter_id):
  """Add crisp canonical visual geometry for T1-T5 tool adapters (local +Z up from mating plate)."""
  # Common K-DOCK Ø74 mm passive tool plate + ±X rack ears + 3x chrome Maxwell balls
  _add_vis_cyl(parent, f"{prefix}_plate", [0, 0, 0.006], 0.037, 0.0055, "petg_slate")
  _add_vis_box(parent, f"{prefix}_ear_px", [0.039, 0, 0.006], [0.004, 0.008, 0.003], "petg_orange")
  _add_vis_box(parent, f"{prefix}_ear_nx", [-0.039, 0, 0.006], [0.004, 0.008, 0.003], "petg_orange")
  for k, deg in enumerate((90.0, 210.0, 330.0)):
    a = math.radians(deg)
    _add_vis_sphere(
        parent,
        f"{prefix}_ball_{k}",
        [0.030 * math.cos(a), 0.030 * math.sin(a), 0.0005],
        0.004,
        "chrome",
    )

  if adapter_id == "T1":
    _add_vis_box(parent, f"{prefix}_gb", [0, 0, 0.024], [0.025, 0.021, 0.012], "petg_dark")
    for s_name, sx in (("R", 1.0), ("L", -1.0)):
      _add_vis_box(parent, f"{prefix}_fin_in_{s_name}", [sx * 0.017, 0, 0.074], [0.0025, 0.0085, 0.036], "petg_dark")
      _add_vis_capsule(parent, f"{prefix}_fin_out_{s_name}", [sx * 0.030, 0, 0.038], [sx * 0.022, 0, 0.110], 0.0042, "petg_dark")
      _add_vis_box(parent, f"{prefix}_pad_{s_name}", [sx * 0.014, 0, 0.074], [0.0014, 0.0080, 0.034], "silicone_teal")
      for r in range(5):
        _add_vis_box(parent, f"{prefix}_rib_{s_name}_{r}", [sx * 0.0128, 0, 0.048 + r * 0.013], [0.0006, 0.0075, 0.0012], "petg_orange")

  elif adapter_id == "T2":
    # 3-Jaw ER Drawbar Rotary Driver + Coaxial 1/4" Hex Bit Extension
    _add_vis_cyl(parent, f"{prefix}_body", [0, 0, 0.032], 0.031, 0.021, "petg_slate")
    _add_vis_cyl(parent, f"{prefix}_ring", [0, 0, 0.052], 0.035, 0.003, "petg_teal")
    for k in range(3):
      a = math.radians(k * 120.0)
      _add_vis_box(
          parent,
          f"{prefix}_jaw_{k}",
          [0.030 * math.cos(a), 0.030 * math.sin(a), 0.070],
          [0.004, 0.014, 0.017],
          "petg_slate",
          euler=[0, 0, a],
      )
      _add_vis_box(
          parent,
          f"{prefix}_epdm_{k}",
          [0.026 * math.cos(a), 0.026 * math.sin(a), 0.070],
          [0.0015, 0.012, 0.015],
          "epdm_rubber",
          euler=[0, 0, a],
      )
    _add_vis_cyl(parent, f"{prefix}_hex_shaft", [0, 0, 0.052], 0.005, 0.026, "chrome")
    _add_vis_cyl(parent, f"{prefix}_hex_tip", [0, 0, 0.076], 0.0065, 0.008, "brass")

  elif adapter_id == "T3":
    # Dual-Regime Tactile Force Stylus + P75 Gold Probe + Trigger Hook
    _add_vis_box(parent, f"{prefix}_tower", [0, 0, 0.039], [0.016, 0.011, 0.028], "petg_dark")
    _add_vis_box(parent, f"{prefix}_band", [0, 0, 0.066], [0.0175, 0.0125, 0.0022], "petg_orange")
    _add_vis_cyl(parent, f"{prefix}_cone", [0, 0, 0.084], 0.008, 0.016, "petg_dark")
    _add_vis_sphere(parent, f"{prefix}_dome", [0, 0, 0.102], 0.0055, "epdm_rubber")
    _add_vis_cyl(parent, f"{prefix}_p75", [-0.009, 0, 0.092], 0.0014, 0.015, "gold")
    _add_vis_capsule(parent, f"{prefix}_hook", [0.014, 0, 0.058], [0.026, 0, 0.080], 0.0038, "petg_slate")

  elif adapter_id == "T4":
    # High-Torque Wrench V-Cradle + Whitney RCC Silicone Grommets
    _add_vis_cyl(parent, f"{prefix}_rcc_base", [0, 0, 0.021], 0.033, 0.011, "petg_dark")
    for k in range(3):
      a = math.radians(k * 120.0)
      _add_vis_cyl(
          parent,
          f"{prefix}_rcc_pad_{k}",
          [0.026 * math.cos(a), 0.026 * math.sin(a), 0.021],
          0.0062,
          0.007,
          "silicone_orange",
      )
    _add_vis_box(parent, f"{prefix}_v_left", [-0.021, 0, 0.058], [0.008, 0.014, 0.026], "petg_dark")
    _add_vis_box(parent, f"{prefix}_v_right", [0.021, 0, 0.058], [0.008, 0.014, 0.026], "petg_dark")
    _add_vis_box(parent, f"{prefix}_v_base", [0, 0, 0.040], [0.027, 0.014, 0.009], "petg_dark")
    _add_vis_cyl(parent, f"{prefix}_strap", [0, 0, 0.068], 0.034, 0.009, "epdm_rubber")

  elif adapter_id == "T5":
    # 20 mL Zero-Pump Syringe-Vacuum Picker + Ø30 mm Silicone Suction Cup
    _add_vis_box(parent, f"{prefix}_rail_L", [0.015, 0, 0.048], [0.003, 0.009, 0.037], "petg_slate")
    _add_vis_box(parent, f"{prefix}_rail_R", [-0.015, 0, 0.048], [0.003, 0.009, 0.037], "petg_slate")
    _add_vis_cyl(parent, f"{prefix}_syr_barrel", [0, 0, 0.050], 0.0108, 0.033, "syringe_clear")
    _add_vis_cyl(parent, f"{prefix}_syr_piston", [0, 0, 0.038], 0.0092, 0.004, "epdm_rubber")
    _add_vis_box(parent, f"{prefix}_nozzle_bridge", [0, 0, 0.085], [0.018, 0.009, 0.004], "petg_slate")
    _add_vis_cyl(parent, f"{prefix}_cup_stem", [0, 0, 0.094], 0.006, 0.006, "silicone_teal")
    _add_vis_cyl(parent, f"{prefix}_cup_bell", [0, 0, 0.106], 0.015, 0.005, "silicone_teal")


class SimPlugin(plugin.SimPlugin):
  """TendoBrick v1.3.1 6-DOF Universal Arm live Studio simulation plugin."""

  # Class-level defaults survive hot-reload swaps cleanly
  mode: str = "idle_home"
  active_adapter: str = "T1"
  target_q_deg: tuple[float, float, float, float, float, float] = HOME_Q_DEG
  tsa_force_n: float = 15.0
  estop_latched: bool = False

  # Internal dynamic runtime state (class-level defaults for hot-reload safety)
  spec: mujoco.MjSpec | None = None
  worm_lock_q: tuple[float, float, float, float, float, float] = tuple(
      math.radians(v) for v in HOME_Q_DEG
  )
  mode_start_time: float = 0.0
  recoil_pulse_start_t: float = -10.0
  last_auto_recoil_t: float = -10.0
  pending_reset_to_home: bool = True
  j6_focus_origin_rad: float = 0.0

  # Cached model indices (refreshed in on_post_model)
  _j_qpos_adr: tuple[int, ...] = ()
  _j_dof_adr: tuple[int, ...] = ()
  _j_act_id: tuple[int, ...] = ()
  _tsa_qpos_adr: int = -1
  _tsa_act_id: int = -1
  _t1_finger_qpos: tuple[int, ...] = ()
  _t1_finger_act: tuple[int, ...] = ()
  _t4_recoil_qpos: int = -1
  _t4_recoil_dof: int = -1
  _t5_piston_act: int = -1
  _scope_knob_act: int = -1
  _scope_z_act: int = -1
  _estop_head_act: int = -1
  _tcp_site_id: int = -1

  def build_spec(self) -> mujoco.MjSpec:
    """Construct complete TendoBrick v1.3.1 6-DOF Universal Arm workstation MjSpec."""
    spec = mujoco.MjSpec()
    spec.modelname = "tendobrick_v131_universal_arm_studio"
    spec.compiler.degree = False
    spec.option.timestep = 0.002
    spec.option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    spec.option.cone = mujoco.mjtCone.mjCONE_ELLIPTIC
    spec.option.impratio = 10

    spec.visual.headlight.diffuse = [0.55, 0.55, 0.58]
    spec.visual.headlight.ambient = [0.28, 0.30, 0.33]
    spec.visual.headlight.specular = [0.15, 0.15, 0.15]
    spec.visual.rgba.haze = [0.22, 0.26, 0.32, 1.0]
    spec.visual.global_.azimuth = 142
    spec.visual.global_.elevation = -24
    spec.visual.global_.offwidth = 1280
    spec.visual.global_.offheight = 800

    _add_materials(spec)

    world = spec.worldbody
    world.add_light(
        pos=[0.8, -0.7, 1.8],
        dir=[-0.4, 0.35, -0.85],
        diffuse=[0.85, 0.84, 0.80],
        type=mujoco.mjtLightType.mjLIGHT_DIRECTIONAL,
    )
    world.add_light(
        pos=[-0.9, 0.8, 1.4],
        dir=[0.5, -0.45, -0.75],
        diffuse=[0.35, 0.40, 0.48],
        type=mujoco.mjtLightType.mjLIGHT_DIRECTIONAL,
    )
    world.add_geom(
        name="workbench_floor",
        type=mujoco.mjtGeom.mjGEOM_PLANE,
        size=[0, 0, 0.05],
        material="bench_floor",
        condim=4,
        friction=[0.7, 0.01, 0.002],
    )

    # =========================================================================
    # 1. WEIGHTED 220x220x18 mm MDF BASE + IEC CAT-0 E-STOP + PEDESTAL TURRET
    # =========================================================================
    base = world.add_body(name="tendobrick_base", pos=[0, 0, 0])
    base.add_geom(
        name="mdf_base_plate",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[0, 0, Z_MDF_M * 0.5],
        size=[0.110, 0.110, Z_MDF_M * 0.5],
        material="mdf_wood",
        density=750,
    )
    for sx in (-0.095, 0.095):
      for sy in (-0.095, 0.095):
        _add_vis_cyl(
            base,
            f"rubber_foot_{int(sx*1000)}_{int(sy*1000)}",
            [sx, sy, 0.001],
            0.010,
            0.001,
            "epdm_rubber",
        )

    # IEC 60204-1 Cat-0 Red Mushroom E-Stop (-80, -80 mm) + Green Reset (-80, -34 mm)
    _add_vis_box(
        base, "estop_yellow_box", [-0.080, -0.080, Z_MDF_M + 0.013], [0.021, 0.021, 0.013], "estop_yellow"
    )
    _add_vis_cyl(
        base, "estop_collar", [-0.080, -0.080, Z_MDF_M + 0.029], 0.011, 0.004, "ic_black"
    )
    estop_btn_body = base.add_body(
        name="estop_mushroom_plunger", pos=[-0.080, -0.080, Z_MDF_M + 0.040]
    )
    estop_btn_body.add_joint(
        name="estop_head_slide",
        type=mujoco.mjtJoint.mjJNT_SLIDE,
        axis=[0, 0, -1],
        range=[0.0, 0.008],
        damping=2.0,
    )
    estop_btn_body.add_geom(
        name="estop_mushroom_cap",
        type=mujoco.mjtGeom.mjGEOM_CYLINDER,
        pos=[0, 0, 0],
        size=[0.019, 0.006, 0],
        material="estop_red",
        contype=0,
        conaffinity=0,
        mass=0.02,
    )
    _add_vis_sphere(estop_btn_body, "estop_mushroom_dome", [0, 0, 0.003], 0.016, "estop_red")

    _add_vis_cyl(base, "reset_collar", [-0.080, -0.034, Z_MDF_M + 0.006], 0.010, 0.006, "ic_black")
    _add_vis_cyl(base, "reset_green_btn", [-0.080, -0.034, Z_MDF_M + 0.013], 0.0075, 0.003, "green_btn")

    # Stationary Pedestal Turret Housing (z = 18..72 mm) + 6061-T6 Hollow Al Shaft + J1 Motor
    _add_vis_cyl(base, "pedestal_drum", [0, 0, Z_MDF_M + 0.027], 0.056, 0.027, "petg_dark")
    _add_vis_cyl(base, "pedestal_j1_al_tube", [0, 0, Z_MDF_M + 0.037], 0.0075, 0.037, "aluminum")
    _add_vis_cyl(base, "j1_motor_can", [0.068, 0, Z_MDF_M + 0.021], 0.018, 0.021, "motor_can")
    _add_vis_cyl(base, "j1_motor_pinion", [0.068, 0, Z_MDF_M + 0.044], 0.008, 0.006, "brass")
    _add_vis_cyl(base, "j1_enc_pulley", [-0.023, 0, Z_MDF_M + 0.026], 0.009, 0.003, "petg_teal")
    _add_vis_box(base, "j1_as5600_pcb", [-0.023, 0, Z_MDF_M + 0.044], [0.011, 0.011, 0.001], "pcb_blue")

    # =========================================================================
    # 2. J1 ROTATING Ø190 mm CAROUSEL + 4x WORM PODS + REAR P6 SADDLE + TOWERS
    # =========================================================================
    j1_body = base.add_body(name="j1_carousel", pos=[0, 0, Z_DECK_M])
    j1_body.add_joint(
        name="j1_yaw",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[0, 0, 1],
        range=[math.radians(-170.0), math.radians(170.0)],
        damping=0.35,
        armature=0.04,
        frictionloss=0.015,
    )
    j1_body.add_geom(
        name="carousel_deck_col",
        type=mujoco.mjtGeom.mjGEOM_CYLINDER,
        pos=[0, 0, 0.005],
        size=[0.095, 0.005, 0],
        material="petg_dark",
        density=1050,
    )
    # 4x P1_MUSCLE_POD JGY-370 Worm Gearmotors (2x W23 orange + 2x W40 teal)
    pod_specs = (
        ("j2_w23", [0.022, 0.036, 0.022], "petg_orange"),
        ("j3_w23", [0.022, -0.036, 0.022], "petg_orange"),
        ("j4a_w40", [-0.024, 0.044, 0.022], "petg_teal"),
        ("j4b_w40", [-0.024, -0.044, 0.022], "petg_teal"),
    )
    for pname, (px, py, pz), dmat in pod_specs:
      _add_vis_box(j1_body, f"pod_{pname}_gb", [px + 0.008, py, pz], [0.020, 0.011, 0.014], "aluminum")
      _add_vis_cyl(
          j1_body,
          f"pod_{pname}_can",
          [px - 0.024, py, pz],
          0.0115,
          0.016,
          "motor_can",
          euler=[0, math.pi / 2, 0],
      )
      s_y = 1.0 if py > 0 else -1.0
      _add_vis_cyl(
          j1_body,
          f"pod_{pname}_brass_hex",
          [px + 0.012, py - s_y * 0.014, pz],
          0.0068,
          0.006,
          "brass",
          euler=[math.pi / 2, 0, 0],
      )
      _add_vis_cyl(
          j1_body,
          f"pod_{pname}_cheek",
          [px + 0.012, py - s_y * 0.021, pz],
          0.0155,
          0.0045,
          dmat,
          euler=[math.pi / 2, 0, 0],
      )
      _add_vis_cyl(
          j1_body,
          f"pod_{pname}_drum",
          [px + 0.012, py - s_y * 0.029, pz],
          0.0085,
          0.006,
          "dyneema",
          euler=[math.pi / 2, 0, 0],
      )

    # Rear P6_CONTROLLER_CORE Vertical Saddle (x = -80 mm, z = 42..112 mm -> clears R_j2=64 mm!)
    _add_vis_box(j1_body, "p6_saddle_frame", [-0.082, 0, 0.077], [0.004, 0.027, 0.036], "petg_dark")
    _add_vis_box(j1_body, "p6_perfboard_pcb", [-0.077, 0, 0.077], [0.0015, 0.025, 0.034], "pcb_green")
    _add_vis_box(j1_body, "p6_esp32_module", [-0.074, -0.009, 0.082], [0.003, 0.011, 0.024], "ic_black")
    _add_vis_box(j1_body, "p6_esp32_rf_can", [-0.0715, -0.009, 0.096], [0.0015, 0.008, 0.008], "aluminum")
    for idx in range(4):
      _add_vis_box(
          j1_body,
          f"p6_tb6612_{idx}",
          [-0.074, 0.012, 0.054 + idx * 0.015],
          [0.0025, 0.009, 0.006],
          "pcb_blue",
      )
    for idx in range(3):
      _add_vis_box(
          j1_body,
          f"p6_ina219_{idx}",
          [-0.074, -0.012 + idx * 0.012, 0.049],
          [0.0025, 0.005, 0.005],
          "pcb_purple",
      )

    # Twin J2 Shoulder A-Frame Towers + Coaxial 688ZZ Axle Stack (z = 115 mm)
    for s_name, sy in (("L", +0.026), ("R", -0.026)):
      _add_vis_capsule(
          j1_body, f"j2_tower_front_{s_name}", [0.028, sy, 0.008], [0.0, sy, Z_SH_REL_M], 0.006, "petg_slate"
      )
      _add_vis_capsule(
          j1_body, f"j2_tower_rear_{s_name}", [-0.028, sy, 0.008], [0.0, sy, Z_SH_REL_M], 0.006, "petg_slate"
      )
    _add_vis_cyl(
        j1_body, "j2_axle_chrome", [0, 0, Z_SH_REL_M], 0.0045, 0.032, "chrome", euler=[math.pi / 2, 0, 0]
    )
    _add_vis_cyl(
        j1_body, "j2_688zz_stack", [0, 0, Z_SH_REL_M], 0.0085, 0.017, "steel_dark", euler=[math.pi / 2, 0, 0]
    )
    _add_vis_box(j1_body, "j2_as5600_pcb", [0, -0.032, Z_SH_REL_M], [0.011, 0.0015, 0.011], "pcb_blue")

    # =========================================================================
    # 3. J2 SHOULDER PITCH + L1 (205 mm) OPEN WARREN TRUSS
    # =========================================================================
    j2_body = j1_body.add_body(name="l1_humerus", pos=[0, 0, Z_SH_REL_M])
    j2_body.add_joint(
        name="j2_shoulder",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[0, -1, 0],
        range=[math.radians(-25.0), math.radians(130.0)],
        damping=0.45,
        armature=0.06,
        frictionloss=0.04,
    )
    # Realistic 112 g installed L1 + J2 sector mass (from architecture.json: 60 g J2 + 52 g L1)
    j2_body.add_geom(
        name="l1_physics_col",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[L1_M * 0.5, 0, 0],
        size=[L1_M * 0.44, 0.0235, 0.012],
        mass=0.112,
        rgba=[0.2, 0.2, 0.2, 0.0],
        contype=2,
        conaffinity=1,
    )
    _add_spoked_pulley(j2_body, "j2_sector_pulley", 0.064, 0.009, 0.025, n_spokes=5, mat="petg_orange")
    _add_warren_truss(j2_body, "l1_truss", L1_M, 0.047, 0.024, 0.020, n_bays=5)
    # Non-crossing open-air Dyneema tendons inside L1 corridor
    for idx, ty in enumerate((-0.012, -0.004, 0.004, 0.012)):
      _add_vis_capsule(j2_body, f"l1_tendon_u_{idx}", [0, ty, 0.0082], [L1_M, ty * 0.72, 0.0082], 0.0005, "dyneema")
      _add_vis_capsule(j2_body, f"l1_tendon_l_{idx}", [0, ty, -0.0082], [L1_M, ty * 0.72, -0.0082], 0.0005, "dyneema")

    # =========================================================================
    # 4. J3 ELBOW PITCH + L2 (205 mm) FOREARM + P2 TSA BOOSTER POD
    # =========================================================================
    j3_body = j2_body.add_body(name="l2_forearm", pos=[L1_M, 0, 0])
    j3_body.add_joint(
        name="j3_elbow",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[0, -1, 0],
        range=[math.radians(-125.0), math.radians(105.0)],
        damping=0.35,
        armature=0.05,
        frictionloss=0.03,
    )
    # Realistic 182 g installed J3 (94 g) + L2 (50 g) + P2 TSA (38 g)
    j3_body.add_geom(
        name="l2_physics_col",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[L2_M * 0.5, 0, 0],
        size=[L2_M * 0.44, 0.018, 0.012],
        mass=0.182,
        rgba=[0.2, 0.2, 0.2, 0.0],
        contype=2,
        conaffinity=1,
    )
    _add_vis_cyl(j3_body, "j3_axle_chrome", [0, 0, 0], 0.0045, 0.026, "chrome", euler=[math.pi / 2, 0, 0])
    _add_spoked_pulley(j3_body, "j3_elbow_pulley", 0.048, 0.008, -0.021, n_spokes=5, mat="petg_orange")
    _add_vis_box(j3_body, "j3_as5600_pcb", [0, -0.028, 0], [0.010, 0.0015, 0.010], "pcb_blue")
    _add_vis_box(j3_body, "j3_pca9548a_pcb", [0.006, 0.024, 0.014], [0.013, 0.0015, 0.010], "pcb_purple")
    _add_warren_truss(j3_body, "l2_truss", L2_M, 0.036, 0.024, 0.0145, n_bays=5)

    # Forearm P2_TSA_BOOSTER Pod (mounted proximally at x = 35..140 mm on +Z face of L2)
    _add_vis_box(j3_body, "p2_tsa_housing", [0.055, 0, 0.022], [0.026, 0.012, 0.009], "petg_slate")
    _add_vis_box(j3_body, "p2_tsa_n20_can", [0.044, 0, 0.023], [0.008, 0.006, 0.005], "motor_can")
    _add_vis_box(j3_body, "p2_tsa_n20_gb", [0.056, 0, 0.023], [0.005, 0.006, 0.005], "brass")
    _add_vis_cyl(j3_body, "p2_tsa_625zz", [0.067, 0, 0.023], 0.008, 0.0025, "chrome", euler=[0, math.pi / 2, 0])
    _add_vis_capsule(j3_body, "p2_tsa_string", [0.070, 0, 0.023], [0.132, 0, 0.023], 0.0014, "dyneema")
    # Animated TSA linear pushrod (strokes 0..15 mm with tsa_force_n!)
    tsa_rod_body = j3_body.add_body(name="p2_tsa_pushrod", pos=[0.145, 0, 0.023])
    tsa_rod_body.add_joint(
        name="tsa_pushrod_slide",
        type=mujoco.mjtJoint.mjJNT_SLIDE,
        axis=[-1, 0, 0],
        range=[0.0, 0.015],
        damping=0.5,
    )
    tsa_rod_body.add_geom(
        name="p2_tsa_rod_vis",
        type=mujoco.mjtGeom.mjGEOM_CYLINDER,
        pos=[0, 0, 0],
        size=[0.0025, 0.020, 0],
        euler=[0, math.pi / 2, 0],
        material="chrome",
        contype=0,
        conaffinity=0,
        mass=0.008,
    )
    _add_vis_cyl(tsa_rod_body, "p2_tsa_collar", [-0.012, 0, 0], 0.0055, 0.003, "petg_orange", euler=[0, math.pi / 2, 0])

    # =========================================================================
    # 5. J4/J5 DIFFERENTIAL WRIST + L3 (90 mm) LOCAL J6 ROLL + P5 K-DOCK MASTER
    # =========================================================================
    j4_body = j3_body.add_body(name="j4_wrist_clevis", pos=[L2_M, 0, 0])
    j4_body.add_joint(
        name="j4_wrist_pitch",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[0, -1, 0],
        range=[math.radians(-105.0), math.radians(105.0)],
        damping=0.22,
        armature=0.025,
        frictionloss=0.02,
    )
    j4_body.add_geom(
        name="j4_clevis_mass",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[0.006, 0, 0],
        size=[0.014, 0.022, 0.014],
        material="petg_slate",
        mass=0.040,
        contype=0,
        conaffinity=0,
    )
    _add_vis_cyl(j4_body, "j4_pulley_L", [0, 0.022, 0], 0.020, 0.003, "petg_teal", euler=[math.pi / 2, 0, 0])
    _add_vis_cyl(j4_body, "j4_pulley_R", [0, -0.022, 0], 0.020, 0.003, "petg_teal", euler=[math.pi / 2, 0, 0])
    _add_vis_box(j4_body, "j4a_as5600_pcb", [0, 0.029, 0], [0.009, 0.0015, 0.009], "pcb_blue")
    _add_vis_box(j4_body, "j4b_as5600_pcb", [0, -0.029, 0], [0.009, 0.0015, 0.009], "pcb_blue")

    j5_body = j4_body.add_body(name="l3_j6_bay", pos=[0, 0, 0])
    j5_body.add_joint(
        name="j5_wrist_yaw",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[0, 0, 1],
        range=[math.radians(-105.0), math.radians(105.0)],
        damping=0.18,
        armature=0.02,
        frictionloss=0.015,
    )
    j5_body.add_geom(
        name="l3_bay_frame_mass",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[0.048, 0, 0],
        size=[0.025, 0.016, 0.016],
        material="petg_dark",
        mass=0.065,
        contype=0,
        conaffinity=0,
    )
    # Local 10 g N20 60 RPM J6 motor + brass pinion (C_j6 = 29 mm) + parallel AS5600 (C_enc = 23 mm)
    _add_vis_box(j5_body, "l3_n20_can", [0.036, 0, 0.029], [0.008, 0.006, 0.005], "motor_can")
    _add_vis_box(j5_body, "l3_n20_gb", [0.048, 0, 0.029], [0.005, 0.006, 0.005], "brass")
    _add_vis_cyl(j5_body, "l3_j6_pinion", [0.056, 0, 0.029], 0.0055, 0.0045, "brass", euler=[0, math.pi / 2, 0])
    _add_vis_cyl(j5_body, "l3_enc_pulley", [0.046, -0.020, -0.0115], 0.0095, 0.0035, "petg_teal", euler=[0, math.pi / 2, 0])
    _add_vis_box(j5_body, "l3_j6_as5600", [0.022, -0.020, -0.0115], [0.0015, 0.009, 0.009], "pcb_blue")

    # J6 Coaxial Hollow Roll Barrel + P5 K-DOCK Master Flange (x = 76..90 mm)
    j6_body = j5_body.add_body(name="j6_kdock_master", pos=[0.048, 0, 0])
    j6_body.add_joint(
        name="j6_roll",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[1, 0, 0],
        range=[math.radians(-180.0), math.radians(180.0)],
        damping=0.06,
        armature=0.008,
        frictionloss=0.008,
    )
    # 75 mm Ø15 mm 6061-T6 aluminum hollow barrel + orange R=20 mm J6 drum
    _add_vis_cyl(j6_body, "j6_al_barrel", [0.0, 0, 0], 0.0075, 0.034, "aluminum", euler=[0, math.pi / 2, 0])
    _add_vis_cyl(j6_body, "j6_capstan_drum", [0.008, 0, 0], 0.020, 0.0055, "petg_orange", euler=[0, math.pi / 2, 0])
    # P5 K-DOCK Master Flange (x_local = 0.028..0.042 m -> world L3 = 0.090 m!)
    j6_body.add_geom(
        name="kdock_master_disc",
        type=mujoco.mjtGeom.mjGEOM_CYLINDER,
        pos=[0.035, 0, 0],
        size=[0.037, 0.007, 0],
        euler=[0, math.pi / 2, 0],
        material="petg_dark",
        mass=0.071,
        contype=2,
        conaffinity=1,
    )
    _add_vis_box(j6_body, "kdock_poka_lug", [0.035, -0.039, 0], [0.005, 0.007, 0.008], "petg_slate")
    _add_vis_cyl(j6_body, "kdock_cam_roller", [0.035, -0.042, 0], 0.006, 0.0025, "chrome")
    # 3x N52 magnet faces + 4 gold pogo pins on +X mating face
    for k, deg in enumerate((30.0, 150.0, 270.0)):
      a = math.radians(deg)
      _add_vis_cyl(
          j6_body,
          f"kdock_master_mag_{k}",
          [0.0415, 0.0185 * math.sin(a), 0.0185 * math.cos(a)],
          0.0095,
          0.001,
          "steel_dark",
          euler=[0, math.pi / 2, 0],
      )
    for k in range(4):
      _add_vis_cyl(
          j6_body,
          f"kdock_pogo_{k}",
          [0.0425, (-3.81 + k * 2.54) * 1e-3, 0.017],
          0.0008,
          0.002,
          "gold",
          euler=[0, math.pi / 2, 0],
      )

    # =========================================================================
    # 6. ACTIVE DOCKED TOOL ADAPTER ON P5 K-DOCK MASTER (x_local = 0.042 m)
    # =========================================================================
    adapter = self.active_adapter if self.active_adapter in user_messages.ADAPTER_IDS else "T1"
    tool_frame = j6_body.add_frame(
        pos=[0.042, 0, 0],
        euler=[0, math.pi / 2, 0],  # Maps tool +Z axis straight out along arm +X!
    )
    if adapter == "T1" and T1_ASSET_XML.exists():
      # Attach our audited SimReady T1 Soft Gripper directly!
      t1_spec = mujoco.MjSpec.from_file(str(T1_ASSET_XML))
      # Disable heavy finger-to-arm collisions while preserving crisp visual + articulated fingers
      for g in t1_spec.geoms:
        if g.group == 3:
          g.contype = 4
          g.conaffinity = 1
      spec.attach(t1_spec, prefix="t1_", frame=tool_frame)
      tcp_offset_x = 0.145
    elif adapter == "T4":
      # T4 Wrench Cradle + Live Preloaded Nailgun Recoil Slide Cartridge (F_pre=40 N, k=1000, c=50)
      t4_mount = tool_frame.attach_body(
          mujoco.MjSpec().worldbody.add_body(name="t4_docked_base"), "", ""
      ) if False else j6_body.add_body(name="t4_docked_base", pos=[0.042, 0, 0], euler=[0, math.pi / 2, 0])
      _add_parked_adapter_visuals(t4_mount, "t4_docked", "T4")
      # Live recoil carriage sliding rearward along -Z_tool (= -X_arm!)
      recoil_body = t4_mount.add_body(name="t4_nailgun_recoil_carriage", pos=[0, 0, 0.068])
      recoil_body.add_joint(
          name="t4_recoil_slide",
          type=mujoco.mjtJoint.mjJNT_SLIDE,
          axis=[0, 0, -1],
          range=[0.0, 0.030],
          damping=50.0,
          armature=1.15,
      )
      # Realistic 0.45 kg desktop-scaled nailgun demo body (real 1.5 kg inertia on recoil axis via armature/mass)
      recoil_body.add_geom(
          name="nailgun_body_mass",
          type=mujoco.mjtGeom.mjGEOM_BOX,
          pos=[0.0, 0.0, 0.024],
          size=[0.022, 0.024, 0.052],
          material="petg_teal",
          mass=0.35,
          contype=0,
          conaffinity=0,
      )
      _add_vis_box(recoil_body, "nailgun_grip", [0.042, 0, -0.004], [0.026, 0.014, 0.014], "petg_dark")
      _add_vis_box(recoil_body, "nailgun_battery", [0.066, 0, -0.006], [0.014, 0.024, 0.024], "nailgun_yellow")
      _add_vis_box(recoil_body, "nailgun_magazine", [0.036, 0, 0.040], [0.028, 0.008, 0.024], "steel_dark")
      _add_vis_cyl(recoil_body, "nailgun_nose", [0, 0, 0.088], 0.007, 0.014, "chrome")
      _add_vis_cyl(recoil_body, "recoil_rod_L", [-0.018, 0.018, -0.012], 0.003, 0.022, "chrome")
      _add_vis_cyl(recoil_body, "recoil_rod_R", [-0.018, -0.018, -0.012], 0.003, 0.022, "chrome")
      tcp_offset_x = 0.205
    else:
      docked_body = j6_body.add_body(
          name=f"docked_{adapter.lower()}_tool",
          pos=[0.042, 0, 0],
          euler=[0, math.pi / 2, 0],
      )
      docked_body.add_geom(
          name=f"docked_{adapter.lower()}_mass",
          type=mujoco.mjtGeom.mjGEOM_CYLINDER,
          pos=[0, 0, 0.045],
          size=[0.025, 0.035, 0],
          mass=0.090,
          rgba=[0, 0, 0, 0],
          contype=0,
          conaffinity=0,
      )
      _add_parked_adapter_visuals(docked_body, f"docked_{adapter.lower()}", adapter)
      if adapter == "T5":
        # Animated syringe plunger piston driven by TSA force
        piston_b = docked_body.add_body(name="t5_active_piston", pos=[0, 0, 0.045])
        piston_b.add_joint(
            name="t5_piston_slide",
            type=mujoco.mjtJoint.mjJNT_SLIDE,
            axis=[0, 0, -1],
            range=[0.0, 0.022],
            damping=0.4,
        )
        piston_b.add_geom(
            name="t5_piston_vis",
            type=mujoco.mjtGeom.mjGEOM_CYLINDER,
            pos=[0, 0, 0],
            size=[0.009, 0.004, 0],
            material="petg_orange",
            contype=0,
            conaffinity=0,
            mass=0.005,
        )
      tcp_offset_x = 0.145

    # TCP reference site on J6 flange/tip
    j6_body.add_site(
        name="tcp_site",
        type=mujoco.mjtSite.mjGEOM_SPHERE if hasattr(mujoco, "mjtSite") else mujoco.mjtGeom.mjGEOM_SPHERE,
        pos=[tcp_offset_x, 0, 0],
        size=[0.005, 0, 0],
        rgba=[0.15, 0.95, 0.45, 0.55],
    )

    # =========================================================================
    # 7. 5-BAY CLOSED-LOOP DUAL-RAIL 6-DEG ATC CAM RACK AT R = 260 mm
    # =========================================================================
    rack_body = world.add_body(name="atc_5bay_cam_rack", pos=[0, 0, 0])
    # Arc base segments & tie beams
    for i in range(9):
      ang = math.radians(-58.0 + i * 14.5)
      _add_vis_box(
          rack_body,
          f"rack_arc_{i}",
          [R_RACK_M * math.cos(ang), R_RACK_M * math.sin(ang), 0.004],
          [0.036, 0.036, 0.004],
          "mdf_wood",
          euler=[0, 0, ang],
      )
    for ang_deg in (-42.0, 0.0, 42.0):
      a = math.radians(ang_deg)
      _add_vis_capsule(
          rack_body,
          f"rack_tie_{int(ang_deg)}",
          [0.105 * math.cos(a), 0.105 * math.sin(a), 0.004],
          [R_RACK_M * math.cos(a), R_RACK_M * math.sin(a), 0.004],
          0.004,
          "petg_dark",
      )

    for b_idx, (ang_deg, aid) in enumerate(zip(BAY_ANGLES_DEG, user_messages.ADAPTER_IDS)):
      a = math.radians(ang_deg)
      bx = R_RACK_M * math.cos(a)
      by = R_RACK_M * math.sin(a)
      bay = rack_body.add_body(name=f"rack_bay_{aid}", pos=[bx, by, 0.008], euler=[0, 0, a])
      # Dual-rail 6-deg cam side walls & rear spine
      for s_name, sy in (("L", 0.041), ("R", -0.041)):
        _add_vis_box(bay, f"bay_{aid}_wall_{s_name}", [0.002, sy, 0.031], [0.027, 0.0025, 0.031], "petg_slate")
        _add_vis_box(bay, f"bay_{aid}_rail_hi_{s_name}", [-0.004, sy * 0.92, 0.049], [0.025, 0.004, 0.0025], "petg_dark")
        _add_vis_box(
            bay,
            f"bay_{aid}_rail_lo_{s_name}",
            [-0.004, sy * 0.92, 0.026],
            [0.025, 0.004, 0.0025],
            "petg_orange",
            euler=[0, math.radians(6.0), 0],
        )
      _add_vis_box(bay, f"bay_{aid}_spine", [0.028, 0, 0.031], [0.0025, 0.041, 0.030], "petg_slate")

      # Park the tool visibly in its bay whenever it is NOT currently docked on the robot!
      if aid != adapter:
        parked = bay.add_body(name=f"parked_{aid}", pos=[0.0, 0.0, 0.028], euler=[0, 0, math.pi / 2])
        _add_parked_adapter_visuals(parked, f"parked_{aid}", aid)

    # =========================================================================
    # 8. INTERACTIVE OPTICAL MICROSCOPE FINE-FOCUS STATION (48.83 nm/step)
    # =========================================================================
    mx, my, mz = MICROSCOPE_POS
    scope = world.add_body(name="optical_microscope_station", pos=[mx, my, mz], euler=[0, 0, math.radians(12.0)])
    # Base plinth & illuminated condenser
    _add_vis_box(scope, "scope_base", [0, 0, 0.012], [0.068, 0.056, 0.012], "petg_dark")
    _add_vis_cyl(scope, "scope_illuminator", [0.015, 0, 0.026], 0.018, 0.003, "screen_glow")
    # C-arm column & angled trinocular head
    _add_vis_box(scope, "scope_column", [-0.045, 0, 0.095], [0.016, 0.024, 0.078], "petg_slate")
    _add_vis_box(scope, "scope_arm_top", [-0.012, 0, 0.172], [0.048, 0.020, 0.014], "petg_slate")
    _add_vis_cyl(scope, "scope_turret", [0.015, 0, 0.148], 0.024, 0.010, "ic_black")
    for k, ang_o in enumerate((0.0, 120.0, 240.0)):
      ao = math.radians(ang_o)
      _add_vis_cyl(
          scope,
          f"scope_obj_{k}",
          [0.015 + 0.014 * math.cos(ao), 0.014 * math.sin(ao), 0.125],
          0.006,
          0.014,
          "brass" if k == 0 else "chrome",
      )
    _add_vis_cyl(scope, "scope_eyepiece", [-0.015, 0, 0.215], 0.012, 0.032, "ic_black", euler=[0, math.radians(-30), 0])

    # Articulated Z-Stage Platform (moves smoothly with fine-focus knob!)
    z_stage = scope.add_body(name="microscope_z_stage", pos=[0.015, 0, 0.088])
    z_stage.add_joint(
        name="microscope_z_stage_slide",
        type=mujoco.mjtJoint.mjJNT_SLIDE,
        axis=[0, 0, 1],
        range=[-0.015, 0.015],
        damping=2.0,
    )
    z_stage.add_geom(
        name="scope_stage_plate",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        pos=[0, 0, 0],
        size=[0.042, 0.042, 0.004],
        material="ic_black",
        contype=0,
        conaffinity=0,
        mass=0.05,
    )
    _add_vis_box(z_stage, "scope_glass_slide", [0, 0, 0.005], [0.028, 0.012, 0.001], "syringe_clear")
    _add_vis_box(z_stage, "scope_specimen", [0, 0, 0.0062], [0.006, 0.006, 0.0005], "petg_orange")

    # Articulated Coaxial Coarse/Fine Focus Knob facing +Y toward the arm!
    knob_body = scope.add_body(name="microscope_focus_knob_body", pos=[-0.035, 0.034, 0.085])
    knob_body.add_joint(
        name="microscope_focus_knob",
        type=mujoco.mjtJoint.mjJNT_HINGE,
        axis=[0, 1, 0],
        range=[-6.283, 6.283],
        damping=0.05,
    )
    knob_body.add_geom(
        name="scope_coarse_knob",
        type=mujoco.mjtGeom.mjGEOM_CYLINDER,
        pos=[0, 0, 0],
        size=[0.020, 0.008, 0],
        euler=[math.pi / 2, 0, 0],
        material="petg_dark",
        contype=0,
        conaffinity=0,
        mass=0.03,
    )
    _add_vis_cyl(knob_body, "scope_fine_knob", [0, 0.012, 0], 0.013, 0.007, "brass", euler=[math.pi / 2, 0, 0])
    # High-contrast orange index notch on fine-focus knob so rotation is unmistakable!
    _add_vis_box(knob_body, "scope_knob_index", [0.012, 0.013, 0], [0.003, 0.006, 0.002], "petg_orange")

    # =========================================================================
    # 9. TARGET INDUSTRIAL MACHINE CONTROL PANEL (Pushbuttons, MCB, HMI, Dial)
    # =========================================================================
    px, py, pz = PANEL_POS
    panel = world.add_body(
        name="target_machine_panel",
        pos=[px, py, pz],
        euler=[0, 0, math.radians(-15.0)],
    )
    _add_vis_box(panel, "panel_housing", [0, 0, 0.095], [0.085, 0.035, 0.095], "petg_slate")
    _add_vis_box(panel, "panel_faceplate", [0, -0.036, 0.098], [0.078, 0.002, 0.086], "aluminum")
    # Backlit Capacitive HMI Touchscreen (0.2-1.5 N T3 stylus target)
    _add_vis_box(panel, "panel_hmi_bezel", [-0.028, -0.038, 0.128], [0.038, 0.002, 0.028], "ic_black")
    _add_vis_box(panel, "panel_hmi_screen", [-0.028, -0.039, 0.128], [0.034, 0.001, 0.024], "screen_glow")
    # Industrial MCB Circuit Breaker Switch (22.5-35 N target)
    _add_vis_box(panel, "panel_mcb_body", [0.038, -0.041, 0.132], [0.014, 0.006, 0.026], "petg_light")
    _add_vis_box(panel, "panel_mcb_toggle", [0.038, -0.050, 0.132], [0.010, 0.008, 0.005], "estop_red", euler=[0.35, 0, 0])
    # Rotary Selector Dial + Green/Red Pushbuttons + Target Nail/Impact Pad
    _add_vis_cyl(panel, "panel_rotary_dial", [-0.042, -0.044, 0.068], 0.015, 0.008, "ic_black", euler=[math.pi / 2, 0, 0])
    _add_vis_box(panel, "panel_dial_ptr", [-0.042, -0.052, 0.074], [0.0025, 0.002, 0.008], "petg_orange")
    _add_vis_cyl(panel, "panel_btn_start", [0.002, -0.042, 0.068], 0.011, 0.005, "green_btn", euler=[math.pi / 2, 0, 0])
    _add_vis_cyl(panel, "panel_btn_stop", [0.034, -0.042, 0.068], 0.011, 0.005, "estop_red", euler=[math.pi / 2, 0, 0])
    # Timber strike block mounted on lower edge for nailgun_recoil demo
    _add_vis_box(panel, "panel_strike_block", [0.0, -0.045, 0.024], [0.065, 0.014, 0.020], "mdf_wood")

    # =========================================================================
    # 10. ACTUATORS (Direct Torque Motors on J1-J6 + Position Servos on Aux)
    # =========================================================================
    for jname, tau_lim in zip(JOINT_NAMES, JOINT_TAU_LIMITS):
      act = spec.add_actuator(name=f"act_{jname}", target=jname)
      act.trntype = mujoco.mjtTrn.mjTRN_JOINT
      act.ctrllimited = True
      act.ctrlrange = [-tau_lim, tau_lim]
      act.gainprm[0] = 1.0

    # Auxiliary kinematic servos for TSA pushrod, E-stop cap, microscope, and active tool
    def _add_pos_servo(aname, jname, kp, rmin, rmax):
      a = spec.add_actuator(name=aname, target=jname)
      a.trntype = mujoco.mjtTrn.mjTRN_JOINT
      a.biastype = mujoco.mjtBias.mjBIAS_AFFINE
      a.ctrllimited = True
      a.ctrlrange = [rmin, rmax]
      a.gainprm[0] = kp
      a.biasprm[1] = -kp
      a.biasprm[2] = -0.1 * kp

    _add_pos_servo("act_tsa_pushrod", "tsa_pushrod_slide", 60.0, 0.0, 0.015)
    _add_pos_servo("act_estop_head", "estop_head_slide", 40.0, 0.0, 0.008)
    _add_pos_servo("act_scope_knob", "microscope_focus_knob", 1.5, -6.283, 6.283)
    _add_pos_servo("act_scope_z", "microscope_z_stage_slide", 40.0, -0.015, 0.015)

    if adapter == "T1" and T1_ASSET_XML.exists():
      _add_pos_servo("act_t1_right_finger", "t1_right_finger_hinge", 2.5, -0.34, 0.14)
      _add_pos_servo("act_t1_left_finger", "t1_left_finger_hinge", 2.5, -0.34, 0.14)
    elif adapter == "T5":
      _add_pos_servo("act_t5_piston", "t5_piston_slide", 25.0, 0.0, 0.022)

    return spec

  def _cache_ids(self, model: mujoco.MjModel) -> None:
    """Resolve joint, actuator, and site IDs cleanly after compile."""
    qpos_adrs = []
    dof_adrs = []
    act_ids = []
    for jname in JOINT_NAMES:
      jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, jname)
      aid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, f"act_{jname}")
      qpos_adrs.append(int(model.jnt_qposadr[jid]))
      dof_adrs.append(int(model.jnt_dofadr[jid]))
      act_ids.append(int(aid))
    self._j_qpos_adr = tuple(qpos_adrs)
    self._j_dof_adr = tuple(dof_adrs)
    self._j_act_id = tuple(act_ids)

    def _opt_act(name: str) -> int:
      return int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, name))

    def _opt_jnt_qpos(name: str) -> int:
      jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name)
      return int(model.jnt_qposadr[jid]) if jid >= 0 else -1

    def _opt_jnt_dof(name: str) -> int:
      jid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name)
      return int(model.jnt_dofadr[jid]) if jid >= 0 else -1

    self._tsa_qpos_adr = _opt_jnt_qpos("tsa_pushrod_slide")
    self._tsa_act_id = _opt_act("act_tsa_pushrod")
    self._estop_head_act = _opt_act("act_estop_head")
    self._scope_knob_act = _opt_act("act_scope_knob")
    self._scope_z_act = _opt_act("act_scope_z")
    self._t5_piston_act = _opt_act("act_t5_piston")
    self._t4_recoil_qpos = _opt_jnt_qpos("t4_recoil_slide")
    self._t4_recoil_dof = _opt_jnt_dof("t4_recoil_slide")
    self._tcp_site_id = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "tcp_site"))

    r_act = _opt_act("act_t1_right_finger")
    l_act = _opt_act("act_t1_left_finger")
    self._t1_finger_act = (r_act, l_act) if (r_act >= 0 and l_act >= 0) else ()
    r_qp = _opt_jnt_qpos("t1_right_finger_hinge")
    l_qp = _opt_jnt_qpos("t1_left_finger_hinge")
    self._t1_finger_qpos = (r_qp, l_qp) if (r_qp >= 0 and l_qp >= 0) else ()

  def _apply_home_pose(self, model: mujoco.MjModel, data: mujoco.MjData) -> None:
    """Place the arm cleanly in its studio showcase home pose."""
    for adr, deg in zip(self._j_qpos_adr, self.target_q_deg):
      data.qpos[adr] = math.radians(deg)
    data.qvel[:] = 0.0
    self.worm_lock_q = tuple(math.radians(deg) for deg in self.target_q_deg)
    mujoco.mj_forward(model, data)

  @messages.handler
  def on_load_model(self, event: messages.LoadModelEvent) -> bool:
    if event.path:
      return False
    self.spec = self.build_spec()
    watch_files = [str(T1_ASSET_XML)] if T1_ASSET_XML.exists() else []
    self.handle.set_model(self.spec, watch=watch_files)
    return True

  @messages.handler
  def on_post_model(self, event: messages.PostModelEvent) -> None:
    self._cache_ids(event.model)
    if self.pending_reset_to_home:
      self.pending_reset_to_home = False
      mujoco.mj_resetData(event.model, event.data)
      self._apply_home_pose(event.model, event.data)

  @messages.handler
  def on_hot_reload(self, event: messages.HotReloadEvent) -> None:
    if self in event.plugins:
      self.handle.reload()

  @messages.handler
  def on_reset(self, event: messages.ResetEvent) -> None:
    del event
    self.mode = "idle_home"
    self.estop_latched = False
    self.target_q_deg = HOME_Q_DEG
    self.tsa_force_n = 15.0
    self.recoil_pulse_start_t = -10.0
    self.last_auto_recoil_t = -10.0
    if self.handle is not None and self.handle.model is not None and self.handle.data is not None:
      mujoco.mj_resetData(self.handle.model, self.handle.data)
      self._apply_home_pose(self.handle.model, self.handle.data)

  @messages.handler
  def on_cmd(self, event: user_messages.TendoBrickCmdEvent) -> None:
    """Handle operator commands from viewer_plugin.py."""
    sim_t = float(self.handle.data.time) if (self.handle and self.handle.data is not None) else 0.0

    # E-Stop latch & Rearm interlock (IEC 60204-1 Cat-0 priority!)
    if event.estop_pressed or event.mode == "estop_hold":
      if not self.estop_latched and self.handle and self.handle.data is not None and self._j_qpos_adr:
        self.worm_lock_q = tuple(float(self.handle.data.qpos[a]) for a in self._j_qpos_adr)
      self.estop_latched = True
      self.mode = "estop_hold"
      return

    if event.rearm_clicked:
      self.estop_latched = False
      if self.mode == "estop_hold":
        self.mode = "idle_home"
      if self.handle and self.handle.data is not None and self._j_qpos_adr:
        self.target_q_deg = tuple(
            math.degrees(float(self.handle.data.qpos[a])) for a in self._j_qpos_adr
        )
      return

    # Mode transition
    new_mode = event.mode if event.mode in user_messages.SCENARIO_MODES else self.mode
    if new_mode != self.mode:
      self.mode = new_mode
      self.mode_start_time = sim_t
      self.last_auto_recoil_t = sim_t - 1.2
      if self.handle and self.handle.data is not None and self._j_qpos_adr:
        self.j6_focus_origin_rad = float(self.handle.data.qpos[self._j_qpos_adr[5]])

    self.target_q_deg = (
        float(event.j1),
        float(event.j2),
        float(event.j3),
        float(event.j4),
        float(event.j5),
        float(event.j6),
    )
    self.tsa_force_n = float(np.clip(event.tsa_force_n, 0.0, 50.0))

    if event.trigger_recoil_pulse and not self.estop_latched:
      self.recoil_pulse_start_t = sim_t

    # Live K-DOCK Tool Adapter swap rebuilds scene while studiod preserves arm joint qpos!
    req_adapter = event.active_adapter
    if req_adapter in user_messages.ADAPTER_IDS and req_adapter != self.active_adapter:
      self.active_adapter = req_adapter
      if self.handle is not None:
        self.handle.reload()

  def _compute_mode_targets(self, sim_t: float) -> tuple[np.ndarray, float]:
    """Return desired joint vector (rad) and microscope knob target (rad) for current mode."""
    dt_m = max(0.0, sim_t - self.mode_start_time)
    scope_knob_rad = 0.0

    if self.mode == "microscope_focus":
      # Align coaxial J6 facing the optical microscope fine-focus knob (-83 deg yaw)
      step_idx = int(dt_m / 0.5)
      j6_sweep_deg = 25.0 * math.sin(0.9 * dt_m) + 1.5 * math.sin(6.0 * dt_m)
      q_deg = (-83.0, 52.0, -96.0, -46.0, 0.0, j6_sweep_deg)
      # Mirror J6 motion directly onto the optical microscope fine-focus knob!
      scope_knob_rad = math.radians(j6_sweep_deg) + 0.04 * (step_idx % 8)
      return np.radians(q_deg), scope_knob_rad

    if self.mode == "nailgun_recoil":
      # Sagittal brace pose aimed square at target machine panel strike pad (+75 deg yaw)
      q_deg = (75.0, 62.0, -104.0, 42.0, 0.0, 0.0)
      if sim_t - self.last_auto_recoil_t >= 2.4:
        self.last_auto_recoil_t = sim_t
        self.recoil_pulse_start_t = sim_t
      return np.radians(q_deg), 0.0

    if self.mode == "kdock_swap":
      # Smooth radial approach + 6-deg dual-rail peel-then-drop sweep across 5 ATC bays
      cycle_t = dt_m % 10.0
      bay_idx = int(cycle_t // 2.0) % 5
      phase = (cycle_t % 2.0) / 2.0
      bay_yaw = BAY_ANGLES_DEG[bay_idx]
      # Radial dip into rack at R=260 mm (q2 ~ 50.6 deg, q3 ~ -101.3 deg) then clear lift
      dip = math.sin(math.pi * phase)
      q2 = 62.0 - 11.4 * dip
      q3 = -92.0 - 9.3 * dip
      q4 = -58.0 + 14.0 * dip
      return np.radians((bay_yaw, q2, q3, q4, 0.0, 0.0)), 0.0

    # Default idle_home: follow operator's J1-J6 sliders directly
    return np.radians(self.target_q_deg), 0.0

  @messages.handler
  def on_pre_step(self, event: messages.PreStepEvent) -> None:
    model = event.model
    data = event.data
    if not self._j_qpos_adr:
      self._cache_ids(model)

    sim_t = float(data.time)
    data.qfrc_applied[:] = 0.0

    # E-stop red mushroom head visual plunge
    if self._estop_head_act >= 0:
      data.ctrl[self._estop_head_act] = 0.0075 if self.estop_latched else 0.0

    # 1. Arm J1-J6 Control OR Passive Single-Start Worm Cat-0 E-Stop Self-Lock (0.0 W!)
    if self.estop_latched:
      for aid in self._j_act_id:
        data.ctrl[aid] = 0.0
      # Passive mechanical worm tooth lock on gravity-bearing axes J2, J3, J4, J5
      k_worm = (0.0, 2400.0, 2200.0, 1200.0, 1200.0, 0.0)
      c_worm = (0.0, 32.0, 28.0, 15.0, 15.0, 0.0)
      for idx in WORM_LOCK_INDICES:
        q = float(data.qpos[self._j_qpos_adr[idx]])
        qd = float(data.qvel[self._j_dof_adr[idx]])
        q_lock = self.worm_lock_q[idx]
        # Stiff mechanical worm flank contact (0.0 W electrical power, <0.5 mm static sag!)
        tau_worm = -k_worm[idx] * (q - q_lock) - c_worm[idx] * qd
        tau_worm = float(np.clip(tau_worm, -WORM_STALL_CAPS[idx], WORM_STALL_CAPS[idx]))
        data.qfrc_applied[self._j_dof_adr[idx]] = tau_worm
      scope_knob_rad = 0.0
    else:
      q_des, scope_knob_rad = self._compute_mode_targets(sim_t)
      kp_gains = (18.0, 48.0, 38.0, 16.0, 14.0, 6.5)
      kd_gains = (2.6, 5.5, 4.2, 1.8, 1.6, 0.65)
      for i in range(6):
        q = float(data.qpos[self._j_qpos_adr[i]])
        qd = float(data.qvel[self._j_dof_adr[i]])
        tau_bias = float(data.qfrc_bias[self._j_dof_adr[i]])
        tau_cmd = kp_gains[i] * (float(q_des[i]) - q) - kd_gains[i] * qd + tau_bias
        tau_lim = JOINT_TAU_LIMITS[i]
        data.ctrl[self._j_act_id[i]] = float(np.clip(tau_cmd, -tau_lim, tau_lim))

    # 2. Forearm P2 TSA Booster Pushrod & Docked Tool Actuation
    tsa_frac = float(np.clip(self.tsa_force_n / 50.0, 0.0, 1.0))
    if self._tsa_act_id >= 0:
      data.ctrl[self._tsa_act_id] = 0.0 if self.estop_latched else 0.015 * tsa_frac
    if self._t1_finger_act:
      # 0 N -> wide open (-0.34 rad), 50 N -> tight pinch (+0.13 rad)
      f_target = -0.34 + 0.47 * tsa_frac
      for fa in self._t1_finger_act:
        data.ctrl[fa] = f_target
    if self._t5_piston_act >= 0:
      data.ctrl[self._t5_piston_act] = 0.020 * tsa_frac

    # 3. Optical Microscope Fine-Focus Knob & Coupled Z-Stage
    if self._scope_knob_act >= 0:
      data.ctrl[self._scope_knob_act] = scope_knob_rad
    if self._scope_z_act >= 0:
      data.ctrl[self._scope_z_act] = float(np.clip(0.008 * math.sin(scope_knob_rad), -0.012, 0.012))

    # 4. Preloaded Nailgun Recoil Buffer (F_pre=40 N, k_c=1000 N/m, c_c=50 N*s/m) + 0.60 N*s / 3 ms Pulse
    if self._t4_recoil_qpos >= 0 and self._t4_recoil_dof >= 0:
      x_rec = float(data.qpos[self._t4_recoil_qpos])
      v_rec = float(data.qvel[self._t4_recoil_dof])
      # Preloaded spring (40 N preload against rigid front stop at x=0)
      f_buf = -(40.0 + 1000.0 * max(0.0, x_rec))
      # Half-sine 0.60 N*s / 3 ms (314.16 N peak) impulse during recoil firing window
      dt_p = sim_t - self.recoil_pulse_start_t
      f_imp = 0.0
      if 0.0 <= dt_p <= 0.003:
        f_imp = 314.159 * math.sin(math.pi * dt_p / 0.003)
      data.qfrc_applied[self._t4_recoil_dof] += f_buf + f_imp
    elif self.mode == "nailgun_recoil" and not self.estop_latched:
      # If viewing nailgun_recoil with another adapter mounted, inject a clean damped wrist disturbance impulse
      dt_p = sim_t - self.recoil_pulse_start_t
      if 0.0 <= dt_p <= 0.008:
        pulse = math.sin(math.pi * dt_p / 0.008)
        data.qfrc_applied[self._j_dof_adr[2]] -= 1.8 * pulse
        data.qfrc_applied[self._j_dof_adr[3]] -= 0.7 * pulse

  @messages.handler
  def on_post_step(self, event: messages.PostStepEvent) -> None:
    data = event.data
    if not self._j_qpos_adr:
      self._cache_ids(event.model)

    j_deg = tuple(
        round(math.degrees(float(data.qpos[a])), 2) for a in self._j_qpos_adr
    )
    if self._tcp_site_id >= 0:
      tcp = data.site_xpos[self._tcp_site_id] * 1000.0
      tcp_mm = (round(float(tcp[0]), 1), round(float(tcp[1]), 1), round(float(tcp[2]), 1))
    else:
      tcp_mm = (0.0, 0.0, 0.0)

    # Honest electrical rail & INA219 current telemetry
    if self.estop_latched:
      vm_v = 0.0
      bus_i = 0.0
      power_w = 0.0
      eff_tsa = 0.0
    else:
      vm_v = V_BUS_NOMINAL
      # Estimate high-side INA219 sum current from active joint torques + TSA + idle quiescent
      torque_load = sum(
          abs(float(data.ctrl[aid])) / lim
          for aid, lim in zip(self._j_act_id, JOINT_TAU_LIMITS)
      )
      bus_i = round(0.18 + 0.42 * torque_load + 0.006 * self.tsa_force_n, 3)
      power_w = round(vm_v * bus_i, 2)
      eff_tsa = round(self.tsa_force_n, 1)

    # J6 optical microscope Z-focus displacement: 200 um/rev -> 48.83 nm per 12-bit AS5600 LSB
    j6_rad = float(data.qpos[self._j_qpos_adr[5]])
    j6_rev = (j6_rad - self.j6_focus_origin_rad) / (2.0 * math.pi)
    # Quantize to 4,096 CPR AS5600 step (48.828125 nm/step)
    j6_steps = round(j6_rev * 4096.0)
    j6_focus_nm = round(j6_steps * (200_000.0 / 4096.0), 2)

    recoil_mm = 0.0
    if self._t4_recoil_qpos >= 0:
      recoil_mm = round(max(0.0, float(data.qpos[self._t4_recoil_qpos]) * 1000.0), 2)

    self.handle.send_to_viewer(
        user_messages.TendoBrickStateSnapshot(
            joint_deg=j_deg,
            tcp_mm=tcp_mm,
            vm_motor_v=vm_v,
            bus_current_a=bus_i,
            tsa_force_n=eff_tsa,
            j6_focus_nm=j6_focus_nm,
            estop_latched=self.estop_latched,
            mode=self.mode,
            active_adapter=self.active_adapter,
            sim_time=round(float(data.time), 2),
            recoil_disp_mm=recoil_mm,
            power_w=power_w,
        )
    )
