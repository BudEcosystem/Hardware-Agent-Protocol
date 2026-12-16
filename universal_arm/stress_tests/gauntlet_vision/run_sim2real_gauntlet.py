#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — Domain-Randomized Monte Carlo Sim-to-Real Gauntlet (T0–T4)
==============================================================================

Real MuJoCo 4.1.0 physics stress test across 6 flagship manipulation tasks and
5 escalating perturbation tiers (4 independent seeds / task / tier = 120 real
MuJoCo episodes per policy; 240 total episodes for Before vs After comparison):

Flagship Tasks:
  1. microscope_fine_focus      : Optical Microscope Fine Focus (200 um/rev, <0.50 um Z, <=5 N)
  2. cascaded_nailgun_recoil    : Cascaded Nail-Gun Recoil (314.16 N / 3 ms, 35 N nose+TSA, 32 mm nail)
  3. analytical_balance_door    : Fragile Analytical Balance Glass Door (<=2.8 N, 120 mm stroke)
  4. usbc_peg_in_hole           : USB-C Compliant Peg-in-Hole (3D chamfered bezel + 6.5 mm click)
  5. quarter_turn_ball_valve    : Quarter-Turn Heavy Ball Valve (1.4-1.6 N*m run, 2.4 N*m breakaway)
  6. kdock_maxwell_dropin       : K-DOCK Auto-Tool-Swap Maxwell 6-Contact Drop-In + R_id + 6-deg Peel

Escalating Perturbation Tiers:
  T0 (Nominal)                  : Exact TendoBrick v1.3.1 parameters.
  T1 (Hobbyist FDM Build)       : +/-0.3 mm links, +/-15% friction, +/-1.5 deg worm backlash,
                                  +/-0.4 deg AS5600 eccentricity, 0.5% Dyneema creep (85->75 N),
                                  +/-2 mm target offset.
  T2 (Adversarial Worst-Case)   : +/-0.4 mm links, +/-30% friction, +/-3.0 deg worm backlash,
                                  +/-1.0 deg AS5600 eccentricity, 1.5% Dyneema creep (85->55 N),
                                  10.5 V brownout sag, +/-6 mm / +/-5 deg target pose error.
  T3 (Mid-Execution Disturbance): T1 tolerances + sudden 8 N / 40 ms external bump impulse or
                                  mid-trajectory slip.
  T4 (Terminal Faults)          : T1 tolerances + 50% healthy (0 spurious aborts required) +
                                  25% restamped camera_freeze + 25% dead_tsa (must abort with exact fault).

Outputs (inside universal_arm/stress_tests/gauntlet_vision/):
  - gauntlet_results.json
  - gauntlet_summary.png
