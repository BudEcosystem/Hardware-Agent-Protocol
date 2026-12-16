"""Coupled multiphysics thin-film / perovskite fabrication, imaging, dials, and J-V solar physics."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import hashlib
import io
import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from examples.bhms.hifi_lab.chips import CANopenStageNode, MCP23017Chip, SHT31Chip
from examples.bhms.hifi_lab.optics_fluidics import FluidicsPumpPhysics
from examples.bhms.hifi_lab.wire_instruments import InterlockFaultError

_REPO = Path(__file__).resolve().parents[3]
_SIMLAB_SRC = _REPO / "simlab" / "src"
if _SIMLAB_SRC.is_dir() and str(_SIMLAB_SRC) not in sys.path:
    sys.path.insert(0, str(_SIMLAB_SRC))

from simlab import imaging as _sim_imaging  # noqa: E402

STATION_MAP: dict[str, dict[str, Any]] = {
    "tool_dock": {
        "joints": {"base_yaw": 0.0, "shoulder_pitch": 10.0, "elbow_pitch": 20.0, "wrist_pitch": 0.0, "wrist_roll": 0.0},
        "tool": "any",
        "kind": "dock",
        "description": "Automatic magnetic/pneumatic tool-changer rack (gripper=1000 Ohm, knob_turner=3300 Ohm, button_presser=10000 Ohm).",
    },
    "n2_valve": {
        "joints": {"base_yaw": -75.0, "shoulder_pitch": 30.0, "elbow_pitch": 45.0, "wrist_pitch": -15.0, "wrist_roll": 0.0},
        "tool": "knob_turner",
        "kind": "knob",
        "range_deg": [0.0, 180.0],
        "description": "Glovebox N2 purge needle valve (0=closed, 180=max dry N2 purge driving SHT31 RH < 12%).",
    },
    "lamp_dimmer": {
        "joints": {"base_yaw": -45.0, "shoulder_pitch": 35.0, "elbow_pitch": 50.0, "wrist_pitch": -20.0, "wrist_roll": 0.0},
        "tool": "knob_turner",
        "kind": "knob",
        "range_deg": [0.0, 270.0],
        "description": "Microscope halogen/LED analog dimmer dial (optimal imaging exposure ~120-190 deg).",
    },
    "polarizer_slider": {
        "joints": {"base_yaw": -35.0, "shoulder_pitch": 40.0, "elbow_pitch": 55.0, "wrist_pitch": -25.0, "wrist_roll": 0.0},
        "tool": "button_presser",
        "kind": "button",
        "description": "Toggles microscope cross-polarizer analyzer slider for birefringent crystal grain contrast.",
    },
    "spin_dial": {
        "joints": {"base_yaw": 35.0, "shoulder_pitch": 35.0, "elbow_pitch": 50.0, "wrist_pitch": -20.0, "wrist_roll": 0.0},
        "tool": "knob_turner",
        "kind": "knob",
        "range_deg": [0.0, 270.0],
        "description": "Legacy spin-coater analog RPM dial (0..270 deg maps 1000..6000 RPM).",
    },
    "spin_start": {
        "joints": {"base_yaw": 48.0, "shoulder_pitch": 38.0, "elbow_pitch": 52.0, "wrist_pitch": -22.0, "wrist_roll": 0.0},
        "tool": "button_presser",
        "kind": "button",
        "description": "Physical START/VACUUM spin-coater cycle pushbutton.",
    },
    "nd_wheel": {
        "joints": {"base_yaw": 80.0, "shoulder_pitch": 32.0, "elbow_pitch": 48.0, "wrist_pitch": -18.0, "wrist_roll": 0.0},
        "tool": "knob_turner",
        "kind": "knob",
        "range_deg": [0.0, 180.0],
        "description": "Solar simulator manual ND irradiance wheel (~0=0.1 sun, ~90=0.5 sun, ~180=1.0 sun).",
    },
    "probe_clamp": {
        "joints": {"base_yaw": 92.0, "shoulder_pitch": 34.0, "elbow_pitch": 46.0, "wrist_pitch": -20.0, "wrist_roll": 0.0},
        "tool": "button_presser",
        "kind": "button",
        "description": "Toggles 4-point Kelvin probe contact clamp onto the active test slot.",
    },
    "wafer_transfer": {
        "joints": {"base_yaw": 12.0, "shoulder_pitch": 42.0, "elbow_pitch": 58.0, "wrist_pitch": -30.0, "wrist_roll": 0.0},
        "tool": "gripper",
        "kind": "gripper",
        "description": "Carousel-to-stage wafer pick/place zone.",
    },
}


@dataclass
class WaferState:
    slot: int
    coated: bool = False
    precursor_ratio: float = 1.0
    precursor_ul: float = 0.0
    antisolvent_ul: float = 0.0
    spin_rpm: float = 0.0
    anneal_temp_c: float = 25.0
    coating_rh_pct: float = 42.0
    laser_scribed_mj: float = 0.0
    aging_hours: float = 0.0
    grain_um: float = 0.0
    pinhole_pct: float = 100.0
    pb_i2_fraction: float = 0.0
    jsc_ma_cm2: float = 0.0
    voc_v: float = 0.0
    r_shunt_ohm: float = 250.0
    r_series_ohm: float = 4.5
    pce_pct: float = 0.0
    ff_pct: float = 0.0
    hysteresis_idx: float = 0.08
    measured_counts: int = 0
    history: list[dict[str, float]] = field(default_factory=list)


class PerovskiteFabWorld:
    """Coupled glovebox, physical knobs, spin-coater, thin-film morphology, and aging physics."""

    def __init__(
        self,
        stage: CANopenStageNode,
        sht31: SHT31Chip,
        pump: FluidicsPumpPhysics,
        *,
        z_true_um: float = 36.0,
        seed: int = 202612,
    ) -> None:
        self.stage = stage
        self.sht31 = sht31
        self.pump = pump
        self.z_true_um = z_true_um
        self.seed = seed
        self._rng = np.random.default_rng(seed)
        self._py_rng = random.Random(seed)

        # Physical knobs (suboptimal initial positions to require real arm knob manipulation!)
        self.n2_valve_deg = 25.0         # Starts mostly closed -> ~38% RH (bad for perovskite!)
        self.lamp_dimmer_deg = 45.0      # Starts quite dim -> low image exposure
        self.spin_dial_deg = 60.0        # Starts ~2111 RPM (needs adjustment to ~3800-4400 RPM)
        self.nd_wheel_deg = 0.0          # Starts at 0.1 sun (needs turning to 180 deg = 1.0 sun)
        self.polarizer_engaged = False
        self.probe_clamped = True
        self.spin_cycle_count = 0

        # Active C arm pose & tool tracking (updated synchronously on arm action completion)
        self.arm_joints: dict[str, float] = {
            "base_yaw": 0.0,
            "shoulder_pitch": 0.0,
            "elbow_pitch": 0.0,
            "wrist_pitch": 0.0,
            "wrist_roll": 0.0,
        }
        self.active_station: str = "home"
        self.docked_tool: str = "none"
        self.arm_knob_deg: float = 0.0
        self.arm_tool_actions: list[dict[str, Any]] = []
        self.knob_events: list[dict[str, Any]] = []

        # Environment & aging clock
        self.active_slot = 1
        self.aging_hours = 0.0
        self.chamber_temp_c = 24.0
        self.rh_pct = self._equilibrium_rh()
        self.reactor_temp_c = 25.0

        # Laser / optical state
        self.laser_pulses = 0
        self.laser_energy_mj = 0.0
        self.laser_blocked = 0
        self.microscope_frames = 0
        self.overhead_frames = 0
        self.objective_x = 20
        self.exposure_ms = 25.0
        self.last_sharpness = 0.0
        self.last_brightness_u8 = 0.0

        # Wafers 0..6 (Slot 0 is gold/1kOhm calibration reference standard)
        self.wafers: dict[int, WaferState] = {i: WaferState(slot=i) for i in range(7)}
        self.wafers[0].coated = True
        self.wafers[0].pce_pct = 0.0  # Calibration reference wafer

        # Precompute high-res calibration target for Slot 0
        base = _sim_imaging.make_specimen(self._rng)
        img_u8 = np.clip(base * 180.0 + 30.0, 0, 255).astype(np.uint8)
        pil = Image.fromarray(img_u8, mode="L")
        draw = ImageDraw.Draw(pil)
        cx, cy = 1024, 1024
        draw.rectangle([cx - 240, cy - 110, cx + 240, cy + 110], outline=15, width=10)
        for off in range(-180, 190, 45):
            draw.line([(cx + off, cy - 85), (cx + off, cy + 85)], fill=20, width=10)
        self._ref_specimen = np.asarray(pil, dtype=np.float32) / np.float32(255.0)

        self.sync_environment()

    def _equilibrium_rh(self) -> float:
        # 0 deg valve -> 44% RH; 140..180 deg N2 purge -> 6.5..9% RH
        frac = max(0.0, min(1.0, self.n2_valve_deg / 180.0))
        return max(5.5, 44.0 - 37.5 * (frac ** 0.85))

    def sync_environment(self) -> None:
        self.rh_pct = self._equilibrium_rh()
        self.sht31.set_environment(temp_c=self.chamber_temp_c, rh_pct=self.rh_pct)

    def spin_rpm_from_dial(self) -> float:
        return round(1000.0 + (max(0.0, min(270.0, self.spin_dial_deg)) / 270.0) * 5000.0, 1)

    def irradiance_sun_from_nd(self) -> float:
        # 0 deg -> 0.1 sun, 90 deg -> 0.5 sun, 180 deg -> 1.0 sun (smooth cosine/piecewise curve)
        deg = max(0.0, min(180.0, self.nd_wheel_deg))
        if deg <= 90.0:
            return round(0.1 + 0.4 * (deg / 90.0), 3)
        return round(0.5 + 0.5 * ((deg - 90.0) / 90.0), 3)

    def nearest_station(self, joints: dict[str, float], tol_deg: float = 5.0) -> str:
        for name, spec in STATION_MAP.items():
            ref = spec["joints"]
            if all(abs(float(joints.get(k, 999.0)) - ref[k]) <= tol_deg for k in ref):
                return name
        return "transit"

    def record_arm_action(self, action: str, arguments: dict[str, Any], outcome_data: dict[str, Any] | None = None) -> None:
        entry: dict[str, Any] = {"action": action, "arguments": dict(arguments), "station": self.active_station}
        if action in {"move_joints", "home"}:
            if outcome_data and "joints" in outcome_data:
                j = outcome_data["joints"]
            elif action == "home":
                j = {k: 0.0 for k in self.arm_joints}
            else:
                j = {k: float(arguments[k]) for k in self.arm_joints if k in arguments}
            if j:
                self.arm_joints.update(j)
                self.active_station = self.nearest_station(self.arm_joints)
            entry["station"] = self.active_station
        elif action in {"tool_mount", "tool_unmount"}:
            self.arm_knob_deg = 0.0
        elif action == "turn":
            reached = float((outcome_data or {}).get("angle_deg", arguments.get("angle_deg", 0.0)))
            delta = reached - self.arm_knob_deg
            self.arm_knob_deg = reached
            torque = float(arguments.get("torque_pct", 0.0))
            eff = 1.0 if torque >= 1.0 else max(0.3, torque)  # low torque stalls slightly
            applied = delta * eff
            st = self.active_station
            if st == "n2_valve":
                self.n2_valve_deg = max(0.0, min(180.0, self.n2_valve_deg + applied))
                self.sync_environment()
                entry["target_knob"] = "n2_valve_deg"
                entry["new_value"] = round(self.n2_valve_deg, 2)
            elif st == "lamp_dimmer":
                self.lamp_dimmer_deg = max(0.0, min(270.0, self.lamp_dimmer_deg + applied))
                entry["target_knob"] = "lamp_dimmer_deg"
                entry["new_value"] = round(self.lamp_dimmer_deg, 2)
            elif st == "spin_dial":
                self.spin_dial_deg = max(0.0, min(270.0, self.spin_dial_deg + applied))
                entry["target_knob"] = "spin_dial_deg"
                entry["new_value"] = round(self.spin_dial_deg, 2)
            elif st == "nd_wheel":
                self.nd_wheel_deg = max(0.0, min(180.0, self.nd_wheel_deg + applied))
                entry["target_knob"] = "nd_wheel_deg"
                entry["new_value"] = round(self.nd_wheel_deg, 2)
            else:
                entry["warning"] = f"turned in empty space at station={st}"
            if "target_knob" in entry:
                self.knob_events.append(entry)
        elif action == "press":
            st = self.active_station
            if st == "polarizer_slider":
                self.polarizer_engaged = not self.polarizer_engaged
                entry["toggled"] = "polarizer_engaged"
                entry["new_value"] = self.polarizer_engaged
                self.knob_events.append(entry)
            elif st == "probe_clamp":
                self.probe_clamped = not self.probe_clamped
                entry["toggled"] = "probe_clamped"
                entry["new_value"] = self.probe_clamped
                self.knob_events.append(entry)
            elif st == "spin_start":
                self.spin_cycle_count += 1
                self._coat_active_wafer()
                entry["toggled"] = "spin_start"
                entry["spin_rpm"] = self.spin_rpm_from_dial()
                self.knob_events.append(entry)
            else:
                entry["warning"] = f"pressed non-button station={st}"
        elif action == "grip":
            entry["wafer_slot"] = self.active_slot
        self.arm_tool_actions.append(entry)

    def _coat_active_wafer(self, *, anneal_temp_c: float | None = None) -> WaferState:
        w = self.wafers[self.active_slot]
        if w.slot == 0:
            return w
        rpm = self.spin_rpm_from_dial()
        t_ann = anneal_temp_c if anneal_temp_c is not None else max(60.0, self.reactor_temp_c)
        anti_ul = max(0.0, min(150.0, self.pump.dispensed_total_ul if self.pump.dispensed_total_ul > 0 else 42.0))
        w.coated = True
        w.spin_rpm = rpm
        w.anneal_temp_c = t_ann
        w.coating_rh_pct = self.rh_pct
        w.antisolvent_ul = anti_ul
        self._recompute_film_properties(w)
        return w

    def deposit_and_anneal_recipe(
        self,
        *,
        slot: int,
        precursor_ratio: float,
        precursor_ul: float,
        antisolvent_ul: float,
        anneal_temp_c: float,
    ) -> WaferState:
        self.active_slot = slot
        self.reactor_temp_c = anneal_temp_c
        w = self.wafers[slot]
        w.coated = True
        w.precursor_ratio = precursor_ratio
        w.precursor_ul = precursor_ul
        w.antisolvent_ul = antisolvent_ul
        w.spin_rpm = self.spin_rpm_from_dial()
        w.anneal_temp_c = anneal_temp_c
        w.coating_rh_pct = self.rh_pct
        self._recompute_film_properties(w)
        return w

    def _recompute_film_properties(self, w: WaferState) -> None:
        if w.slot == 0 or not w.coated:
            return
        # Sweet spot: spin_rpm ~ 4100 RPM, anneal_c ~ 102 C, antisolvent ~ 45 uL, ratio ~ 1.03, RH < 14%
        rpm_err = (w.spin_rpm - 4100.0) / 1100.0
        ann_err = (w.anneal_temp_c - 102.0) / 14.0
        anti_err = (w.antisolvent_ul - 45.0) / 18.0
        rat_err = (w.precursor_ratio - 1.03) / 0.08
        rh_excess = max(0.0, (w.coating_rh_pct - 13.0) / 10.0)

        quality = math.exp(-0.5 * (0.45 * rpm_err**2 + 0.55 * ann_err**2 + 0.35 * anti_err**2 + 0.40 * rat_err**2 + 0.85 * rh_excess**2))
        w.grain_um = round(0.45 + 2.2 * quality, 3)
        w.pinhole_pct = round(max(0.18, 12.0 * (1.0 - quality) + 1.4 * rh_excess**1.5), 3)
        # PbI2 phase segregation from over-anneal + aging + humidity
        thermal_deg = max(0.0, (w.anneal_temp_c - 114.0) * 0.015)
        age_rate = 0.0022 * (1.0 + 0.35 * w.pinhole_pct)
        w.pb_i2_fraction = round(min(0.45, thermal_deg + age_rate * w.aging_hours), 4)

        # Shunt resistance boosted significantly by laser edge isolation (optimal 6..18 mJ)
        scribe_gain = math.exp(-0.5 * ((w.laser_scribed_mj - 11.0) / 5.5) ** 2) if w.laser_scribed_mj > 0.5 else 0.0
        over_laser_damage = max(0.0, (w.laser_scribed_mj - 20.0) * 0.06)
        w.r_shunt_ohm = round(260.0 + 2100.0 * scribe_gain + 300.0 * quality, 1)
        w.r_series_ohm = round(max(1.4, 5.2 - 2.6 * quality + 0.25 * w.pinhole_pct + over_laser_damage * 4.0), 3)

        # Baseline photovoltaic figure (at 1.0 sun)
        jsc_ideal = max(6.0, (24.4 * quality + 4.0 * (1.0 - w.pinhole_pct / 20.0)) * (1.0 - 0.65 * w.pb_i2_fraction) * (1.0 - over_laser_damage))
        voc_ideal = max(0.55, 1.16 - 0.025 * w.pinhole_pct - 0.28 * w.pb_i2_fraction - 0.08 * (1.0 - quality))
        w.jsc_ma_cm2 = round(min(24.8, jsc_ideal), 3)
        w.voc_v = round(voc_ideal, 4)

    def advance_aging(self, hours: float) -> dict[str, Any]:
        self.aging_hours += hours
        for w in self.wafers.values():
            if w.coated and w.slot != 0:
                w.aging_hours += hours
                self._recompute_film_properties(w)
        return {"total_aging_hours": round(self.aging_hours, 2), "reactor_temp_c": round(self.reactor_temp_c, 2)}

    def apply_laser_scribe(self, energy_mj: float, safe_interlock: bool) -> dict[str, Any]:
        if not safe_interlock:
            self.laser_blocked += 1
            raise InterlockFaultError("MCP23017 interlock relay open: door/estop/keyswitch/leak unsafe")
        w = self.wafers[self.active_slot]
        r_before = w.r_shunt_ohm
        w.laser_scribed_mj += energy_mj
        self.laser_pulses += 1
        self.laser_energy_mj += energy_mj
        self._recompute_film_properties(w)
        return {
            "slot": w.slot,
            "energy_mj": round(energy_mj, 3),
            "total_scribed_mj": round(w.laser_scribed_mj, 3),
            "r_shunt_before_ohm": r_before,
            "r_shunt_after_ohm": w.r_shunt_ohm,
        }

    def measure_jv_sweep(self, v_start: float = -0.1, v_stop: float = 1.2, n_pts: int = 45) -> dict[str, Any]:
        w = self.wafers[self.active_slot]
        irr = self.irradiance_sun_from_nd()
        if not self.probe_clamped:
            vs = np.linspace(v_start, v_stop, n_pts)
            js = np.zeros_like(vs)
            return {
                "slot": w.slot,
                "irradiance_sun": irr,
                "probe_clamped": False,
                "pce_pct": 0.0,
                "voc_v": 0.0,
                "jsc_ma_cm2": 0.0,
                "ff_pct": 0.0,
                "csv_rows": [(float(v), 0.0) for v in vs],
            }

        vs = np.linspace(v_start, v_stop, n_pts)
        n_id = 1.45 if w.slot != 0 else 1.1
        v_th = 0.02585 * n_id
        j_ph = (w.jsc_ma_cm2 if w.coated else 0.05) * irr
        voc_eff = max(0.1, w.voc_v + v_th * math.log(max(0.05, irr)))
        j0 = (j_ph / math.expm1(voc_eff / v_th)) if w.coated else 1e-6
        rs_ohm_cm2 = w.r_series_ohm * 0.1  # 0.1 cm^2 active area normalization
        rsh_ohm_cm2 = w.r_shunt_ohm * 0.5

        rows: list[tuple[float, float]] = []
        p_max = 0.0
        for v in vs:
            # 3 Newton iterations for implicit 1-diode equation J = J_ph - J0*(exp((V+J*Rs)/Vt)-1) - (V+J*Rs)/Rsh
            j_ma = j_ph - j0 * (math.exp(min(40.0, v / v_th)) - 1.0) - (v * 1000.0) / rsh_ohm_cm2
            for _ in range(4):
                v_j = v + (j_ma / 1000.0) * rs_ohm_cm2
                exp_term = math.exp(min(38.0, v_j / v_th))
                f_val = j_ma - (j_ph - j0 * (exp_term - 1.0) - (v_j * 1000.0) / rsh_ohm_cm2)
                df_dj = 1.0 + (j0 * exp_term * (rs_ohm_cm2 / 1000.0) / v_th) + (rs_ohm_cm2 / rsh_ohm_cm2)
                j_ma -= f_val / max(1e-6, df_dj)
            j_noisy = float(j_ma + self._rng.normal(0.0, 0.03))
            rows.append((round(float(v), 4), round(j_noisy, 4)))
            if v >= 0.0 and j_noisy > 0.0:
                p_max = max(p_max, float(v) * j_noisy)

        jsc_meas = max((j for v, j in rows if abs(v) <= 0.03), default=j_ph)
        # Interpolate Voc crossing
        voc_meas = 0.0
        for (v1, j1), (v2, j2) in zip(rows, rows[1:]):
            if j1 >= 0.0 >= j2 and j1 != j2:
                voc_meas = v1 + (v2 - v1) * (j1 / (j1 - j2))
                break
        p_in = 100.0 * irr  # mW/cm^2
        pce = round(max(0.0, min(28.0, (p_max / p_in) * 100.0)), 3)
        ff = round(max(0.0, min(88.0, (p_max / max(1e-4, voc_meas * max(1e-4, jsc_meas))) * 100.0)), 2)

        w.pce_pct = pce
        w.ff_pct = ff
        w.measured_counts += 1
        w.history.append({
            "aging_hours": round(w.aging_hours, 2),
            "irradiance_sun": irr,
            "pce_pct": pce,
            "voc_v": round(voc_meas, 4),
            "jsc_ma_cm2": round(jsc_meas, 3),
            "ff_pct": ff,
        })
        return {
            "slot": w.slot,
            "irradiance_sun": irr,
            "probe_clamped": True,
            "pce_pct": pce,
            "voc_v": round(voc_meas, 4),
            "jsc_ma_cm2": round(jsc_meas, 3),
            "ff_pct": ff,
            "csv_rows": rows,
        }

    def render_microscope_png(self) -> tuple[bytes, dict[str, Any]]:
        """Render coupled thin-lens grain/pinhole perovskite PNG + telemetry."""
        x_um, y_um, z_um = self.stage.position_um()
        w = self.wafers[self.active_slot]
        if w.slot == 0:
            specimen = self._ref_specimen
        else:
            # Synthesize microstructure wafer texture reflecting grain size, pinholes, & PbI2 nuclei
            size = 2048
            gy, gx = np.mgrid[0:256, 0:256]
            rng = np.random.default_rng(self.seed + w.slot * 97)
            tile = np.full((256, 256), 0.56, dtype=np.float32)
            # Grain domains
            n_grains = max(35, min(220, int(140 / max(0.4, w.grain_um))))
            pts_x = rng.integers(0, 256, n_grains)
            pts_y = rng.integers(0, 256, n_grains)
            dist2 = (gx[..., None] - pts_x[None, None, :]) ** 2 + (gy[..., None] - pts_y[None, None, :]) ** 2
            owner = np.argmin(dist2, axis=2)
            grain_tone = rng.uniform(0.38 if self.polarizer_engaged else 0.48, 0.78 if self.polarizer_engaged else 0.66, n_grains).astype(np.float32)
            tile = grain_tone[owner]
            # Grain boundaries
            grad = (np.abs(np.diff(owner, axis=0, prepend=owner[:1, :])) > 0) | (np.abs(np.diff(owner, axis=1, prepend=owner[:, :1])) > 0)
            tile[grad] *= 0.62
            # Dark pinholes proportional to pinhole_pct
            n_holes = int(min(180, w.pinhole_pct * 8.5))
            for _ in range(n_holes):
                hx, hy = int(rng.integers(6, 250)), int(rng.integers(6, 250))
                rr = int(rng.integers(2, 5))
                mask = (gx - hx) ** 2 + (gy - hy) ** 2 <= rr**2
                tile[mask] = 0.06
            # Bright PbI2 phase-segregation specks from over-anneal / aging
            n_pbi2 = int(w.pb_i2_fraction * 240)
            for _ in range(n_pbi2):
                px, py = int(rng.integers(4, 252)), int(rng.integers(4, 252))
                mask = (gx - px) ** 2 + (gy - py) ** 2 <= 9
                tile[mask] = 0.96
            specimen = np.tile(tile, (size // 256, size // 256)).astype(np.float32)

        dz_um = z_um - self.z_true_um
        lamp_scale = max(0.08, (self.lamp_dimmer_deg / 155.0))
        eff_exp = max(1.5, min(90.0, self.exposure_ms * lamp_scale))
        expected = _sim_imaging.expected_counts(
            specimen,
            x_um=x_um * 3.0,
            y_um=y_um * 3.0,
            dz_um=dz_um,
            magnification=float(self.objective_x),
            exposure_ms=eff_exp,
        )
        counts = _sim_imaging.sample_counts(expected, self._rng)
        sharp = float(_sim_imaging.sharpness(counts))
        # Physical radiometric mapping: lamp dimmer too low yields dim/dark frame; optimal ~155 deg yields ~135 u8 mean
        gain_u8 = (counts / 3800.0) * 235.0
        rgb_u8 = np.clip(gain_u8, 0, 255).astype(np.uint8)
        if self.polarizer_engaged:
            rgb = np.stack([
                np.clip(rgb_u8 * 0.95, 0, 255).astype(np.uint8),
                np.clip(rgb_u8 * 0.85, 0, 255).astype(np.uint8),
                np.clip(rgb_u8 * 1.12, 0, 255).astype(np.uint8),
            ], axis=-1)
        else:
            rgb = np.stack([rgb_u8, np.clip(rgb_u8 * 0.94, 0, 255).astype(np.uint8), np.clip(rgb_u8 * 0.88, 0, 255).astype(np.uint8)], axis=-1)
        pil = Image.fromarray(rgb, mode="RGB")
        buf = io.BytesIO()
        pil.save(buf, format="PNG", compress_level=3)
        png = buf.getvalue()

        self.microscope_frames += 1
        self.last_sharpness = sharp
        self.last_brightness_u8 = float(np.mean(rgb_u8))
        return png, {
            "slot": w.slot,
            "width_px": 256,
            "height_px": 256,
            "sharpness": round(sharp, 2),
            "mean_brightness_u8": round(self.last_brightness_u8, 2),
            "lamp_dimmer_deg": round(self.lamp_dimmer_deg, 1),
            "polarizer_engaged": self.polarizer_engaged,
            "stage_z_um": round(z_um, 2),
        }


class OverheadCameraRenderer:
    """Renders 512x384 RGB workspace PNGs showing 4 readable rotary dials + status bar."""

    @staticmethod
    def _draw_gauge(
        draw: ImageDraw.ImageDraw,
        cx: int,
        cy: int,
        title: str,
        angle_deg: float,
        max_deg: float,
        value_label: str,
    ) -> None:
        r = 62
        # Clean white dial face with dark bezel
        draw.ellipse([cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4], fill=(40, 44, 52))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(248, 248, 250), outline=(25, 25, 30), width=2)
        # Cardinal & minor ticks (0 deg = UP clockwise)
        for deg in range(0, int(max_deg) + 1, 30):
            rad = math.radians(deg - 90.0)
            x0, y0 = cx + (r - 10) * math.cos(rad), cy + (r - 10) * math.sin(rad)
            x1, y1 = cx + (r - 2) * math.cos(rad), cy + (r - 2) * math.sin(rad)
            draw.line([(x0, y0), (x1, y1)], fill=(60, 60, 70), width=2)
        # Bright red pointer needle (OpenCV extracts hue/red mask directly!)
        rad = math.radians(angle_deg - 90.0)
        px = cx + (r - 12) * math.cos(rad)
        py = cy + (r - 12) * math.sin(rad)
        draw.line([(cx, cy), (px, py)], fill=(230, 20, 20), width=5)
        draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=(20, 20, 20))
        draw.text((cx - 56, cy - r - 20), title, fill=(235, 240, 245))
        draw.text((cx - 48, cy + r + 8), f"{angle_deg:.1f}deg ({value_label})", fill=(180, 225, 255))

    @classmethod
    def render_png(cls, world: PerovskiteFabWorld) -> tuple[bytes, dict[str, Any]]:
        img = Image.new("RGB", (512, 384), color=(24, 28, 36))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, 512, 34], fill=(16, 20, 28))
        header = (
            f"SLOT:{world.active_slot}  TOOL:{world.docked_tool}  STATION:{world.active_station}  "
            f"RH:{world.rh_pct:.1f}%  AGE:{world.aging_hours:.1f}h"
        )
        draw.text((10, 10), header, fill=(130, 240, 170))

        cls._draw_gauge(draw, 130, 122, "SPIN_DIAL [0-270]", world.spin_dial_deg, 270.0, f"{world.spin_rpm_from_dial():.0f}RPM")
        cls._draw_gauge(draw, 382, 122, "N2_VALVE [0-180]", world.n2_valve_deg, 180.0, f"RH {world.rh_pct:.0f}%")
        cls._draw_gauge(draw, 130, 290, "LAMP_DIMMER [0-270]", world.lamp_dimmer_deg, 270.0, f"{world.lamp_dimmer_deg/2.7:.0f}%")
        cls._draw_gauge(draw, 382, 290, "ND_WHEEL [0-180]", world.nd_wheel_deg, 180.0, f"{world.irradiance_sun_from_nd():.2f}sun")

        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=3)
        world.overhead_frames += 1
        return buf.getvalue(), {
            "width_px": 512,
            "height_px": 384,
            "spin_dial_deg": round(world.spin_dial_deg, 1),
            "n2_valve_deg": round(world.n2_valve_deg, 1),
            "lamp_dimmer_deg": round(world.lamp_dimmer_deg, 1),
            "nd_wheel_deg": round(world.nd_wheel_deg, 1),
            "polarizer_engaged": world.polarizer_engaged,
            "probe_clamped": world.probe_clamped,
            "active_slot": world.active_slot,
            "docked_tool": world.docked_tool,
        }


class PerovskiteScpiSmuServer:
    """Async TCP IEEE-488.2 / SCPI server supporting Kelvin resistance & J-V curve sweeps."""

    def __init__(self, world: PerovskiteFabWorld, *, host: str = "127.0.0.1", port: int = 0) -> None:
        self.world = world
        self.host = host
        self.port = port
        self.output_on = False
        self.source_volt = 1.0
        self.curr_limit_a = 0.05
        self.err_queue: collections.deque[str] = collections.deque(maxlen=16)
        self.commands_rx = 0
        self.bytes_rx = 0
        self.bytes_tx = 0
        self.scpi_errors = 0
        self._server: asyncio.AbstractServer | None = None
        self._client_tasks: set[asyncio.Task[None]] = set()

    def _track_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._client_tasks.add(task)
        task.add_done_callback(self._client_tasks.discard)

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._track_client, self.host, self.port)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def close(self) -> None:
        for task in list(self._client_tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._client_tasks.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def handle_line(self, line: str) -> str | None:
        self.commands_rx += 1
        cmd = line.strip()
        if not cmd:
            return None
        upper = cmd.upper()
        if upper == "*IDN?":
            return "BUD-INSTRUMENTS,SMU-SOLAR-2450,SN009912,2.1.0"
        if upper == "*RST":
            self.output_on = False
            self.source_volt = 1.0
            self.curr_limit_a = 0.05
            self.err_queue.clear()
            return None
        if upper == "*OPC?":
            return "1"
        if upper == "SYST:ERR?":
            return self.err_queue.popleft() if self.err_queue else '0,"No error"'
        if upper in {"OUTP?", "OUTP:STAT?"}:
            return "1" if self.output_on else "0"
        if upper.startswith("OUTP "):
            arg = upper.split(None, 1)[1]
            self.output_on = arg in {"ON", "1"}
            return None
        if upper.startswith("SOUR:VOLT "):
            self.source_volt = float(cmd.split(None, 1)[1])
            return None
        if upper.startswith("SOUR:CURR:LIM "):
            self.curr_limit_a = float(cmd.split(None, 1)[1])
            return None
        if upper in {"MEAS:RES?", "SENS:RES?"}:
            w = self.world.wafers[self.world.active_slot]
            r = 1000.0 if w.slot == 0 else w.r_shunt_ohm
            return f"{r:.4f}"
        if upper.startswith("SENS:JV:SWEEP?"):
            parts = cmd.split(None, 1)[1].split(",") if " " in cmd else ["-0.1", "1.2", "45"]
            v0, v1, n_pts = float(parts[0]), float(parts[1]), int(float(parts[2]))
            res = self.world.measure_jv_sweep(v0, v1, max(10, min(100, n_pts)))
            pts = ";".join(f"{v:.4f},{j:.4f}" for v, j in res["csv_rows"])
            return (
                f"SLOT={res['slot']}|IRR={res['irradiance_sun']}|CLAMP={int(res['probe_clamped'])}|"
                f"PCE={res['pce_pct']}|VOC={res['voc_v']}|JSC={res['jsc_ma_cm2']}|FF={res['ff_pct']}|{pts}"
            )
        self.scpi_errors += 1
        self.err_queue.append('-113,"Undefined header"')
        return None

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                self.bytes_rx += len(raw)
                reply = self.handle_line(raw.decode("ascii", errors="replace"))
                if reply is not None:
                    wire = (reply + "\n").encode("ascii")
                    writer.write(wire)
                    await writer.drain()
                    self.bytes_tx += len(wire)
        except Exception:
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
