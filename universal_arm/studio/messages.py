"""Shared immutable Studio messages for TendoBrick v1.3.1 Universal Arm."""

from __future__ import annotations

import dataclasses
from mujoco.studio import messages

SCENARIO_MODES: tuple[str, ...] = (
    "idle_home",
    "microscope_focus",
    "nailgun_recoil",
    "kdock_swap",
    "estop_hold",
)

ADAPTER_IDS: tuple[str, ...] = (
    "T1",
    "T2",
    "T3",
    "T4",
    "T5",
)

ADAPTER_LABELS: dict[str, str] = {
    "T1": "T1: Soft Fin-Ray Gripper (5-50 N)",
    "T2": "T2: 3-Jaw ER Rotary / Micro-Focus",
    "T3": "T3: Tactile Impedance Stylus (0.2-35 N)",
    "T4": "T4: Wrench V-Cradle + Preloaded Recoil",
    "T5": "T5: 20 mL Syringe-Vacuum Picker",
}


@dataclasses.dataclass(frozen=True)
class TendoBrickCmdEvent(messages.Event):
  """UI -> sim: discrete or continuous operator control command."""

  mode: str = "idle_home"
  j1: float = 0.0
  j2: float = 52.0
  j3: float = -76.0
  j4: float = -18.0
  j5: float = 0.0
  j6: float = 0.0
  tsa_force_n: float = 15.0
  active_adapter: str = "T1"
  estop_pressed: bool = False
  rearm_clicked: bool = False
  trigger_recoil_pulse: bool = False


@dataclasses.dataclass(frozen=True)
class TendoBrickStateSnapshot(messages.Snapshot):
  """sim -> UI: latest-wins live TendoBrick v1.3.1 telemetry snapshot."""

  joint_deg: tuple[float, float, float, float, float, float] = (
      0.0,
      48.0,
      -88.0,
      -22.0,
      0.0,
      0.0,
  )
  tcp_mm: tuple[float, float, float] = (280.0, 0.0, 215.0)
  vm_motor_v: float = 11.8
  bus_current_a: float = 0.35
  tsa_force_n: float = 15.0
  j6_focus_nm: float = 0.0
  estop_latched: bool = False
  mode: str = "idle_home"
  active_adapter: str = "T1"
  sim_time: float = 0.0
  recoil_disp_mm: float = 0.0
  power_w: float = 4.13