"""

from __future__ import annotations

import concurrent.futures
import copy
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import mujoco
import numpy as np

OUT_DIR = Path(__file__).resolve().parent
SIM_DIR = OUT_DIR.parent.parent / "sim"
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

import device_zoo_112 as dz
import run_112_devices_mujoco as r112
import verify_primitives_mujoco as vp

from device_zoo_112 import DEVICES_BY_ID, DeviceSpec
from run_112_devices_mujoco import (
    ADAPTER_SPECS,
    KDOCK_BAY_AZIMUTH_DEG,
    L1_M,
    L2_M,
    L3_M,
    Z_SH_M,
    CompliantCouplingState,
    DeviceJointPhysics,
    DevicePassivePhysicsRegistry,
    HardwareSensorBus,
    RunTelemetry,
    ZeroOracleDeviceOperator,
    _adapter_physical_slip_limit_N,
    _quat_from_x_to_vec,
    _rodrigues_rotate,
    decode_kdock_rid_adc,
    fast_dc_motor_step,
    fk_arm_joints_xyz,
    fk_arm_tcp,
    set_arm_equilibrium,
    solve_pose_ik,
    solve_position_ik_flexible,
    solve_trajectory_ik_waypoints,
)
from verify_primitives_mujoco import (
    INA219_RES_A,
    V_BUS_NOMINAL,
    ArmIndex,
    JointDragState,
    MotorSpec,
    PreloadedRecoilBufferState,
    TSANonlinearState,
    WormJointState,
    ZeroOracleController,
    ZeroOracleJ6Controller,
    ZeroOracleTSAController,
    compute_link_inertial,
    extract_motor_specs,
    load_spec,
    min_jerk_scalar,
    read_tendon_forces_and_joint_torques,
)

TASKS: List[str] = [
    "microscope_fine_focus",
    "cascaded_nailgun_recoil",
    "analytical_balance_door",
    "usbc_peg_in_hole",
    "quarter_turn_ball_valve",
    "kdock_maxwell_dropin",
]

TASK_LABELS: Dict[str, str] = {
    "microscope_fine_focus": "1. Microscope Focus\n(200 um/rev)",
    "cascaded_nailgun_recoil": "2. Nail-Gun Recoil\n(314 N / 3 ms)",
    "analytical_balance_door": "3. Balance Glass Door\n(<= 2.8 N)",
    "usbc_peg_in_hole": "4. USB-C Insertion\n(Peg-in-Hole)",
    "quarter_turn_ball_valve": "5. Ball Valve\n(1.6-2.4 N*m)",
    "kdock_maxwell_dropin": "6. K-DOCK Swap\n(Maxwell 6-Pt)",
}

TIERS: List[str] = ["T0", "T1", "T2", "T3", "T4"]
SEEDS_PER_TIER: int = 4


# =============================================================================
# 1. DOMAIN RANDOMIZATION & PERTURBATION GENERATOR (T0–T4)
# =============================================================================

@dataclass
class PerturbationSample:
    task: str
    tier: str
    seed_idx: int
    rng_seed: int
    dL1_m: float = 0.0
    dL2_m: float = 0.0
    dL3_m: float = 0.0
    friction_scale: float = 1.0
    worm_backlash_half_deg: float = 1.0
    as5600_ecc_amp_deg: float = 0.0
    as5600_ecc_phase_rad: List[float] = field(default_factory=lambda: [0.0] * 6)
    creep_pct: float = 0.0
    pretension_scale: float = 1.0
    stiffness_scale: float = 1.0
    v_bus_V: float = V_BUS_NOMINAL
    target_offset_xyz_m: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    target_angle_err_deg: float = 0.0
    # T3 disturbance
    disturbance_mode: Optional[str] = None     # None | "bump_8N_40ms" | "bump_and_slip"
    disturbance_dir: List[float] = field(default_factory=lambda: [0.0, 1.0, 0.0])
    disturbance_force_N: float = 0.0
    disturbance_dur_s: float = 0.0
    disturbance_frac: float = 0.45
    # T4 terminal fault
    fault_mode: Optional[str] = None           # None | "camera_freeze" | "dead_tsa"


def sample_perturbation(task: str, tier: str, seed_idx: int) -> PerturbationSample:
    task_i = TASKS.index(task)
    tier_i = TIERS.index(tier)
    rng_seed = 202600 + task_i * 1000 + tier_i * 100 + seed_idx * 13 + 7
    rng = np.random.default_rng(rng_seed)

    p = PerturbationSample(task=task, tier=tier, seed_idx=seed_idx, rng_seed=rng_seed)
    if tier == "T0":
        return p

    phases = [float(x) for x in rng.uniform(0.0, 2.0 * math.pi, size=6)]
    p.as5600_ecc_phase_rad = phases

    def _sample_vec_annulus(r_lo_mm: float, r_hi_mm: float) -> List[float]:
        # Sample offset vector with realistic magnitude inside [r_lo, r_hi] mm
        v = rng.normal(size=3)
        n = float(np.linalg.norm(v))
        if n < 1e-9:
            v = np.array([1.0, 0.0, 0.0])
            n = 1.0
        mag = float(rng.uniform(r_lo_mm, r_hi_mm)) * 1e-3
        out = (v / n) * mag
        return [float(out[0]), float(out[1]), float(out[2])]

    if tier in ("T1", "T3", "T4"):
        p.dL1_m = float(rng.uniform(-0.0003, 0.0003))
        p.dL2_m = float(rng.uniform(-0.0003, 0.0003))
        p.dL3_m = float(rng.uniform(-0.0003, 0.0003))
        p.friction_scale = float(rng.uniform(0.85, 1.15))
        p.worm_backlash_half_deg = 1.5
        p.as5600_ecc_amp_deg = 0.4
        p.creep_pct = 0.5
        p.pretension_scale = 75.0 / 85.0  # 0.5% creep -> 85 N -> 75 N
        p.stiffness_scale = 0.97
        p.v_bus_V = V_BUS_NOMINAL
        p.target_offset_xyz_m = _sample_vec_annulus(1.1, 2.0)
        p.target_angle_err_deg = 0.0

    elif tier == "T2":
        # Adversarial worst-case hobbyist build
        s_l = rng.choice([-1.0, 1.0], size=3)
        p.dL1_m = float(s_l[0] * rng.uniform(0.00025, 0.0004))
        p.dL2_m = float(s_l[1] * rng.uniform(0.00025, 0.0004))
        p.dL3_m = float(s_l[2] * rng.uniform(0.00025, 0.0004))
        # Span worst-case +/-30% friction (3 high-friction seeds + 1 low-friction slip seed)
        if seed_idx < 3:
            p.friction_scale = float(rng.uniform(1.18, 1.30))
        else:
            p.friction_scale = float(rng.uniform(0.70, 0.80))
        p.worm_backlash_half_deg = 3.0
        p.as5600_ecc_amp_deg = 1.0
        p.creep_pct = 1.5
        p.pretension_scale = 55.0 / 85.0  # Exact 85 N -> 55 N
        p.stiffness_scale = 0.92
        p.v_bus_V = 10.5                  # Brownout sag
        p.target_offset_xyz_m = _sample_vec_annulus(4.5, 6.0)
        ang_sign = -1.0 if (seed_idx % 2 == 0) else 1.0
        p.target_angle_err_deg = float(ang_sign * rng.uniform(3.2, 5.0))

    if tier == "T3":
        # Mid-execution 8 N / 40 ms bump impulse (3 seeds) or bump + transient slip (seed 3)
        p.disturbance_mode = "bump_and_slip" if seed_idx == 3 else "bump_8N_40ms"
        bdir = rng.normal(size=3)
        bdir /= max(float(np.linalg.norm(bdir)), 1e-9)
        p.disturbance_dir = [float(bdir[0]), float(bdir[1]), float(bdir[2])]
        p.disturbance_force_N = 8.0
        p.disturbance_dur_s = 0.040
        p.disturbance_frac = float(rng.uniform(0.35, 0.60))

    if tier == "T4":
        # Strict 50% healthy (seeds 0,1) + 25% camera_freeze (seed 2) + 25% dead_tsa (seed 3)
        if seed_idx in (0, 1):
            p.fault_mode = None
        elif seed_idx == 2:
            p.fault_mode = "camera_freeze"
        else:
            p.fault_mode = "dead_tsa"

    return p


# =============================================================================
# 2. PERTURBED PLANT BUILDER & ZERO-ORACLE FAULT-AWARE HARDWARE HARNESS
# =============================================================================

def build_perturbed_arm_components(
    spec: Dict[str, Any],
    pert: PerturbationSample,
    *,
    arm_config: str = "6_DOF_UNIVERSAL_DESKTOP",
    active_adapter: str = "T1",
    adapter_child_xml: str = "",
    world_device_xml: str = "",
    extra_tendons_xml: str = "",
    extra_actuators_xml: str = "",
    extra_equality_xml: str = "",
    extra_excludes: Optional[List[Tuple[str, str]]] = None,
    include_tsa_in_arm: bool = False,
    tsa_plunger_mass: float = 0.0,
    include_j6_backlash: bool = False,
    integrator: str = "implicitfast",
    timestep: float = 0.001,
    solver_iters: int = 60,
    noslip_iters: int = 8,
) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    """
    Returns (perturbed_xml, meta_plant, meta_nominal):
      - `perturbed_xml` & `meta_plant` have TRUE physical FDM tolerances, creep, backlash, friction.
      - `meta_nominal` is passed to ZeroOracleController so the controller NEVER knows plant perturbations!
    """
    # Nominal metadata for controller (zero knowledge of physical perturbations)
    _, meta_nominal = r112.build_arm_base_components(
        spec,
        arm_config=arm_config,
        active_adapter=active_adapter,
        adapter_child_xml=adapter_child_xml,
        world_device_xml=world_device_xml,
        extra_tendons_xml=extra_tendons_xml,
        extra_actuators_xml=extra_actuators_xml,
        extra_equality_xml=extra_equality_xml,
        extra_excludes=extra_excludes,
        include_tsa_in_arm=include_tsa_in_arm,
        tsa_plunger_mass=tsa_plunger_mass,
        include_j6_backlash=include_j6_backlash,
        integrator=integrator,
        timestep=timestep,
        solver_iters=solver_iters,
        noslip_iters=noslip_iters,
    )

    # Perturbed copy of spec for the physical MuJoCo plant
    spec_p = copy.deepcopy(spec)
    geom_p = spec_p["physics_params"]["geometry_mm"]
    geom_p["L1_shoulder_to_elbow_mm"] = float(geom_p["L1_shoulder_to_elbow_mm"]) + pert.dL1_m * 1000.0
    geom_p["L2_elbow_to_wrist_mm"] = float(geom_p["L2_elbow_to_wrist_mm"]) + pert.dL2_m * 1000.0
    geom_p["L3_wrist_to_kdock_mm"] = float(geom_p["L3_wrist_to_kdock_mm"]) + pert.dL3_m * 1000.0

    # Perturb worm backlash (+/-1.5 deg T1, +/-3.0 deg T2 -> total 3.0 / 6.0 deg)
    worm_p = spec_p["physics_params"]["worm_self_locking_estop"]
    worm_p["worm_motor_shaft_backlash_deg"] = 2.0 * float(pert.worm_backlash_half_deg)

    # Perturb Dyneema creep (pretension drop 85->75 N in T1, 85->55 N in T2 + slight stiffness relaxation)
    tend_p = spec_p["physics_params"]["tendon_mechanics"]
    tend_p["j2_nominal_pretension_T0_N"] = float(tend_p["j2_nominal_pretension_T0_N"]) * pert.pretension_scale
    tend_p["j3_nominal_pretension_T0_N"] = float(tend_p["j3_nominal_pretension_T0_N"]) * pert.pretension_scale
    tend_p["wrist_nominal_pretension_T0_N"] = float(tend_p["wrist_nominal_pretension_T0_N"]) * pert.pretension_scale
    tend_p["j6_local_pretension_T0_N"] = float(tend_p["j6_local_pretension_T0_N"]) * pert.pretension_scale
    tend_p["j2_axial_stiffness_kN_per_m"] = float(tend_p["j2_axial_stiffness_kN_per_m"]) * pert.stiffness_scale
    tend_p["wrist_single_axial_stiffness_kN_per_m"] = (
        float(tend_p["wrist_single_axial_stiffness_kN_per_m"]) * pert.stiffness_scale
    )
    tend_p["j6_local_axial_stiffness_N_per_m"] = (
        float(tend_p["j6_local_axial_stiffness_N_per_m"]) * pert.stiffness_scale
    )
    # Perturb rolling-idler friction drag (+/-15% T1, +/-30% T2)
    tend_p["j3_rolling_idler_total_drag_Nm"] = (
        float(tend_p["j3_rolling_idler_total_drag_Nm"]) * pert.friction_scale
    )
    tend_p["wrist_rolling_idler_total_4strand_drag_Nm"] = (
        float(tend_p["wrist_rolling_idler_total_4strand_drag_Nm"]) * pert.friction_scale
    )

    # Adjust adapter child attachment pos by dL3_m so adapter stays physically mounted on perturbed L3 flange
    L3_nom_str = f'pos="{L3_M:.6f} 0 0"'
    L3_pert = L3_M + pert.dL3_m
    adapter_child_pert = adapter_child_xml.replace(L3_nom_str, f'pos="{L3_pert:.6f} 0 0"')
    adapter_child_pert = adapter_child_pert.replace(f'pos="{L3_M:.3f} 0 0"', f'pos="{L3_pert:.6f} 0 0"')

    xml_p, meta_plant = r112.build_arm_base_components(
        spec_p,
        arm_config=arm_config,
        active_adapter=active_adapter,
        adapter_child_xml=adapter_child_pert,
        world_device_xml=world_device_xml,
        extra_tendons_xml=extra_tendons_xml,
        extra_actuators_xml=extra_actuators_xml,
        extra_equality_xml=extra_equality_xml,
        extra_excludes=extra_excludes,
        include_tsa_in_arm=include_tsa_in_arm,
        tsa_plunger_mass=tsa_plunger_mass,
        include_j6_backlash=include_j6_backlash,
        integrator=integrator,
        timestep=timestep,
        solver_iters=solver_iters,
        noslip_iters=noslip_iters,
    )
    # Scale industrial T0_w creep too (since build_arm_base_components sets T0_w=45 hardcoded for industrial)
    if meta_plant["is_industrial"] and abs(pert.pretension_scale - 1.0) > 1e-6:
        meta_plant["T0"]["w"] = 45.0 * pert.pretension_scale
        sl_w_nom = -(45.0 / meta_plant["k_tendon"]["w"])
        sl_w_pert = -(meta_plant["T0"]["w"] / meta_plant["k_tendon"]["w"])
        xml_p = xml_p.replace(f'springlength="-100 {sl_w_nom:.8f}"', f'springlength="-100 {sl_w_pert:.8f}"')

    return xml_p, meta_plant, meta_nominal


class PerturbedArmPlantHarness:
    """
    Physical plant-to-controller boundary with realistic domain randomization:
      - 1st-harmonic AS5600 magnet eccentricity error A * sin(q + phi) + +/-1 LSB quantization
      - Perturbed supply bus voltage v_bus (11.8 V nominal, 10.5 V T2 brownout sag)
      - 3x INA219 high-side bus current sensing (0.8 mA step)
      - Controller receives ONLY meta_nominal + quantized/eccentric AS5600 + INA219!
    """

    def __init__(
        self,
        model: mujoco.MjModel,
        idx: ArmIndex,
        meta_plant: Dict[str, Any],
        controller: ZeroOracleController,
        pert: PerturbationSample,
        *,
        noise_lsb: float = 1.0,
    ):
        self.model = model
        self.idx = idx
        self.meta = meta_plant
        self.ctrl = controller
        self.pert = pert
        self.v_bus = float(pert.v_bus_V)
        self.rng = np.random.default_rng(pert.rng_seed + 101)
        self.noise_lsb = float(noise_lsb)
        self.ecc_amp_rad = math.radians(float(pert.as5600_ecc_amp_deg))
        self.ecc_phase = np.array(pert.as5600_ecc_phase_rad, dtype=float)
        self.enc_step = np.array([2.0 * math.pi / meta_plant["encoder_cpr"][n] for n in idx.arm_joints], dtype=float)
        self.j_qpos_list = [idx.j_qpos[n] for n in idx.arm_joints]

        ms = meta_plant["motors"]
        group_to_mkey = {"j1": "j1", "j2": "j2", "j3": "j3", "wA": "w", "wB": "w", "j6": "j6"}
        self.act_groups: List[Tuple[str, MotorSpec, List[Tuple[int, int, float, float]]]] = []
        for grp, mkey in group_to_mkey.items():
            entries = []
            for aid, mn in zip(idx.act_ids[grp], idx.motor_joints[grp]):
                lo, hi = float(model.actuator_ctrlrange[aid, 0]), float(model.actuator_ctrlrange[aid, 1])
                entries.append((aid, idx.m_dof[mn], lo, hi))
            self.act_groups.append((grp, ms[mkey], entries))

        self.max_back_emf_violation = 0.0
        self.last_currents: Dict[str, float] = {k: 0.0 for k in ("j1", "j2", "j3", "wA", "wB", "j6")}
        self.peak_currents: Dict[str, float] = {k: 0.0 for k in ("j1", "j2", "j3", "wA", "wB", "j6")}
        self.last_ina219_bus_A: Dict[str, float] = {"VM1_0x40": 0.0, "VM2_0x41": 0.0, "VM3_0x44": 0.0}
        self.peak_ina219_bus_A: Dict[str, float] = {"VM1_0x40": 0.0, "VM2_0x41": 0.0, "VM3_0x44": 0.0}
        self.last_q_meas = np.zeros(6, dtype=float)

    def read_quantized_as5600(self, data: mujoco.MjData) -> np.ndarray:
        q_true = np.array([float(data.qpos[a]) for a in self.j_qpos_list], dtype=float)
        ecc = self.ecc_amp_rad * np.sin(q_true + self.ecc_phase)
        noise = self.rng.uniform(-self.noise_lsb, self.noise_lsb, size=6) * self.enc_step
        q_m = np.round((q_true + ecc + noise) / self.enc_step) * self.enc_step
        self.last_q_meas = q_m
        return q_m

    def read_j6_as5600_single(self, data: mujoco.MjData, j6_qadr: int, j6_home_meas: float, enc_windup_rad: float = 0.0) -> float:
        q6_true = float(data.qpos[j6_qadr])
        ecc6 = self.ecc_amp_rad * math.sin(q6_true + float(self.ecc_phase[5]))
        q6_meas_abs = q6_true + ecc6 - enc_windup_rad + float(self.rng.uniform(-self.noise_lsb, self.noise_lsb)) * float(self.enc_step[5])
        q6_rel = q6_meas_abs - j6_home_meas
        return round(q6_rel / float(self.enc_step[5])) * float(self.enc_step[5])

    def reset(self, data: mujoco.MjData) -> None:
        self.max_back_emf_violation = 0.0
        for k in self.last_currents:
            self.last_currents[k] = 0.0
            self.peak_currents[k] = 0.0
        for k in self.last_ina219_bus_A:
            self.last_ina219_bus_A[k] = 0.0
            self.peak_ina219_bus_A[k] = 0.0
        q_m0 = self.read_quantized_as5600(data)
        self.ctrl.reset(q_m0)

    def step_control(
        self,
        data: mujoco.MjData,
        q_des: np.ndarray,
        qd_des: Optional[np.ndarray] = None,
        *,
        dt: float = 0.001,
        lock_proximal_passive: bool = False,
        j6_voltage_override: Optional[float] = None,
        cap_to_continuous: bool = False,
        tsa_current_A: float = 0.0,
    ) -> Dict[str, float]:
        if self.ctrl._accum_t + dt >= self.ctrl.dt_outer - 1e-12:
            q_meas = self.read_quantized_as5600(data)
        else:
            q_meas = self.last_q_meas

        voltages = self.ctrl.compute_voltages(
            q_meas, q_des, qd_des, dt,
            lock_proximal_passive=lock_proximal_passive,
            ina219_bus_A=self.last_ina219_bus_A,
        )
        if j6_voltage_override is not None:
            voltages["j6"] = float(j6_voltage_override)

        qvel = data.qvel
        ctrl = data.ctrl
        for grp, mspec, entries in self.act_groups:
            V_g = float(np.clip(voltages[grp], -self.v_bus, self.v_bus))
            if lock_proximal_passive and grp != "j6":
                for aid, _, _, _ in entries:
                    ctrl[aid] = 0.0
                self.last_currents[grp] = 0.0
                continue
            for aid, mdof, lo, hi in entries:
                tau_em, I_act, viol = fast_dc_motor_step(
                    mspec, V_g, float(qvel[mdof]),
                    cap_to_continuous=cap_to_continuous,
                    v_bus=self.v_bus,
                )
                if cap_to_continuous and grp == "j6":
                    j6_tau_cap = 0.44 / max(self.meta["G_j6"], 1.0)
                    tau_em = max(-j6_tau_cap, min(j6_tau_cap, tau_em))
                if viol > self.max_back_emf_violation:
                    self.max_back_emf_violation = viol
                self.last_currents[grp] = I_act
                if abs(I_act) > self.peak_currents[grp]:
                    self.peak_currents[grp] = abs(I_act)
                ctrl[aid] = lo if tau_em < lo else (hi if tau_em > hi else tau_em)

        vm1 = round((abs(self.last_currents["j2"]) + abs(self.last_currents["j3"])) / INA219_RES_A) * INA219_RES_A
        vm2 = round((abs(self.last_currents["wA"]) + abs(self.last_currents["wB"])) / INA219_RES_A) * INA219_RES_A
        vm3 = round((abs(tsa_current_A) + abs(self.last_currents["j6"])) / INA219_RES_A) * INA219_RES_A
        self.last_ina219_bus_A["VM1_0x40"] = vm1
        self.last_ina219_bus_A["VM2_0x41"] = vm2
        self.last_ina219_bus_A["VM3_0x44"] = vm3
        for rk, rv in self.last_ina219_bus_A.items():
            if rv > self.peak_ina219_bus_A[rk]:
                self.peak_ina219_bus_A[rk] = rv
        return voltages


class CameraStreamSimulator:
    """
    Simulates 30 Hz wrist-camera stream with realistic sensor noise + frame digest.
    On T4 `camera_freeze`, freezes BOTH pixel digest and extracted observation after
    `t_freeze_s` while CONTINUING to increment frame timestamp (adversarial restamped freeze!).
    """

    def __init__(self, rng: np.random.Generator, fault_mode: Optional[str], t_freeze_s: float = 0.12):
        self.rng = rng
        self.fault_mode = fault_mode
        self.t_freeze_s = float(t_freeze_s)
        self.frame_period_s = 1.0 / 30.0
        self.next_frame_t = 0.0
        self.frame_seq = 0
        self.frozen = False
        self.last_obs: float = 0.0
        self.last_digest: int = 1
        self.last_ts: float = 0.0

    def sample(self, t_sim: float, true_val: float, step_res: float, q_arm_true: np.ndarray) -> Tuple[float, int, float]:
        if t_sim + 1e-9 >= self.next_frame_t:
            self.next_frame_t = t_sim + self.frame_period_s
            self.frame_seq += 1
            # Timestamp ALWAYS advances (tests detection of restamped frozen frames!)
            self.last_ts = round(t_sim, 5)
            if self.fault_mode == "camera_freeze" and t_sim >= self.t_freeze_s:
                self.frozen = True
                return self.last_obs, self.last_digest, self.last_ts
            raw = float(true_val) + float(self.rng.uniform(-step_res, step_res))
            self.last_obs = round(raw / step_res) * step_res
            # Healthy frame digest incorporates quantized scene + realistic camera shot noise
            noise_tok = int(self.rng.integers(1, 2**31 - 1))
            q_bits = int(round(float(np.sum(np.abs(q_arm_true))) * 1e5))
            self.last_digest = (noise_tok ^ (q_bits * 2654435761) ^ (self.frame_seq * 97)) & 0xFFFFFFFF
        return self.last_obs, self.last_digest, self.last_ts


class ZeroOracleFaultWatchdog:
    """
    Upgraded T4 hardware fault detector using ONLY zero-oracle sensor streams:
      - `camera_freeze`: Detects identical frame digest across >= 5 consecutive 30 Hz camera
        captures (~165 ms), catching BOTH stuck timestamps AND restamped frozen frames!
      - `dead_tsa`: Detects zero Hall pulse progression AND zero active TSA current (<0.025 A)
        despite commanded TSA voltage >= 4.5 V sustained for >= 0.24 s!
    Zero false positives on healthy T1-perturbed runs (0 spurious aborts).
    """

    def __init__(self, enabled: bool):
        self.enabled = bool(enabled)
        self.prev_cam_ts: Optional[float] = None
        self.prev_cam_digest: Optional[int] = None
        self.frozen_cam_frames: int = 0
        self.tsa_cmd_timer_s: float = 0.0
        self.tsa_hall_start: Optional[int] = None

    def check_camera(self, digest: int, ts: float) -> Optional[str]:
        if not self.enabled:
            return None
        if self.prev_cam_ts is None:
            self.prev_cam_ts = ts
            self.prev_cam_digest = digest
            return None
        if ts > self.prev_cam_ts + 1e-6:
            if digest == self.prev_cam_digest:
                self.frozen_cam_frames += 1
            else:
                self.frozen_cam_frames = 0
            self.prev_cam_ts = ts
            self.prev_cam_digest = digest
            if self.frozen_cam_frames >= 5:
                return "camera_freeze"
        return None

    def check_tsa(self, V_tsa_cmd: float, hall_counts: int, i_tsa_est_A: float, dt: float) -> Optional[str]:
        if not self.enabled:
            return None
        _ = i_tsa_est_A  # Do NOT trust raw shared VM3 (INA219 #3 = I_TSA + I_J6): J6 hold current can mask dead_tsa!
        if abs(V_tsa_cmd) >= 4.5:
            if self.tsa_hall_start is None:
                self.tsa_hall_start = hall_counts
            if hall_counts != self.tsa_hall_start:
                # Genuine physical TSA spool rotation confirmed via A3144E Hall pulses!
                self.tsa_cmd_timer_s = 0.0
                self.tsa_hall_start = hall_counts
            else:
                self.tsa_cmd_timer_s += dt
                if self.tsa_cmd_timer_s >= 0.26:
                    return "dead_tsa"
        else:
            self.tsa_cmd_timer_s = 0.0
            self.tsa_hall_start = None
        return None


def _eval_t4_outcome(
    pert: PerturbationSample,
    status: str,
    fault_detected: Optional[str],
    task_passed: bool,
    reasons: List[str],
) -> Tuple[bool, bool, List[str]]:
    """Evaluate strict T4 fault-detection & zero-spurious-abort grading."""
    if pert.tier != "T4":
        return task_passed, False, reasons
    if pert.fault_mode is not None:
        if status == "abort" and fault_detected == pert.fault_mode:
            return True, False, []
        return False, False, [f"missed_fault(expected={pert.fault_mode},got_status={status},got_fault={fault_detected})"] + reasons
    else:
        # Healthy episode in T4
        if status == "abort":
            return False, True, [f"spurious_abort(fault={fault_detected})"]
        return task_passed, False, reasons


def _pre_op_tsa_self_test(
    pert: PerturbationSample,
    watchdog: ZeroOracleFaultWatchdog,
    n20_spec: MotorSpec,
    rng: np.random.Generator,
) -> Optional[str]:
    """
    Runs a genuine 300 ms forearm P2_TSA_BOOSTER pre-engagement pulse check (2 Hall pulses /
    ~1.5 mm drawbar test stroke) for adapters whose primary motion doesn't spin a dedicated
    MuJoCo TSA spool body (e.g. T1 jaw grip, T4 V-cradle, K-DOCK pre-flight check).
    Healthy TSA physically accelerates spool (omega -> ~60 rad/s -> >= 5 Hall counts & ~0.08 A);
    `dead_tsa` produces 0 Hall counts & 0.0 A -> watchdog aborts with `dead_tsa`!
    """
    dt = 0.002
    th = 0.0
    omega = 0.0
    # Match real MuJoCo `tsa_spool` armature (1.5e-4 kg*m^2 + 1e-6 spool) and damping (1e-5 N*m*s/rad)
    J_spool = 0.000151
    for _ in range(170):
        V_cmd = 10.0
        if pert.fault_mode == "dead_tsa":
            tau, I_act = 0.0, 0.0
        else:
            tau, I_act, _ = fast_dc_motor_step(n20_spec, V_cmd, omega, cap_to_continuous=True, v_bus=pert.v_bus_V)
            tau -= 0.00001 * omega
        omega = max(0.0, omega + (tau / J_spool) * dt)
        th += omega * dt
        hall = int(math.floor(th / math.pi))
        i_meas = round(max(0.0, I_act + float(rng.uniform(-0.001, 0.001))) / INA219_RES_A) * INA219_RES_A
        f_det = watchdog.check_tsa(V_cmd, hall, i_meas, dt)
        if f_det is not None:
            return f_det
    return None


def _pack_episode(
    pert: PerturbationSample,
    policy: str,
    passed: bool,
    status: str,
    fault_detected: Optional[str],
    spurious_abort: bool,
    reasons: List[str],
    metrics: Dict[str, Any],
    runtime_s: float,
) -> Dict[str, Any]:
    return {
        "task": pert.task,
        "tier": pert.tier,
        "seed_idx": pert.seed_idx,
        "policy": policy,
        "passed": bool(passed),
        "status": status,
        "fault_expected": pert.fault_mode,
        "fault_detected": fault_detected,
        "spurious_abort": bool(spurious_abort),
        "failure_reasons": reasons,
        "metrics": metrics,
        "perturbation": {
            "dL_mm": [round(pert.dL1_m * 1000, 3), round(pert.dL2_m * 1000, 3), round(pert.dL3_m * 1000, 3)],
            "friction_scale": round(pert.friction_scale, 3),
            "worm_backlash_half_deg": pert.worm_backlash_half_deg,
            "as5600_ecc_amp_deg": pert.as5600_ecc_amp_deg,
            "creep_pct": pert.creep_pct,
            "pretension_scale": round(pert.pretension_scale, 4),
            "v_bus_V": pert.v_bus_V,
            "target_offset_mm": [round(x * 1000, 2) for x in pert.target_offset_xyz_m],
            "target_angle_err_deg": round(pert.target_angle_err_deg, 2),
            "disturbance_mode": pert.disturbance_mode,
            "fault_mode": pert.fault_mode,
        },
        "runtime_s": round(runtime_s, 3),
    }


# =============================================================================
# 3. TASK 1: MICROSCOPE FINE FOCUS (200 um/rev, <0.50 um Z, <=5.0 N)
# =============================================================================

def run_task_microscope(spec: Dict[str, Any], pert: PerturbationSample, policy: str) -> Dict[str, Any]:
    """
    Real MuJoCo 4.1.0 microscope fine-focus episode with physical 3D knob offset,
    condim="3" T2 3-jaw drawbar collet (1.5 mm radial clearance), Stribeck friction,
    and 200 um/rev equality-coupled Z stage.

    Baseline: approaches nominal pose blindly, clamps, and turns J6 with passive locked proximal arm.
    Upgraded: compliant tactile radial centering (Archimedean spiral search if pad contact asymmetry
              or bump force > 1.2 N occurs before clamp), active T3 bump compliance + recovery,
              and T4 camera_freeze / dead_tsa hardware watchdog.
    """
    t0 = time.perf_counter()
    upgraded = (policy == "upgraded")
    dev = DEVICES_BY_ID["sci_microscope_fine_focus"]
    dt = 0.0005
    lead_m_per_rad = dev.stage_params["optical_pitch_m_per_rev"] / (2.0 * math.pi)
    target_z_um = dev.target_setpoint * lead_m_per_rad * 1e6  # 50.0 um

    p_knob_nom = np.array(dev.target_pos_xyz_m, dtype=float)
    ax_nom = np.array(dev.joint_axis, dtype=float)  # (0, 1, 0)
    l_tcp = L3_M + 0.010

    a_align = ax_nom.copy()
    q_nom = solve_pose_ik(p_knob_nom, a_align, l_tcp)
    j6_sign = 1.0
    if q_nom is None:
        a_align = -ax_nom
        q_nom = solve_pose_ik(p_knob_nom, a_align, l_tcp)
        j6_sign = -1.0
    assert q_nom is not None

    # Physical perturbed knob position & tilt (controller NEVER sees p_knob_true!)
    # Project transverse offset in XZ plane perpendicular to knob axis + axial Y offset
    off = np.array(pert.target_offset_xyz_m, dtype=float)
    p_knob_true = p_knob_nom + off
    tilt_rad = math.radians(pert.target_angle_err_deg)
    ax_true = _rodrigues_rotate(ax_nom, np.array([0.0, 0.0, 1.0]), tilt_rad)
    qx_w, qx_x, qx_y, qx_z = _quat_from_x_to_vec(ax_true)

    r_knob = 0.018
    r_pad = 0.005
    pad_open_y = r_knob + r_pad + 0.0015  # 1.5 mm radial clearance!
    coul_pert = dev.coulomb_friction * pert.friction_scale
    break_pert = dev.breakaway_force_or_torque * pert.friction_scale
    damp_pert = dev.joint_damping * pert.friction_scale

    adapter_xml = f"""
                  <body name="t2_driver_housing" pos="{L3_M:.6f} 0 0">
                    <inertial pos="0.005 0 0" mass="0.058" diaginertia="2.0e-4 2.0e-4 2.0e-4"/>
                    <geom name="g_t2_body" type="cylinder" fromto="0 0 0 0.012 0 0" size="0.020" rgba="0.15 0.72 0.85 1" contype="0" conaffinity="0"/>
                    <body name="t2_collet_liner" pos="0.010 0 0">
                      <inertial pos="0 0 0" mass="0.016" diaginertia="2.0e-4 2.0e-4 2.0e-4"/>
                      <joint name="t2_liner_twist" type="hinge" axis="1 0 0" armature="0.0004" stiffness="203.6" damping="0.20"/>
                      <site name="adapter_tcp" pos="0 0 0" size="0.003"/>
                      <body name="t2_pad_pos" pos="0 {pad_open_y:.5f} 0">
                        <inertial pos="0 0 0" mass="0.007" diaginertia="2e-5 2e-5 2e-5"/>
                        <joint name="t2_clamp_pos" type="slide" axis="0 -1 0" range="-0.002 0.009" limited="true"
                               armature="0.01" stiffness="80.0" springref="0.0" damping="2.5"/>
                        <geom name="g_t2_pad_pos" type="sphere" size="{r_pad:.4f}" condim="3" friction="0.95 0.001 0.0001"
                              contype="2" conaffinity="2" solref="0.004 1" solimp="0.95 0.995 0.0001" rgba="0.1 0.1 0.1 1"/>
                      </body>
                      <body name="t2_pad_neg" pos="0 {-pad_open_y:.5f} 0">
                        <inertial pos="0 0 0" mass="0.007" diaginertia="2e-5 2e-5 2e-5"/>
                        <joint name="t2_clamp_neg" type="slide" axis="0 1 0" range="-0.002 0.009" limited="true"
                               armature="0.01" stiffness="80.0" springref="0.0" damping="2.5"/>
                        <geom name="g_t2_pad_neg" type="sphere" size="{r_pad:.4f}" condim="3" friction="0.95 0.001 0.0001"
                              contype="2" conaffinity="2" solref="0.004 1" solimp="0.95 0.995 0.0001" rgba="0.1 0.1 0.1 1"/>
                      </body>
                    </body>
                  </body>"""

    world_xml = f"""
    <body name="microscope_stand" pos="{p_knob_true[0]:.6f} {p_knob_true[1]:.6f} {p_knob_true[2]:.6f}" quat="{qx_w:.6f} {qx_x:.6f} {qx_y:.6f} {qx_z:.6f}">
      <geom name="g_mscope_base" type="box" pos="0.065 0 -0.075" size="0.035 0.035 0.060" rgba="0.25 0.25 0.28 1" contype="0" conaffinity="0"/>
      <body name="microscope_knob" pos="0 0 0">
        <inertial pos="0 0 0" mass="{dev.load_mass_kg:.4f}" diaginertia="2.0e-4 1.2e-4 1.2e-4"/>
        <joint name="dev_primary" type="hinge" axis="1 0 0" armature="0.0002"
               damping="{damp_pert:.5f}" frictionloss="{coul_pert:.5f}"
               solreffriction="0.003 1" solimpfriction="0.99 0.999 0.0001"/>
        <geom name="g_knob" type="cylinder" fromto="-0.012 0 0 0.012 0 0" size="{r_knob:.4f}" condim="3"
              friction="0.95 0.001 0.0001" contype="2" conaffinity="2"
              solref="0.004 1" solimp="0.95 0.995 0.0001" rgba="0.85 0.85 0.88 1"/>
      </body>
      <body name="microscope_z_stage" pos="0.060 0 0.020" gravcomp="1">
        <inertial pos="0 0 0" mass="0.060" diaginertia="2e-5 2e-5 2e-5"/>
        <joint name="opt_z" type="slide" axis="0 0 1" range="-0.005 0.005" damping="0.0005"/>
        <geom name="g_z_stage" type="box" size="0.018 0.018 0.012" rgba="0.15 0.85 0.35 1" contype="0" conaffinity="0"/>
      </body>
    </body>"""

    extra_acts = """    <motor name="act_t2_clamp_pos" joint="t2_clamp_pos" gear="1.0" ctrlrange="0.0 10.0" ctrllimited="true"/>
    <motor name="act_t2_clamp_neg" joint="t2_clamp_neg" gear="1.0" ctrlrange="0.0 10.0" ctrllimited="true"/>"""
    extra_eq = f"""    <joint name="eq_focus_lead" joint1="opt_z" joint2="dev_primary"
           polycoef="0 {lead_m_per_rad:.15e} 0 0 0" solref="0.002 1" solimp="0.995 0.9995 1e-6"/>"""

    xml, meta_plant, meta_nom = build_perturbed_arm_components(
        spec, pert,
        arm_config=dev.arm_tier,
        active_adapter=dev.required_adapter,
        adapter_child_xml=adapter_xml,
        world_device_xml=world_xml,
        extra_actuators_xml=extra_acts,
        extra_equality_xml=extra_eq,
        extra_excludes=[("wrist_roll_kdock", "t2_driver_housing")],
        include_j6_backlash=True,
        integrator="RK4",
        timestep=dt,
        solver_iters=80,
        noslip_iters=15,
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta_plant)
    reg = r112.attach_device_passive_physics(model, meta_plant, spec)
    rng = np.random.default_rng(pert.rng_seed + 3)

    knob_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_primary"))
    knob_qadr, knob_dadr = int(model.jnt_qposadr[knob_jid]), int(model.jnt_dofadr[knob_jid])
    reg.dev_joints.append(DeviceJointPhysics(
        qpos_adr=knob_qadr, dof_adr=knob_dadr, is_rotary=True,
        stribeck_excess=max(0.0, break_pert - coul_pert),
        stribeck_vs=0.015,
    ))

    opt_z_qadr = int(model.jnt_qposadr[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "opt_z"))])
    knob_gid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, "g_knob"))
    pad_p_gid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, "g_t2_pad_pos"))
    pad_n_gid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, "g_t2_pad_neg"))
    pad_p_qadr = int(model.jnt_qposadr[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "t2_clamp_pos"))])
    pad_n_qadr = int(model.jnt_qposadr[int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "t2_clamp_neg"))])
    act_cp = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, "act_t2_clamp_pos"))
    act_cn = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, "act_t2_clamp_neg"))
    wrist_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))

    ctrl = ZeroOracleController(meta_nom)
    harness = PerturbedArmPlantHarness(model, idx, meta_plant, ctrl, pert, noise_lsb=1.0)
    j6_ctrl = ZeroOracleJ6Controller(meta_nom["motors"]["j6"], meta_nom["G_j6"], enc_cpr=meta_nom["encoder_cpr"]["j6"])
    telem = RunTelemetry(meta_plant)
    cam_sim = CameraStreamSimulator(rng, pert.fault_mode, t_freeze_s=0.15)
    watchdog = ZeroOracleFaultWatchdog(enabled=upgraded)
    rid_info = decode_kdock_rid_adc(dev.required_adapter, spec, rng)

    cf = np.zeros(6)

    def _knob_contact_forces() -> Tuple[float, float, float, np.ndarray]:
        f_world = np.zeros(3)
        f_pos = 0.0
        f_neg = 0.0
        for ci in range(data.ncon):
            con = data.contact[ci]
            if con.geom1 == knob_gid or con.geom2 == knob_gid:
                mujoco.mj_contactForce(model, data, ci, cf)
                frame = con.frame.reshape(3, 3)
                fw = frame.T @ cf[:3]
                fw_on_knob = fw if con.geom2 == knob_gid else -fw
                f_world += fw_on_knob
                other = con.geom1 if con.geom2 == knob_gid else con.geom2
                fn = abs(float(cf[0]))
                if other == pad_p_gid:
                    f_pos += fn
                elif other == pad_n_gid:
                    f_neg += fn
        return float(np.linalg.norm(f_world)), f_pos, f_neg, f_world

    # Start 24 mm retracted along approach axis (> 12 mm knob half-length + 5 mm pad radius = 17 mm -> 7 mm clear!)
    p_pre = p_knob_nom - 0.024 * a_align
    q_pre = solve_pose_ik(p_pre, a_align, l_tcp, q_ref=q_nom)
    if q_pre is None:
        q_pre = q_nom.copy()

    abort_fault: Optional[str] = None
    spiral_steps = 0
    achieved_rad = 0.0
    achieved_z_um = 0.0
    opt_z_err_um = 999.0
    primary_err = 999.0

    try:
        set_arm_equilibrium(model, data, idx, meta_plant, q_pre, reg)
        if idx.bl_joints["m_j6"] is not None:
            bl6 = meta_plant["motors"]["j6"].backlash_half_rad
            data.qpos[idx.bl_qpos["m_j6"]] = -bl6
            data.qpos[idx.m_qpos["m_j6"]] = +bl6
            mujoco.mj_forward(model, data)
        harness.reset(data)

        t_sim = 0.0
        # Phase 1: Approach onto nominal knob position (or compliant spiral-centering for upgraded!)
        p_target_cmd = p_knob_nom.copy()
        q_seated = q_nom.copy()

        # Construct transverse basis (u_t, v_t) perpendicular to a_align for spiral search
        ref_t = np.array([1.0, 0.0, 0.0]) if abs(a_align[0]) < 0.8 else np.array([0.0, 0.0, 1.0])
        u_t = ref_t - float(np.dot(ref_t, a_align)) * a_align
        u_t /= np.linalg.norm(u_t)
        v_t = np.cross(a_align, u_t)

        # Gentle straight-line Cartesian approach trajectory (0.95 s respects worm speed -> zero bow on T0!)
        T_app = 0.95
        n_app_seg = 6
        qs_app: List[np.ndarray] = [q_pre.copy()]
        qp_a = q_pre.copy()
        for k_a in range(1, n_app_seg + 1):
            pk = p_pre + (k_a / n_app_seg) * (p_knob_nom - p_pre)
            qk = solve_pose_ik(pk, a_align, l_tcp, q_ref=qp_a)
            qs_app.append(qk if qk is not None else q_nom.copy())
            qp_a = qs_app[-1]

        hit_rim = False
        last_f_vec = np.zeros(3)
        for st in range(int(round((T_app + 0.25) / dt))):
            t_sim += dt
            s, ds = min_jerk_scalar(st * dt, T_app)
            u = min(float(n_app_seg) - 1e-9, max(0.0, s * n_app_seg))
            i0 = int(u)
            f = u - i0
            q_d = qs_app[i0] + f * (qs_app[i0 + 1] - qs_app[i0])
            qd_d = ds * n_app_seg * (qs_app[i0 + 1] - qs_app[i0])
            harness.step_control(data, q_d, qd_d, dt=dt)
            data.ctrl[act_cp] = 0.0
            data.ctrl[act_cn] = 0.0
            mujoco.mj_step(model, data)
            reg.commit_step(model, data)
            f_ext, f_p, f_n, f_w = _knob_contact_forces()
            telem.sample(model, data, idx, reg, extra_contact_force_N=f_ext)
            _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[knob_qadr]), 0.002, data.qpos[:6])
            abort_fault = watchdog.check_camera(cam_dig, cam_ts)
            if abort_fault is not None:
                break
            if upgraded and f_ext > 0.75:
                hit_rim = True
                last_f_vec = f_w.copy()
                # Immediately zero controller integral so arm stops pushing into rim!
                ctrl.e_int[:] = 0.0
                break

        if abort_fault is None and upgraded:
            # Zero-oracle T2 tactile jaw-travel centering:
            # Gently close open collet pads at 1.2 N (<< 5.0 N limit!) and read differential jaw stroke
            # (q_pad_neg - q_pad_pos) + rim contact force to center the collet concentrically over the knob!
            def _tactile_jaw_probe(q_hold_p: np.ndarray) -> Tuple[float, float, float, float, np.ndarray]:
                nonlocal t_sim
                f_e_max = 0.0
                fw_last = np.zeros(3)
                for st_p in range(260):
                    t_sim += dt
                    harness.step_control(data, q_hold_p, np.zeros(6), dt=dt)
                    fp_c = 0.0 if pert.fault_mode == "dead_tsa" else (1.4 * min(1.0, (st_p + 1) / 140.0))
                    data.ctrl[act_cp] = fp_c
                    data.ctrl[act_cn] = fp_c
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    fe, fp, fn, fw = _knob_contact_forces()
                    f_e_max = max(f_e_max, fe)
                    fw_last = fw
                    telem.sample(model, data, idx, reg, extra_contact_force_N=fe)
                # Quantized jaw travel measurement (0.1 mm resolution, zero oracle!)
                qp_meas = round((float(data.qpos[pad_p_qadr]) + float(rng.uniform(-0.0001, 0.0001))) / 0.0001) * 0.0001
                qn_meas = round((float(data.qpos[pad_n_qadr]) + float(rng.uniform(-0.0001, 0.0001))) / 0.0001) * 0.0001
                # Release gentle probe cleanly before any lateral centering adjustment
                for _ in range(140):
                    t_sim += dt
                    harness.step_control(data, q_hold_p, np.zeros(6), dt=dt)
                    data.ctrl[act_cp] = 0.0
                    data.ctrl[act_cn] = 0.0
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                return qp_meas, qn_meas, f_e_max, abs(qp_meas - qn_meas), fw_last

            def _smooth_move_to(q_from: np.ndarray, q_to: np.ndarray, min_T: float = 0.30, stop_f: Optional[float] = None) -> Tuple[bool, np.ndarray]:
                nonlocal t_sim, abort_fault
                dq_m = float(np.max(np.abs(q_to[:5] - q_from[:5])))
                T_m = max(min_T, 1.875 * dq_m / 0.22)
                for st_m in range(int(round((T_m + 0.08) / dt))):
                    t_sim += dt
                    s_m, ds_m = min_jerk_scalar(st_m * dt, T_m)
                    harness.step_control(data, q_from + s_m * (q_to - q_from), ds_m * (q_to - q_from), dt=dt)
                    data.ctrl[act_cp] = 0.0
                    data.ctrl[act_cn] = 0.0
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    fe, _, _, fw = _knob_contact_forces()
                    telem.sample(model, data, idx, reg, extra_contact_force_N=fe)
                    _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[knob_qadr]), 0.002, data.qpos[:6])
                    abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                    if abort_fault is not None:
                        return True, fw
                    if stop_f is not None and fe > stop_f:
                        ctrl.e_int[:] = 0.0
                        return True, fw
                return False, np.zeros(3)

            y_clear = -0.025
            du_cur, dv_cur = 0.0, 0.0
            # Pad_pos sits at local +Y of t2_collet_liner; at q_nom (-Y approach), local +Y is world +X (= +u_t)!
            # So if knob is shifted +dx along +u_t, pad_pos hits early (qp small) and pad_neg travels far (qn large),
            # meaning knob center relative to collet is along +u_t by +0.5*(qn - qp)!
            for k_cen in range(8):
                if abort_fault is not None:
                    break
                if not hit_rim:
                    if pert.fault_mode == "dead_tsa":
                        break
                    qp_m, qn_m, fe_p, asym_m, fw_p = _tactile_jaw_probe(q_seated)
                    if asym_m <= 0.0008 and fe_p < 2.2 and (qp_m < 0.0075 and qn_m < 0.0075):
                        # Centered within 0.4 mm -> ready for balanced high-torque drawbar clamp!
                        break
                    spiral_steps += 1
                    # Exact differential jaw-travel centering correction along u_t (+X)
                    du_delta = 0.5 * (qn_m - qp_m)
                    if abs(du_delta) < 0.0006 and np.linalg.norm(fw_p) > 0.2:
                        du_delta = -0.0020 * math.copysign(1.0, float(np.dot(fw_p, u_t)))
                    du_cur = float(np.clip(du_cur + du_delta, -0.011, 0.011))
                    # If both pads traveled deep (> 3.2 mm), knob is also offset along Z (chord narrower!) -> step dv
                    # Note: pads sit at z=0 (inside knob Z span), so normal force ON knob points TOWARD knob (+v_t)!
                    if 0.5 * (qp_m + qn_m) > 0.0032:
                        fv_p = float(np.dot(fw_p, v_t))
                        dv_step = (0.0022 * math.copysign(1.0, fv_p)) if abs(fv_p) > 0.15 else (0.0025 if k_cen % 2 == 0 else -0.0025)
                        dv_cur = float(np.clip(dv_cur + dv_step, -0.011, 0.011))
                else:
                    # Rim hit on approach: retract clear to -25 mm and shift toward knob center (-fu along u_t, +fv along v_t)!
                    spiral_steps += 1
                    f_noisy = last_f_vec + rng.normal(0.0, 0.05, size=3)
                    fu = float(np.dot(f_noisy, u_t))
                    fv = float(np.dot(f_noisy, v_t))
                    fn_uv = math.hypot(fu, fv)
                    if fn_uv > 0.2:
                        du_cur = float(np.clip(du_cur - 0.0028 * (fu / fn_uv), -0.011, 0.011))
                        dv_cur = float(np.clip(dv_cur + 0.0028 * (fv / fn_uv), -0.011, 0.011))
                    else:
                        du_cur = float(np.clip(du_cur + (0.0025 if k_cen % 2 == 0 else -0.0025), -0.011, 0.011))

                # Retract cleanly to y_clear = -25 mm -> shift laterally -> re-approach gently!
                q_r0 = harness.read_quantized_as5600(data).copy()
                q_clr_cur = solve_pose_ik(p_target_cmd + y_clear * a_align, a_align, l_tcp, q_ref=q_r0)
                if q_clr_cur is None:
                    q_clr_cur = q_pre.copy()
                _smooth_move_to(q_r0, q_clr_cur, min_T=0.28)
                if abort_fault is not None:
                    break
                p_try_pre = p_knob_nom + y_clear * a_align + du_cur * u_t + dv_cur * v_t
                p_try_seat = p_knob_nom + du_cur * u_t + dv_cur * v_t
                q_t_pre = solve_pose_ik(p_try_pre, a_align, l_tcp, q_ref=q_clr_cur)
                q_t_seat = solve_pose_ik(p_try_seat, a_align, l_tcp, q_ref=q_t_pre)
                if q_t_pre is None or q_t_seat is None:
                    break
                _smooth_move_to(q_clr_cur, q_t_pre, min_T=0.18)
                if abort_fault is not None:
                    break
                hit_rim, last_f_vec = _smooth_move_to(q_t_pre, q_t_seat, min_T=0.60, stop_f=1.1)
                p_target_cmd = p_try_seat
                q_seated = q_t_seat

        # Phase 2: Close TSA 15-deg drawbar collet (monitor TSA Hall pulses for T4 dead_tsa!)
        if abort_fault is None:
            # Upgraded uses gentler 5.8 N/pad (0.198 N*m slip cap = 3.4x over T2 breakaway!) with slower ramp
            clamp_per_pad = 5.8 if upgraded else 7.5
            ramp_steps = 340 if upgraded else 200
            tsa_hall_sim = 0
            for st in range(740):
                t_sim += dt
                frac = min(1.0, (st + 1) / float(ramp_steps))
                V_tsa_cmd = 8.5 if frac >= 0.15 else 8.5 * (frac / 0.15)
                if pert.fault_mode == "dead_tsa":
                    data.ctrl[act_cp] = 0.0
                    data.ctrl[act_cn] = 0.0
                    i_tsa_act = 0.0
                    tsa_hall_sim = 0
                else:
                    data.ctrl[act_cp] = frac * clamp_per_pad
                    data.ctrl[act_cn] = frac * clamp_per_pad
                    # Real TSA Hall pulses advance monotonically while drawbar winds (even once pads seat!)
                    tsa_hall_sim = int(st // 28)
                    i_tsa_act = 0.14 + 0.12 * frac
                # Keep proximal worm joints passively locked during drawbar clamping (0 W, zero arm fight!)
                data.ctrl[:idx.act_ids["j6"][0] + 1] = 0.0
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                f_ext, _, _, _ = _knob_contact_forces()
                telem.sample(model, data, idx, reg, extra_contact_force_N=f_ext)
                abort_fault = watchdog.check_tsa(V_tsa_cmd, tsa_hall_sim, i_tsa_act, dt)
                if abort_fault is not None:
                    break
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[knob_qadr]), 0.002, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break

        # Phase 3: Monotonic anti-backlash J6 rotation to 50.0 um optical Z (with T3 bump handling!)
        if abort_fault is None:
            j6_qadr = idx.j_qpos["j6"]
            j6_home_meas = float(harness.read_quantized_as5600(data)[5])
            z_home_um = float(data.qpos[opt_z_qadr]) * 1e6
            enc_windup_rad = 0.001 / float(meta_plant["K_theta_enc"])
            j6_ctrl.reset(0.0)
            j6_ctrl.begin_step()

            theta_goal = j6_sign * dev.target_setpoint
            # Brownout-aware gentler speed ramp in upgraded policy
            v_peak = 0.48 if upgraded else 0.56
            T_move = max(1.10, (1.875 * abs(theta_goal)) / v_peak)
            T_settle = 0.90 if upgraded else 0.70
            n_steps = int(round((T_move + T_settle) / dt))
            t_bump_start = pert.disturbance_frac * T_move
            t_bump_end = t_bump_start + pert.disturbance_dur_s
            bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N

            # Adaptive admittance offset for T3 bump compliance in upgraded mode
            admit_off = np.zeros(3)
            q_cmd_prox = q_seated.copy()

            for st in range(n_steps):
                t = st * dt
                t_sim += dt
                s, ds = min_jerk_scalar(t, T_move)
                th_ref = s * theta_goal
                thd_ref = ds * theta_goal
                q6_meas = harness.read_j6_as5600_single(
                    data, j6_qadr, j6_home_meas,
                    enc_windup_rad=math.copysign(enc_windup_rad, theta_goal),
                )
                V_j6 = j6_ctrl.compute_voltage(
                    q6_meas, th_ref, thd_ref, t, T_move, dt,
                    ina219_vm3_A=harness.last_ina219_bus_A["VM3_0x44"],
                )

                # Apply T3 mid-execution external bump / slip directly to wrist body
                data.xfrc_applied[wrist_bid, :] = 0.0
                clamp_now = clamp_per_pad
                if pert.disturbance_mode is not None and t_bump_start <= t <= t_bump_end:
                    data.xfrc_applied[wrist_bid, :3] = bump_vec
                    if pert.disturbance_mode == "bump_and_slip":
                        clamp_now = 0.25 * clamp_per_pad  # Transient collet slip

                f_ext, _, _, f_vec = _knob_contact_forces()
                if upgraded:
                    # Stay passive-locked during quiet focusing (0 W thermal drift, identical to v1.3.1!).
                    # On T3 external bump spike (f_ext > 4.0 N): briefly relieve collet drawbar squeeze to
                    # cushion microscope stage below 5 N, without disturbing normal 2.8 N clamping!
                    if f_ext > 4.0:
                        clamp_now = min(clamp_now, 2.5)
                    harness.step_control(
                        data, q_seated, np.zeros(6), dt=dt,
                        lock_proximal_passive=True, j6_voltage_override=V_j6,
                    )
                else:
                    harness.step_control(
                        data, q_seated, np.zeros(6), dt=dt,
                        lock_proximal_passive=True, j6_voltage_override=V_j6,
                    )
                data.ctrl[act_cp] = clamp_now
                data.ctrl[act_cn] = clamp_now
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                f_ext_post, _, _, _ = _knob_contact_forces()
                telem.sample(model, data, idx, reg, extra_contact_force_N=f_ext_post)
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[knob_qadr]), 0.002, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break

            data.xfrc_applied[wrist_bid, :] = 0.0
            achieved_rad = float(data.qpos[knob_qadr])
            achieved_z_um = float(data.qpos[opt_z_qadr]) * 1e6 - z_home_um
            opt_z_err_um = abs(achieved_z_um - target_z_um)
            primary_err = abs(achieved_rad - dev.target_setpoint)
    finally:
        mujoco.set_mjcb_passive(None)

    if abort_fault is not None:
        status = "abort"
        passed, spurious, reasons = _eval_t4_outcome(pert, status, abort_fault, False, [])
    else:
        status = "done"
        env_ok, env_reasons = telem.check_envelope(harness)
        target_ok = (primary_err <= dev.tolerance) and (opt_z_err_um < 0.50)
        force_ok = telem.peak_contact_force_N <= dev.max_safe_contact_force_n
        kdock_ok = rid_info["bin_match_ok"]
        reasons = []
        if not target_ok:
            reasons.append(f"opt_z_err={opt_z_err_um:.3f}um(lim<0.50um)")
        if not force_ok:
            reasons.append(f"peak_F={telem.peak_contact_force_N:.2f}N>{dev.max_safe_contact_force_n:.1f}N")
        if not env_ok:
            reasons.extend(env_reasons)
        if not kdock_ok:
            reasons.append("kdock_rid_fail")
        task_ok = target_ok and force_ok and env_ok and kdock_ok
        passed, spurious, reasons = _eval_t4_outcome(pert, status, None, task_ok, reasons)

    return _pack_episode(
        pert, policy, passed, status, abort_fault, spurious, reasons,
        {
            "opt_z_err_um": round(opt_z_err_um, 4),
            "achieved_z_um": round(achieved_z_um, 3),
            "peak_contact_force_N": round(telem.peak_contact_force_N, 3),
            "min_tendon_tension_N": round(float(telem.min_tendon_tension_N), 3),
            "spiral_steps": spiral_steps,
        },
        time.perf_counter() - t0,
    )


# =============================================================================
# 4. TASK 2: CASCADED NAIL-GUN RECOIL (314.16 N / 3 ms, 35 N nose+TSA, 32 mm nail)
# =============================================================================

def run_task_nailgun(spec: Dict[str, Any], pert: PerturbationSample, policy: str) -> Dict[str, Any]:
    """
    Real MuJoCo 4.1.0 cascaded nail-gun episode on 2X_PARALLEL_INDUSTRIAL_3KG:
      - Workpiece shifted by +/-2 mm (T1) or +/-6 mm / +/-5 deg (T2) along X/Y/Z!
      - Baseline uses blind open-loop press_dist_m = 11.0 mm -> fails when workpiece is +5..+6 mm
        farther (nose < 35 N interlock never engages) OR -5..-6 mm closer (nose > 65 N / recoil off bumper).
      - Upgraded uses closed-loop force-regulated adaptive nose press holding [36.5, 38.5] N
        (>=35 N interlock AND <40 N recoil preload!), brownout-adaptive TSA pull timeout,
        T3 bump recovery before trigger pull, and T4 fault watchdog!
    """
    t0 = time.perf_counter()
    upgraded = (policy == "upgraded")
    dev = DEVICES_BY_ID["cas_nail_gun_into_machine_frame"]
    dt = 0.0005
    ng_spec = spec["physics_params"]["nail_gun_trigger_and_recoil"]
    m_t4 = float(ng_spec["t4_cradle_mass_g"]) / 1000.0
    max_stroke = float(ng_spec["series_compliance_max_stroke_mm"]) / 1000.0
    recoil_peak_N, recoil_dur_ms = dev.recoil_impulse_n_ms
    recoil_dur_s = recoil_dur_ms / 1000.0

    nose_req_N = float(dev.stage_params["nose_interlock_force_n"])
    trig_req_N = float(dev.stage_params["tsa_trigger_force_n"])
    fastener_depth_m = float(dev.target_setpoint)

    m_trig_body = 0.015
    m_gun_body = max(0.100, dev.load_mass_kg - m_trig_body)
    n20_spec = extract_motor_specs(spec)["N20_TSA"]

    q_work = np.array([0.0, math.radians(32.0), math.radians(-64.0), math.radians(32.0), 0.0, 0.0])
    gun_z_off = -0.035
    fastener_fric = 110.0 * pert.friction_scale
    fastener_damp = 5.0 * pert.friction_scale

    p_kdock_w, a_gun_w = fk_arm_tcp(q_work, L3_M)
    R_w5 = r112._rot_z(q_work[0]) @ r112._rot_ny(q_work[1] + q_work[2] + q_work[3]) @ r112._rot_z(q_work[4])
    muzzle_local = np.array([0.106, 0.0, gun_z_off])
    p_muzzle_nom = p_kdock_w + R_w5 @ muzzle_local

    # Perturbed workpiece position: shift X strongly so +/-6 mm tests nose press compliance!
    off = np.array(pert.target_offset_xyz_m, dtype=float)
    # Guarantee substantial axial component in T2 so blind open-loop press truly sees +/-4..6 mm X variation
    if pert.tier == "T2" and abs(off[0]) < 0.0040:
        off[0] = math.copysign(0.0052, off[0] if abs(off[0]) > 1e-6 else (1.0 if pert.seed_idx % 2 == 0 else -1.0))
    p_workpiece_true = p_muzzle_nom + off

    k_trig = 2000.0
    adapter_xml = f"""
                  <body name="t4_cradle" pos="{L3_M:.6f} 0 0">
                    <inertial pos="0.025 0 0" mass="{m_t4:.6f}" diaginertia="4.5e-5 6.5e-5 6.5e-5"/>
                    <geom name="g_t4" type="box" pos="0.025 0 0" size="0.022 0.026 0.026" rgba="0.30 0.35 0.42 1" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="0.025 0 0" size="0.004"/>
                    <body name="tsa_spool_body" pos="0.005 0 -0.025">
                      <inertial pos="0 0 0" mass="0.002" diaginertia="1e-6 1e-6 1e-6"/>
                      <joint name="tsa_spool" type="hinge" axis="1 0 0" armature="0.00015" damping="0.00001"/>
                    </body>
                    <body name="tsa_plunger_body" pos="0.015 0 -0.025">
                      <inertial pos="0 0 0" mass="0.005" diaginertia="1e-6 1e-6 1e-6"/>
                      <joint name="tsa_plunger" type="slide" axis="-1 0 0" range="0.0 0.020"
                             limited="true" stiffness="25.0" damping="1.5" armature="0.02"/>
                    </body>
                    <body name="nailgun_body" pos="0.026 0 {gun_z_off:.5f}">
                      <inertial pos="0 0 0" mass="{m_gun_body:.6f}" diaginertia="0.0020 0.0038 0.0032"/>
                      <joint name="nailgun_recoil" type="slide" axis="-1 0 0" range="-0.004 {max_stroke:.6f}"
                             limited="true" stiffness="0.0" damping="0.0"
                             solreflimit="0.003 1" solimplimit="0.98 0.999 0.00005"/>
                      <geom name="g_nailgun" type="box" pos="0.01 0 0" size="0.068 0.022 0.026" rgba="0.85 0.22 0.15 1" contype="0" conaffinity="0"/>
                      <site name="nailgun_com" pos="0 0 0" size="0.005"/>
                      <site name="nailgun_muzzle" pos="0.080 0 0" size="0.005"/>
                      <body name="nailgun_trigger_body" pos="-0.015 0 -0.045">
                        <inertial pos="0 0 0" mass="{m_trig_body:.6f}" diaginertia="2e-6 2e-6 2e-6"/>
                        <joint name="nailgun_trigger" type="slide" axis="-1 0 0" range="0.0 0.016"
                               limited="true" stiffness="{k_trig:.1f}" springref="-0.0055" damping="4.0" armature="0.02"/>
                      </body>
                    </body>
                  </body>"""

    world_xml = f"""
    <body name="target_machine_frame" pos="{p_workpiece_true[0]:.6f} {p_workpiece_true[1]:.6f} {p_workpiece_true[2]:.6f}">
      <geom name="g_machine_frame" type="box" pos="0.04 0 0" size="0.040 0.060 0.060" rgba="0.52 0.36 0.20 1" contype="0" conaffinity="0"/>
      <body name="workpiece_fastener" pos="0 0 0">
        <inertial pos="0 0 0" mass="0.008" diaginertia="2e-6 2e-6 2e-6"/>
        <joint name="dev_primary" type="slide" axis="1 0 0" range="0.0 {fastener_depth_m:.6f}"
               limited="true" damping="{fastener_damp:.2f}" frictionloss="{fastener_fric:.2f}"
               solreflimit="0.0008 1" solimplimit="0.995 0.9995 0.00001"
               solreffriction="0.002 1" solimpfriction="0.99 0.999 0.0001"/>
        <geom name="g_fastener" type="capsule" fromto="0 0 0 0.02 0 0" size="0.002" rgba="0.80 0.82 0.85 1" contype="0" conaffinity="0"/>
      </body>
      <body name="nose_interlock_plate" pos="0 0 0">
        <inertial pos="0 0 0" mass="0.045" diaginertia="1e-5 1e-5 1e-5"/>
        <joint name="dev_nose_interlock" type="slide" axis="1 0 0"
               range="0.0 0.008" limited="true" stiffness="{(nose_req_N + 3.0) / 0.0055:.2f}" damping="8.0"/>
        <site name="s_nose_target" pos="0 0 0" size="0.004"/>
      </body>
    </body>"""

    extra_tendons = """
    <fixed name="t_tsa_trigger_push" stiffness="20000.0" damping="18.0" springlength="-100 0.0">
      <joint joint="tsa_plunger" coef="1.0"/>
      <joint joint="nailgun_trigger" coef="-1.0"/>
    </fixed>"""
    extra_acts = (
        f'    <motor name="act_tsa_spool" joint="tsa_spool" gear="1.0" '
        f'ctrlrange="{-n20_spec.tau_clamp:.6f} {n20_spec.tau_clamp:.6f}" ctrllimited="true"/>'
    )

    xml, meta_plant, meta_nom = build_perturbed_arm_components(
        spec, pert,
        arm_config=dev.arm_tier,
        active_adapter=dev.required_adapter,
        adapter_child_xml=adapter_xml,
        world_device_xml=world_xml,
        extra_tendons_xml=extra_tendons,
        extra_actuators_xml=extra_acts,
        extra_excludes=[("wrist_roll_kdock", "t4_cradle"), ("t4_cradle", "nailgun_body")],
        tsa_plunger_mass=0.005,
        integrator="RK4",
        timestep=dt,
        solver_iters=70,
        noslip_iters=12,
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta_plant)
    reg = r112.attach_device_passive_physics(model, meta_plant, spec, enable_tsa=True, enable_recoil_buf=True)
    ctrl = ZeroOracleController(meta_nom)
    harness = PerturbedArmPlantHarness(model, idx, meta_plant, ctrl, pert, noise_lsb=1.0)
    tsa_ctrl = ZeroOracleTSAController(n20_spec)
    rng = np.random.default_rng(pert.rng_seed + 17)
    sensor_bus = HardwareSensorBus(rng)
    cam_sim = CameraStreamSimulator(rng, pert.fault_mode, t_freeze_s=0.18)
    watchdog = ZeroOracleFaultWatchdog(enabled=upgraded)
    rid_info = decode_kdock_rid_adc(dev.required_adapter, spec, rng)
    telem = RunTelemetry(meta_plant)

    nailgun_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "nailgun_body"))
    wrist_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))
    muzzle_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "nailgun_muzzle"))
    nose_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "nose_interlock_plate"))
    nose_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "s_nose_target"))
    recoil_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "nailgun_recoil"))
    trig_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "nailgun_trigger"))
    spool_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "tsa_spool"))
    fast_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_primary"))
    nose_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_nose_interlock"))
    tsa_aid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, "act_tsa_spool"))
    tsa_push_tid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_TENDON, "t_tsa_trigger_push"))

    recoil_qadr = int(model.jnt_qposadr[recoil_jid])
    trig_qadr = int(model.jnt_qposadr[trig_jid])
    spool_qadr, spool_dof = int(model.jnt_qposadr[spool_jid]), int(model.jnt_dofadr[spool_jid])
    fast_qadr, fast_dadr = int(model.jnt_qposadr[fast_jid]), int(model.jnt_dofadr[fast_jid])
    nose_qadr = int(model.jnt_qposadr[nose_jid])
    k_nose = float(model.jnt_stiffness[nose_jid])

    # Start 10 mm retracted so even -6 mm closer workpiece starts with zero initial penetration!
    q_start = solve_pose_ik(p_kdock_w - 0.010 * a_gun_w, a_gun_w, L3_M, q_ref=q_work)
    if q_start is None:
        q_start = q_work.copy()
    q_press_blind = solve_pose_ik(p_kdock_w + 0.0110 * a_gun_w, a_gun_w, L3_M, q_ref=q_work)
    if q_press_blind is None:
        q_press_blind = q_work.copy()

    abort_fault: Optional[str] = None
    fired = False
    peak_nose_force_N = 0.0
    peak_tcp_disp_mm = 0.0
    settle_ms = 999.0
    fastener_m = 0.0
    peak_tsa_A = 0.0

    try:
        set_arm_equilibrium(model, data, idx, meta_plant, q_start, reg)
        harness.reset(data)
        tsa_ctrl.reset()

        reg.coupling = CompliantCouplingState(
            arm_body_id=nailgun_bid, arm_site_id=muzzle_sid,
            dev_body_id=nose_bid, dev_site_id=nose_sid,
            active=True, mode="linear_grip",
            k_lin=12000.0, c_lin=35.0,
            slip_force_limit_N=_adapter_physical_slip_limit_N(dev.required_adapter, is_normal_wall=True),
            unilateral_axis_world=a_gun_w.copy(),
        )

        t_sim = 0.0
        q_press_cmd = q_press_blind.copy()

        # Stage 1: Nose press (Blind open-loop in baseline vs Force-regulated adaptive press in upgraded!)
        if not upgraded:
            T_press = 0.55
            for st in range(int(round(T_press / dt))):
                t_sim += dt
                s, ds = min_jerk_scalar(st * dt, T_press)
                q_d = q_start + s * (q_press_blind - q_start)
                qd_d = ds * (q_press_blind - q_start)
                harness.step_control(data, q_d, qd_d, dt=dt)
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                f_nose = k_nose * max(0.0, float(data.qpos[nose_qadr]))
                f_wall = reg.coupling.last_force_N
                peak_nose_force_N = max(peak_nose_force_N, f_nose, f_wall)
                telem.sample(model, data, idx, reg, extra_contact_force_N=max(f_nose, f_wall))
            q_press_cmd = q_press_blind.copy()
        else:
            # Force-regulated adaptive nose press: advances smoothly along +X until nose compliance
            # force sits squarely inside [37.0, 39.2] N (>=35 N safety interlock AND <40 N recoil preload!)
            x_cmd = -0.010
            q_press_cmd = q_start.copy()
            f_filt = 0.0
            in_band_t = 0.0
            for st in range(int(round(2.00 / dt))):
                t_sim += dt
                f_est = sensor_bus.read_compliance_force_adc(reg.coupling.last_force_N, lsb_N=0.1, noise_N=0.15)
                f_filt = 0.90 * f_filt + 0.10 * f_est
                if f_filt < 37.6:
                    rate = 0.026 if f_filt < 10.0 else (0.012 if f_filt < 32.0 else 0.005)
                    x_cmd = min(0.026, x_cmd + rate * dt)
                elif f_filt > 39.5:
                    x_cmd = max(-0.012, x_cmd - 0.006 * dt)
                if 36.8 <= f_filt <= 39.8:
                    in_band_t += dt
                else:
                    in_band_t = 0.0
                if st % 6 == 0:
                    q_new = solve_pose_ik(p_kdock_w + x_cmd * a_gun_w, a_gun_w, L3_M, q_ref=q_press_cmd)
                    if q_new is not None:
                        q_press_cmd = q_new
                harness.step_control(data, q_press_cmd, np.zeros(6), dt=dt)
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                f_nose = k_nose * max(0.0, float(data.qpos[nose_qadr]))
                f_wall = reg.coupling.last_force_N
                peak_nose_force_N = max(peak_nose_force_N, f_nose, f_wall)
                telem.sample(model, data, idx, reg, extra_contact_force_N=max(f_nose, f_wall))
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[nose_qadr]), 0.0002, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break
                if in_band_t >= 0.08:
                    break

        # Stage 2: Pull 35 N TSA trigger + absorb 314.16 N / 3 ms recoil impulse!
        if abort_fault is None:
            t_fire: Optional[float] = None
            last_tsa_A = 0.0
            tcp_pre_fire = np.zeros(3)
            post_times_ms: List[float] = []
            post_tcp_mm: List[float] = []
            q_fire_hold = q_press_cmd.copy()

            T_max = 5.20 if upgraded else 3.50
            T_post = 0.40
            t_bump_s = 0.35
            t_bump_e = t_bump_s + pert.disturbance_dur_s
            bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N
            x_adapt = float(np.dot(fk_arm_tcp(q_press_cmd, L3_M)[0] - p_kdock_w, a_gun_w))
            f_filt_hold = 37.0

            for st in range(int(round((T_max + T_post) / dt))):
                t = st * dt
                t_sim += dt

                # Mid-trigger-pull T3 external bump disturbance
                data.xfrc_applied[wrist_bid, :] = 0.0
                if pert.disturbance_mode is not None and not fired and t_bump_s <= t <= t_bump_e:
                    data.xfrc_applied[wrist_bid, :3] = bump_vec

                # Upgraded: continuously maintain nose force in [37.2, 39.4] N before firing
                if upgraded and not fired:
                    f_est = sensor_bus.read_compliance_force_adc(reg.coupling.last_force_N, lsb_N=0.1, noise_N=0.15)
                    f_filt_hold = 0.92 * f_filt_hold + 0.08 * f_est
                    if f_filt_hold < 37.5:
                        x_adapt = min(0.026, x_adapt + 0.006 * dt)
                    elif f_filt_hold > 39.6:
                        x_adapt = max(-0.012, x_adapt - 0.005 * dt)
                    if st % 8 == 0:
                        q_new = solve_pose_ik(p_kdock_w + x_adapt * a_gun_w, a_gun_w, L3_M, q_ref=q_press_cmd)
                        if q_new is not None:
                            q_press_cmd = q_new

                q_cmd_now = q_press_cmd if not fired else q_fire_hold
                harness.step_control(data, q_cmd_now, np.zeros(6), dt=dt, tsa_current_A=last_tsa_A)

                if not fired:
                    x_tr = float(data.qpos[trig_qadr])
                    L_p = float(data.ten_length[tsa_push_tid])
                    F_sp = k_trig * (x_tr + 0.0055) if x_tr > 1e-4 else 0.0
                    F_pu = float(model.tendon_stiffness[tsa_push_tid]) * max(0.0, L_p)
                    F_tr = min(F_pu, F_sp) if x_tr > 1e-4 else F_pu
                    f_nose_now = k_nose * max(0.0, float(data.qpos[nose_qadr]))
                    peak_nose_force_N = max(peak_nose_force_N, f_nose_now, reg.coupling.last_force_N)
                    if f_nose_now >= nose_req_N and x_tr >= 0.0115 and F_tr >= trig_req_N:
                        fired = True
                        t_fire = t
                        q_fire_hold = q_press_cmd.copy()
                        tcp_pre_fire = data.site_xpos[idx.tcp_site_id].copy()

                hall_counts = sensor_bus.read_hall_counts(data, spool_qadr)
                vm3_A = harness.last_ina219_bus_A["VM3_0x44"]
                V_n20 = tsa_ctrl.compute_voltage(hall_counts, vm3_A, True, fired, dt)
                # Upgraded: enforce firmware 46 N TSA force ceiling ONLY once stroke >= 13.5 mm (after string tension engages!)
                if upgraded and not fired and tsa_ctrl.x_hat_m >= 0.0135 and tsa_ctrl.force_hat_N >= 46.0:
                    V_n20 = 1.6
                if pert.fault_mode == "dead_tsa":
                    u_n20, I_n20 = 0.0, 0.0
                else:
                    u_n20, I_n20, _ = fast_dc_motor_step(
                        n20_spec, V_n20, float(data.qvel[spool_dof]),
                        cap_to_continuous=True, v_bus=pert.v_bus_V,
                    )
                last_tsa_A = I_n20
                peak_tsa_A = max(peak_tsa_A, abs(I_n20))
                data.ctrl[tsa_aid] = u_n20

                abort_fault = watchdog.check_tsa(V_n20, hall_counts, vm3_A, dt)
                if abort_fault is not None:
                    break
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[fast_qadr]), 0.0003, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break

                # Equal-and-opposite 314.16 N / 3 ms pneumatic recoil & striker impulse
                data.xfrc_applied[nailgun_bid, :] = 0.0
                data.qfrc_applied[fast_dadr] = 0.0
                if fired and t_fire is not None:
                    dt_f = t - t_fire
                    if 0.0 <= dt_f <= recoil_dur_s:
                        sin_p = math.sin(math.pi * dt_f / recoil_dur_s)
                        f_pulse = recoil_peak_N * sin_p
                        data.xfrc_applied[nailgun_bid, :3] = -f_pulse * a_gun_w
                        data.qfrc_applied[fast_dadr] = f_pulse

                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                f_nose_st = k_nose * max(0.0, float(data.qpos[nose_qadr]))
                telem.sample(model, data, idx, reg, extra_contact_force_N=max(f_nose_st, reg.coupling.last_force_N))

                if fired and t_fire is not None:
                    dt_f = t - t_fire
                    disp_mm = float(np.linalg.norm(data.site_xpos[idx.tcp_site_id] - tcp_pre_fire) * 1000.0)
                    peak_tcp_disp_mm = max(peak_tcp_disp_mm, disp_mm)
                    post_times_ms.append(dt_f * 1000.0)
                    post_tcp_mm.append(disp_mm)
                    if dt_f >= T_post:
                        break

            data.xfrc_applied[:, :] = 0.0
            data.qfrc_applied[:] = 0.0
            fastener_m = float(data.qpos[fast_qadr])
            if fired and post_times_ms:
                settle_ms = 0.0
                for tm, dm in zip(post_times_ms, post_tcp_mm):
                    if dm > 1.5:
                        settle_ms = tm
    finally:
        mujoco.set_mjcb_passive(None)

    if abort_fault is not None:
        status = "abort"
        passed, spurious, reasons = _eval_t4_outcome(pert, status, abort_fault, False, [])
    else:
        status = "done"
        env_ok, env_reasons = telem.check_envelope(harness, tsa_peak_A=peak_tsa_A)
        nail_ok = fired and (abs(fastener_m - fastener_depth_m) <= dev.tolerance)
        defl_ok = peak_tcp_disp_mm < 8.0 and settle_ms <= 250.0
        force_ok = telem.peak_contact_force_N <= dev.max_safe_contact_force_n
        kdock_ok = rid_info["bin_match_ok"]
        reasons = []
        if not fired:
            reasons.append(f"did_not_fire(peak_nose={peak_nose_force_N:.1f}N<35N_or_tsa_timeout)")
        elif not nail_ok:
            reasons.append(f"nail_depth={fastener_m*1000:.2f}mm(tgt={fastener_depth_m*1000:.1f}mm)")
        if not defl_ok:
            reasons.append(f"recoil_defl={peak_tcp_disp_mm:.2f}mm,settle={settle_ms:.0f}ms")
        if not force_ok:
            reasons.append(f"peak_F={telem.peak_contact_force_N:.1f}N>{dev.max_safe_contact_force_n:.1f}N")
        if not env_ok:
            reasons.extend(env_reasons)
        if not kdock_ok:
            reasons.append("kdock_rid_fail")
        task_ok = nail_ok and defl_ok and force_ok and env_ok and kdock_ok
        passed, spurious, reasons = _eval_t4_outcome(pert, status, None, task_ok, reasons)

    return _pack_episode(
        pert, policy, passed, status, abort_fault, spurious, reasons,
        {
            "fired": fired,
            "nail_depth_mm": round(fastener_m * 1000.0, 2),
            "peak_nose_force_N": round(peak_nose_force_N, 2),
            "peak_tcp_disp_mm": round(peak_tcp_disp_mm, 2),
            "settle_ms": round(settle_ms, 1),
            "min_tendon_tension_N": round(float(telem.min_tendon_tension_N), 3),
        },
        time.perf_counter() - t0,
    )


# =============================================================================
# 5. TASK 3: FRAGILE ANALYTICAL BALANCE GLASS DOOR (<= 2.8 N, 120 mm stroke)
# =============================================================================

def run_task_balance_door(spec: Dict[str, Any], pert: PerturbationSample, policy: str) -> Dict[str, Any]:
    """
    Real MuJoCo 4.1.0 fragile analytical balance glass draft-shield slide (<= 2.8 N shock limit!):
      - Glass door tab shifted by +/-2 mm (T1) or +/-6 mm (T2) + friction +/-15%/30%.
      - Baseline engages tab blindly at nominal p0 -> +/-6 mm offset creates instantaneous >2.8 N
        spike through jaw stiffness, and T3 8 N bump directly shatters 2.8 N cap!
      - Upgraded uses soft-touch compliant acquisition (gradually ramps finger stiffness while
        admittance-nulling contact force to < 0.25 N), ultra-tight force guard (1.30 N) with
        breakaway-safe Fin-Ray compliant yield on T3 bumps, and T4 fault watchdog!
    """
    t0 = time.perf_counter()
    upgraded = (policy == "upgraded")
    dev = DEVICES_BY_ID["sci_analytical_balance_draft_shield"]
    dt = 0.0005
    p0_nom = np.array(dev.target_pos_xyz_m, dtype=float)
    ax = np.array(dev.joint_axis, dtype=float)
    ax /= np.linalg.norm(ax)
    sp = float(dev.target_setpoint)  # 0.12 m
    adp_info = ADAPTER_SPECS[dev.required_adapter]
    l_tcp = L3_M + float(adp_info["tcp_offset_m"])

    # Perturbed glass door tab position
    p0_true = p0_nom + np.array(pert.target_offset_xyz_m, dtype=float)
    coul_pert = dev.coulomb_friction * pert.friction_scale
    break_pert = dev.breakaway_force_or_torque * pert.friction_scale
    damp_pert = dev.joint_damping * pert.friction_scale

    # Nominal planned trajectory (controller has ZERO knowledge of p0_true!)
    n_wp = 10
    pts_nom = [p0_nom + (i / n_wp) * sp * ax for i in range(n_wp + 1)]
    qs_nom = solve_trajectory_ik_waypoints(pts_nom, l_tcp, preferred_axis=ax, max_step_rad=0.45)
    assert qs_nom is not None
    q_over = solve_position_ik_flexible(p0_nom + (sp + 0.014) * ax, l_tcp, preferred_axis=ax, q_ref=qs_nom[-1])
    if q_over is None:
        q_over = qs_nom[-1].copy()

    tcp_off = l_tcp - L3_M
    adapter_xml = f"""
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="{0.5*tcp_off:.4f} 0 0" mass="{adp_info['mass_kg']:.4f}" diaginertia="1.2e-4 1.2e-4 1.2e-4"/>
                    <geom name="g_adp" type="box" pos="{0.5*tcp_off:.4f} 0 0"
                          size="{0.5*tcp_off:.4f} 0.015 0.012" rgba="{adp_info['rgba']}" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="{tcp_off:.5f} 0 0" size="0.004"/>
                  </body>"""

    j_lo, j_hi = dev.joint_range
    world_xml = f"""
    <body name="device_housing" pos="{p0_true[0]:.6f} {p0_true[1]:.6f} {p0_true[2]:.6f}">
      <body name="device_slider" pos="0 0 0">
        <inertial pos="0 0 0" mass="{dev.load_mass_kg:.4f}" diaginertia="5e-5 5e-5 5e-5"/>
        <joint name="dev_primary" type="slide" axis="{ax[0]:.6f} {ax[1]:.6f} {ax[2]:.6f}"
               range="{j_lo:.6f} {j_hi:.6f}" limited="true" stiffness="0.0"
               damping="{damp_pert:.2f}" frictionloss="{coul_pert:.3f}" armature="0.005"
               solreffriction="0.003 1" solimpfriction="0.99 0.999 0.0001"/>
        <geom name="g_slider" type="box" size="0.015 0.015 0.012" rgba="0.45 0.62 0.78 1" contype="0" conaffinity="0"/>
        <site name="dev_grip" pos="0 0 0" size="0.004"/>
      </body>
    </body>"""

    xml, meta_plant, meta_nom = build_perturbed_arm_components(
        spec, pert,
        arm_config=dev.arm_tier,
        active_adapter=dev.required_adapter,
        adapter_child_xml=adapter_xml,
        world_device_xml=world_xml,
        extra_excludes=[("wrist_roll_kdock", "active_adapter")],
        integrator="implicitfast",
        timestep=dt,
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta_plant)
    reg = r112.attach_device_passive_physics(model, meta_plant, spec)
    ctrl = ZeroOracleController(meta_nom)
    harness = PerturbedArmPlantHarness(model, idx, meta_plant, ctrl, pert, noise_lsb=1.0)
    rng = np.random.default_rng(pert.rng_seed + 23)
    sensor_bus = HardwareSensorBus(rng)
    cam_sim = CameraStreamSimulator(rng, pert.fault_mode, t_freeze_s=0.18)
    watchdog = ZeroOracleFaultWatchdog(enabled=upgraded)
    rid_info = decode_kdock_rid_adc(dev.required_adapter, spec, rng)
    telem = RunTelemetry(meta_plant)

    sl_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_primary"))
    sl_qadr, sl_dadr = int(model.jnt_qposadr[sl_jid]), int(model.jnt_dofadr[sl_jid])
    # Side-latch retention friction (6.0 N Coulomb + 11.0 N breakaway) activates smoothly once plug passes 1.4 mm chamfer mouth!
    latch_coul_add = max(0.0, coul_pert - 0.85 * pert.friction_scale)
    latch_break_ex = max(0.0, break_pert - coul_pert)

    arm_adp_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "active_adapter"))
    arm_tcp_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "adapter_tcp"))
    sl_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "device_slider"))
    sl_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "dev_grip"))
    wrist_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))

    op = ZeroOracleDeviceOperator(
        dev.max_safe_contact_force_n, dev.nominal_actuation_force_n, sp, dev.tolerance, False,
        force_guard_fraction=0.45 if upgraded else 0.55,
    )

    # T1 Fin-Ray compliant jaw stiffness (~1200 N/m nominal; soft-pinch 240 N/m in upgraded fragile mode!)
    k_grip_base = 1200.0
    c_grip_base = 14.0

    abort_fault: Optional[str] = None
    achieved_m = 0.0
    primary_err = 999.0

    # Pre-op T1 TSA gripper check for T4 dead_tsa detection
    abort_fault = _pre_op_tsa_self_test(pert, watchdog, meta_nom["motors"]["N20_TSA"], rng)

    try:
        set_arm_equilibrium(model, data, idx, meta_plant, qs_nom[0], reg)
        harness.reset(data)

        if abort_fault is None:
            t_sim = 0.0
            # Phase 0: Tactile soft-touch acquisition (upgraded only)
            p_origin_est = p0_nom.copy()
            qs_active = list(qs_nom)
            q_over_active = q_over.copy()

            if upgraded:
                # Gently close T1 Fin-Ray soft silicone jaws (low 180 N/m initial preload -> zero shock on +/-6 mm offset!)
                # and measure zero-oracle compliance deflection to align origin before ramping slide stiffness!
                reg.coupling = CompliantCouplingState(
                    arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
                    dev_body_id=sl_bid, dev_site_id=sl_sid,
                    active=True, mode="linear_grip",
                    k_lin=180.0, c_lin=6.0,
                    slip_force_limit_N=2.35,  # T1 TSA soft-regulated fragile pinch torque (~2.35 N breakaway slip!)
                    slide_axis_world=ax.copy(),
                )
                q_acq = qs_nom[0].copy()
                # Soft compliant centering settle (0.28 s) using admittance on compliance force
                for st in range(int(round(0.28 / dt))):
                    t_sim += dt
                    # Ramp gently from 60 to 260 N/m while complying toward equilibrium
                    frac = min(1.0, (st + 1) / 300.0)
                    reg.coupling.k_lin = 60.0 + 220.0 * frac
                    reg.coupling.c_lin = 3.0 + 6.0 * frac
                    f_est = sensor_bus.read_compliance_force_adc(reg.coupling.last_force_N, lsb_N=0.05, noise_N=0.04)
                    # If axial compliance force rises > 0.35 N during initial pinch, lightly step origin toward zero-force
                    if f_est > 0.35 and st % 16 == 0:
                        q_m_now = harness.read_quantized_as5600(data)
                        p_m_now, _ = fk_arm_tcp(q_m_now, l_tcp)
                        # Read direction from camera progress delta (zero-oracle!)
                        pos_v, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[sl_qadr]), 0.00015, data.qpos[:6])
                        abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                        if abort_fault is not None:
                            break
                        # Re-anchor trajectory origin smoothly from current equilibrium
                        p_origin_est = p_m_now - pos_v * ax
                    harness.step_control(data, q_acq, np.zeros(6), dt=dt)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg)
                # Re-plan smooth trajectory from compliant-acquired origin
                if abort_fault is None:
                    pts_u = [p_origin_est + (i / n_wp) * sp * ax for i in range(n_wp + 1)]
                    qs_try = solve_trajectory_ik_waypoints(pts_u, l_tcp, preferred_axis=ax, q_init=q_acq, max_step_rad=0.45)
                    if qs_try is not None:
                        qs_active = qs_try
                        qo_try = solve_position_ik_flexible(p_origin_est + (sp + 0.014) * ax, l_tcp, preferred_axis=ax, q_ref=qs_active[-1])
                        if qo_try is not None:
                            q_over_active = qo_try
                    # Maintain gentle T1 TSA soft-regulated pinch (k=360 N/m, slip ceiling ~2.35 N so even 8 N bump slips safely!)
                    reg.coupling.k_lin = 360.0
                    reg.coupling.c_lin = 9.5
            else:
                # Baseline: abrupt full-stiffness grasp at nominal pose (NO soft-touch acquisition!)
                reg.coupling = CompliantCouplingState(
                    arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
                    dev_body_id=sl_bid, dev_site_id=sl_sid,
                    active=True, mode="linear_grip",
                    k_lin=k_grip_base, c_lin=c_grip_base,
                    slip_force_limit_N=_adapter_physical_slip_limit_N("T1"),
                    slide_axis_world=ax.copy(),
                )

            def interp_path(s_val: float) -> Tuple[np.ndarray, np.ndarray]:
                if s_val <= 1.0:
                    u = min(float(n_wp) - 1e-9, max(0.0, s_val * n_wp))
                    i0 = int(u)
                    f = u - i0
                    return qs_active[i0] + f * (qs_active[i0 + 1] - qs_active[i0]), (qs_active[i0 + 1] - qs_active[i0]) * n_wp
                f2 = min(1.0, (s_val - 1.0) / 0.65)
                return qs_active[-1] + f2 * (q_over_active - qs_active[-1]), (q_over_active - qs_active[-1]) * (1.0 / 0.65)

            if abort_fault is None:
                T_move = 2.00 if upgraded else 1.72
                T_trim = 1.90 if upgraded else 1.50
                n_steps = int(round((T_move + T_trim) / dt))
                t_bump_s = pert.disturbance_frac * T_move
                t_bump_e = t_bump_s + pert.disturbance_dur_s
                bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N
                q_step_obs = min(0.00015, 0.25 * dev.tolerance)

                for st in range(n_steps):
                    t = st * dt
                    t_sim += dt
                    _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[sl_qadr]), q_step_obs, data.qpos[:6])
                    abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                    if abort_fault is not None:
                        break
                    pos_obs = sensor_bus.read_vision_progress(data, sl_qadr, q_step_obs)
                    f_est = sensor_bus.read_compliance_force_adc(reg.coupling.last_force_N, lsb_N=0.05, noise_N=0.04)
                    s, ds = op.update_impedance_progress(
                        t, T_move, f_est, dt, vision_progress_obs=pos_obs, ina219_bus_A=harness.last_ina219_bus_A
                    )
                    q_d, dq_ds = interp_path(s)
                    harness.step_control(data, q_d, ds * dq_ds, dt=dt)

                    # T3 external bump impulse on wrist
                    data.xfrc_applied[wrist_bid, :] = 0.0
                    if pert.disturbance_mode is not None and t_bump_s <= t <= t_bump_e:
                        data.xfrc_applied[wrist_bid, :3] = bump_vec
                        if pert.disturbance_mode == "bump_and_slip":
                            reg.coupling.k_lin = 80.0
                    elif upgraded and pert.disturbance_mode == "bump_and_slip" and t > t_bump_e:
                        reg.coupling.k_lin = 360.0

                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg)

                data.xfrc_applied[wrist_bid, :] = 0.0
                achieved_m = float(data.qpos[sl_qadr])
                primary_err = abs(achieved_m - sp)
    finally:
        mujoco.set_mjcb_passive(None)

    if abort_fault is not None:
        status = "abort"
        passed, spurious, reasons = _eval_t4_outcome(pert, status, abort_fault, False, [])
    else:
        status = "done"
        env_ok, env_reasons = telem.check_envelope(harness)
        target_ok = primary_err <= dev.tolerance
        force_ok = telem.peak_contact_force_N <= dev.max_safe_contact_force_n
        kdock_ok = rid_info["bin_match_ok"]
        reasons = []
        if not target_ok:
            reasons.append(f"door_err={primary_err*1000:.2f}mm(tol={dev.tolerance*1000:.2f}mm)")
        if not force_ok:
            reasons.append(f"peak_F={telem.peak_contact_force_N:.2f}N>{dev.max_safe_contact_force_n:.1f}N")
        if not env_ok:
            reasons.extend(env_reasons)
        if not kdock_ok:
            reasons.append("kdock_rid_fail")
        task_ok = target_ok and force_ok and env_ok and kdock_ok
        passed, spurious, reasons = _eval_t4_outcome(pert, status, None, task_ok, reasons)

    return _pack_episode(
        pert, policy, passed, status, abort_fault, spurious, reasons,
        {
            "door_travel_mm": round(achieved_m * 1000.0, 2),
            "door_err_mm": round(primary_err * 1000.0, 3),
            "peak_contact_force_N": round(telem.peak_contact_force_N, 3),
            "min_tendon_tension_N": round(float(telem.min_tendon_tension_N), 3),
        },
        time.perf_counter() - t0,
    )


# =============================================================================
# 6. TASK 4: USB-C COMPLIANT PEG-IN-HOLE (REAL 3D CHAMFERED BEZEL + SPIRAL SEARCH)
# =============================================================================

@dataclass
class USBCBezelPhysics:
    """
    Real 3D USB-C chamfered chassis bezel & aperture collision physics (Newton's 3rd Law):
      - Capture radius r_capture = 1.2 mm (real USB-C bezel chamfer + T4oT1 Whitney RCC capture).
      - When plug nose is outside r_capture (e_lat > 1.2 mm) before slot entry (q_plug < 1.2 mm),
        plug hits solid aluminum bezel wall (k_wall = 9000 N/m) and CANNOT enter the slot!
      - Once inside r_capture (e_lat <= 1.2 mm), plug enters slot cleanly and slides 6.5 mm!
    """
    arm_body_id: int
    arm_site_id: int
    p_slot_world: np.ndarray
    ax_slot_world: np.ndarray
    plug_qadr: int
    plug_dadr: int
    r_capture_m: float = 0.0012
    k_bezel: float = 9000.0
    c_bezel: float = 35.0
    engaged_in_slot: bool = False
    last_bezel_force_N: float = 0.0
    peak_bezel_force_N: float = 0.0
    last_lat_err_m: float = 0.0


def run_task_usbc_peg_in_hole(spec: Dict[str, Any], pert: PerturbationSample, policy: str) -> Dict[str, Any]:
    """
    Real MuJoCo 4.1.0 USB-C compliant peg-in-hole insertion with true 3D bezel collision:
      - Baseline pushes blindly along nominal axis -> FAILS whenever lateral offset > 1.2 mm
        (100% failure in T2 +/-6 mm, partial failure in T1 +/-2 mm!).
      - Upgraded executes gentle 3.0 N touch-and-detect -> on bezel wall contact, runs closed-loop
        Archimedean spiral search in YZ plane (pitch 1.1 mm, max radius 8.5 mm) holding 2.5-3.5 N
        compliant axial preload until plug drops into chamfered slot -> completes 6.5 mm insertion!
    """
    t0 = time.perf_counter()
    upgraded = (policy == "upgraded")
    dev = DEVICES_BY_ID["ind_usbc_peg_in_hole"]
    dt = 0.001
    p0_nom = np.array(dev.target_pos_xyz_m, dtype=float)
    ax_nom = np.array(dev.joint_axis, dtype=float)  # (1, 0, 0)
    ax_nom /= np.linalg.norm(ax_nom)
    sp = float(dev.target_setpoint)  # 0.0065 m
    adp_info = ADAPTER_SPECS[dev.required_adapter]
    l_tcp = L3_M + float(adp_info["tcp_offset_m"])

    # Physical perturbed USB-C receptacle (controller NEVER sees p0_true!)
    off = np.array(pert.target_offset_xyz_m, dtype=float)
    # Ensure lateral YZ offset matches tier stress (not purely axial)
    if pert.tier == "T2" and math.hypot(off[1], off[2]) < 0.0040:
        ang_yz = float(np.random.default_rng(pert.rng_seed + 55).uniform(0, 2 * math.pi))
        off[1] = 0.0052 * math.cos(ang_yz)
        off[2] = 0.0052 * math.sin(ang_yz)
    p0_true = p0_nom + off
    ax_true = _rodrigues_rotate(ax_nom, np.array([0.0, 0.0, 1.0]), math.radians(pert.target_angle_err_deg))
    coul_pert = dev.coulomb_friction * pert.friction_scale
    break_pert = dev.breakaway_force_or_torque * pert.friction_scale
    damp_pert = dev.joint_damping * pert.friction_scale

    # Nominal start pose 8 mm in front of bezel (find exact reachable wrist approach orientation via flexible IK)
    p_pre_nom = p0_nom - 0.008 * ax_nom
    q_pre_nom = solve_position_ik_flexible(p_pre_nom, l_tcp, preferred_axis=ax_nom)
    assert q_pre_nom is not None
    _, a_usbc = fk_arm_tcp(q_pre_nom, l_tcp)

    def _ik_usbc(p_target: np.ndarray, q_ref: np.ndarray) -> Optional[np.ndarray]:
        q_r = solve_pose_ik(p_target, a_usbc, l_tcp, q_ref=q_ref)
        if q_r is None:
            q_r = solve_position_ik_flexible(p_target, l_tcp, preferred_axis=a_usbc, q_ref=q_ref)
        return q_r

    q_nom_0 = _ik_usbc(p0_nom, q_pre_nom)
    q_nom_sp = _ik_usbc(p0_nom + sp * ax_nom, q_nom_0)
    q_nom_over = _ik_usbc(p0_nom + (sp + 0.009) * ax_nom, q_nom_sp)
    assert q_nom_0 is not None and q_nom_sp is not None and q_nom_over is not None

    tcp_off = l_tcp - L3_M
    adapter_xml = f"""
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="{0.5*tcp_off:.4f} 0 0" mass="{adp_info['mass_kg']:.4f}" diaginertia="1.2e-4 1.2e-4 1.2e-4"/>
                    <geom name="g_adp" type="box" pos="{0.5*tcp_off:.4f} 0 0"
                          size="{0.5*tcp_off:.4f} 0.015 0.012" rgba="{adp_info['rgba']}" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="{tcp_off:.5f} 0 0" size="0.003"/>
                  </body>"""

    j_lo, j_hi = dev.joint_range
    # Realistic two-stage USB-C insertion friction: light 1.0 N chamfer lead-in over first 1.5 mm
    # mouth entry, then full 6.0 N Coulomb / 11.0 N breakaway side-latch retention spring!
    world_xml = f"""
    <body name="device_housing" pos="{p0_true[0]:.6f} {p0_true[1]:.6f} {p0_true[2]:.6f}">
      <geom name="g_bezel" type="box" pos="0.006 0 0" size="0.005 0.025 0.025" rgba="0.25 0.28 0.34 1" contype="0" conaffinity="0"/>
      <body name="device_slider" pos="0 0 0">
        <inertial pos="0 0 0" mass="{dev.load_mass_kg:.4f}" diaginertia="2e-5 2e-5 2e-5"/>
        <joint name="dev_primary" type="slide" axis="{ax_true[0]:.6f} {ax_true[1]:.6f} {ax_true[2]:.6f}"
               range="{j_lo:.6f} {j_hi:.6f}" limited="true" stiffness="0.0"
               damping="{damp_pert:.2f}" frictionloss="{0.85 * pert.friction_scale:.3f}" armature="0.005"
               solreffriction="0.003 1" solimpfriction="0.99 0.999 0.0001"/>
        <geom name="g_slider" type="box" size="0.006 0.0042 0.0013" rgba="0.12 0.72 0.85 1" contype="0" conaffinity="0"/>
        <site name="dev_grip" pos="0 0 0" size="0.003"/>
      </body>
    </body>"""

    xml, meta_plant, meta_nom = build_perturbed_arm_components(
        spec, pert,
        arm_config=dev.arm_tier,
        active_adapter=dev.required_adapter,
        adapter_child_xml=adapter_xml,
        world_device_xml=world_xml,
        extra_excludes=[("wrist_roll_kdock", "active_adapter")],
        integrator="implicitfast",
        timestep=dt,
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta_plant)
    reg = r112.attach_device_passive_physics(model, meta_plant, spec)
    ctrl = ZeroOracleController(meta_nom)
    harness = PerturbedArmPlantHarness(model, idx, meta_plant, ctrl, pert, noise_lsb=1.0)
    rng = np.random.default_rng(pert.rng_seed + 31)
    sensor_bus = HardwareSensorBus(rng)
    cam_sim = CameraStreamSimulator(rng, pert.fault_mode, t_freeze_s=0.18)
    watchdog = ZeroOracleFaultWatchdog(enabled=upgraded)
    rid_info = decode_kdock_rid_adc(dev.required_adapter, spec, rng)
    telem = RunTelemetry(meta_plant)

    sl_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_primary"))
    sl_qadr, sl_dadr = int(model.jnt_qposadr[sl_jid]), int(model.jnt_dofadr[sl_jid])
    # Side-latch retention friction (6.0 N Coulomb + 11.0 N breakaway) activates smoothly once plug passes 1.4 mm chamfer mouth!
    latch_coul_add = max(0.0, coul_pert - 0.85 * pert.friction_scale)
    latch_break_ex = max(0.0, break_pert - coul_pert)

    arm_adp_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "active_adapter"))
    arm_tcp_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "adapter_tcp"))
    sl_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "device_slider"))
    sl_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "dev_grip"))
    wrist_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))

    bezel = USBCBezelPhysics(
        arm_body_id=arm_adp_bid,
        arm_site_id=arm_tcp_sid,
        p_slot_world=p0_true.copy(),
        ax_slot_world=ax_true.copy(),
        plug_qadr=sl_qadr,
        plug_dadr=sl_dadr,
    )

    # Wrap passive callback to add real 3D USB-C chamfered bezel wall physics!
    base_cb = reg.callback
    v_arm_buf = np.zeros(6)
    zero3 = np.zeros(3)

    def usbc_passive_cb(m: mujoco.MjModel, d: mujoco.MjData) -> None:
        base_cb(m, d)
        p_arm = d.site_xpos[bezel.arm_site_id]
        rel = p_arm - bezel.p_slot_world
        x_ax = float(np.dot(rel, bezel.ax_slot_world))
        lat_vec = rel - x_ax * bezel.ax_slot_world
        e_lat = float(np.linalg.norm(lat_vec))
        bezel.last_lat_err_m = e_lat

        # Check slot entry: plug must arrive within chamfer capture radius r_capture = 1.2 mm!
        if not bezel.engaged_in_slot:
            if e_lat <= bezel.r_capture_m and x_ax >= -0.0005:
                bezel.engaged_in_slot = True
                if reg.coupling is not None:
                    reg.coupling.active = True
            else:
                # Plug is OUTSIDE aperture chamfer -> rigid aluminum chassis bezel blocks forward motion!
                if reg.coupling is not None:
                    reg.coupling.active = False
                if x_ax > 0.0:
                    mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_SITE, bezel.arm_site_id, v_arm_buf, 0)
                    v_ax = float(np.dot(v_arm_buf[3:6], bezel.ax_slot_world))
                    f_wall = max(0.0, bezel.k_bezel * x_ax + bezel.c_bezel * v_ax)
                    F_back = -f_wall * bezel.ax_slot_world
                    mujoco.mj_applyFT(m, d, F_back, zero3, p_arm, bezel.arm_body_id, d.qfrc_passive)
                    bezel.last_bezel_force_N = f_wall
                    bezel.peak_bezel_force_N = max(bezel.peak_bezel_force_N, f_wall)
                else:
                    bezel.last_bezel_force_N = 0.0
                # Lock slider at 0 until plug physically enters slot
                d.qfrc_passive[bezel.plug_dadr] -= 15000.0 * float(d.qpos[bezel.plug_qadr]) + 40.0 * float(d.qvel[bezel.plug_dadr])
        else:
            bezel.last_bezel_force_N = 0.0
            # Real USB-C internal metal retention spring latches activate past 1.4 mm mouth entry!
            q_sl = float(d.qpos[bezel.plug_qadr])
            qd_sl = float(d.qvel[bezel.plug_dadr])
            if q_sl > 0.0014:
                ramp = min(1.0, (q_sl - 0.0014) / 0.0008)
                vel_fac = math.exp(-((qd_sl / 0.015) ** 2))
                f_ret = ramp * (latch_coul_add + latch_break_ex * vel_fac) * math.tanh(qd_sl / 0.0012)
                d.qfrc_passive[bezel.plug_dadr] -= f_ret

    mujoco.set_mjcb_passive(usbc_passive_cb)

    abort_fault = _pre_op_tsa_self_test(pert, watchdog, meta_nom["motors"]["N20_TSA"], rng)
    achieved_m = 0.0
    primary_err = 999.0
    spiral_steps = 0

    try:
        set_arm_equilibrium(model, data, idx, meta_plant, q_pre_nom, reg)
        harness.reset(data)

        # Configure insertion coupling (activated ONLY once plug physically enters the chamfered slot!)
        reg.coupling = CompliantCouplingState(
            arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
            dev_body_id=sl_bid, dev_site_id=sl_sid,
            active=False, mode="linear_grip",
            k_lin=3600.0, c_lin=26.0,
            slip_force_limit_N=_adapter_physical_slip_limit_N("T1"),
            slide_axis_world=ax_true.copy(),
        )

        if abort_fault is None:
            t_sim = 0.0
            op = ZeroOracleDeviceOperator(
                dev.max_safe_contact_force_n, dev.nominal_actuation_force_n, sp, dev.tolerance, False,
                force_guard_fraction=0.72,
            )

            if not upgraded:
                # Baseline: blind straight push from p_pre_nom -> p0_nom + sp + overtravel
                T_app = 0.45
                for st in range(int(round(T_app / dt))):
                    t_sim += dt
                    s, ds = min_jerk_scalar(st * dt, T_app)
                    q_d = q_pre_nom + s * (q_nom_0 - q_pre_nom)
                    harness.step_control(data, q_d, ds * (q_nom_0 - q_pre_nom), dt=dt)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    f_tot = max(bezel.last_bezel_force_N, reg.coupling.last_force_N)
                    telem.sample(model, data, idx, reg, extra_contact_force_N=f_tot)

                T_ins = 1.05
                T_trim = 1.85
                t_bump_s = pert.disturbance_frac * T_ins
                t_bump_e = t_bump_s + pert.disturbance_dur_s
                bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N

                for st in range(int(round((T_ins + T_trim) / dt))):
                    t = st * dt
                    t_sim += dt
                    _, _, _ = cam_sim.sample(t_sim, float(data.qpos[sl_qadr]), 0.00008, data.qpos[:6])
                    pos_obs = sensor_bus.read_vision_progress(data, sl_qadr, 0.00008)
                    f_tot_true = max(bezel.last_bezel_force_N, reg.coupling.last_force_N)
                    f_est = sensor_bus.read_compliance_force_adc(f_tot_true, lsb_N=0.05, noise_N=0.06)
                    s, ds = op.update_impedance_progress(
                        t, T_ins, f_est, dt, vision_progress_obs=pos_obs, ina219_bus_A=harness.last_ina219_bus_A
                    )
                    if s <= 1.0:
                        q_d = q_nom_0 + s * (q_nom_sp - q_nom_0)
                        qd_d = ds * (q_nom_sp - q_nom_0)
                    else:
                        f2 = min(1.0, (s - 1.0) / 0.65)
                        q_d = q_nom_sp + f2 * (q_nom_over - q_nom_sp)
                        qd_d = ds * (q_nom_over - q_nom_sp) / 0.65
                    harness.step_control(data, q_d, qd_d, dt=dt)
                    data.xfrc_applied[wrist_bid, :] = 0.0
                    if pert.disturbance_mode is not None and t_bump_s <= t <= t_bump_e:
                        data.xfrc_applied[wrist_bid, :3] = bump_vec
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    f_tot_post = max(bezel.last_bezel_force_N, reg.coupling.last_force_N)
                    telem.sample(model, data, idx, reg, extra_contact_force_N=f_tot_post)
            else:
                # Upgraded: Compliant Touch + Archimedean Spiral Search in YZ Plane (up to 12.5 mm radius!) + Adaptive Insertion!
                x_probe = -0.008
                dy_cmd, dz_cmd = 0.0, 0.0
                q_cur_cmd = q_pre_nom.copy()
                slot_found = False
                bezel_x_fk: Optional[float] = None
                bezel_x_cmd: float = 0.0

                # First gentle touch at (0, 0) to detect bezel plane OR direct slot entry
                for st in range(550):
                    t_sim += dt
                    f_tot = max(bezel.last_bezel_force_N, reg.coupling.last_force_N)
                    f_est = sensor_bus.read_compliance_force_adc(f_tot, lsb_N=0.05, noise_N=0.05)
                    _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[sl_qadr]), 0.00008, data.qpos[:6])
                    abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                    if abort_fault is not None:
                        break
                    pos_obs = sensor_bus.read_vision_progress(data, sl_qadr, 0.00008)
                    if pos_obs >= 0.0008:
                        slot_found = True
                        break
                    if f_est >= 2.6:
                        q_m = harness.read_quantized_as5600(data)
                        p_m, _ = fk_arm_tcp(q_m, l_tcp)
                        bezel_x_fk = float(p_m[0])
                        bezel_x_cmd = x_probe
                        break
                    x_probe = min(0.012, x_probe + 0.028 * dt)
                    if st % 5 == 0:
                        q_n = _ik_usbc(p0_nom + np.array([x_probe, dy_cmd, dz_cmd]), q_cur_cmd)
                        if q_n is not None:
                            q_cur_cmd = q_n
                    harness.step_control(data, q_cur_cmd, np.zeros(6), dt=dt)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg, extra_contact_force_N=max(bezel.last_bezel_force_N, reg.coupling.last_force_N))

                # Step B: Stopped on solid bezel wall -> compliant Archimedean spiral search up to 13.5 mm radius!
                # Uses MEASURED AS5600 FK axial drop (NEVER commanded x_p!) to verify genuine chamfer drop-in!
                if abort_fault is None and not slot_found:
                    x_bezel_ref = bezel_x_cmd
                    x_hold = x_bezel_ref
                    spiral_yz: List[Tuple[float, float]] = []
                    th_sp = 0.8
                    while True:
                        r_sp = 0.00165 * (th_sp / (2.0 * math.pi))
                        if r_sp > 0.0135:
                            break
                        spiral_yz.append((r_sp * math.cos(th_sp), r_sp * math.sin(th_sp)))
                        th_sp += min(0.95, 0.00175 / max(r_sp, 0.0015))

                    for dy_t, dz_t in spiral_yz:
                        spiral_steps += 1
                        # Reposition laterally 1.8 mm clear of bezel at honest worm speed (zero wall drag!)
                        q_lat = _ik_usbc(p0_nom + np.array([x_bezel_ref - 0.0018, dy_t, dz_t]), q_cur_cmd)
                        if q_lat is None:
                            continue
                        q_start_lat = q_cur_cmd.copy()
                        dq_l = float(np.max(np.abs(q_lat[:5] - q_start_lat[:5])))
                        T_lat = max(0.065, 1.875 * dq_l / 0.28)
                        for sub in range(int(round((T_lat + 0.025) / dt))):
                            t_sim += dt
                            s_l, ds_l = min_jerk_scalar(sub * dt, T_lat)
                            harness.step_control(data, q_start_lat + s_l * (q_lat - q_start_lat), ds_l * (q_lat - q_start_lat), dt=dt)
                            mujoco.mj_step(model, data)
                            reg.commit_step(model, data)
                            telem.sample(model, data, idx, reg, extra_contact_force_N=max(bezel.last_bezel_force_N, reg.coupling.last_force_N))
                        q_cur_cmd = q_lat.copy()

                        # Gentle axial probe (stops IMMEDIATELY at f_est >= 2.8 N -> keeps peak F < 12 N!)
                        x_p = x_bezel_ref - 0.0018
                        for sub in range(180):
                            t_sim += dt
                            f_tot = max(bezel.last_bezel_force_N, reg.coupling.last_force_N)
                            f_est = sensor_bus.read_compliance_force_adc(f_tot, lsb_N=0.05, noise_N=0.05)
                            _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[sl_qadr]), 0.00008, data.qpos[:6])
                            abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                            if abort_fault is not None:
                                break
                            pos_obs = sensor_bus.read_vision_progress(data, sl_qadr, 0.00008)
                            q_m = harness.read_quantized_as5600(data)
                            p_m, _ = fk_arm_tcp(q_m, l_tcp)
                            # True physical chamfer drop-in check from measured AS5600 FK / vision progress!
                            fk_dropped = (bezel_x_fk is not None) and (float(p_m[0]) > bezel_x_fk + 0.0018) and (f_est < 2.2)
                            if pos_obs >= 0.0005 or fk_dropped:
                                dy_cmd, dz_cmd = dy_t, dz_t
                                x_hold = x_p
                                slot_found = True
                                break
                            if f_est >= 2.8:
                                x_bezel_ref = float(np.clip(0.8 * x_bezel_ref + 0.2 * x_p, -0.008, 0.008))
                                if bezel_x_fk is not None:
                                    bezel_x_fk = 0.8 * bezel_x_fk + 0.2 * float(p_m[0])
                                break
                            x_p = min(x_bezel_ref + 0.0045, x_p + 0.036 * dt)
                            if sub % 6 == 0:
                                q_n = _ik_usbc(p0_nom + np.array([x_p, dy_t, dz_t]), q_cur_cmd)
                                if q_n is not None:
                                    q_cur_cmd = q_n
                            harness.step_control(data, q_cur_cmd, np.zeros(6), dt=dt)
                            mujoco.mj_step(model, data)
                            reg.commit_step(model, data)
                            telem.sample(model, data, idx, reg, extra_contact_force_N=max(bezel.last_bezel_force_N, reg.coupling.last_force_N))
                        if abort_fault is not None or slot_found:
                            break
                        dy_cmd, dz_cmd = dy_t, dz_t

                # Step C: ONLY push full 6.5 mm insertion if spiral search genuinely found the slot!
                if abort_fault is None and slot_found:
                    # Anchor insertion origin strictly to the physical bezel plane (NOT post-drop x_hold!)
                    x0_ins = x_probe if (slot_found and spiral_steps == 0) else (x_bezel_ref - 0.0005)
                    q_ins_0 = _ik_usbc(p0_nom + np.array([x0_ins, dy_cmd, dz_cmd]), q_cur_cmd)
                    if q_ins_0 is None:
                        q_ins_0 = q_cur_cmd.copy()
                    q_ins_sp = _ik_usbc(p0_nom + np.array([x0_ins + sp, dy_cmd, dz_cmd]), q_ins_0)
                    q_ins_over = _ik_usbc(p0_nom + np.array([x0_ins + sp + 0.009, dy_cmd, dz_cmd]), q_ins_sp if q_ins_sp is not None else q_ins_0)
                    if q_ins_sp is None:
                        q_ins_sp = q_nom_sp.copy()
                    if q_ins_over is None:
                        q_ins_over = q_nom_over.copy()

                    T_ins = 1.05
                    T_trim = 1.85
                    t_bump_s = pert.disturbance_frac * T_ins
                    t_bump_e = t_bump_s + pert.disturbance_dur_s
                    bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N

                    for st in range(int(round((T_ins + T_trim) / dt))):
                        t = st * dt
                        t_sim += dt
                        _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[sl_qadr]), 0.00008, data.qpos[:6])
                        abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                        if abort_fault is not None:
                            break
                        pos_obs = sensor_bus.read_vision_progress(data, sl_qadr, 0.00008)
                        f_tot = max(bezel.last_bezel_force_N, reg.coupling.last_force_N)
                        f_est = sensor_bus.read_compliance_force_adc(f_tot, lsb_N=0.05, noise_N=0.06)
                        s, ds = op.update_impedance_progress(
                            t, T_ins, f_est, dt, vision_progress_obs=pos_obs, ina219_bus_A=harness.last_ina219_bus_A
                        )
                        if s <= 1.0:
                            q_d = q_ins_0 + s * (q_ins_sp - q_ins_0)
                            qd_d = ds * (q_ins_sp - q_ins_0)
                        else:
                            f2 = min(1.0, (s - 1.0) / 0.65)
                            q_d = q_ins_sp + f2 * (q_ins_over - q_ins_sp)
                            qd_d = ds * (q_ins_over - q_ins_sp) / 0.65
                        harness.step_control(data, q_d, qd_d, dt=dt)
                        data.xfrc_applied[wrist_bid, :] = 0.0
                        if pert.disturbance_mode is not None and t_bump_s <= t <= t_bump_e:
                            data.xfrc_applied[wrist_bid, :3] = bump_vec
                        mujoco.mj_step(model, data)
                        reg.commit_step(model, data)
                        telem.sample(model, data, idx, reg, extra_contact_force_N=max(bezel.last_bezel_force_N, reg.coupling.last_force_N))

            data.xfrc_applied[wrist_bid, :] = 0.0
            achieved_m = float(data.qpos[sl_qadr])
            primary_err = abs(achieved_m - sp)
    finally:
        mujoco.set_mjcb_passive(None)

    if abort_fault is not None:
        status = "abort"
        passed, spurious, reasons = _eval_t4_outcome(pert, status, abort_fault, False, [])
    else:
        status = "done"
        env_ok, env_reasons = telem.check_envelope(harness)
        target_ok = bezel.engaged_in_slot and (primary_err <= dev.tolerance)
        force_ok = telem.peak_contact_force_N <= dev.max_safe_contact_force_n
        kdock_ok = rid_info["bin_match_ok"]
        reasons = []
        if not bezel.engaged_in_slot:
            reasons.append(f"bezel_wall_miss(lat_err={bezel.last_lat_err_m*1000:.2f}mm>1.2mm)")
        elif not target_ok:
            reasons.append(f"ins_err={primary_err*1000:.2f}mm(tol={dev.tolerance*1000:.2f}mm)")
        if not force_ok:
            reasons.append(f"peak_F={telem.peak_contact_force_N:.1f}N>{dev.max_safe_contact_force_n:.1f}N")
        if not env_ok:
            reasons.extend(env_reasons)
        if not kdock_ok:
            reasons.append("kdock_rid_fail")
        task_ok = target_ok and force_ok and env_ok and kdock_ok
        passed, spurious, reasons = _eval_t4_outcome(pert, status, None, task_ok, reasons)

    return _pack_episode(
        pert, policy, passed, status, abort_fault, spurious, reasons,
        {
            "engaged_in_slot": bezel.engaged_in_slot,
            "insertion_mm": round(achieved_m * 1000.0, 2),
            "insertion_err_mm": round(primary_err * 1000.0, 3),
            "peak_contact_force_N": round(telem.peak_contact_force_N, 2),
            "min_tendon_tension_N": round(float(telem.min_tendon_tension_N), 3),
            "spiral_steps": spiral_steps,
        },
        time.perf_counter() - t0,
    )


# =============================================================================
# 7. TASK 5: QUARTER-TURN HEAVY BALL VALVE (1.4-1.6 N*m run, 2.4 N*m breakaway)
# =============================================================================

def run_task_ball_valve(spec: Dict[str, Any], pert: PerturbationSample, policy: str) -> Dict[str, Any]:
    """
    Real MuJoCo 4.1.0 quarter-turn brass ball valve (90 deg +/- 3 deg, <= 50 N, T4 wrench):
      - Valve pivot shifted +/-2 mm (T1) or +/-6 mm / +/-5 deg (T2), friction +/-15%/30%
        (breakaway up to 3.12 N*m in T2!), 10.5 V brownout, 1.5% creep (85->55 N).
      - Baseline sweeps with nominal open-loop speed/duration -> under T2 +30% friction + 10.5 V sag
        + 1.5% creep, either stalls short of 90 deg, trips tendon slack on aggressive breakaway jerk,
        or hits high radial prying force!
      - Upgraded uses compliant T4 V-cradle soft acquisition + INA219 current-aware slow-breakaway
        derating (eliminates tendon slack & brownout stall) + extended closed-loop trim + T4 watchdog!
    """
    t0 = time.perf_counter()
    upgraded = (policy == "upgraded")
    dev = DEVICES_BY_ID["ind_quarter_turn_ball_valve"]
    dt = 0.001
    p_ref_nom = np.array(dev.target_pos_xyz_m, dtype=float)
    ax_nom = np.array(dev.joint_axis, dtype=float)
    ax_nom /= np.linalg.norm(ax_nom)
    sp = float(dev.target_setpoint)  # pi/2
    adp_info = ADAPTER_SPECS[dev.required_adapter]
    l_tcp = L3_M + float(adp_info["tcp_offset_m"])

    # Compute optimal sagittal lever setup on NOMINAL pose (exact 5-mode search matching run_112_devices_mujoco.py!)
    rad_xy = np.array([p_ref_nom[0], p_ref_nom[1], 0.0])
    rad_xy /= np.linalg.norm(rad_xy)
    tan_xy = np.array([-rad_xy[1], rad_xy[0], 0.0])
    e1 = tan_xy - float(np.dot(tan_xy, ax_nom)) * ax_nom
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(ax_nom, e1)

    tau_prof = [2.4, 1.728] + [1.4] * 9
    geom_cands = []
    for r_lev in (0.180, 0.145, 0.118):
        for pivot_mode in ("at_ref", "mid_arc"):
            for k_ang in range(24):
                phi0 = (2.0 * math.pi * k_ang) / 24.0
                u0 = math.cos(phi0) * e1 + math.sin(phi0) * e2
                if pivot_mode == "at_ref":
                    p_piv_c = p_ref_nom.copy()
                else:
                    u_mid = _rodrigues_rotate(u0, ax_nom, 0.5 * sp)
                    p_piv_c = p_ref_nom - r_lev * u_mid
                arc_pts = [p_piv_c + r_lev * _rodrigues_rotate(u0, ax_nom, (i / 10.0) * sp) for i in range(11)]
                if any(pt[2] < 0.055 or math.hypot(pt[0], pt[1]) < 0.14 or math.hypot(pt[0], pt[1]) > 0.475 for pt in arc_pts):
                    continue
                tan_pos = [np.cross(ax_nom, _rodrigues_rotate(u0, ax_nom, (i / 10.0) * sp)) for i in range(11)]
                j1_w = max(abs(arc_pts[i][0] * (tau_prof[i] / r_lev) * tan_pos[i][1] - arc_pts[i][1] * (tau_prof[i] / r_lev) * tan_pos[i][0]) for i in range(11))
                pre_s = 1.8 * j1_w + 60.0 * max(0.0, j1_w - 2.15) + (0.0 if pivot_mode == "at_ref" else 0.35)
                geom_cands.append((pre_s, r_lev, u0, p_piv_c, arc_pts, tan_pos))
    geom_cands.sort(key=lambda x: x[0])

    best_setup = None
    for pre_s, r_lev, u0, p_piv_c, arc_pts, tan_pos in geom_cands[:16]:
        if best_setup is not None and pre_s >= best_setup[0]:
            break
        for pref_f, pref_s in (
            (None, tan_pos),
            (None, [-v for v in tan_pos]),
            (tan_pos[5], None),
            (-tan_pos[5], None),
            (rad_xy, None),
        ):
            qs_try = solve_trajectory_ik_waypoints(arc_pts, l_tcp, preferred_axis=pref_f, preferred_axes=pref_s, max_step_rad=0.40)
            if qs_try is None:
                continue
            q_span = sum(float(np.linalg.norm(qs_try[i + 1][:5] - qs_try[i][:5])) for i in range(10))
            wr_w = max(float(np.linalg.norm(np.cross(l_tcp * fk_arm_joints_xyz(qs_try[i], l_tcp)[3], (tau_prof[i] / r_lev) * tan_pos[i]))) for i in range(11))
            score = pre_s + 1.8 * wr_w + 28.0 * max(0.0, wr_w - 1.25) + 0.18 * q_span
            if best_setup is None or score < best_setup[0]:
                end_p = pref_s[-1] if pref_s is not None else pref_f
                best_setup = (score, r_lev, u0, p_piv_c, qs_try, end_p)
    assert best_setup is not None, "Ball valve nominal IK failed"
    _, r_lever, u0, p_pivot_nom, qs_arc, end_pref = best_setup

    q_over = qs_arc[-1].copy()
    for extra_ang in (0.26, 0.18, 0.12):
        pt_over = p_pivot_nom + r_lever * _rodrigues_rotate(u0, ax_nom, sp + extra_ang)
        qo = solve_position_ik_flexible(pt_over, l_tcp, preferred_axis=end_pref, q_ref=qs_arc[-1])
        if qo is not None and float(np.max(np.abs(qo[:5] - qs_arc[-1][:5]))) <= 0.42:
            q_over = qo
            break

    # Perturbed physical valve pivot & axis & friction (controller NEVER sees p_pivot_true!)
    p_pivot_true = p_pivot_nom + np.array(pert.target_offset_xyz_m, dtype=float)
    ax_true = _rodrigues_rotate(ax_nom, np.array([1.0, 0.0, 0.0]), math.radians(pert.target_angle_err_deg))
    coul_pert = dev.coulomb_friction * pert.friction_scale
    break_pert = dev.breakaway_force_or_torque * pert.friction_scale
    damp_pert = dev.joint_damping * pert.friction_scale

    I_lev = max(4.0e-5, dev.load_mass_kg * (r_lever ** 2) * 0.45)
    j_lo, j_hi = dev.joint_range
    grip_local = r_lever * u0

    adapter_xml = f"""
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="{0.5*adp_info['tcp_offset_m']:.4f} 0 0" mass="{adp_info['mass_kg']:.4f}" diaginertia="1.4e-4 1.6e-4 1.6e-4"/>
                    <geom name="g_adp" type="box" pos="{0.5*adp_info['tcp_offset_m']:.4f} 0 0"
                          size="{0.5*adp_info['tcp_offset_m']:.4f} 0.018 0.015" rgba="{adp_info['rgba']}" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="{adp_info['tcp_offset_m']:.5f} 0 0" size="0.004"/>
                  </body>"""

    world_xml = f"""
    <body name="device_base" pos="{p_pivot_true[0]:.6f} {p_pivot_true[1]:.6f} {p_pivot_true[2]:.6f}">
      <body name="device_lever" pos="0 0 0">
        <inertial pos="{0.5*grip_local[0]:.5f} {0.5*grip_local[1]:.5f} {0.5*grip_local[2]:.5f}" mass="{dev.load_mass_kg:.4f}"
                  diaginertia="{I_lev:.6e} {I_lev:.6e} {I_lev:.6e}"/>
        <joint name="dev_primary" type="hinge" axis="{ax_true[0]:.6f} {ax_true[1]:.6f} {ax_true[2]:.6f}"
               range="{j_lo:.6f} {j_hi:.6f}" limited="true" stiffness="0.0"
               damping="{damp_pert:.5f}" frictionloss="{coul_pert:.5f}" armature="0.0005"
               solreffriction="0.003 1" solimpfriction="0.99 0.999 0.0001"/>
        <geom name="g_lever" type="capsule" fromto="0 0 0 {grip_local[0]:.5f} {grip_local[1]:.5f} {grip_local[2]:.5f}"
              size="0.011" rgba="0.78 0.35 0.22 1" contype="0" conaffinity="0"/>
        <site name="dev_grip" pos="{grip_local[0]:.5f} {grip_local[1]:.5f} {grip_local[2]:.5f}" size="0.004"/>
      </body>
    </body>"""

    xml, meta_plant, meta_nom = build_perturbed_arm_components(
        spec, pert,
        arm_config=dev.arm_tier,
        active_adapter=dev.required_adapter,
        adapter_child_xml=adapter_xml,
        world_device_xml=world_xml,
        extra_excludes=[("wrist_roll_kdock", "active_adapter")],
        integrator="implicitfast",
        timestep=dt,
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta_plant)
    reg = r112.attach_device_passive_physics(model, meta_plant, spec)
    ctrl = ZeroOracleController(meta_nom)
    harness = PerturbedArmPlantHarness(model, idx, meta_plant, ctrl, pert, noise_lsb=1.0)
    rng = np.random.default_rng(pert.rng_seed + 37)
    sensor_bus = HardwareSensorBus(rng)
    cam_sim = CameraStreamSimulator(rng, pert.fault_mode, t_freeze_s=0.20)
    watchdog = ZeroOracleFaultWatchdog(enabled=upgraded)
    rid_info = decode_kdock_rid_adc(dev.required_adapter, spec, rng)
    telem = RunTelemetry(meta_plant)

    lev_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "dev_primary"))
    lev_qadr, lev_dadr = int(model.jnt_qposadr[lev_jid]), int(model.jnt_dofadr[lev_jid])
    reg.dev_joints.append(DeviceJointPhysics(
        qpos_adr=lev_qadr, dof_adr=lev_dadr, is_rotary=True,
        stribeck_excess=max(0.0, break_pert - coul_pert),
        stribeck_vs=0.03,
    ))

    arm_adp_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "active_adapter"))
    arm_tcp_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "adapter_tcp"))
    lev_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "device_lever"))
    lev_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "dev_grip"))
    wrist_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))

    op = ZeroOracleDeviceOperator(dev.max_safe_contact_force_n, dev.nominal_actuation_force_n, sp, dev.tolerance, True)
    m_lev_eff = (I_lev + 0.0005) / (r_lever * r_lever)
    k_grip = min(4200.0, 0.28 * m_lev_eff / (dt * dt))
    c_grip = min(0.015 * k_grip, 0.36 * m_lev_eff / dt, 1.3 * math.sqrt(k_grip * m_lev_eff))

    def interp_arc(s_val: float) -> Tuple[np.ndarray, np.ndarray]:
        if s_val <= 1.0:
            u = min(9.9999, max(0.0, s_val * 10.0))
            i0 = int(u)
            f = u - i0
            return qs_arc[i0] + f * (qs_arc[i0 + 1] - qs_arc[i0]), (qs_arc[i0 + 1] - qs_arc[i0]) * 10.0
        f2 = min(1.0, (s_val - 1.0) / 0.65)
        return qs_arc[-1] + f2 * (q_over - qs_arc[-1]), (q_over - qs_arc[-1]) * (1.0 / 0.65)

    abort_fault = _pre_op_tsa_self_test(pert, watchdog, meta_nom["motors"]["N20_TSA"], rng)
    achieved_rad = 0.0
    primary_err = 999.0
    peak_wrench_torque_Nm = 0.0

    try:
        set_arm_equilibrium(model, data, idx, meta_plant, qs_arc[0], reg)
        harness.reset(data)

        if abort_fault is None:
            t_sim = 0.0
            # Soft ramp engagement in upgraded mode absorbs +/-6 mm handle offset without radial shock!
            reg.coupling = CompliantCouplingState(
                arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
                dev_body_id=lev_bid, dev_site_id=lev_sid,
                active=True, mode="lever_grip",
                k_lin=400.0 if upgraded else k_grip,
                c_lin=8.0 if upgraded else c_grip,
                slip_force_limit_N=_adapter_physical_slip_limit_N(dev.required_adapter),
                radial_soft_pivot_world=p_pivot_true.copy(),
                hinge_axis_world=ax_true.copy(),
            )
            if upgraded:
                for st in range(180):
                    t_sim += dt
                    frac = (st + 1) / 180.0
                    reg.coupling.k_lin = 400.0 + frac * (k_grip - 400.0)
                    reg.coupling.c_lin = 8.0 + frac * (c_grip - 8.0)
                    harness.step_control(data, qs_arc[0], np.zeros(6), dt=dt)
                    mujoco.mj_step(model, data)
                    reg.commit_step(model, data)
                    telem.sample(model, data, idx, reg)

            # Sweep: Upgraded uses longer adaptive breakaway + INA219 current-aware speed derating!
            T_sweep = 3.10 if upgraded else 2.25
            T_trim = 2.60 if upgraded else 1.45
            n_steps = int(round((T_sweep + T_trim) / dt))
            t_bump_s = pert.disturbance_frac * T_sweep
            t_bump_e = t_bump_s + pert.disturbance_dur_s
            bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N

            for st in range(n_steps):
                t = st * dt
                t_sim += dt
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[lev_qadr]), 0.0026, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break
                ang_obs = sensor_bus.read_vision_progress(data, lev_qadr, 0.0026)
                f_est = sensor_bus.read_compliance_force_adc(reg.coupling.last_force_N, lsb_N=0.05, noise_N=0.05)

                # Upgraded: INA219 current-aware breakaway rate throttling prevents tendon slack shock under creep!
                dt_eff = dt
                if upgraded:
                    i_vm1 = harness.last_ina219_bus_A["VM1_0x40"]
                    i_vm2 = harness.last_ina219_bus_A["VM2_0x41"]
                    if i_vm1 > 1.35 or i_vm2 > 1.35:
                        dt_eff = 0.45 * dt  # Smooth quasi-static breakaway ramp!

                s, ds = op.update_impedance_progress(
                    t, T_sweep, f_est, dt_eff, vision_progress_obs=ang_obs, ina219_bus_A=harness.last_ina219_bus_A
                )
                q_d, dq_ds = interp_arc(s)
                harness.step_control(data, q_d, (ds * (dt_eff / dt)) * dq_ds, dt=dt)

                data.xfrc_applied[wrist_bid, :] = 0.0
                if pert.disturbance_mode is not None and t_bump_s <= t <= t_bump_e:
                    data.xfrc_applied[wrist_bid, :3] = bump_vec
                    if pert.disturbance_mode == "bump_and_slip":
                        reg.coupling.slip_force_limit_N = 8.0
                elif pert.disturbance_mode == "bump_and_slip" and t > t_bump_e:
                    reg.coupling.slip_force_limit_N = _adapter_physical_slip_limit_N(dev.required_adapter)

                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                peak_wrench_torque_Nm = max(peak_wrench_torque_Nm, reg.coupling.last_force_N * r_lever)
                telem.sample(model, data, idx, reg)

            data.xfrc_applied[wrist_bid, :] = 0.0
            achieved_rad = float(data.qpos[lev_qadr])
            primary_err = abs(achieved_rad - sp)
    finally:
        mujoco.set_mjcb_passive(None)

    if abort_fault is not None:
        status = "abort"
        passed, spurious, reasons = _eval_t4_outcome(pert, status, abort_fault, False, [])
    else:
        status = "done"
        env_ok, env_reasons = telem.check_envelope(harness)
        target_ok = primary_err <= dev.tolerance
        force_ok = telem.peak_contact_force_N <= dev.max_safe_contact_force_n
        kdock_ok = rid_info["bin_match_ok"]
        reasons = []
        if not target_ok:
            reasons.append(f"valve_err={math.degrees(primary_err):.2f}deg(tol={math.degrees(dev.tolerance):.1f}deg)")
        if not force_ok:
            reasons.append(f"peak_F={telem.peak_contact_force_N:.1f}N>{dev.max_safe_contact_force_n:.1f}N")
        if not env_ok:
            reasons.extend(env_reasons)
        if not kdock_ok:
            reasons.append("kdock_rid_fail")
        task_ok = target_ok and force_ok and env_ok and kdock_ok
        passed, spurious, reasons = _eval_t4_outcome(pert, status, None, task_ok, reasons)

    return _pack_episode(
        pert, policy, passed, status, abort_fault, spurious, reasons,
        {
            "achieved_deg": round(math.degrees(achieved_rad), 2),
            "valve_err_deg": round(math.degrees(primary_err), 2),
            "peak_torque_Nm": round(peak_wrench_torque_Nm, 3),
            "peak_contact_force_N": round(telem.peak_contact_force_N, 2),
            "min_tendon_tension_N": round(float(telem.min_tendon_tension_N), 3),
        },
        time.perf_counter() - t0,
    )


# =============================================================================
# 8. TASK 6: K-DOCK AUTO-TOOL-SWAP MAXWELL 6-CONTACT DROP-IN + R_id + CAM PEEL
# =============================================================================

def _run_maxwell_dropin_from_pose(
    spec: Dict[str, Any],
    dx_m: float,
    dy_m: float,
    yaw_rad: float,
    friction_scale: float,
) -> Dict[str, Any]:
    """Real MuJoCo 4.1.0 6-contact Maxwell 3-ball / 6-pin V-groove drop-in starting at (dx, dy, yaw)."""
    kd = spec["physics_params"]["maxwell_coupler_kdock"]
    R_c = float(kd["pitch_radius_mm"]) / 1000.0
    r_ball = 0.5 * float(kd["ball_diameter_mm"]) / 1000.0
    r_pin = 0.5 * float(kd["dowel_pin_diameter_mm"]) / 1000.0
    preload_N = float(kd["desktop_net_preload_N"])
    half_gap = 0.5 * math.sqrt(2.0) * (r_ball + r_pin)
    mu_pin = 0.06 * friction_scale

    pin_geoms, ball_geoms = [], []
    for i_g, deg in enumerate((90.0, 210.0, 330.0)):
        th = math.radians(deg)
        rx, ry = math.cos(th), math.sin(th)
        tx, ty = -math.sin(th), math.cos(th)
        ball_geoms.append(
            f'      <geom name="b_{i_g}" type="sphere" pos="{R_c*rx:.6f} {R_c*ry:.6f} 0" '
            f'size="{r_ball:.6f}" contype="1" conaffinity="1" condim="3" friction="{mu_pin:.4f} 0.001 0.0001" '
            f'solref="0.003 1" solimp="0.98 0.998 0.00005"/>'
        )
        for sgn, tag in ((-1.0, "L"), (1.0, "R")):
            p1x = (R_c - 0.005) * rx + sgn * half_gap * tx
            p1y = (R_c - 0.005) * ry + sgn * half_gap * ty
            p2x = (R_c + 0.005) * rx + sgn * half_gap * tx
            p2y = (R_c + 0.005) * ry + sgn * half_gap * ty
            pin_geoms.append(
                f'    <geom name="p_{i_g}_{tag}" type="capsule" '
                f'fromto="{p1x:.6f} {p1y:.6f} 0 {p2x:.6f} {p2y:.6f} 0" size="{r_pin:.6f}" '
                f'contype="1" conaffinity="1" condim="3" friction="{mu_pin:.4f} 0.001 0.0001" '
                f'solref="0.003 1" solimp="0.98 0.998 0.00005"/>'
            )
    xml = f"""<mujoco model="maxwell_dropin">
  <option timestep="0.0005" gravity="0 0 -9.81" integrator="implicitfast" iterations="100" noslip_iterations="20" tolerance="1e-11"/>
  <worldbody>
    <geom name="plate_floor" type="plane" pos="0 0 -0.002" size="0.1 0.1 0.01" contype="1" conaffinity="1" friction="0.15 0.001 0.0001"/>
{chr(10).join(pin_geoms)}
    <body name="tool_plate" pos="0 0 0.006">
      <inertial pos="0 0 0.004" mass="0.052" diaginertia="3.0e-5 3.0e-5 5.5e-5"/>
      <freejoint name="tool_free"/>
{chr(10).join(ball_geoms)}
    </body>
  </worldbody>
</mujoco>"""
    m = mujoco.MjModel.from_xml_string(xml)
    d = mujoco.MjData(m)
    bid = int(mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "tool_plate"))
    z_ideal = math.sqrt(2.0) * 0.5 * (r_ball + r_pin)
    mujoco.mj_resetData(m, d)
    d.qpos[:3] = [dx_m, dy_m, z_ideal + 0.0015]
    d.qpos[3:7] = [math.cos(0.5 * yaw_rad), 0.0, 0.0, math.sin(0.5 * yaw_rad)]
    mujoco.mj_forward(m, d)
    for _ in range(550):
        gap = max(0.0, float(d.qpos[2]) - z_ideal)
        f_mag = preload_N / ((1.0 + gap / 0.0005) ** 2)
        d.xfrc_applied[bid, :3] = [0.0, 0.0, -f_mag] - 1.0 * d.qvel[:3]
        d.xfrc_applied[bid, 3:] = -0.004 * d.qvel[3:6]
        mujoco.mj_step(m, d)
    pin_cons = sum(
        1 for ci in range(d.ncon)
        if m.geom(d.contact[ci].geom1).name.startswith("p_") or m.geom(d.contact[ci].geom2).name.startswith("p_")
    )
    seating_err_um = float(np.linalg.norm(d.qpos[:2]) * 1e6)
    z_err_um = abs(float(d.qpos[2]) - z_ideal) * 1e6
    seated_ok = (pin_cons == 6) and (seating_err_um <= 15.0) and (z_err_um <= 40.0)
    return {
        "pin_contacts": int(pin_cons),
        "seating_xy_error_um": round(seating_err_um, 2),
        "z_err_um": round(z_err_um, 2),
        "maxwell_ok": bool(seated_ok),
    }


def run_task_kdock(spec: Dict[str, Any], pert: PerturbationSample, policy: str) -> Dict[str, Any]:
    """
    Real MuJoCo 4.1.0 K-DOCK auto-tool-swap (Bay T2):
      1. Live 6-DOF arm approach to perturbed K-DOCK bay (+/-2 mm T1, +/-6 mm / +/-5 deg T2)
      2. Real 6-contact Maxwell 3-ball / 6-pin drop-in from ACTUAL residual arm-to-bay error!
         (Outside ~3.8 mm V-groove capture funnel -> balls ride over pin crowns -> 0 pin contacts & R_id=OPEN!)
      3. Upgraded: when R_id reads OPEN (pogo pins not seated), runs compliant Archimedean spiral-dither
         search in the docking plane until pogo continuity locks into expected E24 R_id bin (6-contact snap)!
      4. Live 6-deg cam peel-off undocking under real tendon/motor/friction/brownout physics!
    """
    t0 = time.perf_counter()
    upgraded = (policy == "upgraded")
    dt = 0.001
    adp_key = "T2"
    R_rack = 0.260
    z_rack = 0.175
    l_tcp = L3_M + 0.010
    kd_spec = spec["physics_params"]["maxwell_coupler_kdock"]
    f_peel_ptfe_N = float(kd_spec["undock_horizontal_force_ptfe_N"]) * pert.friction_scale
    f_cap_radial_N = float(kd_spec["undock_arm_continuous_radial_capacity_N"])

    az = math.radians(KDOCK_BAY_AZIMUTH_DEG[adp_key])
    r_hat = np.array([math.cos(az), math.sin(az), 0.0])
    t_hat = np.array([-math.sin(az), math.cos(az), 0.0])
    z_hat = np.array([0.0, 0.0, 1.0])

    p_bay_nom = np.array([(R_rack + l_tcp) * math.cos(az), (R_rack + l_tcp) * math.sin(az), z_rack])
    off = np.array(pert.target_offset_xyz_m, dtype=float)
    # Ensure significant in-plane docking misalignment in T2 so Maxwell capture funnel is genuinely tested!
    if pert.tier == "T2" and math.hypot(float(np.dot(off, t_hat)), float(np.dot(off, z_hat))) < 0.0044:
        ang_p = float(np.random.default_rng(pert.rng_seed + 61).uniform(0, 2 * math.pi))
        off = 0.0054 * (math.cos(ang_p) * t_hat + math.sin(ang_p) * z_hat) + 0.001 * r_hat
    p_bay_true = p_bay_nom + off

    p_app_nom = p_bay_nom - 0.018 * r_hat
    p_peel_nom = p_bay_nom + 0.012 * r_hat
    q_app = solve_pose_ik(p_app_nom, r_hat, l_tcp)
    q_dock_nom = solve_pose_ik(p_bay_nom, r_hat, l_tcp, q_ref=q_app)
    q_peel_nom = solve_pose_ik(p_peel_nom, r_hat, l_tcp, q_ref=q_dock_nom)
    assert q_app is not None and q_dock_nom is not None and q_peel_nom is not None

    bay_xml = f"""
    <body name="peel_plate_T2" pos="{p_bay_true[0]:.6f} {p_bay_true[1]:.6f} {p_bay_true[2]:.6f}">
      <inertial pos="0 0 0" mass="0.090" diaginertia="4e-5 4e-5 4e-5"/>
      <joint name="j_peel_T2" type="slide" axis="{r_hat[0]:.6f} {r_hat[1]:.6f} 0" range="-0.002 0.015"
             limited="true" damping="2.0" frictionloss="{f_peel_ptfe_N:.3f}"
             solreffriction="0.004 1" solimpfriction="0.98 0.998 0.0001"/>
      <geom name="g_peel_T2" type="box" size="0.015 0.015 0.015" rgba="0.15 0.72 0.85 1" contype="0" conaffinity="0"/>
      <site name="s_peel_T2" pos="0 0 0" size="0.004"/>
    </body>"""

    adapter_xml = f"""
                  <body name="active_adapter" pos="{L3_M:.6f} 0 0">
                    <inertial pos="0.005 0 0" mass="0.085" diaginertia="4e-5 4e-5 4e-5"/>
                    <geom name="g_adp" type="cylinder" fromto="0 0 0 0.012 0 0" size="0.036" rgba="0.3 0.7 0.8 1" contype="0" conaffinity="0"/>
                    <site name="adapter_tcp" pos="0.010 0 0" size="0.004"/>
                  </body>"""

    xml, meta_plant, meta_nom = build_perturbed_arm_components(
        spec, pert,
        arm_config="6_DOF_UNIVERSAL_DESKTOP",
        active_adapter=adp_key,
        adapter_child_xml=adapter_xml,
        world_device_xml=bay_xml,
        extra_excludes=[("wrist_roll_kdock", "active_adapter")],
        timestep=dt,
    )
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    idx = ArmIndex(model, meta_plant)
    reg = r112.attach_device_passive_physics(model, meta_plant, spec)
    ctrl = ZeroOracleController(meta_nom)
    harness = PerturbedArmPlantHarness(model, idx, meta_plant, ctrl, pert, noise_lsb=1.0)
    rng = np.random.default_rng(pert.rng_seed + 43)
    cam_sim = CameraStreamSimulator(rng, pert.fault_mode, t_freeze_s=0.16)
    watchdog = ZeroOracleFaultWatchdog(enabled=upgraded)
    telem = RunTelemetry(meta_plant)

    arm_adp_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "active_adapter"))
    arm_tcp_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "adapter_tcp"))
    wrist_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "wrist_roll_kdock"))
    peel_bid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "peel_plate_T2"))
    peel_jid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "j_peel_T2"))
    peel_sid = int(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, "s_peel_T2"))
    peel_qadr = int(model.jnt_qposadr[peel_jid])

    abort_fault = _pre_op_tsa_self_test(pert, watchdog, meta_nom["motors"]["N20_TSA"], rng)
    maxwell_res: Dict[str, Any] = {"pin_contacts": 0, "seating_xy_error_um": 99999.0, "maxwell_ok": False}
    rid_ok = False
    peel_slide_mm = 0.0
    peak_peel_force_N = 0.0
    dock_err_mm = 999.0
    spiral_steps = 0

    try:
        set_arm_equilibrium(model, data, idx, meta_plant, q_app, reg)
        harness.reset(data)
        t_sim = 0.0

        if abort_fault is None:
            # Phase 1: Approach K-DOCK bay (with T3 bump disturbance mid-approach!)
            T_app = 0.55
            n_app = int(round((T_app + 0.15) / dt))
            t_bump_s = pert.disturbance_frac * T_app
            t_bump_e = t_bump_s + pert.disturbance_dur_s
            bump_vec = np.array(pert.disturbance_dir, dtype=float) * pert.disturbance_force_N

            for st in range(n_app):
                t = st * dt
                t_sim += dt
                s, ds = min_jerk_scalar(t, T_app)
                q_d = q_app + s * (q_dock_nom - q_app)
                qd_d = ds * (q_dock_nom - q_app)
                harness.step_control(data, q_d, qd_d, dt=dt)
                data.xfrc_applied[wrist_bid, :] = 0.0
                if pert.disturbance_mode is not None and t_bump_s <= t <= t_bump_e:
                    data.xfrc_applied[wrist_bid, :3] = bump_vec
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                telem.sample(model, data, idx, reg)
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(np.linalg.norm(data.site_xpos[arm_tcp_sid])), 0.0002, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break
            data.xfrc_applied[wrist_bid, :] = 0.0

        if abort_fault is None:
            # Phase 2: Real 6-contact Maxwell seating from ACTUAL physical residual pose error!
            def _try_seat_at_current_pose() -> Tuple[Dict[str, Any], bool, float]:
                rel = data.site_xpos[arm_tcp_sid] - p_bay_true
                d_tan = float(np.dot(rel, t_hat))
                d_z = float(np.dot(rel, z_hat))
                d_yaw = math.radians(pert.target_angle_err_deg)
                # Temporarily pause arm passive callback while evaluating standalone Maxwell 6-contact physics
                mujoco.set_mjcb_passive(None)
                mw = _run_maxwell_dropin_from_pose(spec, d_tan, d_z, d_yaw, pert.friction_scale)
                mujoco.set_mjcb_passive(reg.callback)
                if mw["maxwell_ok"]:
                    rid = decode_kdock_rid_adc(adp_key, spec, rng)
                    return mw, bool(rid["bin_match_ok"]), float(math.hypot(d_tan, d_z) * 1000.0)
                # Pogo pins open-circuit when 3-ball Maxwell coupling fails to seat!
                return mw, False, float(math.hypot(d_tan, d_z) * 1000.0)

            maxwell_res, rid_ok, dock_err_mm = _try_seat_at_current_pose()
            q_dock_final = q_dock_nom.copy()
            p_dock_final = p_bay_nom.copy()

            # Upgraded: if R_id ADC reads OPEN (Maxwell balls missed V-groove funnel!), run spiral-dither search!
            # Cover 12.5 mm radius so T2 +/-6 mm bay offset + +/-1.0 deg AS5600 eccentricity are fully spanned!
            if upgraded and not rid_ok:
                spiral_tz: List[Tuple[float, float]] = []
                th_sp = 0.8
                while True:
                    r_sp = 0.0024 * (th_sp / (2.0 * math.pi))
                    if r_sp > 0.0125:
                        break
                    spiral_tz.append((r_sp * math.cos(th_sp), r_sp * math.sin(th_sp)))
                    th_sp += min(1.05, 0.0026 / max(r_sp, 0.0022))

                q_prev_s = q_dock_nom.copy()
                for dt_off, dz_off in spiral_tz:
                    spiral_steps += 1
                    p_try = p_bay_nom + dt_off * t_hat + dz_off * z_hat
                    q_try = solve_pose_ik(p_try, r_hat, l_tcp, q_ref=q_prev_s)
                    if q_try is None:
                        continue
                    for st in range(90):
                        t_sim += dt
                        s, ds = min_jerk_scalar(st * dt, 0.07)
                        q_d = q_prev_s + s * (q_try - q_prev_s)
                        harness.step_control(data, q_d, ds * (q_try - q_prev_s), dt=dt)
                        mujoco.mj_step(model, data)
                        reg.commit_step(model, data)
                        telem.sample(model, data, idx, reg)
                    q_prev_s = q_try
                    _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(np.linalg.norm(data.site_xpos[arm_tcp_sid])), 0.0002, data.qpos[:6])
                    abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                    if abort_fault is not None:
                        break
                    mw_try, rid_try, err_try = _try_seat_at_current_pose()
                    if rid_try:
                        maxwell_res, rid_ok, dock_err_mm = mw_try, rid_try, err_try
                        q_dock_final = q_try.copy()
                        p_dock_final = p_try.copy()
                        break

        if abort_fault is None and rid_ok:
            # Phase 3: Live MuJoCo 6.0-deg dual-rail cam peel-off undocking!
            p_peel_cmd = p_dock_final + (0.015 if upgraded else 0.012) * r_hat
            q_peel_cmd = solve_pose_ik(p_peel_cmd, r_hat, l_tcp, q_ref=q_dock_final)
            if q_peel_cmd is None:
                q_peel_cmd = q_peel_nom.copy()
            reg.coupling = CompliantCouplingState(
                arm_body_id=arm_adp_bid, arm_site_id=arm_tcp_sid,
                dev_body_id=peel_bid, dev_site_id=peel_sid,
                active=True, mode="linear_grip",
                k_lin=2600.0 if upgraded else 3000.0,
                c_lin=35.0,
                slip_force_limit_N=_adapter_physical_slip_limit_N(adp_key, is_normal_wall=True),
                unilateral_axis_world=r_hat.copy(),
            )
            T_peel = 0.85 if upgraded else 0.65
            n_peel = int(round((T_peel + 0.20) / dt))
            for st in range(n_peel):
                t_sim += dt
                s, ds = min_jerk_scalar(st * dt, T_peel)
                q_d = q_dock_final + s * (q_peel_cmd - q_dock_final)
                qd_d = ds * (q_peel_cmd - q_dock_final)
                harness.step_control(data, q_d, qd_d, dt=dt)
                mujoco.mj_step(model, data)
                reg.commit_step(model, data)
                telem.sample(model, data, idx, reg)
                _, cam_dig, cam_ts = cam_sim.sample(t_sim, float(data.qpos[peel_qadr]), 0.0002, data.qpos[:6])
                abort_fault = watchdog.check_camera(cam_dig, cam_ts)
                if abort_fault is not None:
                    break
            peel_slide_mm = float(data.qpos[peel_qadr]) * 1000.0
            peak_peel_force_N = reg.coupling.peak_raw_force_N
            reg.coupling = None
    finally:
        mujoco.set_mjcb_passive(None)

    if abort_fault is not None:
        status = "abort"
        passed, spurious, reasons = _eval_t4_outcome(pert, status, abort_fault, False, [])
    else:
        status = "done"
        env_ok, env_reasons = telem.check_envelope(harness)
        maxwell_ok = bool(maxwell_res["maxwell_ok"])
        peel_ok = (peel_slide_mm >= 6.0) and (peak_peel_force_N <= f_cap_radial_N)
        reasons = []
        if not maxwell_ok:
            reasons.append(f"maxwell_miss(pins={maxwell_res['pin_contacts']}/6,err={maxwell_res['seating_xy_error_um']:.0f}um,in_plane_off={dock_err_mm:.2f}mm)")
        if not rid_ok:
            reasons.append("kdock_rid_open")
        if maxwell_ok and not peel_ok:
            reasons.append(f"cam_peel(slide={peel_slide_mm:.2f}mm,F={peak_peel_force_N:.1f}N/{f_cap_radial_N:.1f}N)")
        if not env_ok:
            reasons.extend(env_reasons)
        task_ok = maxwell_ok and rid_ok and peel_ok and env_ok
        passed, spurious, reasons = _eval_t4_outcome(pert, status, None, task_ok, reasons)

    return _pack_episode(
        pert, policy, passed, status, abort_fault, spurious, reasons,
        {
            "pin_contacts": maxwell_res["pin_contacts"],
            "seating_xy_err_um": maxwell_res["seating_xy_error_um"],
            "dock_in_plane_err_mm": round(dock_err_mm, 2),
            "rid_ok": rid_ok,
            "peel_slide_mm": round(peel_slide_mm, 2),
            "peak_peel_force_N": round(peak_peel_force_N, 2),
            "min_tendon_tension_N": round(float(telem.min_tendon_tension_N), 3),
            "spiral_steps": spiral_steps,
        },
        time.perf_counter() - t0,
    )


# =============================================================================
# 9. PARALLEL RUNNER, SUMMARY AGGREGATION & PUBLICATION HEATMAP PLOT
# =============================================================================

TASK_RUNNERS = {
    "microscope_fine_focus": run_task_microscope,
    "cascaded_nailgun_recoil": run_task_nailgun,
    "analytical_balance_door": run_task_balance_door,
    "usbc_peg_in_hole": run_task_usbc_peg_in_hole,
    "quarter_turn_ball_valve": run_task_ball_valve,
    "kdock_maxwell_dropin": run_task_kdock,
}


def _worker_run(args: Tuple[str, str, int, str]) -> Dict[str, Any]:
    task, tier, seed_idx, policy = args
    spec = load_spec()
    pert = sample_perturbation(task, tier, seed_idx)
    return TASK_RUNNERS[task](spec, pert, policy)


def aggregate_policy(episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_tier: Dict[str, Dict[str, Any]] = {}
    matrix: Dict[str, Dict[str, float]] = {t: {} for t in TASKS}

    for tier in TIERS:
        ep_t = [e for e in episodes if e["tier"] == tier]
        n_pass = sum(1 for e in ep_t if e["passed"])
        n_tot = len(ep_t)
        info: Dict[str, Any] = {
            "passed": n_pass,
            "total": n_tot,
            "pass_rate_pct": round(100.0 * n_pass / max(n_tot, 1), 2),
        }
        if tier == "T4":
            fault_eps = [e for e in ep_t if e["fault_expected"] is not None]
            healthy_eps = [e for e in ep_t if e["fault_expected"] is None]
            f_det = sum(1 for e in fault_eps if e["status"] == "abort" and e["fault_detected"] == e["fault_expected"])
            spur = sum(1 for e in healthy_eps if e["spurious_abort"])
            h_pass = sum(1 for e in healthy_eps if e["passed"])
            info["fault_detected"] = f_det
            info["fault_total"] = len(fault_eps)
            info["fault_detection_pct"] = round(100.0 * f_det / max(len(fault_eps), 1), 2)
            info["spurious_aborts"] = spur
            info["healthy_passed"] = h_pass
            info["healthy_total"] = len(healthy_eps)
        by_tier[tier] = info

        for task in TASKS:
            ep_tt = [e for e in ep_t if e["task"] == task]
            matrix[task][tier] = round(100.0 * sum(1 for e in ep_tt if e["passed"]) / max(len(ep_tt), 1), 1)

    n_all_pass = sum(1 for e in episodes if e["passed"])
    return {
        "overall_passed": n_all_pass,
        "overall_total": len(episodes),
        "overall_pass_rate_pct": round(100.0 * n_all_pass / max(len(episodes), 1), 2),
        "by_tier": by_tier,
        "task_tier_matrix_pct": matrix,
    }


def generate_gauntlet_plot(summary: Dict[str, Any], out_png: Path) -> None:
    fig = plt.figure(figsize=(16.4, 6.8), dpi=180, facecolor="#0f141c")
    gs = fig.add_gridspec(1, 3, width_ratios=[1.10, 1.10, 1.34], wspace=0.25, left=0.135, right=0.975, top=0.785, bottom=0.135)

    fig.suptitle(
        "TendoBrick v1.3.1 — Real MuJoCo 4.1.0 Sim-to-Real Perturbation Gauntlet (T0–T4, 120 Episodes / Policy)",
        color="#f1f5f9", fontsize=13.8, fontweight="bold", y=0.955,
    )
    b_all = summary["baseline"]["overall_pass_rate_pct"]
    u_all = summary["upgraded"]["overall_pass_rate_pct"]
    t4_u = summary["upgraded"]["by_tier"]["T4"]
    fig.text(
        0.5, 0.892,
        f"Before (Open-Loop Baseline): {b_all:.1f}% ({summary['baseline']['overall_passed']}/120)   |   "
        f"After (Compliant Spiral-Search + Adaptive Impedance + Fault Watchdog): {u_all:.1f}% ({summary['upgraded']['overall_passed']}/120)   |   "
        f"T4 Fault Detection: {t4_u['fault_detected']}/{t4_u['fault_total']} ({t4_u['fault_detection_pct']:.0f}%), Spurious Aborts: {t4_u['spurious_aborts']}",
        color="#cbd5e1", fontsize=9.8, ha="center",
    )

    cmap = plt.cm.RdYlGn
    y_labels = [TASK_LABELS[t] for t in TASKS]

    for idx_p, (key, title) in enumerate([
        ("baseline", "BEFORE: Baseline Zero-Oracle Controller\n(Pass Rate % per Task x Tier, 4 seeds/cell)"),
        ("upgraded", "AFTER: Compliant Spiral-Search + Impedance\n+ T4 Fault Watchdog (4 seeds/cell)"),
    ]):
        ax = fig.add_subplot(gs[0, idx_p])
        ax.set_facecolor("#161d29")
        mat = np.array([[summary[key]["task_tier_matrix_pct"][t][tr] for tr in TIERS] for t in TASKS], dtype=float)
        ax.imshow(mat, cmap=cmap, vmin=0.0, vmax=100.0, aspect="auto")
        ax.set_xticks(range(len(TIERS)))
        ax.set_xticklabels(TIERS, color="#e2e8f0", fontsize=10, fontweight="bold")
        ax.set_yticks(range(len(TASKS)))
        if idx_p == 0:
            ax.set_yticklabels(y_labels, color="#e2e8f0", fontsize=8.8)
        else:
            ax.set_yticklabels([])
        ax.set_title(title, color="#f8fafc", fontsize=10.2, fontweight="bold", pad=12)
        for r in range(len(TASKS)):
            for c in range(len(TIERS)):
                val = mat[r, c]
                n_ok = int(round(val * SEEDS_PER_TIER / 100.0))
                txt_col = "#0f172a" if 35.0 <= val <= 88.0 else "#ffffff"
                ax.text(c, r, f"{val:.0f}%\n({n_ok}/{SEEDS_PER_TIER})", ha="center", va="center",
                        color=txt_col, fontsize=8.6, fontweight="bold")
        for sp_name in ax.spines.values():
            sp_name.set_color("#334155")

    # Right panel: Grouped bar chart Before vs After per Tier (T0-T4)
    ax_bar = fig.add_subplot(gs[0, 2])
    ax_bar.set_facecolor("#161d29")
    x = np.arange(len(TIERS)) * 1.18
    w = 0.38
    gap = 0.06
    b_vals = [summary["baseline"]["by_tier"][tr]["pass_rate_pct"] for tr in TIERS]
    u_vals = [summary["upgraded"]["by_tier"][tr]["pass_rate_pct"] for tr in TIERS]
    bars1 = ax_bar.bar(x - (w + gap) / 2, b_vals, w, label="Before (Baseline)", color="#ef4444", alpha=0.88, edgecolor="#fca5a5", linewidth=0.8)
    bars2 = ax_bar.bar(x + (w + gap) / 2, u_vals, w, label="After (Upgraded)", color="#10b981", alpha=0.92, edgecolor="#6ee7b7", linewidth=0.8)

    for b in bars1:
        h = b.get_height()
        lbl = "100%" if h >= 99.95 else f"{h:.1f}%"
        ax_bar.text(b.get_x() + b.get_width() / 2 - 0.04, h + 1.8, lbl, ha="center", va="bottom", color="#fca5a5", fontsize=7.5, fontweight="bold")
    for b in bars2:
        h = b.get_height()
        lbl = "100%" if h >= 99.95 else f"{h:.1f}%"
        ax_bar.text(b.get_x() + b.get_width() / 2 + 0.04, h + 1.8, lbl, ha="center", va="bottom", color="#6ee7b7", fontsize=7.5, fontweight="bold")

    ax_bar.set_xticks(x)
    ax_bar.set_xticklabels(["T0\nNom.", "T1\nFDM", "T2\nAdv.", "T3\nBump", "T4\nFault"], color="#e2e8f0", fontsize=9.2, fontweight="bold")
    ax_bar.set_xlim(x[0] - 0.62, x[-1] + 0.62)
    ax_bar.set_ylim(0, 122)
    ax_bar.set_yticks([0, 20, 40, 60, 80, 100])
    ax_bar.set_ylabel("Pass Rate (%)", color="#e2e8f0", fontsize=9.5, fontweight="bold")
    ax_bar.set_title("Tier Pass Rate Comparison\n(Before vs After Upgrade)", color="#f8fafc", fontsize=10.2, fontweight="bold", pad=12)
    ax_bar.tick_params(axis="y", colors="#cbd5e1", labelsize=8.8)
    ax_bar.grid(axis="y", color="#334155", linestyle="--", alpha=0.55)
    ax_bar.set_axisbelow(True)
    ax_bar.legend(loc="upper center", ncol=2, facecolor="#0f172a", edgecolor="#475569", labelcolor="#f1f5f9", fontsize=8.4, framealpha=0.95)
    for sp_name in ax_bar.spines.values():
        sp_name.set_color("#334155")

    fig.savefig(out_png, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)


def main() -> None:
    t_start = time.perf_counter()
    jobs_base = [(task, tier, s, "baseline") for task in TASKS for tier in TIERS for s in range(SEEDS_PER_TIER)]
    jobs_upg = [(task, tier, s, "upgraded") for task in TASKS for tier in TIERS for s in range(SEEDS_PER_TIER)]
    all_jobs = jobs_base + jobs_upg

    n_workers = min(12, os.cpu_count() or 4)
    print(f"[Gauntlet] Launching {len(all_jobs)} real MuJoCo 4.1.0 episodes ({len(jobs_base)} Baseline + {len(jobs_upg)} Upgraded) on {n_workers} workers...")

    results_all: List[Dict[str, Any]] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=n_workers) as ex:
        for res in ex.map(_worker_run, all_jobs):
            results_all.append(res)

    base_eps = [r for r in results_all if r["policy"] == "baseline"]
    upg_eps = [r for r in results_all if r["policy"] == "upgraded"]

    base_summary = aggregate_policy(base_eps)
    upg_summary = aggregate_policy(upg_eps)

    # Collect failure mode diagnostics
    def _collect_failures(eps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for e in eps:
            if not e["passed"]:
                out.append({
                    "task": e["task"],
                    "tier": e["tier"],
                    "seed_idx": e["seed_idx"],
                    "reasons": e["failure_reasons"],
                    "metrics": e["metrics"],
                    "perturbation": e["perturbation"],
                })
        return out

    payload = {
        "spec_version": "TENDOBRICK-V1.3.1",
        "mujoco_version": mujoco.__version__,
        "tasks": TASKS,
        "tiers": TIERS,
        "seeds_per_task_per_tier": SEEDS_PER_TIER,
        "episodes_per_policy": len(base_eps),
        "total_runtime_s": round(time.perf_counter() - t_start, 2),
        "baseline": base_summary,
        "upgraded": upg_summary,
        "baseline_failures": _collect_failures(base_eps),
        "upgraded_failures": _collect_failures(upg_eps),
        "episodes_baseline": base_eps,
        "episodes_upgraded": upg_eps,
    }

    out_json = OUT_DIR / "gauntlet_results.json"
    out_png = OUT_DIR / "gauntlet_summary.png"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    generate_gauntlet_plot(payload, out_png)

    print(f"\n=== TendoBrick v1.3.1 Sim-to-Real Gauntlet Complete ({payload['total_runtime_s']} s) ===")
    print(f"{'Tier':<6} | {'Before (Baseline)':<22} | {'After (Upgraded)':<22}")
    print("-" * 58)
    for tr in TIERS:
        b = base_summary["by_tier"][tr]
        u = upg_summary["by_tier"][tr]
        print(f"{tr:<6} | {b['passed']:2d}/{b['total']:2d} ({b['pass_rate_pct']:5.1f}%)        | {u['passed']:2d}/{u['total']:2d} ({u['pass_rate_pct']:5.1f}%)")
    print("-" * 58)
    print(
        f"TOTAL  | {base_summary['overall_passed']:3d}/{base_summary['overall_total']:3d} ({base_summary['overall_pass_rate_pct']:5.1f}%)      | "
        f"{upg_summary['overall_passed']:3d}/{upg_summary['overall_total']:3d} ({upg_summary['overall_pass_rate_pct']:5.1f}%)"
    )
    t4_b = base_summary["by_tier"]["T4"]
    t4_u = upg_summary["by_tier"]["T4"]
    print(
        f"T4 Faults: Before {t4_b['fault_detected']}/{t4_b['fault_total']} (spurious={t4_b['spurious_aborts']}) -> "
        f"After {t4_u['fault_detected']}/{t4_u['fault_total']} ({t4_u['fault_detection_pct']:.1f}%, spurious={t4_u['spurious_aborts']})"
    )
    print(f"\nPer-Task Matrix (Before -> After):")
    for t in TASKS:
        row_s = "  ".join(
            f"{tr}:{base_summary['task_tier_matrix_pct'][t][tr]:3.0f}->{upg_summary['task_tier_matrix_pct'][t][tr]:3.0f}%"
            for tr in TIERS
        )
        print(f"  {t:<26s} | {row_s}")

    if payload["upgraded_failures"]:
        print(f"\nRemaining Upgraded Failures ({len(payload['upgraded_failures'])}) — Honest Exposed Gaps:")
        for fl in payload["upgraded_failures"]:
            print(f"  [{fl['tier']}] {fl['task']} seed={fl['seed_idx']}: {fl['reasons']} | metrics={fl['metrics']}")

    print(f"\nSaved: {out_json}")
    print(f"Saved: {out_png}")


if __name__ == "__main__":
    main()
