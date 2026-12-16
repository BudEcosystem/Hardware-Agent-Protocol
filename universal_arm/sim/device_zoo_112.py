#!/usr/bin/env python3
"""
TendoBrick v1.3.1 Universal Manipulation Device Zoo (112 Real-World Physical Devices)
====================================================================================

Single-source-of-truth typed catalog of 112 genuinely distinct real-world physical
devices spanning 7 industries & settings, ready to instantiate as real MuJoCo 4.1.0
rigid-body mechanisms inside the TendoBrick v1.3.1 500 mm workspace.

Grounded directly in:
    /home/bud/Desktop/bud/hms/universal_arm/spec/architecture.json

TendoBrick v1.3.1 Coordinate & Workspace Convention:
    - World floor: z = 0.000 m
    - Rotating Ø190 mm carousel deck: z_carousel = 0.060 m (outer radius = 0.095 m)
    - Shoulder origin (J2): (0.000, 0.000, 0.175) m (z_shoulder_rel = 0.115 m)
    - Link pitch spans: L1 = 0.205 m, L2 = 0.205 m, L3 = 0.090 m -> R_reach = 0.500 m
    - K-DOCK master flange outer radius: 0.037 m -> table clearance z >= 0.060 m
    - J1 azimuth limits: ±170 deg; J2/J3/J4/J5 limits: ±110 deg; J6 local roll: ±180 deg

TendoBrick v1.3.1 Primitives & Universal K-DOCK Adapters:
    - Primitives: P1_MUSCLE_POD, P2_TSA_BOOSTER, P3_JOINT_CONDYLE,
                  P4_LINK_BONE, P5_KDOCK_COUPLER, P6_CONTROLLER_CORE
    - Adapters:
        T1 -> T1_SOFT_GRIPPER_TRIGGER     (Pinch/enveloping soft gripper, 5-50 N TSA)
        T2 -> T2_COMPLIANT_ROTARY_DRIVER  (TSA 3-jaw ER collet, local J6 sub-50 nm focus)
        T3 -> T3_TACTILE_STYLUS_PUSHER    (Dual-regime 0.2-35 N impedance stylus/pusher)
        T4 -> T4_HIGH_TORQUE_WRENCH_JAW   (Sagittal wrenching, Whitney RCC, recoil cradle)
        T5 -> T5_UNIVERSAL_BLANK_MOUNT    (₹55 blank plate & 20 mL syringe-vacuum picker)

Domain Breakdown (Total = 112 devices):
    1. scientific_lab        : 22 devices (incl. all 6 optical microscope mechanisms)
    2. cascaded_tools        : 12 devices (multi-stage tool-in-hand operating another machine)
    3. home_appliances       : 20 devices
    4. industrial_workshop   : 20 devices
    5. medical_assistive     : 12 devices
    6. office_electronics    : 14 devices
    7. agriculture_utility   : 12 devices
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

# =============================================================================
# TENDOBRICK v1.3.1 WORKSPACE & SPECIFICATION CONSTANTS
# =============================================================================

SHOULDER_ORIGIN_M: Tuple[float, float, float] = (0.0, 0.0, 0.175)
ARM_REACH_M: float = 0.500  # L1 (0.205) + L2 (0.205) + L3 (0.090)
CAROUSEL_RADIUS_M: float = 0.095
KDOCK_RADIUS_M: float = 0.037
MIN_FLOOR_CLEARANCE_Z_M: float = 0.055

PRIMITIVE_IDS: Tuple[str, ...] = (
    "P1_MUSCLE_POD",
    "P2_TSA_BOOSTER",
    "P3_JOINT_CONDYLE",
    "P4_LINK_BONE",
    "P5_KDOCK_COUPLER",
    "P6_CONTROLLER_CORE",
)

ADAPTER_CATALOG: Dict[str, str] = {
    "T1": "T1_SOFT_GRIPPER_TRIGGER",
    "T2": "T2_COMPLIANT_ROTARY_DRIVER",
    "T3": "T3_TACTILE_STYLUS_PUSHER",
    "T4": "T4_HIGH_TORQUE_WRENCH_JAW",
    "T5": "T5_UNIVERSAL_BLANK_MOUNT",
}

EXPECTED_DOMAIN_COUNTS: Dict[str, int] = {
    "scientific_lab": 22,
    "cascaded_tools": 12,
    "home_appliances": 20,
    "industrial_workshop": 20,
    "medical_assistive": 12,
    "office_electronics": 14,
    "agriculture_utility": 12,
}

VALID_MECHANISM_TYPES: Tuple[str, ...] = (
    "rotary_smooth",
    "rotary_fine_optical",
    "rotary_detent",
    "linear_slide",
    "lever_hinge",
    "push_button",
    "push_and_turn",
    "peg_in_hole",
    "pinch_pull_latch",
    "suction_pick_place",
    "cascaded_recoil",
    "cascaded_driver",
    "cascaded_pipette",
    "cascaded_wrench",
    "cascaded_probe",
    "cascaded_syringe",
)

ROTARY_MECHANISM_TYPES: Tuple[str, ...] = (
    "rotary_smooth",
    "rotary_fine_optical",
    "rotary_detent",
    "lever_hinge",
    "push_and_turn",
    "cascaded_wrench",
)

VALID_ARM_TIERS: Tuple[str, ...] = (
    "6_DOF_UNIVERSAL_DESKTOP",
    "2X_PARALLEL_INDUSTRIAL_3KG",
)


# =============================================================================
# TYPED DEVICE SPECIFICATION DATACLASS
# =============================================================================


@dataclass(frozen=True)
class DeviceSpec:
    """
    Physical specification for a single MuJoCo 4.1.0 rigid-body mechanism
    operated by TendoBrick v1.3.1.

    Units:
        - Rotary mechanisms (`setpoint_unit == "rad"`):
            `target_setpoint`, `tolerance`, `joint_range` in rad;
            `joint_damping` in N*m*s/rad;
            `coulomb_friction`, `breakaway_force_or_torque`, `detent_torque_nm` in N*m;
            `stiffness` in N*m/rad.
        - Linear mechanisms (`setpoint_unit == "m"`):
            `target_setpoint`, `tolerance`, `joint_range` in m;
            `joint_damping` in N*s/m;
            `coulomb_friction`, `breakaway_force_or_torque` in N;
            `stiffness` in N/m.
    """

    device_id: str
    name: str
    domain: str
    mechanism_type: str
    required_adapter: str  # "T1" | "T2" | "T3" | "T4" | "T5"
    target_pos_xyz_m: Tuple[float, float, float]
    joint_damping: float
    coulomb_friction: float
    stiffness: float
    detent_torque_nm: float
    breakaway_force_or_torque: float
    load_mass_kg: float
    target_setpoint: float
    secondary_setpoint: Optional[float]
    tolerance: float
    max_safe_contact_force_n: float
    recoil_impulse_n_ms: Optional[Tuple[float, float]]
    description: str
    human_equivalent_action: str
    # MuJoCo 4.1.0 instantiation & TendoBrick execution metadata
    setpoint_unit: str = "rad"  # "rad" or "m"
    secondary_unit: Optional[str] = None
    joint_axis: Tuple[float, float, float] = (1.0, 0.0, 0.0)
    joint_range: Tuple[float, float] = (-3.141593, 3.141593)
    detent_count: int = 0
    nominal_actuation_force_n: float = 2.0
    arm_tier: str = "6_DOF_UNIVERSAL_DESKTOP"
    adapter_composition: str = ""
    geom_type: str = "cylinder"  # "cylinder" | "box" | "capsule" | "sphere"
    geom_size_m: Tuple[float, float, float] = (0.018, 0.018, 0.018)
    stage_params: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to a plain JSON-serializable dictionary."""
        d = asdict(self)
        d["target_pos_xyz_m"] = list(self.target_pos_xyz_m)
        d["joint_axis"] = list(self.joint_axis)
        d["joint_range"] = list(self.joint_range)
        d["geom_size_m"] = list(self.geom_size_m)
        if self.recoil_impulse_n_ms is not None:
            d["recoil_impulse_n_ms"] = list(self.recoil_impulse_n_ms)
        return d

    @property
    def adapter_full_id(self) -> str:
        return ADAPTER_CATALOG[self.required_adapter]

    @property
    def shoulder_distance_m(self) -> float:
        dx = self.target_pos_xyz_m[0] - SHOULDER_ORIGIN_M[0]
        dy = self.target_pos_xyz_m[1] - SHOULDER_ORIGIN_M[1]
        dz = self.target_pos_xyz_m[2] - SHOULDER_ORIGIN_M[2]
        return math.sqrt(dx * dx + dy * dy + dz * dz)


def _deg(angle_deg: float) -> float:
    return round(math.radians(angle_deg), 6)


# =============================================================================
# 1. SCIENTIFIC LAB (22 DEVICES)
# =============================================================================

SCIENTIFIC_LAB_DEVICES: List[DeviceSpec] = [
    # --- All 6 Optical Microscope Mechanisms (Mandatory Exact IDs) ---
    DeviceSpec(
        device_id="sci_microscope_coarse_focus",
        name="Optical Microscope Coarse Focus Knob",
        domain="scientific_lab",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.340, -0.060, 0.175),
        joint_damping=0.008,
        coulomb_friction=0.075,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.095,
        load_mass_kg=0.120,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(1.2),
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "Coaxial Ø36 mm knurled coarse rack-and-pinion focus knob (12 mm/rev Z travel) "
            "with slip-clutch torque limiter on upright compound microscope."
        ),
        human_equivalent_action=(
            "Grasp outer coarse knob with thumb and index finger and rotate smoothly 90 deg "
            "to bring specimen plane into rough focal capture range."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=2.5,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.018, 0.012, 0.018),
        stage_params={"optical_pitch_m_per_rev": 12.0e-3, "target_optical_z_m": 3.0e-3},
    ),
    DeviceSpec(
        device_id="sci_microscope_fine_focus",
        name="Optical Microscope Fine Focus Knob (200 um/rev, <0.5 um Z)",
        domain="scientific_lab",
        mechanism_type="rotary_fine_optical",
        required_adapter="T2",
        target_pos_xyz_m=(0.355, -0.045, 0.175),
        joint_damping=0.003,
        coulomb_friction=0.038,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.045,
        load_mass_kg=0.045,
        target_setpoint=_deg(90.0),  # 50.0 um optical Z step
        secondary_setpoint=0.157080,  # 5.0 um monotonic anti-backlash pre-approach overshoot
        tolerance=0.015700,  # 0.4997 um optical Z (< 0.5 um spec on 200 um/rev knob)
        max_safe_contact_force_n=5.0,
        recoil_impulse_n_ms=None,
        description=(
            "Planetary-reduced inner Ø22 mm fine focus knob (200 um/rev optical Z pitch; "
            "0.0157 rad = 0.4997 um < 0.5 um DOF ceiling). Operated with zero-Bowden local L3 J6 "
            "(48.83 nm/step AS5600) and zero-insertion-force TSA 3-jaw drawbar collet."
        ),
        human_equivalent_action=(
            "Feather inner fine-focus vernier knob monotonically to lock a 40x/0.65 NA "
            "specimen within ±0.5 um optical depth of field without disturbing stage alignment."
        ),
        setpoint_unit="rad",
        secondary_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=1.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.011, 0.010, 0.011),
        stage_params={
            "optical_pitch_m_per_rev": 200.0e-6,
            "target_optical_z_m": 50.0e-6,
            "optical_z_tolerance_m": 0.5e-6,
            "monotonic_overshoot_m": 5.0e-6,
            "j6_as5600_z_step_nm": 48.83,
        },
    ),
    DeviceSpec(
        device_id="sci_microscope_xy_stage_x",
        name="Optical Microscope Coaxial Mechanical Stage X-Knob",
        domain="scientific_lab",
        mechanism_type="rotary_fine_optical",
        required_adapter="T2",
        target_pos_xyz_m=(0.330, 0.065, 0.140),
        joint_damping=0.0025,
        coulomb_friction=0.025,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.032,
        load_mass_kg=0.085,
        target_setpoint=_deg(60.0),
        secondary_setpoint=None,
        tolerance=0.004200,  # ~10 um X specimen positioning at 15 mm/rev
        max_safe_contact_force_n=5.0,
        recoil_impulse_n_ms=None,
        description=(
            "Upper coaxial knurled drop-down stage X-axis rack-and-pinion knob (15 mm/rev) "
            "translating glass slide holder across optical field of view."
        ),
        human_equivalent_action=(
            "Rotate upper drop-down mechanical stage knob smoothly to pan slide 2.5 mm "
            "along X and center a target cell within ±10 um."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=1.2,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.009, 0.011, 0.009),
        stage_params={"stage_pitch_m_per_rev": 15.0e-3, "target_stage_x_m": 2.5e-3},
    ),
    DeviceSpec(
        device_id="sci_microscope_xy_stage_y",
        name="Optical Microscope Coaxial Mechanical Stage Y-Knob",
        domain="scientific_lab",
        mechanism_type="rotary_fine_optical",
        required_adapter="T2",
        target_pos_xyz_m=(0.330, 0.065, 0.115),
        joint_damping=0.0028,
        coulomb_friction=0.028,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.036,
        load_mass_kg=0.095,
        target_setpoint=_deg(48.0),
        secondary_setpoint=None,
        tolerance=0.004200,  # ~10 um Y specimen positioning at 15 mm/rev
        max_safe_contact_force_n=5.0,
        recoil_impulse_n_ms=None,
        description=(
            "Lower coaxial knurled drop-down stage Y-axis knob (15 mm/rev) translating "
            "slide carriage orthogonally beneath objective lens."
        ),
        human_equivalent_action=(
            "Rotate lower drop-down stage knob smoothly to pan slide 2.0 mm along Y "
            "for multi-tile brightfield microscopy scanning."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=1.2,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.011, 0.010, 0.011),
        stage_params={"stage_pitch_m_per_rev": 15.0e-3, "target_stage_y_m": 2.0e-3},
    ),
    DeviceSpec(
        device_id="sci_microscope_objective_turret",
        name="Optical Microscope 4-Position Objective Nosepiece Turret",
        domain="scientific_lab",
        mechanism_type="rotary_detent",
        required_adapter="T1",
        target_pos_xyz_m=(0.340, 0.000, 0.255),
        joint_damping=0.012,
        coulomb_friction=0.040,
        stiffness=0.0,
        detent_torque_nm=0.140,
        breakaway_force_or_torque=0.180,
        load_mass_kg=0.220,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(1.8),
        max_safe_contact_force_n=6.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø72 mm rubber-knurled revolving quadruple nosepiece with spring-loaded steel "
            "ball detents at 90 deg intervals (4x, 10x, 40x, 100x objectives)."
        ),
        human_equivalent_action=(
            "Grip the knurled nosepiece collar (never the objective barrels) and rotate "
            "90 deg until the spring ball clicks crisply into the next magnification detent."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        detent_count=4,
        nominal_actuation_force_n=3.0,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.036, 0.012, 0.036),
    ),
    DeviceSpec(
        device_id="sci_microscope_illumination_dimmer",
        name="Optical Microscope LED Illumination Dimmer Knob",
        domain="scientific_lab",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.310, -0.090, 0.095),
        joint_damping=0.0015,
        coulomb_friction=0.012,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.018,
        load_mass_kg=0.015,
        target_setpoint=_deg(120.0),
        secondary_setpoint=None,
        tolerance=_deg(2.0),
        max_safe_contact_force_n=5.0,
        recoil_impulse_n_ms=None,
        description=(
            "Base-mounted 270 deg smooth rotary PWM rheostat controlling Köhler "
            "transmitted LED lamp intensity."
        ),
        human_equivalent_action=(
            "Twist base dimmer knob smoothly to set brightfield camera exposure level "
            "without clipping specimen highlights."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(270.0)),
        nominal_actuation_force_n=0.9,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.009, 0.008, 0.009),
    ),
    # --- Remaining 16 Scientific Lab Devices ---
    DeviceSpec(
        device_id="sci_centrifuge_lid_latch",
        name="Benchtop Microcentrifuge Lid Release Latch",
        domain="scientific_lab",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.320, 0.140, 0.180),
        joint_damping=8.0,
        coulomb_friction=4.5,
        stiffness=420.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=12.0,
        load_mass_kg=0.320,
        target_setpoint=0.012,  # 12 mm latch depress/release stroke
        secondary_setpoint=_deg(70.0),  # 70 deg gas-damped lid lift
        tolerance=0.0015,
        max_safe_contact_force_n=25.0,
        recoil_impulse_n_ms=None,
        description=(
            "Front safety interlock squeeze-latch and gas-spring assisted polycarbonate "
            "rotor lid on 24-place benchtop microcentrifuge."
        ),
        human_equivalent_action=(
            "Squeeze front release catch 12 mm to disengage solenoid-cleared striker "
            "and lift centrifuge cover open 70 deg."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.018),
        nominal_actuation_force_n=12.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.012, 0.025, 0.010),
    ),
    DeviceSpec(
        device_id="sci_centrifuge_rpm_dial",
        name="Benchtop Centrifuge Digital RPM Encoder Dial",
        domain="scientific_lab",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.305, 0.160, 0.130),
        joint_damping=0.002,
        coulomb_friction=0.015,
        stiffness=0.0,
        detent_torque_nm=0.025,
        breakaway_force_or_torque=0.035,
        load_mass_kg=0.022,
        target_setpoint=_deg(90.0),  # 6 detents on 24-detent encoder
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=10.0,
        recoil_impulse_n_ms=None,
        description=(
            "24-detent optical/mechanical front-panel speed selector dial setting "
            "rotor RCF/RPM in 100 RPM increments."
        ),
        human_equivalent_action=(
            "Rotate knurled centrifuge speed dial 6 clicks clockwise to dial in target spin RPM."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        detent_count=24,
        nominal_actuation_force_n=1.8,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.014, 0.010, 0.014),
    ),
    DeviceSpec(
        device_id="sci_pcr_thermocycler_cam_lid",
        name="PCR Thermocycler Heated-Lid Over-Center Cam Lever",
        domain="scientific_lab",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.340, -0.150, 0.210),
        joint_damping=0.08,
        coulomb_friction=0.35,
        stiffness=0.25,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.85,
        load_mass_kg=0.380,
        target_setpoint=_deg(80.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "Heated compression-platen cam handle clamping 96-well PCR plate seal against "
            "evaporation during 95 C denaturation cycles."
        ),
        human_equivalent_action=(
            "Grasp heated-lid cam bar and pull smoothly through 80 deg over-center travel "
            "to release/lock PCR block lid."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(95.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.015, 0.055, 0.012),
    ),
    DeviceSpec(
        device_id="sci_analytical_balance_draft_shield",
        name="Analytical Balance Sliding Glass Draft Shield (<3 N Fragile)",
        domain="scientific_lab",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.310, 0.110, 0.220),
        joint_damping=1.8,
        coulomb_friction=0.35,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.55,
        load_mass_kg=0.140,
        target_setpoint=0.120,  # 120 mm low-shock slide open
        secondary_setpoint=None,
        tolerance=0.0015,
        max_safe_contact_force_n=2.8,  # Strictly < 3.0 N fragile glass impact limit!
        recoil_impulse_n_ms=None,
        description=(
            "Tempered 2 mm glass side draft-shield door on 0.1 mg analytical microbalance "
            "riding on low-friction PTFE runners with strict <3 N shock limit to avoid load-cell overload."
        ),
        human_equivalent_action=(
            "Pinch glass door tab lightly and glide it open 120 mm smoothly without bumping "
            "end stops or vibrating the weighing pan."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.145),
        nominal_actuation_force_n=0.9,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.006, 0.014, 0.040),
    ),
    DeviceSpec(
        device_id="sci_magnetic_stirrer_temp_knob",
        name="Magnetic Stirrer Hotplate Temperature Control Knob",
        domain="scientific_lab",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.290, -0.170, 0.110),
        joint_damping=0.005,
        coulomb_friction=0.038,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.055,
        load_mass_kg=0.025,
        target_setpoint=_deg(135.0),
        secondary_setpoint=None,
        tolerance=_deg(2.0),
        max_safe_contact_force_n=12.0,
        recoil_impulse_n_ms=None,
        description=(
            "Analog rotary potentiometer dial on ceramic-top magnetic hotplate stirrer "
            "spanning ambient to 380 C."
        ),
        human_equivalent_action=(
            "Turn heat dial 135 deg clockwise to establish steady 150 C heating setpoint."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(270.0)),
        nominal_actuation_force_n=2.2,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.015, 0.011, 0.015),
    ),
    DeviceSpec(
        device_id="sci_oscilloscope_timebase_knob",
        name="Digital Oscilloscope Horizontal Timebase Knob",
        domain="scientific_lab",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.350, 0.090, 0.215),
        joint_damping=0.0022,
        coulomb_friction=0.016,
        stiffness=0.0,
        detent_torque_nm=0.030,
        breakaway_force_or_torque=0.042,
        load_mass_kg=0.018,
        target_setpoint=_deg(54.0),  # 3 detents on 20-detent encoder (1 ms -> 100 us/div)
        secondary_setpoint=None,
        tolerance=_deg(2.5),
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "20-detent horizontal SEC/DIV rotary encoder knob on bench digital storage oscilloscope "
            "selecting 1-2-5 decade sweep rates."
        ),
        human_equivalent_action=(
            "Click timebase encoder 3 detents clockwise to zoom in on a 100 us/div trigger edge."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        detent_count=20,
        nominal_actuation_force_n=1.5,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.012, 0.009, 0.012),
    ),
    DeviceSpec(
        device_id="sci_oscilloscope_probe_button",
        name="Oscilloscope Front-Panel Channel / Auto-Set Button",
        domain="scientific_lab",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.350, 0.130, 0.230),
        joint_damping=1.4,
        coulomb_friction=0.25,
        stiffness=750.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.80,
        load_mass_kg=0.004,
        target_setpoint=0.0020,  # 2.0 mm silicone dome travel
        secondary_setpoint=None,
        tolerance=0.0003,
        max_safe_contact_force_n=6.0,
        recoil_impulse_n_ms=None,
        description=(
            "Backlit silicone elastomer tactile pushbutton enabling probe attenuation "
            "or single-shot capture on oscilloscope front bezel."
        ),
        human_equivalent_action=(
            "Press front-panel silicone key 2.0 mm until tactile snap registers trigger capture."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.0030),
        nominal_actuation_force_n=1.8,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.004, 0.007, 0.005),
    ),
    DeviceSpec(
        device_id="sci_bench_psu_vernier_dial",
        name="Bench PSU 10-Turn Precision Vernier Voltage Dial",
        domain="scientific_lab",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.335, -0.115, 0.165),
        joint_damping=0.0020,
        coulomb_friction=0.018,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.025,
        load_mass_kg=0.030,
        target_setpoint=_deg(144.0),  # 0.40 turn = +1.20 V on 30 V / 10-turn rail
        secondary_setpoint=None,
        tolerance=_deg(0.5),  # ±4 mV precision trim
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "Helical 10-turn wirewound precision potentiometer with counting vernier dial "
            "on linear lab DC power supply."
        ),
        human_equivalent_action=(
            "Turn 10-turn counting dial smoothly 144 deg ±0.5 deg to trim rail voltage to 11.800 V."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=1.2,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.012, 0.012, 0.012),
        stage_params={"volts_per_rev": 3.0},
    ),
    DeviceSpec(
        device_id="sci_fume_hood_sash_handle",
        name="Laboratory Fume Hood Counterweighted Sash Handle",
        domain="scientific_lab",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.360, 0.000, 0.150),
        joint_damping=12.0,
        coulomb_friction=6.5,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=9.5,
        load_mass_kg=0.450,  # residual unbalanced mass of counterweighted safety glass
        target_setpoint=0.180,  # 180 mm vertical sash lift to working height
        secondary_setpoint=None,
        tolerance=0.0030,
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "Stainless airfoil handle bar on cable-counterweighted laminated glass "
            "chemical fume hood vertical sash."
        ),
        human_equivalent_action=(
            "Grasp sash handle bar and raise vertically 180 mm to the marked 0.5 m/s face-velocity stop."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.240),
        nominal_actuation_force_n=11.0,
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.010, 0.060, 0.010),
    ),
    DeviceSpec(
        device_id="sci_syringe_pump_clamp",
        name="Precision Syringe Pump Barrel Retaining Clamp",
        domain="scientific_lab",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.285, 0.150, 0.135),
        joint_damping=4.0,
        coulomb_friction=2.2,
        stiffness=380.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=8.5,
        load_mass_kg=0.065,
        target_setpoint=0.018,  # 18 mm spring-loaded pull-up
        secondary_setpoint=_deg(90.0),  # 90 deg swing to clear syringe V-block
        tolerance=0.0015,
        max_safe_contact_force_n=18.0,
        recoil_impulse_n_ms=None,
        description=(
            "Spring-loaded vertical pull-and-twist aluminum barrel clamp securing "
            "1-60 mL glass or plastic syringes in a microfluidic infusion pump."
        ),
        human_equivalent_action=(
            "Pull knurled spring clamp upward 18 mm and rotate 90 deg to load or release syringe barrel."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.024),
        nominal_actuation_force_n=8.5,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.010, 0.016, 0.010),
    ),
    DeviceSpec(
        device_id="sci_spectrophotometer_cuvette_lid",
        name="UV-Vis Spectrophotometer Cuvette Compartment Lid",
        domain="scientific_lab",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.315, -0.140, 0.155),
        joint_damping=0.025,
        coulomb_friction=0.090,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.160,
        load_mass_kg=0.110,
        target_setpoint=_deg(75.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=10.0,
        recoil_impulse_n_ms=None,
        description=(
            "Light-tight black anodized hinged cover sealing the 10 mm quartz cuvette "
            "optical path against ambient stray light."
        ),
        human_equivalent_action=(
            "Lift molded lid lip smoothly through 75 deg to access cuvette turret for sample swap."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(95.0)),
        nominal_actuation_force_n=3.5,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.045, 0.040, 0.008),
    ),
    DeviceSpec(
        device_id="sci_ph_meter_keypad",
        name="Benchtop pH Meter Membrane Calibration Keypad",
        domain="scientific_lab",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.275, 0.120, 0.095),
        joint_damping=1.8,
        coulomb_friction=0.30,
        stiffness=1800.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.60,
        load_mass_kg=0.003,
        target_setpoint=0.0012,  # 1.2 mm sealed polyester membrane dome snap
        secondary_setpoint=None,
        tolerance=0.00025,
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "IP54 splash-proof sealed polyester membrane tactile dome key initiating "
            "3-point buffer calibration on benchtop pH/mV meter."
        ),
        human_equivalent_action=(
            "Press CAL membrane pad firmly with fingertip (2.6 N) until crisp dome click triggers read."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0020),
        nominal_actuation_force_n=2.6,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.008, 0.008, 0.002),
    ),
    DeviceSpec(
        device_id="sci_peristaltic_pump_latch",
        name="Peristaltic Pump Head Over-Center Occlusion Latch",
        domain="scientific_lab",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.300, -0.180, 0.175),
        joint_damping=0.05,
        coulomb_friction=0.28,
        stiffness=0.30,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.65,
        load_mass_kg=0.145,
        target_setpoint=_deg(60.0),
        secondary_setpoint=None,
        tolerance=_deg(2.5),
        max_safe_contact_force_n=20.0,
        recoil_impulse_n_ms=None,
        description=(
            "Easy-load Masterflex-style over-center occlusion lever compressing silicone "
            "peristaltic tubing against 3-roller stainless rotor."
        ),
        human_equivalent_action=(
            "Flip top cam handle 60 deg over-center to clamp tubing into pump head occlusion bed."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(75.0)),
        nominal_actuation_force_n=12.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.012, 0.045, 0.010),
    ),
    DeviceSpec(
        device_id="sci_incubator_magnetic_door",
        name="Lab Incubator Magnetic Gasket Door Pull",
        domain="scientific_lab",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.350, 0.175, 0.220),
        joint_damping=0.18,
        coulomb_friction=0.45,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.25,
        load_mass_kg=0.650,
        target_setpoint=_deg(45.0),
        secondary_setpoint=14.0,  # 14 N perimeter magnetic seal breakaway pull
        tolerance=_deg(3.0),
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "Insulated benchtop microbiology incubator outer door sealed by a flexible "
            "magnetic perimeter gasket (~14 N breakaway force)."
        ),
        human_equivalent_action=(
            "Hook door handle and pull smoothly past 14 N magnetic seal breakaway "
            "to swing door open 45 deg."
        ),
        setpoint_unit="rad",
        secondary_unit="N",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(95.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.015, 0.020, 0.060),
    ),
    DeviceSpec(
        device_id="sci_vacuum_needle_valve",
        name="Vacuum Manifold Fine-Pitch Needle Bleed Valve",
        domain="scientific_lab",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.325, -0.020, 0.245),
        joint_damping=0.008,
        coulomb_friction=0.110,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.160,
        load_mass_kg=0.055,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(1.0),
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "316SS PTFE-packed tapered needle metering valve venting a vacuum desiccator "
            "or Schlenk line without disturbing powders."
        ),
        human_equivalent_action=(
            "Crack knurled needle-valve stem precisely 90 deg ±1 deg to bleed chamber slowly to atmosphere."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=4.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.014, 0.014, 0.014),
    ),
    DeviceSpec(
        device_id="sci_gas_cylinder_regulator_thandle",
        name="Gas Cylinder Pressure Regulator T-Handle",
        domain="scientific_lab",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.310, 0.020, 0.280),
        joint_damping=0.035,
        coulomb_friction=0.350,
        stiffness=0.450,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.650,
        load_mass_kg=0.130,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(2.0),
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "Dual-stage brass nitrogen/argon regulator compression-spring T-bar adjusting "
            "delivery outlet pressure against main diaphragm spring."
        ),
        human_equivalent_action=(
            "Engage regulator T-bar and turn clockwise 90 deg against spring preload "
            "to dial outlet gauge pressure to 2.0 bar."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=12.0,
        adapter_composition="T4",
        geom_type="capsule",
        geom_size_m=(0.007, 0.045, 0.007),
    ),
]


# =============================================================================
# 2. CASCADED TOOLS (12 DEVICES — MULTI-STAGE TOOL-IN-HAND)
# =============================================================================

CASCADED_TOOLS_DEVICES: List[DeviceSpec] = [
    DeviceSpec(
        device_id="cas_nail_gun_into_machine_frame",
        name="Cordless Framing/Finish Nail Gun Driving Nail Into Machine Frame",
        domain="cascaded_tools",
        mechanism_type="cascaded_recoil",
        required_adapter="T4",
        target_pos_xyz_m=(0.350, 0.000, 0.175),
        joint_damping=50.0,  # T4 Industrial silicone shear damper c_c = 50 N*s/m
        coulomb_friction=6.0,
        stiffness=1000.0,  # T4 Industrial preloaded dual springs k_c = 1,000 N/m
        detent_torque_nm=0.0,
        breakaway_force_or_torque=35.0,  # 35 N safety-nose interlock preload
        load_mass_kg=1.500,  # 1.5 kg nail gun
        target_setpoint=0.032,  # 32 mm finish nail driven flush into workpiece
        secondary_setpoint=0.015,  # 15 mm TSA floating-sheath trigger pull at 35 N
        tolerance=0.0010,  # ±1.0 mm flush head verification
        max_safe_contact_force_n=65.0,  # Preloaded buffer cuts 314.16 N -> ~54.9 N peak!
        recoil_impulse_n_ms=(314.16, 3.0),  # 0.60 N*s half-sine: 314.16 N peak / 3.0 ms
        description=(
            "Cascaded 3-stage fastening: 1.5 kg cordless nail gun mounted in T4 Industrial "
            "Preloaded Recoil Cartridge (F_pre=40 N > 35 N nose press), depress 35 N safety nose "
            "interlock on machine frame, pull 35 N floating-sheath TSA trigger (0 N slide disturbance), "
            "absorb 314.16 N / 3 ms recoil impulse, and verify 32 mm nail driven flush."
        ),
        human_equivalent_action=(
            "Firmly press heavy nail gun nose against target machine frame to clear safety interlock, "
            "squeeze trigger, brace against sharp kickback, and verify nail head sits flush."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.040),
        nominal_actuation_force_n=35.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T4+TSA",
        geom_type="box",
        geom_size_m=(0.090, 0.035, 0.085),
        stage_params={
            "nose_interlock_force_n": 35.0,
            "nose_interlock_stroke_m": 0.006,
            "tsa_trigger_force_n": 35.0,
            "tsa_trigger_stroke_m": 0.015,
            "nail_drive_depth_m": 0.032,
            "recoil_impulse_ns": 0.60,
            "recoil_preload_n": 40.0,
        },
    ),
    DeviceSpec(
        device_id="cas_cordless_drill_drive_screw",
        name="Cordless Drill/Driver Driving M4 Screw Flush Into Machine Panel",
        domain="cascaded_tools",
        mechanism_type="cascaded_driver",
        required_adapter="T4",
        target_pos_xyz_m=(0.340, 0.085, 0.185),
        joint_damping=18.0,
        coulomb_friction=4.0,
        stiffness=250.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=12.0,  # 12 N axial feed force preventing bit cam-out
        load_mass_kg=1.100,  # 1.1 kg cordless driver
        target_setpoint=0.0080,  # 8.0 mm M4 screw driven flush into machine panel
        secondary_setpoint=0.0100,  # 10.0 mm TSA variable-speed trigger pull at 18 N
        tolerance=0.0005,
        max_safe_contact_force_n=40.0,
        recoil_impulse_n_ms=None,
        description=(
            "1.1 kg brushless cordless driver in T4 cradle + floating-sheath TSA trigger: "
            "apply steady 12 N axial feed to seat Phillips/hex bit while pulling 18 N trigger "
            "to drive M4x8 mm machine screw flush into tapped aluminum panel."
        ),
        human_equivalent_action=(
            "Hold cordless driver coaxial with M4 screw, push steadily at 12 N to prevent cam-out, "
            "feather trigger until screw head seats flush and clutch clicks."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.014),
        nominal_actuation_force_n=18.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T4+TSA",
        geom_type="box",
        geom_size_m=(0.075, 0.030, 0.070),
        stage_params={
            "axial_feed_force_n": 12.0,
            "tsa_trigger_force_n": 18.0,
            "screw_pitch_m": 0.0007,
            "screw_depth_m": 0.008,
            "clutch_torque_nm": 1.8,
        },
    ),
    DeviceSpec(
        device_id="cas_micropipette_aspirate_dispense",
        name="P200 Air-Displacement Micropipette Aspirate & 96-Well Dispense",
        domain="cascaded_tools",
        mechanism_type="cascaded_pipette",
        required_adapter="T1",
        target_pos_xyz_m=(0.300, -0.080, 0.210),
        joint_damping=12.0,
        coulomb_friction=1.2,
        stiffness=800.0,  # 8 N at 10 mm 1st stop
        detent_torque_nm=0.0,
        breakaway_force_or_torque=8.0,  # 1st stop aspirate threshold
        load_mass_kg=0.095,
        target_setpoint=0.0100,  # 10 mm 1st stop aspirate (8 N)
        secondary_setpoint=0.0140,  # 14 mm 2nd blowout stop (18 N) into 96-well plate
        tolerance=0.00025,
        max_safe_contact_force_n=25.0,
        recoil_impulse_n_ms=None,
        description=(
            "P200 micropipette clamped in T1 V-grooves with piggyback T3+TSA thumb plunger: "
            "depress to 8 N first stop, submerge tip & release smoothly to aspirate 200 uL, "
            "translate to 96-well plate, and drive to 18 N blowout stop for complete dispense."
        ),
        human_equivalent_action=(
            "Hold micropipette vertically, press plunger to 8 N first stop, draw 200 uL reagent, "
            "move over target microplate well, and press through 18 N second stop to blow out."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.016),
        nominal_actuation_force_n=18.0,
        adapter_composition="T1+T3+TSA",
        geom_type="cylinder",
        geom_size_m=(0.012, 0.095, 0.012),
        stage_params={
            "first_stop_force_n": 8.0,
            "first_stop_stroke_m": 0.010,
            "blowout_stop_force_n": 18.0,
            "blowout_stop_stroke_m": 0.014,
            "target_volume_ul": 200.0,
            "well_transfer_dx_m": 0.045,
        },
    ),
    DeviceSpec(
        device_id="cas_adjustable_wrench_hex_nut",
        name="Adjustable Wrench Tightening 14 mm Hex Nut on Pump Flange",
        domain="cascaded_tools",
        mechanism_type="cascaded_wrench",
        required_adapter="T4",
        target_pos_xyz_m=(0.270, 0.040, 0.165),
        joint_damping=0.15,
        coulomb_friction=1.20,
        stiffness=0.80,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.60,  # 1.6 N*m quarter-turn tightening torque
        load_mass_kg=0.240,
        target_setpoint=_deg(90.0),  # quarter-turn flange nut torque
        secondary_setpoint=1.60,  # 1.6 N*m seating torque target
        tolerance=_deg(3.0),
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "200 mm adjustable wrench clamped in T4 sagittal wrench jaw engaging a 14 mm AF "
            "stainless hex nut on a process pump flange and applying 1.6 N*m quarter-turn torque "
            "via J2/J3 sagittal lever amplification."
        ),
        human_equivalent_action=(
            "Seat adjustable wrench flats squarely onto 14 mm flange nut and pull handle "
            "through a smooth 90 deg arc to 1.6 N*m seated tightness."
        ),
        setpoint_unit="rad",
        secondary_unit="N*m",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(110.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T4",
        geom_type="box",
        geom_size_m=(0.095, 0.014, 0.008),
        stage_params={"wrench_lever_arm_m": 0.18, "hex_af_m": 0.014, "target_torque_nm": 1.60},
    ),
    DeviceSpec(
        device_id="cas_multimeter_probe_pcb",
        name="P75 Multimeter Spring Probe on 1.5 mm PCB Test Pad (<0.4 mm Slip)",
        domain="cascaded_tools",
        mechanism_type="cascaded_probe",
        required_adapter="T3",
        target_pos_xyz_m=(0.315, 0.060, 0.095),
        joint_damping=1.5,
        coulomb_friction=0.18,
        stiffness=800.0,  # T3 Stage-A + P75 internal spring
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.50,  # 1.5 N controlled contact force
        load_mass_kg=0.045,
        target_setpoint=0.0019,  # 1.9 mm compliant spring compression -> 1.5 N
        secondary_setpoint=1.50,  # 1.5 N regulated electrical contact dwell force
        tolerance=0.0004,  # < 0.4 mm lateral slip tolerance on 1.5 mm pad!
        max_safe_contact_force_n=3.0,
        recoil_impulse_n_ms=None,
        description=(
            "Gold-plated P75 spring test probe on T3 dual-regime impedance stylus landing "
            "on a Ø1.5 mm live PCB test pad at regulated 1.5 N contact force with <0.4 mm slip "
            "to prevent shorting adjacent SMD nets."
        ),
        human_equivalent_action=(
            "Rest probe tip gently on 1.5 mm PCB test pad at ~1.5 N steady pressure for 0.5 s "
            "voltage acquisition without skidding onto neighboring pins."
        ),
        setpoint_unit="m",
        secondary_unit="N",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0040),
        nominal_actuation_force_n=1.5,
        adapter_composition="T3",
        geom_type="capsule",
        geom_size_m=(0.003, 0.040, 0.003),
        stage_params={
            "pad_diameter_m": 0.0015,
            "contact_force_n": 1.5,
            "max_lateral_slip_m": 0.0004,
            "dwell_time_s": 0.5,
        },
    ),
    DeviceSpec(
        device_id="cas_medical_syringe_vial_inject",
        name="T5 Medical Syringe Module Piercing Vial Septum & Dispensing",
        domain="cascaded_tools",
        mechanism_type="cascaded_syringe",
        required_adapter="T5",
        target_pos_xyz_m=(0.305, 0.115, 0.185),
        joint_damping=14.0,  # fluid viscous resistance through 21G needle
        coulomb_friction=3.5,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=9.0,  # 9 N butyl-rubber septum puncture peak
        load_mass_kg=0.085,
        target_setpoint=0.0250,  # 25 mm controlled TSA plunger dispense stroke
        secondary_setpoint=0.0120,  # 12 mm vertical septum-piercing needle insertion
        tolerance=0.0005,
        max_safe_contact_force_n=20.0,
        recoil_impulse_n_ms=None,
        description=(
            "20 mL medical syringe mounted on T5 universal plate driven by P2_TSA_BOOSTER: "
            "pierce sealed glass vial butyl septum vertically (9 N peak), then actuate TSA "
            "at regulated 12 N plunger thrust for metered reagent injection."
        ),
        human_equivalent_action=(
            "Push syringe needle straight through vial rubber septum (9 N), stabilize barrel, "
            "and depress plunger smoothly at 12 N to dispense target liquid volume."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.035),
        nominal_actuation_force_n=12.0,
        adapter_composition="T5+TSA",
        geom_type="cylinder",
        geom_size_m=(0.011, 0.055, 0.011),
        stage_params={
            "septum_pierce_force_n": 9.0,
            "septum_pierce_depth_m": 0.012,
            "plunger_dispense_force_n": 12.0,
            "plunger_stroke_m": 0.025,
        },
    ),
    DeviceSpec(
        device_id="cas_soldering_iron_pcb_joint",
        name="Thermal Soldering Wand Touching 2 mm PCB Pad (0.8 N Controlled Dwell)",
        domain="cascaded_tools",
        mechanism_type="cascaded_probe",
        required_adapter="T4",
        target_pos_xyz_m=(0.320, -0.055, 0.100),
        joint_damping=1.8,
        coulomb_friction=0.15,
        stiffness=600.0,  # Whitney RCC compliant Z contact
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.80,  # 0.8 N gentle thermal bridge contact
        load_mass_kg=0.140,  # 140 g compact USB-C soldering wand (<400 g Desktop T4 cradle)
        target_setpoint=0.0013,  # 1.3 mm compliant Z touch -> 0.8 N
        secondary_setpoint=2.0,  # 2.0 s controlled thermal wetting dwell
        tolerance=0.0004,
        max_safe_contact_force_n=2.0,  # Zero excessive force: prevents lifting copper PCB pad!
        recoil_impulse_n_ms=None,
        description=(
            "140 g compact soldering wand clamped in T4 light-tool V-cradle with RCC unlocked: "
            "land chisel tip on Ø2.0 mm PCB pad at delicate 0.8 N contact force for a 2.0 s "
            "reflow dwell without exceeding 2.0 N copper-pad peel limit."
        ),
        human_equivalent_action=(
            "Touch hot iron tip lightly against PCB pad and component lead at ~0.8 N for 2 s "
            "to wet solder fillet cleanly without gouging FR4 laminate."
        ),
        setpoint_unit="m",
        secondary_unit="s",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0035),
        nominal_actuation_force_n=0.8,
        adapter_composition="T4",
        geom_type="capsule",
        geom_size_m=(0.008, 0.075, 0.008),
        stage_params={"pad_diameter_m": 0.002, "contact_force_n": 0.8, "thermal_dwell_s": 2.0},
    ),
    DeviceSpec(
        device_id="cas_vernier_caliper_measure_part",
        name="Digital Vernier Caliper Measuring Machined Block (2.0 N Jaw Contact)",
        domain="cascaded_tools",
        mechanism_type="cascaded_probe",
        required_adapter="T1",
        target_pos_xyz_m=(0.295, 0.015, 0.120),
        joint_damping=2.5,
        coulomb_friction=0.80,
        stiffness=1200.0,  # contact stiffness against machined steel gauge block
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.00,  # 2.0 N controlled measuring force
        load_mass_kg=0.165,
        target_setpoint=0.0250,  # 25.0 mm sliding jaw closure onto gauge block
        secondary_setpoint=2.00,  # 2.0 N regulated contact force (prevents jaw flex)
        tolerance=0.0002,
        max_safe_contact_force_n=4.5,
        recoil_impulse_n_ms=None,
        description=(
            "150 mm stainless digital caliper held in T1 with thumb-roller actuated by piggyback T3: "
            "close sliding jaw smoothly onto a 25.00 mm machined block at repeatable 2.0 N force "
            "to eliminate Abbe-error jaw deflection."
        ),
        human_equivalent_action=(
            "Support caliper beam squarely on workpiece and roll thumb wheel until external jaws "
            "kiss block faces at a consistent ~2 N measuring pressure."
        ),
        setpoint_unit="m",
        secondary_unit="N",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, 0.050),
        nominal_actuation_force_n=2.0,
        adapter_composition="T1+T3",
        geom_type="box",
        geom_size_m=(0.012, 0.075, 0.006),
        stage_params={"jaw_contact_force_n": 2.0, "target_part_width_m": 0.025},
    ),
    DeviceSpec(
        device_id="cas_trigger_spray_bottle_clean",
        name="Trigger Spray Bottle Aim & Dual-Cycle 24 N Atomizer Pull",
        domain="cascaded_tools",
        mechanism_type="cascaded_pipette",
        required_adapter="T1",
        target_pos_xyz_m=(0.290, -0.110, 0.215),
        joint_damping=18.0,  # liquid atomizer jet viscosity
        coulomb_friction=4.0,
        stiffness=1200.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=24.0,  # 24 N finger trigger squeeze
        load_mass_kg=0.380,
        target_setpoint=0.0180,  # 18 mm full atomizer pump stroke
        secondary_setpoint=2.0,  # 2 complete spray-and-prime cycles
        tolerance=0.0015,
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "300 mL benchtop IPA cleaning spray bottle grasped by T1 neck wrap with piggyback "
            "T3+TSA trigger hook: orient nozzle toward optical bench target and execute 2 full "
            "18 mm / 24 N misting pulls."
        ),
        human_equivalent_action=(
            "Grip spray bottle neck, aim nozzle at work surface, and squeeze trigger completely "
            "twice (24 N each pull) to mist cleaner evenly."
        ),
        setpoint_unit="m",
        secondary_unit="cycles",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.022),
        nominal_actuation_force_n=24.0,
        adapter_composition="T1+T3+TSA",
        geom_type="cylinder",
        geom_size_m=(0.032, 0.080, 0.032),
        stage_params={"trigger_force_n": 24.0, "trigger_stroke_m": 0.018, "cycles": 2.0},
    ),
    DeviceSpec(
        device_id="cas_torque_screwdriver_trimpot",
        name="Precision Screwdriver Calibrating Recessed PCB Trimpot (42.5 ± 0.5 deg)",
        domain="cascaded_tools",
        mechanism_type="cascaded_driver",
        required_adapter="T2",
        target_pos_xyz_m=(0.330, 0.030, 0.115),
        joint_damping=0.0015,
        coulomb_friction=0.012,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.018,
        load_mass_kg=0.055,
        target_setpoint=_deg(42.5),  # 42.5 deg exact calibration rotation
        secondary_setpoint=0.0040,  # 4 mm axial thread-lead float seating into recessed slot
        tolerance=_deg(0.5),  # ±0.5 deg precision trim!
        max_safe_contact_force_n=3.5,
        recoil_impulse_n_ms=None,
        description=(
            "Insulated precision flat-blade trimmer bit in T2 magnetic hex chuck using 4 mm "
            "axial float: seat gently into recessed machine-PCB trimpot slot and rotate "
            "42.5 deg ± 0.5 deg via local zero-Bowden J6."
        ),
        human_equivalent_action=(
            "Engage miniature screwdriver blade gently in recessed PCB trimpot and dial exactly "
            "42.5 deg (±0.5 deg) to zero sensor bridge offset."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(135.0), _deg(135.0)),
        nominal_actuation_force_n=1.2,
        adapter_composition="T2",
        geom_type="cylinder",
        geom_size_m=(0.004, 0.045, 0.004),
        stage_params={"target_angle_deg": 42.5, "angle_tolerance_deg": 0.5, "axial_seat_force_n": 1.2},
    ),
    DeviceSpec(
        device_id="cas_heat_gun_shrink_tubing",
        name="Compact Heat Wand Shrinking Cable Harness Tubing (40 mm Standoff Sweep)",
        domain="cascaded_tools",
        mechanism_type="cascaded_driver",
        required_adapter="T4",
        target_pos_xyz_m=(0.310, 0.135, 0.165),
        joint_damping=2.0,
        coulomb_friction=0.50,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=4.50,  # rocker power switch actuation
        load_mass_kg=0.340,  # compact 340 g SMD/craft heat wand (<400 g Desktop T4 cradle)
        target_setpoint=0.080,  # 80 mm uniform lateral sweep over sleeve
        secondary_setpoint=0.040,  # 40 mm constant standoff height above harness
        tolerance=0.0030,
        max_safe_contact_force_n=12.0,
        recoil_impulse_n_ms=None,
        description=(
            "340 g compact hot-air wand secured in T4 V-cradle: flip power rocker switch (4.5 N) "
            "via piggyback T3, then sweep nozzle 80 mm at steady 20 mm/s keeping exact 40 mm "
            "standoff above cable-harness polyolefin shrink tubing."
        ),
        human_equivalent_action=(
            "Thumb power rocker switch ON and sweep heat wand steadily 40 mm above cable harness "
            "so tubing shrinks evenly without scorching wire jackets."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, 0.110),
        nominal_actuation_force_n=4.5,
        adapter_composition="T4+T3",
        geom_type="capsule",
        geom_size_m=(0.018, 0.070, 0.018),
        stage_params={
            "rocker_switch_force_n": 4.5,
            "standoff_height_m": 0.040,
            "sweep_length_m": 0.080,
            "sweep_speed_m_s": 0.020,
        },
    ),
    DeviceSpec(
        device_id="cas_staple_gun_fasten_tag",
        name="Heavy-Duty Staple Tacker Fastening Asset Tag (15 N Nose + 36 N Fire + Recoil)",
        domain="cascaded_tools",
        mechanism_type="cascaded_recoil",
        required_adapter="T4",
        target_pos_xyz_m=(0.335, -0.090, 0.165),
        joint_damping=40.0,
        coulomb_friction=5.0,
        stiffness=1000.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=36.0,  # 36 N mainspring trigger release peak
        load_mass_kg=0.850,
        target_setpoint=0.0100,  # 10 mm T50 staple driven flush through asset tag
        secondary_setpoint=0.0150,  # 15 mm TSA trigger squeeze stroke
        tolerance=0.0010,
        max_safe_contact_force_n=55.0,
        recoil_impulse_n_ms=(145.0, 4.0),  # 0.37 N*s spring-striker snap recoil
        description=(
            "All-steel heavy staple tacker in T4 Industrial Recoil Cradle + TSA trigger: "
            "preload nose 15 N onto wooden shipping crate tag, squeeze 36 N trigger lever, "
            "and damp 145 N / 4 ms striker recoil impulse so crown seats flush."
        ),
        human_equivalent_action=(
            "Press staple gun nose firmly at 15 N onto tag, pull heavy 36 N handle through "
            "spring release point, and hold flat through recoil snap."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.020),
        nominal_actuation_force_n=36.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T4+TSA",
        geom_type="box",
        geom_size_m=(0.075, 0.020, 0.055),
        stage_params={
            "nose_press_force_n": 15.0,
            "tsa_trigger_force_n": 36.0,
            "staple_leg_depth_m": 0.010,
            "recoil_impulse_ns": 0.37,
        },
    ),
]


# =============================================================================
# 3. HOME APPLIANCES (20 DEVICES)
# =============================================================================

HOME_APPLIANCES_DEVICES: List[DeviceSpec] = [
    DeviceSpec(
        device_id="home_gas_stove_push_turn_knob",
        name="Gas Stove Safety Push-and-Turn Burner Knob",
        domain="home_appliances",
        mechanism_type="push_and_turn",
        required_adapter="T2",
        target_pos_xyz_m=(0.330, -0.040, 0.130),
        joint_damping=0.012,
        coulomb_friction=0.065,
        stiffness=0.0,
        detent_torque_nm=0.060,
        breakaway_force_or_torque=0.140,
        load_mass_kg=0.045,
        target_setpoint=_deg(90.0),  # 90 deg to HIGH ignition flame
        secondary_setpoint=0.0060,  # 6 mm axial safety unlock push (~9 N)
        tolerance=_deg(3.0),
        max_safe_contact_force_n=18.0,
        recoil_impulse_n_ms=None,
        description=(
            "Child-safe spring-interlocked gas cooktop burner valve requiring 6 mm axial "
            "push before rotating 90 deg counterclockwise past piezo igniter click."
        ),
        human_equivalent_action=(
            "Push stove knob inward 6 mm against spring interlock and turn 90 deg to HIGH flame."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(240.0)),
        detent_count=2,
        nominal_actuation_force_n=9.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.022, 0.014, 0.022),
    ),
    DeviceSpec(
        device_id="home_induction_capacitive_touch",
        name="Induction Cooktop Capacitive Glass Touch Control (0.4 N < 1.5 N)",
        domain="home_appliances",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.300, 0.045, 0.080),
        joint_damping=0.8,
        coulomb_friction=0.05,
        stiffness=800.0,  # T3 Stage-A soft compliance 0.80 N/mm
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.40,  # 0.4 N gentle capacitive glass touch!
        load_mass_kg=0.004,
        target_setpoint=0.0005,  # 0.5 mm conductive dome kiss = 0.40 N
        secondary_setpoint=None,
        tolerance=0.0002,
        max_safe_contact_force_n=1.5,  # Strictly < 1.5 N ceramic-glass fragile limit!
        recoil_impulse_n_ms=None,
        description=(
            "Schott Ceran glass-ceramic capacitive touch zone operated via T3 2N7000-grounded "
            "Shore-30A conductive stylus dome at regulated 0.4 N contact force (<1.5 N ceiling)."
        ),
        human_equivalent_action=(
            "Rest fingertip lightly (~0.4 N) on induction '+' glass icon until power level increments."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0015),
        nominal_actuation_force_n=0.4,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.012, 0.012, 0.002),
    ),
    DeviceSpec(
        device_id="home_microwave_latch_button",
        name="Microwave Oven Mechanical Door-Release Latch Button",
        domain="home_appliances",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.345, 0.125, 0.160),
        joint_damping=6.0,
        coulomb_friction=3.0,
        stiffness=1100.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=15.0,
        load_mass_kg=0.055,
        target_setpoint=0.0120,  # 12 mm push bar travel lifting twin door hooks
        secondary_setpoint=None,
        tolerance=0.0015,
        max_safe_contact_force_n=28.0,
        recoil_impulse_n_ms=None,
        description=(
            "Spring-loaded mechanical push-bar lifting dual interlock door hooks and "
            "popping open a countertop microwave oven door."
        ),
        human_equivalent_action=(
            "Press lower-right release button firmly inward 12 mm (15 N) until door pops ajar."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.016),
        nominal_actuation_force_n=15.0,
        adapter_composition="T3+TSA",
        geom_type="box",
        geom_size_m=(0.010, 0.022, 0.014),
    ),
    DeviceSpec(
        device_id="home_washing_machine_dial",
        name="Washing Machine 12-Detent Program Selector Dial",
        domain="home_appliances",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.340, -0.105, 0.215),
        joint_damping=0.008,
        coulomb_friction=0.030,
        stiffness=0.0,
        detent_torque_nm=0.075,
        breakaway_force_or_torque=0.105,
        load_mass_kg=0.048,
        target_setpoint=_deg(90.0),  # 3 detents (30 deg/program)
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø48 mm front-load washer 12-position rotary program selector with crisp "
            "30 deg spring-cam detents (Cotton, Quick 30, Delicates, Spin)."
        ),
        human_equivalent_action=(
            "Turn central program knob 3 clicks clockwise to select Quick-Wash cycle."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        detent_count=12,
        nominal_actuation_force_n=4.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.024, 0.014, 0.024),
    ),
    DeviceSpec(
        device_id="home_fridge_magnetic_door",
        name="Refrigerator Magnetic Vacuum-Seal Door Pull",
        domain="home_appliances",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.310, 0.165, 0.245),
        joint_damping=0.45,
        coulomb_friction=0.60,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.80,  # High magnetic + partial-vacuum gasket seal torque
        load_mass_kg=1.800,
        target_setpoint=_deg(50.0),
        secondary_setpoint=32.0,  # 32 N gasket seal breakaway pull force
        tolerance=_deg(4.0),
        max_safe_contact_force_n=55.0,
        recoil_impulse_n_ms=None,
        description=(
            "Heavy insulated refrigerator door with continuous magnetic PVC gasket "
            "requiring ~32 N initial breakaway tension before swinging freely on pivots."
        ),
        human_equivalent_action=(
            "Hook refrigerator handle firmly and pull through 32 N magnetic gasket seal "
            "to swing door open 50 deg."
        ),
        setpoint_unit="rad",
        secondary_unit="N",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(100.0)),
        nominal_actuation_force_n=32.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.012, 0.075, 0.012),
    ),
    DeviceSpec(
        device_id="home_espresso_portafilter_bayonet",
        name="Espresso Machine 58 mm Portafilter Bayonet Lock",
        domain="home_appliances",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.285, -0.030, 0.210),
        joint_damping=0.12,
        coulomb_friction=0.85,
        stiffness=1.80,  # Silicone grouphead gasket compression ramp
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.20,
        load_mass_kg=0.460,
        target_setpoint=_deg(45.0),  # 45 deg bayonet lock sweep
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=40.0,
        recoil_impulse_n_ms=None,
        description=(
            "58 mm brass dual-ear espresso portafilter rotating 45 deg into cast grouphead "
            "bayonet cams against a 9-bar elastomeric silicone brew gasket."
        ),
        human_equivalent_action=(
            "Seat portafilter ears in grouphead slots and sweep handle 45 deg right to lock tight."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(60.0)),
        nominal_actuation_force_n=16.0,
        adapter_composition="T4",
        geom_type="capsule",
        geom_size_m=(0.014, 0.065, 0.014),
    ),
    DeviceSpec(
        device_id="home_toaster_carriage_lever",
        name="Pop-Up Toaster Spring-Loaded Bread Carriage Lever",
        domain="home_appliances",
        mechanism_type="linear_slide",
        required_adapter="T3",
        target_pos_xyz_m=(0.315, 0.105, 0.165),
        joint_damping=4.0,
        coulomb_friction=1.5,
        stiffness=140.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=11.0,
        load_mass_kg=0.150,
        target_setpoint=0.065,  # 65 mm downward stroke to magnetic hold latch
        secondary_setpoint=None,
        tolerance=0.0020,
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "Vertical spring-return toast carriage tab pressed 65 mm downward until "
            "electromagnet latches bread rack in energized heating position."
        ),
        human_equivalent_action=(
            "Push toaster tab straight down 65 mm against coil spring until solenoid clicks latched."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.072),
        nominal_actuation_force_n=11.0,
        adapter_composition="T3+TSA",
        geom_type="box",
        geom_size_m=(0.016, 0.020, 0.008),
    ),
    DeviceSpec(
        device_id="home_blender_speed_dial",
        name="Countertop Kitchen Blender 6-Speed Detented Dial",
        domain="home_appliances",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.320, -0.145, 0.125),
        joint_damping=0.008,
        coulomb_friction=0.032,
        stiffness=0.0,
        detent_torque_nm=0.080,
        breakaway_force_or_torque=0.110,
        load_mass_kg=0.035,
        target_setpoint=_deg(60.0),  # 2 detents -> Speed 2
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "6-position cam-switch rotary speed selector dial (OFF, Pulse, 1-4) on "
            "countertop kitchen blender base."
        ),
        human_equivalent_action=(
            "Twist blender dial clockwise two detents from OFF to medium blending speed."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(180.0)),
        detent_count=6,
        nominal_actuation_force_n=4.2,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.020, 0.014, 0.020),
    ),
    DeviceSpec(
        device_id="home_kitchen_mixer_faucet_lever",
        name="Kitchen Sink Single-Handle 2-DOF Mixer Faucet Lever",
        domain="home_appliances",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.355, 0.045, 0.215),
        joint_damping=0.045,
        coulomb_friction=0.220,  # Ceramic disc cartridge smooth drag
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.350,
        load_mass_kg=0.160,
        target_setpoint=_deg(25.0),  # 25 deg lift for medium flow
        secondary_setpoint=_deg(30.0),  # 30 deg lateral yaw for warm mix
        tolerance=_deg(2.5),
        max_safe_contact_force_n=20.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ceramic-disc 2-DOF kitchen faucet handle lifting vertically for flow rate "
            "and swiveling left/right for hot-cold temperature proportioning."
        ),
        human_equivalent_action=(
            "Lift faucet lever 25 deg upward to start flow and swing 30 deg toward warm."
        ),
        setpoint_unit="rad",
        secondary_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(40.0)),
        nominal_actuation_force_n=5.0,
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.008, 0.050, 0.008),
    ),
    DeviceSpec(
        device_id="home_wall_light_toggle_switch",
        name="Domestic Wall Light Snap-Action Toggle Switch",
        domain="home_appliances",
        mechanism_type="lever_hinge",
        required_adapter="T3",
        target_pos_xyz_m=(0.365, -0.075, 0.270),
        joint_damping=0.005,
        coulomb_friction=0.015,
        stiffness=0.150,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.060,
        load_mass_kg=0.008,
        target_setpoint=_deg(26.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=12.0,
        recoil_impulse_n_ms=None,
        description=(
            "Standard 10 A wall-plate snap-action toggle bat switching room lighting circuit."
        ),
        human_equivalent_action=(
            "Flick toggle bat upward through 26 deg over-center snap to switch light ON."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(-_deg(30.0), _deg(30.0)),
        nominal_actuation_force_n=4.0,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.009, 0.005, 0.012),
    ),
    DeviceSpec(
        device_id="home_rotary_wall_dimmer",
        name="Wall-Mounted Rotary Push-On Lighting Dimmer Knob",
        domain="home_appliances",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.365, -0.025, 0.270),
        joint_damping=0.004,
        coulomb_friction=0.035,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.055,
        load_mass_kg=0.020,
        target_setpoint=_deg(120.0),
        secondary_setpoint=0.0030,  # 3 mm push-on click
        tolerance=_deg(2.5),
        max_safe_contact_force_n=12.0,
        recoil_impulse_n_ms=None,
        description=(
            "Wall-plate push-to-toggle / rotate-to-dim TRIAC phase-cut lighting dimmer knob."
        ),
        human_equivalent_action=(
            "Push dimmer knob 3 mm to click power ON, then rotate 120 deg to warm ambient brightness."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(270.0)),
        nominal_actuation_force_n=3.5,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.018, 0.010, 0.018),
    ),
    DeviceSpec(
        device_id="home_round_doorknob_twist_pull",
        name="Interior Passage Round Doorknob (Twist + Pull)",
        domain="home_appliances",
        mechanism_type="push_and_turn",
        required_adapter="T1",
        target_pos_xyz_m=(0.335, 0.140, 0.200),
        joint_damping=0.04,
        coulomb_friction=0.18,
        stiffness=0.55,  # Internal tubular latch torsion return spring
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.85,
        load_mass_kg=0.220,
        target_setpoint=_deg(65.0),  # 65 deg twist retracts spring latch bolt
        secondary_setpoint=0.120,  # 120 mm pull clears strike plate
        tolerance=_deg(4.0),
        max_safe_contact_force_n=28.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø55 mm brushed-steel spherical passage doorknob requiring 65 deg coaxial twist "
            "against latch spring followed by synchronized rearward door pull."
        ),
        human_equivalent_action=(
            "Wrap hand around round doorknob, twist 65 deg to retract latch bolt, and pull door open."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(80.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T1+TSA",
        geom_type="sphere",
        geom_size_m=(0.0275, 0.0275, 0.0275),
    ),
    DeviceSpec(
        device_id="home_door_lever_handle",
        name="Interior Door Spring-Return Lever Handle",
        domain="home_appliances",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.340, -0.155, 0.205),
        joint_damping=0.05,
        coulomb_friction=0.20,
        stiffness=1.10,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.15,
        load_mass_kg=0.260,
        target_setpoint=_deg(40.0),  # 40 deg depress retracts latch
        secondary_setpoint=0.120,  # 120 mm door pull
        tolerance=_deg(3.0),
        max_safe_contact_force_n=30.0,
        recoil_impulse_n_ms=None,
        description=(
            "ADA-compliant 120 mm horizontal stainless door lever handle linked to spring-loaded "
            "mortise latch spindle."
        ),
        human_equivalent_action=(
            "Press door lever downward 40 deg against return spring and pull door open smoothly."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(50.0)),
        nominal_actuation_force_n=12.0,
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.010, 0.060, 0.010),
    ),
    DeviceSpec(
        device_id="home_deadbolt_thumbturn",
        name="Entry Door Single-Cylinder Deadbolt Thumbturn",
        domain="home_appliances",
        mechanism_type="rotary_detent",
        required_adapter="T1",
        target_pos_xyz_m=(0.350, 0.080, 0.265),
        joint_damping=0.020,
        coulomb_friction=0.120,
        stiffness=0.0,
        detent_torque_nm=0.180,
        breakaway_force_or_torque=0.350,
        load_mass_kg=0.095,
        target_setpoint=_deg(90.0),  # 90 deg lock/unlock deadbolt throw
        secondary_setpoint=None,
        tolerance=_deg(3.5),
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "Interior thumbturn paddle driving a hardened 25 mm throw steel deadbolt "
            "between vertical unlocked and horizontal locked stops."
        ),
        human_equivalent_action=(
            "Pinch thumbturn blade and rotate 90 deg firmly until deadbolt seats in jamb pocket."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(95.0)),
        detent_count=2,
        nominal_actuation_force_n=9.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.012, 0.005, 0.016),
    ),
    DeviceSpec(
        device_id="home_casement_window_cam_latch",
        name="Casement Window Multi-Point Cam Handle",
        domain="home_appliances",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.355, -0.110, 0.255),
        joint_damping=0.06,
        coulomb_friction=0.38,
        stiffness=0.25,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.90,
        load_mass_kg=0.185,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(3.5),
        max_safe_contact_force_n=28.0,
        recoil_impulse_n_ms=None,
        description=(
            "Aluminum espagnolette casement window lock lever releasing compression roller "
            "cams along sash perimeter."
        ),
        human_equivalent_action=(
            "Grasp vertical window handle and swing 90 deg horizontal to unlatch sash cams."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(100.0)),
        nominal_actuation_force_n=13.0,
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.009, 0.052, 0.009),
    ),
    DeviceSpec(
        device_id="home_kitchen_drawer_pull",
        name="Soft-Close Ball-Bearing Kitchen Drawer Pull",
        domain="home_appliances",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.300, 0.000, 0.100),
        joint_damping=18.0,
        coulomb_friction=7.5,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=14.0,  # Soft-close pneumatic catch breakaway
        load_mass_kg=2.500,  # Loaded cutlery drawer riding on horizontal ball slides
        target_setpoint=0.200,  # 200 mm pull out
        secondary_setpoint=None,
        tolerance=0.0040,
        max_safe_contact_force_n=30.0,
        recoil_impulse_n_ms=None,
        description=(
            "Full-extension ball-bearing kitchen utensil drawer with soft-close return "
            "damper catch (~14 N initial breakaway, 7.5 N smooth glide)."
        ),
        human_equivalent_action=(
            "Hook bar pull and draw cabinet drawer straight out 200 mm past soft-close detent."
        ),
        setpoint_unit="m",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.250),
        nominal_actuation_force_n=14.0,
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.008, 0.065, 0.008),
    ),
    DeviceSpec(
        device_id="home_screw_top_jar_lid",
        name="Vacuum-Sealed Glass Preserve Jar Twist-Off Lid",
        domain="home_appliances",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.280, 0.095, 0.145),
        joint_damping=0.025,
        coulomb_friction=0.180,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.850,  # Vacuum plastisol-gasket seal breakaway torque
        load_mass_kg=0.065,
        target_setpoint=_deg(90.0),  # 90 deg vacuum seal break & unthread start
        secondary_setpoint=None,
        tolerance=_deg(5.0),
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø70 mm metal lug-style vacuum-sealed preserve jar lid exhibiting high initial "
            "1.85 N*m plastisol stiction breakaway before dropping to 0.18 N*m free spin."
        ),
        human_equivalent_action=(
            "Clamp jar lid tightly and apply firm 1.85 N*m counterclockwise breakaway torque "
            "until safety vacuum button pops."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(180.0)),
        nominal_actuation_force_n=18.0,
        adapter_composition="T4",
        geom_type="cylinder",
        geom_size_m=(0.035, 0.008, 0.035),
    ),
    DeviceSpec(
        device_id="home_pet_bottle_cap",
        name="Carbonated PET Beverage Bottle Tamper-Evident Cap",
        domain="home_appliances",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.295, -0.095, 0.185),
        joint_damping=0.005,
        coulomb_friction=0.060,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.650,  # HDPE tamper-band bridge shear torque
        load_mass_kg=0.005,
        target_setpoint=_deg(180.0),
        secondary_setpoint=None,
        tolerance=_deg(5.0),
        max_safe_contact_force_n=18.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø28 mm ribbed HDPE PCO-1881 screw cap with frangible tamper-evident ring "
            "requiring 0.65 N*m initial torque shear."
        ),
        human_equivalent_action=(
            "Grip bottle cap tightly and twist counterclockwise past bridge snap to unseal."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(240.0)),
        nominal_actuation_force_n=8.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.014, 0.010, 0.014),
    ),
    DeviceSpec(
        device_id="home_kettle_thermal_rocker",
        name="Electric Kettle Bimetallic Boil-Switch Rocker",
        domain="home_appliances",
        mechanism_type="lever_hinge",
        required_adapter="T3",
        target_pos_xyz_m=(0.310, 0.175, 0.115),
        joint_damping=0.006,
        coulomb_friction=0.018,
        stiffness=0.120,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.055,
        load_mass_kg=0.012,
        target_setpoint=_deg(22.0),
        secondary_setpoint=None,
        tolerance=_deg(2.5),
        max_safe_contact_force_n=12.0,
        recoil_impulse_n_ms=None,
        description=(
            "Strix-style translucent indicator boil-start rocker paddle latched by "
            "steam-triggered bimetallic disc."
        ),
        human_equivalent_action=(
            "Depress kettle handle rocker paddle 22 deg downward until boil indicator lights."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(28.0)),
        nominal_actuation_force_n=3.5,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.014, 0.010, 0.006),
    ),
    DeviceSpec(
        device_id="home_thermostat_linear_slider",
        name="Wall HVAC Thermostat Linear Temperature Slider",
        domain="home_appliances",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.355, 0.015, 0.275),
        joint_damping=1.8,
        coulomb_friction=1.20,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.80,
        load_mass_kg=0.012,
        target_setpoint=0.0320,  # 32 mm -> +4 C adjustment
        secondary_setpoint=None,
        tolerance=0.0008,  # ±0.1 C precision
        max_safe_contact_force_n=10.0,
        recoil_impulse_n_ms=None,
        description=(
            "Horizontal linear slide potentiometer lever setting room heating/cooling "
            "deadband temperature on wall-mounted thermostat."
        ),
        human_equivalent_action=(
            "Pinch thermostat tab lightly and slide 32 mm right to set target room temperature."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, 0.065),
        nominal_actuation_force_n=2.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.008, 0.008, 0.012),
    ),
]


# =============================================================================
# 4. INDUSTRIAL WORKSHOP (20 DEVICES)
# =============================================================================

INDUSTRIAL_WORKSHOP_DEVICES: List[DeviceSpec] = [
    DeviceSpec(
        device_id="ind_quarter_turn_ball_valve",
        name="1/2-in Brass Quarter-Turn Industrial Ball Valve",
        domain="industrial_workshop",
        mechanism_type="lever_hinge",
        required_adapter="T4",
        target_pos_xyz_m=(0.285, -0.065, 0.165),
        joint_damping=0.14,
        coulomb_friction=1.40,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.40,  # PTFE ball-seat stiction breakaway
        load_mass_kg=0.180,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=50.0,
        recoil_impulse_n_ms=None,
        description=(
            "Vinyl-sleeved steel lever handle on 1/2-in NPT full-port brass ball valve "
            "with PTFE seats requiring 2.4 N*m breakaway torque."
        ),
        human_equivalent_action=(
            "Grasp valve lever and swing 90 deg from perpendicular CLOSED to inline OPEN stop."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(95.0)),
        nominal_actuation_force_n=22.0,
        adapter_composition="T4",
        geom_type="box",
        geom_size_m=(0.055, 0.012, 0.008),
    ),
    DeviceSpec(
        device_id="ind_gate_valve_handwheel",
        name="Cast-Iron Multi-Turn Gate Valve Spoked Handwheel",
        domain="industrial_workshop",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.300, 0.070, 0.210),
        joint_damping=0.22,
        coulomb_friction=1.80,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=3.20,
        load_mass_kg=0.450,
        target_setpoint=_deg(180.0),  # Half-turn unseating & indexing stroke
        secondary_setpoint=4.0,  # 4 full turns to fully open wedge gate
        tolerance=_deg(4.0),
        max_safe_contact_force_n=60.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø110 mm 5-spoke red cast-iron gate valve handwheel driving rising bronze wedge "
            "stem through packed gland seal."
        ),
        human_equivalent_action=(
            "Engage handwheel spoke, crack wedge seat past 3.2 N*m breakaway, and turn "
            "counterclockwise across multi-turn travel."
        ),
        setpoint_unit="rad",
        secondary_unit="turns",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(360.0)),
        nominal_actuation_force_n=28.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T4",
        geom_type="cylinder",
        geom_size_m=(0.055, 0.012, 0.055),
    ),
    DeviceSpec(
        device_id="ind_mcb_circuit_breaker_toggle",
        name="DIN-Rail 16 A MCB Circuit Breaker Toggle (22 N)",
        domain="industrial_workshop",
        mechanism_type="lever_hinge",
        required_adapter="T3",
        target_pos_xyz_m=(0.255, 0.000, 0.215),  # Retracted 255 mm sagittal plane -> 22.5 N Desktop rating!
        joint_damping=0.018,
        coulomb_friction=0.140,
        stiffness=0.350,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.440,  # 22 N on 20 mm toggle radius
        load_mass_kg=0.025,
        target_setpoint=_deg(50.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "IEC 60898 single-pole 16 A miniature circuit breaker toggle requiring 22 N "
            "upward snap force to cock internal trip-free spring mechanism."
        ),
        human_equivalent_action=(
            "Push breaker toggle firmly upward with 22 N thumb thrust until spring mechanism snaps ON."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(-_deg(30.0), _deg(55.0)),
        nominal_actuation_force_n=22.0,
        adapter_composition="T3+TSA",
        geom_type="box",
        geom_size_m=(0.012, 0.009, 0.014),
    ),
    DeviceSpec(
        device_id="ind_mushroom_estop_press_twist",
        name="IEC 60204-1 Mushroom E-Stop (Press-Latch & Twist-Release)",
        domain="industrial_workshop",
        mechanism_type="push_and_turn",
        required_adapter="T2",
        target_pos_xyz_m=(0.320, -0.120, 0.140),
        joint_damping=0.020,
        coulomb_friction=0.090,
        stiffness=0.0,
        detent_torque_nm=0.180,
        breakaway_force_or_torque=0.280,
        load_mass_kg=0.045,
        target_setpoint=_deg(45.0),  # 45 deg clockwise twist unlatches head
        secondary_setpoint=0.0080,  # 8 mm press-to-latch stroke (16 N)
        tolerance=_deg(3.0),
        max_safe_contact_force_n=45.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø40 mm red latching mushroom emergency-stop pushbutton with positive-opening "
            "NC safety contacts: 16 N axial press latches OFF; 45 deg clockwise twist releases."
        ),
        human_equivalent_action=(
            "Slap mushroom E-stop 8 mm to latch machine safe, then grip head and twist 45 deg "
            "clockwise until spring pops it back to ready."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(55.0)),
        detent_count=2,
        nominal_actuation_force_n=16.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.020, 0.015, 0.020),
    ),
    DeviceSpec(
        device_id="ind_guarded_missile_toggle",
        name="Guarded Safety Flip-Cover Missile Toggle Switch",
        domain="industrial_workshop",
        mechanism_type="lever_hinge",
        required_adapter="T3",
        target_pos_xyz_m=(0.335, 0.100, 0.220),
        joint_damping=0.008,
        coulomb_friction=0.035,
        stiffness=0.220,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.120,
        load_mass_kg=0.018,
        target_setpoint=_deg(35.0),  # Inner metal toggle flip
        secondary_setpoint=_deg(85.0),  # Stage-1 red flip safety cover lift
        tolerance=_deg(3.0),
        max_safe_contact_force_n=20.0,
        recoil_impulse_n_ms=None,
        description=(
            "Two-stage military/industrial guarded toggle: lift spring-loaded translucent red "
            "cover 85 deg first, then flip internal 20 A metal bat toggle 35 deg."
        ),
        human_equivalent_action=(
            "Flip spring safety guard open 85 deg with fingertip, then snap inner toggle switch ON."
        ),
        setpoint_unit="rad",
        secondary_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(-_deg(40.0), _deg(90.0)),
        nominal_actuation_force_n=7.0,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.012, 0.010, 0.022),
    ),
    DeviceSpec(
        device_id="ind_bnc_coax_bayonet",
        name="BNC 50-Ohm Coaxial RF Bayonet Connector",
        domain="industrial_workshop",
        mechanism_type="push_and_turn",
        required_adapter="T2",
        target_pos_xyz_m=(0.345, -0.020, 0.190),
        joint_damping=0.005,
        coulomb_friction=0.055,
        stiffness=0.080,
        detent_torque_nm=0.050,
        breakaway_force_or_torque=0.140,
        load_mass_kg=0.028,
        target_setpoint=_deg(90.0),  # 90 deg bayonet lug lock
        secondary_setpoint=0.0060,  # 6 mm axial spring-washer compression (8 N)
        tolerance=_deg(3.0),
        max_safe_contact_force_n=20.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø14.5 mm knurled nickel-plated BNC plug engaging bulkhead jack pins via "
            "6 mm axial push followed by 90 deg quarter-turn bayonet lock."
        ),
        human_equivalent_action=(
            "Align bayonet slots, push BNC collar inward 6 mm against wave spring, and twist 90 deg."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(100.0)),
        detent_count=2,
        nominal_actuation_force_n=8.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.0073, 0.015, 0.0073),
    ),
    DeviceSpec(
        device_id="ind_usbc_peg_in_hole",
        name="USB-C Compliant Peg-in-Hole Connector Insertion",
        domain="industrial_workshop",
        mechanism_type="peg_in_hole",
        required_adapter="T1",
        target_pos_xyz_m=(0.320, 0.040, 0.115),
        joint_damping=6.0,
        coulomb_friction=6.0,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=11.0,  # Stainless side retention-spring snap force
        load_mass_kg=0.015,
        target_setpoint=0.0065,  # 6.5 mm full receptacle seating
        secondary_setpoint=None,
        tolerance=0.0003,
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "8.4 x 2.6 mm reversible USB Type-C plug mated into chassis receptacle using "
            "T4∘T1 Whitney RCC passive lateral/angular compliance to eliminate wedging/jamming."
        ),
        human_equivalent_action=(
            "Guide USB-C plug into bezel opening with gentle compliance and push 6.5 mm until click."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.0085),
        nominal_actuation_force_n=11.0,
        adapter_composition="T4oT1",
        geom_type="box",
        geom_size_m=(0.012, 0.005, 0.003),
    ),
    DeviceSpec(
        device_id="ind_iec_mains_3prong_plug",
        name="IEC 60320 C13/C14 3-Prong Mains Plug Insertion",
        domain="industrial_workshop",
        mechanism_type="peg_in_hole",
        required_adapter="T1",
        target_pos_xyz_m=(0.275, -0.095, 0.135),
        joint_damping=12.0,
        coulomb_friction=14.0,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=20.0,  # Triple brass wiper contact friction
        load_mass_kg=0.068,
        target_setpoint=0.0180,  # 18 mm full recessed shroud seating
        secondary_setpoint=None,
        tolerance=0.0008,
        max_safe_contact_force_n=40.0,
        recoil_impulse_n_ms=None,
        description=(
            "10 A molded 3-prong IEC C13 power plug inserted 18 mm into shrouded C14 "
            "equipment power inlet with T4∘T1 RCC compliance."
        ),
        human_equivalent_action=(
            "Align chamfered C13 plug body with power inlet and push steadily at 20 N until fully seated."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.022),
        nominal_actuation_force_n=20.0,
        adapter_composition="T4oT1",
        geom_type="box",
        geom_size_m=(0.022, 0.014, 0.010),
    ),
    DeviceSpec(
        device_id="ind_over_center_draw_latch",
        name="IP65 Enclosure Over-Center Toggle Draw Latch",
        domain="industrial_workshop",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.315, 0.155, 0.195),
        joint_damping=10.0,
        coulomb_friction=6.5,
        stiffness=650.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=19.0,
        load_mass_kg=0.085,
        target_setpoint=0.0250,  # 25 mm bail draw/release stroke
        secondary_setpoint=_deg(105.0),  # 105 deg lever flip past dead-center
        tolerance=0.0020,
        max_safe_contact_force_n=40.0,
        recoil_impulse_n_ms=None,
        description=(
            "Stainless steel Southco-style over-center tension draw latch compressing "
            "EPDM gasket on industrial control enclosure."
        ),
        human_equivalent_action=(
            "Hook draw-latch lever edge, pull past 19 N over-center dead point, and unhook wire bail."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.032),
        nominal_actuation_force_n=19.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.012, 0.018, 0.032),
    ),
    DeviceSpec(
        device_id="ind_cnc_pendant_jog_wheel",
        name="CNC Pendant 100-Pulse Manual Pulse Generator (MPG) Jog Wheel",
        domain="industrial_workshop",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.305, -0.150, 0.165),
        joint_damping=0.004,
        coulomb_friction=0.018,
        stiffness=0.0,
        detent_torque_nm=0.035,
        breakaway_force_or_torque=0.048,
        load_mass_kg=0.090,
        target_setpoint=_deg(36.0),  # 10 clicks = 1.00 mm at 0.1 mm/pulse
        secondary_setpoint=None,
        tolerance=_deg(0.9),  # ±0.25 pulse capture
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø56 mm CNC handwheel MPG with 100 discrete magnetic-detent clicks per revolution "
            "for step-jogging machine tool axes."
        ),
        human_equivalent_action=(
            "Rotate CNC MPG dial precisely 10 clicks (36 deg) to advance tool axis 1.00 mm."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        detent_count=100,
        nominal_actuation_force_n=2.2,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.028, 0.010, 0.028),
    ),
    DeviceSpec(
        device_id="ind_3d_printer_bed_thumbwheel",
        name="3D Printer Heated-Bed M4 Tramming Thumbwheel",
        domain="industrial_workshop",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.335, 0.060, 0.085),
        joint_damping=0.004,
        coulomb_friction=0.065,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.095,
        load_mass_kg=0.032,
        target_setpoint=_deg(51.4),  # 0.100 mm Z tramming adjustment on 0.7 mm M4 pitch
        secondary_setpoint=None,
        tolerance=_deg(2.6),  # ±5 um Z height accuracy!
        max_safe_contact_force_n=10.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø48 mm knurled aluminum M4 (0.7 mm pitch) bed leveling nut preloaded by "
            "silicone/die-spring spacer underneath 3D printer build plate."
        ),
        human_equivalent_action=(
            "Rotate corner thumbwheel 51.4 deg clockwise to raise print bed corner exactly 0.10 mm."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=3.5,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.024, 0.006, 0.024),
        stage_params={"thread_pitch_m_per_rev": 0.0007},
    ),
    DeviceSpec(
        device_id="ind_lathe_cross_slide_handwheel",
        name="Bench Lathe Cross-Slide Geared Micrometer Handwheel",
        domain="industrial_workshop",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.295, 0.125, 0.155),
        joint_damping=0.040,
        coulomb_friction=0.450,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.720,
        load_mass_kg=0.380,
        target_setpoint=_deg(90.0),  # 0.50 mm cross-slide infeed on 2.0 mm leadscrew
        secondary_setpoint=None,
        tolerance=_deg(0.72),  # ±4 um radial cut precision!
        max_safe_contact_force_n=45.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø85 mm graduated steel cross-slide handwheel driving lubricated cast-iron "
            "dovetail saddle along 2.0 mm pitch Acme leadscrew."
        ),
        human_equivalent_action=(
            "Turn cross-slide handwheel clockwise 90 deg taking up backlash to dial in 0.50 mm cut depth."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T4",
        geom_type="cylinder",
        geom_size_m=(0.042, 0.012, 0.042),
        stage_params={"leadscrew_pitch_m_per_rev": 0.0020},
    ),
    DeviceSpec(
        device_id="ind_bench_vise_tommy_bar",
        name="Machinist Bench Vise Sliding Tommy Bar",
        domain="industrial_workshop",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.270, -0.045, 0.135),
        joint_damping=0.25,
        coulomb_friction=1.50,
        stiffness=2.50,  # Elastic clamping compliance against workpiece
        detent_torque_nm=0.0,
        breakaway_force_or_torque=3.50,
        load_mass_kg=0.650,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(4.0),
        max_safe_contact_force_n=60.0,
        recoil_impulse_n_ms=None,
        description=(
            "Steel sliding T-handle tommy bar driving a 16 mm trapezoidal vise leadscrew "
            "to clamp machined aluminum stock firmly between serrated jaws."
        ),
        human_equivalent_action=(
            "Sweep bench vise tommy bar 90 deg clockwise to apply positive workpiece clamping preload."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(180.0)),
        nominal_actuation_force_n=28.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T4",
        geom_type="capsule",
        geom_size_m=(0.008, 0.090, 0.008),
    ),
    DeviceSpec(
        device_id="ind_conveyor_diverter_lever",
        name="Sorting Conveyor 3-Position Indexed Diverter Gate Lever",
        domain="industrial_workshop",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.330, -0.175, 0.195),
        joint_damping=0.09,
        coulomb_friction=0.45,
        stiffness=0.0,
        detent_torque_nm=0.35,
        breakaway_force_or_torque=0.95,
        load_mass_kg=0.340,
        target_setpoint=_deg(45.0),  # Center -> Lane B detent
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=45.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ball-knob steel selector lever indexing a gravity-roller diverter plow across "
            "3 spring-plunger stops (-45 deg Lane A, 0 deg Straight, +45 deg Lane B)."
        ),
        human_equivalent_action=(
            "Grasp spherical lever knob and throw handle 45 deg into Lane B spring detent."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(50.0), _deg(50.0)),
        detent_count=3,
        nominal_actuation_force_n=12.0,
        adapter_composition="T1+TSA",
        geom_type="capsule",
        geom_size_m=(0.014, 0.065, 0.014),
    ),
    DeviceSpec(
        device_id="ind_panel_cam_lock_key",
        name="Electrical Control Cabinet Triangular Cam-Lock Key",
        domain="industrial_workshop",
        mechanism_type="peg_in_hole",
        required_adapter="T2",
        target_pos_xyz_m=(0.350, 0.145, 0.245),
        joint_damping=4.0,
        coulomb_friction=3.5,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=6.0,  # Key spline engagement axial push
        load_mass_kg=0.042,
        target_setpoint=0.0140,  # 14 mm key engagement depth
        secondary_setpoint=_deg(90.0),  # 90 deg quarter-turn cam-tongue unlock
        tolerance=0.0008,
        max_safe_contact_force_n=25.0,
        recoil_impulse_n_ms=None,
        description=(
            "DIN 8 mm triangular cabinet key seated via T4∘T2 compliant driver 14 mm into "
            "recessed steel escutcheon and rotated 90 deg (0.45 N*m) to unlatch cabinet door."
        ),
        human_equivalent_action=(
            "Insert triangular cabinet key 14 mm onto lock stud and turn 90 deg clockwise to unlock."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.018),
        nominal_actuation_force_n=6.0,
        adapter_composition="T4oT2",
        geom_type="cylinder",
        geom_size_m=(0.008, 0.022, 0.008),
        stage_params={"cam_turn_rad": _deg(90.0), "cam_torque_nm": 0.45},
    ),
    DeviceSpec(
        device_id="ind_din_rail_fuse_carrier",
        name="Modular DIN-Rail 10x38 mm Hinged Fuse Disconnect Carrier",
        domain="industrial_workshop",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.320, -0.065, 0.245),
        joint_damping=0.020,
        coulomb_friction=0.140,
        stiffness=0.0,
        detent_torque_nm=0.250,  # Brass fuse-clip extraction detent
        breakaway_force_or_torque=0.380,
        load_mass_kg=0.038,
        target_setpoint=_deg(60.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=30.0,
        recoil_impulse_n_ms=None,
        description=(
            "Finger-safe IP20 hinged DIN-rail fuse holder pivoting 60 deg forward out of "
            "spring brass contact jaws for safe cartridge inspection."
        ),
        human_equivalent_action=(
            "Pinch grooved fuse drawer tab and pivot carrier 60 deg outward past clip detent."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(70.0)),
        detent_count=2,
        nominal_actuation_force_n=10.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.018, 0.009, 0.028),
    ),
    DeviceSpec(
        device_id="ind_pneumatic_quick_coupler",
        name="1/4-in Industrial Pneumatic Air-Line Quick-Coupler Collar",
        domain="industrial_workshop",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.280, 0.145, 0.130),
        joint_damping=6.0,
        coulomb_friction=4.5,
        stiffness=1400.0,  # Heavy stainless ball-locking sleeve spring
        detent_torque_nm=0.0,
        breakaway_force_or_torque=18.0,
        load_mass_kg=0.095,
        target_setpoint=0.0100,  # 10 mm knurled sleeve retraction
        secondary_setpoint=0.0220,  # 22 mm male nipple insertion/ejection
        tolerance=0.0010,
        max_safe_contact_force_n=40.0,
        recoil_impulse_n_ms=None,
        description=(
            "ISO 6150-B knurled brass pneumatic quick-connect socket whose spring-loaded "
            "collar retracts 10 mm at 18 N to release steel locking balls."
        ),
        human_equivalent_action=(
            "Wrap fingers around knurled brass sleeve and retract 10 mm against spring to disconnect air hose."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.014),
        nominal_actuation_force_n=18.0,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.014, 0.018, 0.014),
    ),
    DeviceSpec(
        device_id="ind_pressure_relief_pull_ring",
        name="ASME Compressor Tank Pressure-Relief Manual Test Pull Ring",
        domain="industrial_workshop",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.265, -0.140, 0.185),
        joint_damping=5.0,
        coulomb_friction=3.5,
        stiffness=1500.0,  # Calibrated relief-valve spring
        detent_torque_nm=0.0,
        breakaway_force_or_torque=20.0,
        load_mass_kg=0.030,
        target_setpoint=0.0120,  # 12 mm stem lift unseating Viton poppet
        secondary_setpoint=None,
        tolerance=0.0015,
        max_safe_contact_force_n=45.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø26 mm stainless steel manual pop-test pull ring on ASME brass safety relief "
            "valve lifting valve stem 12 mm against calibrated spring."
        ),
        human_equivalent_action=(
            "Hook finger through stainless test ring and pull axially 12 mm (20 N) to verify free valve pop."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.015),
        nominal_actuation_force_n=20.0,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.013, 0.003, 0.013),
    ),
    DeviceSpec(
        device_id="ind_3phase_cam_isolator_switch",
        name="3-Phase 32 A Padlockable Rotary Cam Isolator Switch",
        domain="industrial_workshop",
        mechanism_type="rotary_detent",
        required_adapter="T4",
        target_pos_xyz_m=(0.285, 0.025, 0.250),
        joint_damping=0.06,
        coulomb_friction=0.35,
        stiffness=0.0,
        detent_torque_nm=1.10,  # Heavy snap-action 3-pole cam spring
        breakaway_force_or_torque=1.65,
        load_mass_kg=0.140,
        target_setpoint=_deg(90.0),  # 90 deg OFF -> ON snap throw
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=50.0,
        recoil_impulse_n_ms=None,
        description=(
            "IEC 60947-3 red-on-yellow 3-pole 32 A main disconnect switch with heavy "
            "1.65 N*m snap-action cam mechanism."
        ),
        human_equivalent_action=(
            "Grip isolator bar handle firmly and snap 90 deg clockwise from 0-OFF to I-ON."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(95.0)),
        detent_count=2,
        nominal_actuation_force_n=22.0,
        adapter_composition="T4",
        geom_type="box",
        geom_size_m=(0.018, 0.012, 0.036),
    ),
    DeviceSpec(
        device_id="ind_roller_micro_limit_switch",
        name="Precision Snap-Action Roller Micro-Limit Switch",
        domain="industrial_workshop",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.345, -0.075, 0.105),
        joint_damping=2.0,
        coulomb_friction=0.40,
        stiffness=1200.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=3.20,
        load_mass_kg=0.012,
        target_setpoint=0.0025,  # 2.5 mm operating position trip point
        secondary_setpoint=None,
        tolerance=0.0002,  # ±0.2 mm snap repeatability
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "Industrial Omron-style roller-plunger snap-action limit switch verifying "
            "end-of-travel home/interlock calibration at exact 2.5 mm operating depth."
        ),
        human_equivalent_action=(
            "Depress roller plunger axially 2.5 mm ±0.2 mm until microswitch leaf snaps audibly."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0045),
        nominal_actuation_force_n=3.2,
        adapter_composition="T3",
        geom_type="cylinder",
        geom_size_m=(0.005, 0.006, 0.005),
    ),
]


# =============================================================================
# 5. MEDICAL & ASSISTIVE (12 DEVICES)
# =============================================================================

MEDICAL_ASSISTIVE_DEVICES: List[DeviceSpec] = [
    DeviceSpec(
        device_id="med_infusion_pump_keypad",
        name="Clinical IV Infusion Pump Silicone Bolus/Rate Keypad",
        domain="medical_assistive",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.330, 0.070, 0.210),
        joint_damping=1.6,
        coulomb_friction=0.25,
        stiffness=1100.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.20,
        load_mass_kg=0.004,
        target_setpoint=0.0018,  # 1.8 mm sealed medical silicone tactile snap
        secondary_setpoint=None,
        tolerance=0.0003,
        max_safe_contact_force_n=6.0,
        recoil_impulse_n_ms=None,
        description=(
            "IPX4 wipe-clean medical-grade silicone keypad on bedside volumetric IV "
            "infusion pump confirming dosage rate and start/pause state."
        ),
        human_equivalent_action=(
            "Press START silicone key gently (2.2 N, 1.8 mm) until audible confirmation beep."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.0028),
        nominal_actuation_force_n=2.2,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.003, 0.008, 0.006),
    ),
    DeviceSpec(
        device_id="med_childproof_pill_bottle",
        name="Child-Resistant Push-and-Turn Prescription Pill Bottle Cap",
        domain="medical_assistive",
        mechanism_type="push_and_turn",
        required_adapter="T2",
        target_pos_xyz_m=(0.295, -0.070, 0.145),
        joint_damping=0.008,
        coulomb_friction=0.140,
        stiffness=0.0,
        detent_torque_nm=0.045,
        breakaway_force_or_torque=0.320,
        load_mass_kg=0.015,
        target_setpoint=_deg(180.0),  # 180 deg unthread pass
        secondary_setpoint=0.0050,  # 5 mm downward axial clutch engagement (14 N)
        tolerance=_deg(5.0),
        max_safe_contact_force_n=25.0,
        recoil_impulse_n_ms=None,
        description=(
            "ASTM D3475 dual-shell polypropylene child-resistant medicine cap requiring "
            "14 N downward clutch engagement while rotating counterclockwise."
        ),
        human_equivalent_action=(
            "Press palm downward 5 mm onto cap to engage clutch lugs, then twist counterclockwise."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(240.0)),
        detent_count=4,
        nominal_actuation_force_n=14.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.019, 0.012, 0.019),
    ),
    DeviceSpec(
        device_id="med_bp_cuff_air_bleed_valve",
        name="Aneroid Sphygmomanometer Knurled Air-Bleed Thumb Valve",
        domain="medical_assistive",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.310, 0.030, 0.130),
        joint_damping=0.0020,
        coulomb_friction=0.018,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.028,
        load_mass_kg=0.018,
        target_setpoint=_deg(30.0),  # Controlled 30 deg crack for 2-3 mmHg/s deflation
        secondary_setpoint=None,
        tolerance=_deg(1.0),
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "Chrome-plated knurled needle air-release screw on manual blood-pressure "
            "cuff bulb governing precise 2-3 mmHg/s Korotkoff auscultation bleed rate."
        ),
        human_equivalent_action=(
            "Crack knurled air-bleed thumbscrew gently 30 deg ±1 deg to bleed cuff smoothly."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(180.0)),
        nominal_actuation_force_n=1.5,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.007, 0.009, 0.007),
    ),
    DeviceSpec(
        device_id="med_hospital_bed_rail_latch",
        name="Hospital Bed Side-Rail Pull-Pin & Fold Safety Latch",
        domain="medical_assistive",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.315, -0.145, 0.190),
        joint_damping=8.0,
        coulomb_friction=4.5,
        stiffness=750.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=15.0,
        load_mass_kg=0.420,
        target_setpoint=0.0160,  # 16 mm locking plunger pull
        secondary_setpoint=_deg(90.0),  # 90 deg rail stowage fold
        tolerance=0.0015,
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "Spring-loaded pull-knob safety detent unlocking articulated hospital bed "
            "guard rail for patient transfer."
        ),
        human_equivalent_action=(
            "Pull release knob outward 16 mm against spring pin and fold side rail down 90 deg."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(0.0, -1.0, 0.0),
        joint_range=(0.0, 0.022),
        nominal_actuation_force_n=15.0,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.015, 0.018, 0.015),
    ),
    DeviceSpec(
        device_id="med_wheelchair_brake_lever",
        name="Manual Wheelchair Over-Center Push-to-Lock Brake Lever",
        domain="medical_assistive",
        mechanism_type="lever_hinge",
        required_adapter="T4",
        target_pos_xyz_m=(0.275, 0.115, 0.165),
        joint_damping=0.09,
        coulomb_friction=0.45,
        stiffness=1.40,  # Tire compression spring resistance over-center
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.10,
        load_mass_kg=0.260,
        target_setpoint=_deg(65.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=45.0,
        recoil_impulse_n_ms=None,
        description=(
            "Rubber-tipped steel toggle wheel-lock lever pressing notched brake shoe into "
            "pneumatic wheelchair tire tread past over-center lock."
        ),
        human_equivalent_action=(
            "Push brake lever forward 65 deg until toggle snaps firmly over-center against tire."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, _deg(72.0)),
        nominal_actuation_force_n=19.0,
        adapter_composition="T4",
        geom_type="capsule",
        geom_size_m=(0.009, 0.055, 0.009),
    ),
    DeviceSpec(
        device_id="med_oxygen_flowmeter_knob",
        name="Medical Wall Oxygen Thorpe-Tube Flowmeter Needle Knob",
        domain="medical_assistive",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.355, -0.045, 0.250),
        joint_damping=0.004,
        coulomb_friction=0.040,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.060,
        load_mass_kg=0.030,
        target_setpoint=_deg(60.0),  # 60 deg metering turn -> 4.0 L/min float mark
        secondary_setpoint=None,
        tolerance=_deg(1.0),  # ±0.1 L/min clinical accuracy
        max_safe_contact_force_n=10.0,
        recoil_impulse_n_ms=None,
        description=(
            "Green color-coded fluted medical oxygen Thorpe-tube flow control valve "
            "regulating 0-15 L/min nasal cannula delivery."
        ),
        human_equivalent_action=(
            "Rotate fluted green flow knob 60 deg counterclockwise until stainless float ball "
            "centers on 4.0 L/min graduation."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(300.0)),
        nominal_actuation_force_n=2.8,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.015, 0.012, 0.015),
    ),
    DeviceSpec(
        device_id="med_autoclave_door_wheel",
        name="Steam Autoclave Sterilizer Radial Locking Door Wheel",
        domain="medical_assistive",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.290, 0.000, 0.230),
        joint_damping=0.18,
        coulomb_friction=1.20,
        stiffness=1.60,  # Silicone pressure-vessel door gasket compression
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.80,
        load_mass_kg=0.580,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(3.5),
        max_safe_contact_force_n=55.0,
        recoil_impulse_n_ms=None,
        description=(
            "Multi-spoke heat-insulated spider handwheel driving radial locking bars and "
            "compressing 2-bar steam autoclave chamber gasket."
        ),
        human_equivalent_action=(
            "Turn central autoclave spider wheel clockwise 90 deg until pressure seal seats firmly."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(180.0)),
        nominal_actuation_force_n=26.0,
        arm_tier="2X_PARALLEL_INDUSTRIAL_3KG",
        adapter_composition="T4",
        geom_type="cylinder",
        geom_size_m=(0.055, 0.016, 0.055),
    ),
    DeviceSpec(
        device_id="med_iv_roller_clamp_thumbwheel",
        name="Gravity IV Drip Set Roller Clamp Thumbwheel",
        domain="medical_assistive",
        mechanism_type="linear_slide",
        required_adapter="T3",
        target_pos_xyz_m=(0.320, 0.125, 0.140),
        joint_damping=3.5,
        coulomb_friction=2.50,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=4.20,
        load_mass_kg=0.008,
        target_setpoint=0.0140,  # 14 mm tapered ramp advance pinching 3 mm PVC line
        secondary_setpoint=None,
        tolerance=0.0004,
        max_safe_contact_force_n=10.0,
        recoil_impulse_n_ms=None,
        description=(
            "Disposable ABS tapered-channel IV administration roller clamp progressively "
            "occluding flexible PVC tubing to titrate gravity drip rate."
        ),
        human_equivalent_action=(
            "Roll grooved plastic wheel 14 mm along tapered body to narrow lumen to target drops/min."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.026),
        nominal_actuation_force_n=4.2,
        adapter_composition="T3",
        geom_type="cylinder",
        geom_size_m=(0.007, 0.006, 0.007),
    ),
    DeviceSpec(
        device_id="med_blister_pack_foil_push",
        name="Pharmaceutical Blister-Pack Controlled Tablet Foil Push",
        domain="medical_assistive",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.285, 0.060, 0.085),
        joint_damping=4.0,
        coulomb_friction=1.80,
        stiffness=950.0,  # Thermoformed PVC cavity dome + 20 um aluminum foil burst
        detent_torque_nm=0.0,
        breakaway_force_or_torque=8.50,
        load_mass_kg=0.002,
        target_setpoint=0.0065,  # 6.5 mm dome collapse & clean foil pop
        secondary_setpoint=None,
        tolerance=0.0006,
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "Thermoformed PVC/aluminum medication blister cavity pushed with rounded T3 tip "
            "at 8.5 N rupture threshold to pop tablet cleanly without crushing pill."
        ),
        human_equivalent_action=(
            "Press thumb pad smoothly onto clear blister dome until 20 um backing foil pops tablet out."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.009),
        nominal_actuation_force_n=8.5,
        adapter_composition="T3+TSA",
        geom_type="sphere",
        geom_size_m=(0.006, 0.006, 0.004),
    ),
    DeviceSpec(
        device_id="med_glucometer_test_strip_insert",
        name="Blood Glucometer Delicate Electrochemical Test-Strip Insertion",
        domain="medical_assistive",
        mechanism_type="peg_in_hole",
        required_adapter="T1",
        target_pos_xyz_m=(0.310, -0.030, 0.090),
        joint_damping=1.8,
        coulomb_friction=0.60,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.10,
        load_mass_kg=0.001,
        target_setpoint=0.0110,  # 11 mm gold contact-pad insertion
        secondary_setpoint=None,
        tolerance=0.0003,
        max_safe_contact_force_n=2.5,  # Prevents buckling 0.5 mm PET strip!
        recoil_impulse_n_ms=None,
        description=(
            "0.5 mm thick x 6 mm wide PET electrochemical glucose strip guided via T4∘T1 "
            "RCC compliance into narrow meter slot (<2.5 N buckling ceiling)."
        ),
        human_equivalent_action=(
            "Hold thin test strip gently by edges and slide 11 mm straight into glucometer port."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.014),
        nominal_actuation_force_n=1.1,
        adapter_composition="T4oT1",
        geom_type="box",
        geom_size_m=(0.015, 0.003, 0.001),
    ),
    DeviceSpec(
        device_id="med_vacuum_suction_slide_pick_place",
        name="Clinical Glass Slide / Petri Cap Vacuum Suction Pick-and-Place (T5)",
        domain="medical_assistive",
        mechanism_type="suction_pick_place",
        required_adapter="T5",
        target_pos_xyz_m=(0.300, 0.095, 0.095),
        joint_damping=2.0,
        coulomb_friction=0.20,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.80,  # Gentle Ø30 mm silicone cup sealing preload
        load_mass_kg=0.005,  # 75x25x1 mm borosilicate microscope slide
        target_setpoint=0.060,  # 60 mm vertical pick clearance lift
        secondary_setpoint=0.120,  # 120 mm lateral slide-rack transfer distance
        tolerance=0.0008,
        max_safe_contact_force_n=3.5,  # Fragile 1 mm borosilicate glass ceiling!
        recoil_impulse_n_ms=None,
        description=(
            "Zero-pump T5 20 mL syringe-vacuum Ø30 mm silicone cup driven by P2_TSA_BOOSTER: "
            "touch 1 mm glass pathology slide at 1.8 N (<3.5 N), pull vacuum, lift 60 mm, and transfer."
        ),
        human_equivalent_action=(
            "Lift flat glass microscope slide cleanly from top face without smudging specimen "
            "and place into staining rack."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.090),
        nominal_actuation_force_n=1.8,
        adapter_composition="T5+TSA",
        geom_type="box",
        geom_size_m=(0.0375, 0.0125, 0.0015),
    ),
    DeviceSpec(
        device_id="med_glass_vial_stopper_pull",
        name="Borosilicate Reagent Vial Elastomeric Rubber Stopper Pull",
        domain="medical_assistive",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.285, -0.115, 0.135),
        joint_damping=5.5,
        coulomb_friction=5.50,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=9.00,  # Butyl elastomer interference friction
        load_mass_kg=0.006,
        target_setpoint=0.0140,  # 14 mm vertical stopper extraction
        secondary_setpoint=None,
        tolerance=0.0010,
        max_safe_contact_force_n=16.0,
        recoil_impulse_n_ms=None,
        description=(
            "20 mm flanged chlorobutyl rubber lyophilization stopper extracted vertically "
            "from borosilicate glass vial neck without lateral side-loading."
        ),
        human_equivalent_action=(
            "Pinch rubber stopper flange squarely and pull straight upward (9 N) to uncap vial."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.022),
        nominal_actuation_force_n=9.0,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.010, 0.007, 0.010),
    ),
]


# =============================================================================
# 6. OFFICE & ELECTRONICS (14 DEVICES)
# =============================================================================

OFFICE_ELECTRONICS_DEVICES: List[DeviceSpec] = [
    DeviceSpec(
        device_id="off_mechanical_keyboard_key",
        name="Mechanical Keyboard Tactile Keyswitch Press (0.6 N)",
        domain="office_electronics",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.305, 0.020, 0.085),
        joint_damping=0.6,
        coulomb_friction=0.08,
        stiffness=165.0,  # ~0.60 N at 3.6 mm tactile keystroke
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.60,
        load_mass_kg=0.002,
        target_setpoint=0.0036,  # 3.6 mm stroke past 2.0 mm electrical actuation
        secondary_setpoint=None,
        tolerance=0.0004,
        max_safe_contact_force_n=4.0,
        recoil_impulse_n_ms=None,
        description=(
            "Cherry MX-style 4 mm travel tactile mechanical keyswitch (0.60 N actuation bump) "
            "pressed cleanly via T3 Stage-A compliant stylus."
        ),
        human_equivalent_action=(
            "Tap mechanical keycap straight down 3.6 mm at ~0.6 N to type a clean keystroke."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0042),
        nominal_actuation_force_n=0.6,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.0085, 0.0085, 0.005),
    ),
    DeviceSpec(
        device_id="off_mouse_xy_drag_click",
        name="Optical Desktop Mouse XY Drag & Microswitch Click",
        domain="office_electronics",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.295, -0.105, 0.085),
        joint_damping=1.4,
        coulomb_friction=0.45,  # PTFE mouse skates on fabric pad
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.65,
        load_mass_kg=0.085,
        target_setpoint=0.0850,  # 85 mm smooth cursor drag translation
        secondary_setpoint=0.0010,  # 1.0 mm Omron microswitch left-click (0.7 N)
        tolerance=0.0010,
        max_safe_contact_force_n=5.0,
        recoil_impulse_n_ms=None,
        description=(
            "85 g wireless desktop optical mouse guided across mousepad by T1 soft fingers "
            "while piggyback T3 stylus clicks the 0.7 N left microswitch button."
        ),
        human_equivalent_action=(
            "Hold mouse gently, glide 85 mm across pad to target UI icon, and click left button."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(-0.100, 0.120),
        nominal_actuation_force_n=0.7,
        adapter_composition="T1+T3",
        geom_type="box",
        geom_size_m=(0.055, 0.031, 0.018),
    ),
    DeviceSpec(
        device_id="off_smartphone_touchscreen_tap_swipe",
        name="Smartphone Capacitive Touchscreen Tap & Swipe (0.35 N < 1.5 N)",
        domain="office_electronics",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.290, 0.075, 0.075),
        joint_damping=0.7,
        coulomb_friction=0.04,
        stiffness=800.0,  # T3 Stage-A 0.80 N/mm flexure -> 0.44 mm = 0.35 N
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.35,  # 0.35 N ultra-gentle capacitive touch!
        load_mass_kg=0.004,
        target_setpoint=0.00044,  # 0.44 mm T3 Stage-A deflection = 0.35 N
        secondary_setpoint=0.0550,  # 55 mm unlock/scroll swipe gesture
        tolerance=0.00015,
        max_safe_contact_force_n=1.5,  # Strictly < 1.5 N Gorilla Glass ceiling!
        recoil_impulse_n_ms=None,
        description=(
            "Smartphone projected-capacitive OLED touchscreen actuated by T3 2N7000-grounded "
            "conductive dome (f_n=71.2 Hz -> 0.045 N impact at 25 mm/s) at 0.35 N (<1.5 N limit)."
        ),
        human_equivalent_action=(
            "Tap glass touchscreen lightly at 0.35 N and glide 55 mm smoothly to unlock/scroll."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0015),
        nominal_actuation_force_n=0.35,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.072, 0.036, 0.004),
    ),
    DeviceSpec(
        device_id="off_laptop_friction_hinge_lid",
        name="Clamshell Laptop Constant-Torque Friction-Hinge Lid Open",
        domain="office_electronics",
        mechanism_type="lever_hinge",
        required_adapter="T5",
        target_pos_xyz_m=(0.335, 0.000, 0.115),
        joint_damping=0.08,
        coulomb_friction=0.65,  # Dual constant-torque barrel clutch hinges
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.85,
        load_mass_kg=0.380,
        target_setpoint=_deg(105.0),  # 105 deg ergonomic viewing angle
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=14.0,
        recoil_impulse_n_ms=None,
        description=(
            "Anodized aluminum 14-in laptop lid lifted along circular hinge arc using "
            "T5 syringe-vacuum silicone suction cup without prying or scratching thin bezel."
        ),
        human_equivalent_action=(
            "Lift laptop display lid smoothly along its circular arc to 105 deg viewing angle."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, -1.0, 0.0),
        joint_range=(0.0, _deg(135.0)),
        nominal_actuation_force_n=5.5,
        adapter_composition="T5+TSA",
        geom_type="box",
        geom_size_m=(0.110, 0.155, 0.004),
    ),
    DeviceSpec(
        device_id="off_audio_mixer_linear_fader",
        name="Studio Audio Mixer 60 mm Conductive-Plastic Linear Fader (±0.3 mm)",
        domain="office_electronics",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.325, -0.055, 0.110),
        joint_damping=1.2,
        coulomb_friction=0.45,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.65,
        load_mass_kg=0.008,
        target_setpoint=0.0420,  # 42.0 mm -> 0.0 dB unity gain mark
        secondary_setpoint=None,
        tolerance=0.0003,  # ±0.3 mm exact studio fader accuracy!
        max_safe_contact_force_n=6.0,
        recoil_impulse_n_ms=None,
        description=(
            "60 mm travel studio mixing console channel fader with silky damped wipe feel "
            "requiring ±0.3 mm repeatability (~0.2 dB audio gain accuracy)."
        ),
        human_equivalent_action=(
            "Pinch saddle fader cap lightly and glide 42.0 mm ±0.3 mm to 0 dB unity mark."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.060),
        nominal_actuation_force_n=0.8,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.011, 0.006, 0.008),
    ),
    DeviceSpec(
        device_id="off_studio_gain_potentiometer",
        name="Audio Interface Silicone-Damped Mic Preamp Gain Potentiometer",
        domain="office_electronics",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.340, 0.110, 0.125),
        joint_damping=0.0045,
        coulomb_friction=0.022,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.032,
        load_mass_kg=0.014,
        target_setpoint=_deg(100.0),  # +24 dB preamp trim
        secondary_setpoint=None,
        tolerance=_deg(1.0),
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "Machined aluminum Ø16 mm greased rotary gain knob on desktop studio audio "
            "interface controlling microphone preamplifier gain."
        ),
        human_equivalent_action=(
            "Rotate preamp gain knob smoothly 100 deg ±1 deg to set -12 dBFS vocal input headroom."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, _deg(270.0)),
        nominal_actuation_force_n=1.4,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.008, 0.010, 0.008),
    ),
    DeviceSpec(
        device_id="off_printer_paper_tray_pull",
        name="Laser Printer A4 Input Paper Cassette Tray Pull",
        domain="office_electronics",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.310, 0.000, 0.085),
        joint_damping=14.0,
        coulomb_friction=6.0,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=11.5,  # Rear snap retention detent
        load_mass_kg=1.800,  # Loaded 250-sheet A4 paper cassette on plastic rails
        target_setpoint=0.180,  # 180 mm tray extraction
        secondary_setpoint=None,
        tolerance=0.0040,
        max_safe_contact_force_n=28.0,
        recoil_impulse_n_ms=None,
        description=(
            "250-sheet A4 office laser printer paper drawer with rear spring retention clip "
            "(11.5 N breakaway) sliding on molded ABS side tracks."
        ),
        human_equivalent_action=(
            "Hook recessed front tray handle and pull paper cassette straight out 180 mm."
        ),
        setpoint_unit="m",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.220),
        nominal_actuation_force_n=11.5,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.015, 0.065, 0.014),
    ),
    DeviceSpec(
        device_id="off_ethernet_rj45_latch_unplug",
        name="Ethernet Cat6 RJ45 Modular Plug Tab Pinch & Unplug",
        domain="office_electronics",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.350, -0.095, 0.145),
        joint_damping=4.0,
        coulomb_friction=3.5,
        stiffness=1200.0,  # Polycarbonate cantilevered spring tab
        detent_torque_nm=0.0,
        breakaway_force_or_torque=9.0,
        load_mass_kg=0.012,
        target_setpoint=0.0200,  # 20 mm clean axial unplug travel
        secondary_setpoint=0.0035,  # 3.5 mm polycarbonate locking-tab depression (5.5 N)
        tolerance=0.0010,
        max_safe_contact_force_n=18.0,
        recoil_impulse_n_ms=None,
        description=(
            "8P8C RJ45 Ethernet patch plug requiring simultaneous 3.5 mm pinch on flexible "
            "polycarbonate retention tab while withdrawing plug straight from switch port."
        ),
        human_equivalent_action=(
            "Depress RJ45 locking tab 3.5 mm with thumb and pull Ethernet plug cleanly out 20 mm."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.025),
        nominal_actuation_force_n=9.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.011, 0.006, 0.005),
    ),
    DeviceSpec(
        device_id="off_sd_card_push_push_slot",
        name="Spring-Loaded SD Memory Card Push-Push Slot Click",
        domain="office_electronics",
        mechanism_type="peg_in_hole",
        required_adapter="T1",
        target_pos_xyz_m=(0.335, 0.065, 0.105),
        joint_damping=2.5,
        coulomb_friction=1.4,
        stiffness=650.0,  # Heart-cam eject spring
        detent_torque_nm=0.0,
        breakaway_force_or_torque=3.50,
        load_mass_kg=0.002,
        target_setpoint=0.0240,  # 24 mm full card seating into slot
        secondary_setpoint=0.0025,  # 2.5 mm over-travel heart-cam click-latch
        tolerance=0.0004,
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "Standard 24x32x2.1 mm SD card guided with T4∘T1 RCC compliance into push-push "
            "heart-cam card reader slot until spring clicks latched."
        ),
        human_equivalent_action=(
            "Slide SD card straight into reader slot and press 2.5 mm past edge until click latches."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.028),
        nominal_actuation_force_n=3.5,
        adapter_composition="T4oT1",
        geom_type="box",
        geom_size_m=(0.016, 0.012, 0.0012),
    ),
    DeviceSpec(
        device_id="off_pcb_miniature_trimpot",
        name="PCB Miniature Single-Turn Trimpot (0.015 N*m)",
        domain="office_electronics",
        mechanism_type="rotary_smooth",
        required_adapter="T2",
        target_pos_xyz_m=(0.315, -0.025, 0.095),
        joint_damping=0.0010,
        coulomb_friction=0.011,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.015,  # Exact 0.015 N*m specification
        load_mass_kg=0.002,
        target_setpoint=_deg(60.0),
        secondary_setpoint=None,
        tolerance=_deg(1.0),
        max_safe_contact_force_n=3.0,
        recoil_impulse_n_ms=None,
        description=(
            "6 mm Bourns 3362P board-mounted cermet trimming potentiometer (0.015 N*m drag) "
            "adjusted via T2 axial-float micro-blade without stressing solder joints."
        ),
        human_equivalent_action=(
            "Seat trimmer tool gently in PCB pot cross-slot and rotate 60 deg ±1 deg to calibrate gain."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(-_deg(120.0), _deg(120.0)),
        nominal_actuation_force_n=1.0,
        adapter_composition="T2",
        geom_type="cylinder",
        geom_size_m=(0.003, 0.0025, 0.003),
    ),
    DeviceSpec(
        device_id="off_miniature_dip_switch_flip",
        name="PCB Miniature 1.2 mm Pitch DIP Switch Actuator Flip",
        domain="office_electronics",
        mechanism_type="linear_slide",
        required_adapter="T3",
        target_pos_xyz_m=(0.305, 0.055, 0.085),
        joint_damping=1.2,
        coulomb_friction=0.60,
        stiffness=1800.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.80,
        load_mass_kg=0.001,
        target_setpoint=0.0012,  # 1.2 mm miniature slide throw!
        secondary_setpoint=None,
        tolerance=0.0002,
        max_safe_contact_force_n=6.0,
        recoil_impulse_n_ms=None,
        description=(
            "8-position 2.54 mm pitch PCB DIP configuration switch with 1.2 mm white "
            "nylon slider flipped individually using T3 P75 gold micro-probe tip."
        ),
        human_equivalent_action=(
            "Nudge miniature DIP switch slider 1.2 mm cleanly from OFF to ON using a fine stylus tip."
        ),
        setpoint_unit="m",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(0.0, 0.0016),
        nominal_actuation_force_n=2.8,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.0012, 0.0008, 0.0015),
    ),
    DeviceSpec(
        device_id="off_battery_compartment_slide_latch",
        name="Handheld Meter / Remote Battery Compartment Slide Latch",
        domain="office_electronics",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.285, 0.130, 0.095),
        joint_damping=3.0,
        coulomb_friction=3.20,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=6.50,  # Snap-tab lip release + thumb shear
        load_mass_kg=0.018,
        target_setpoint=0.0120,  # 12 mm cover slide-off travel
        secondary_setpoint=4.0,  # 4 N normal preload on ribbed thumb grip
        tolerance=0.0010,
        max_safe_contact_force_n=14.0,
        recoil_impulse_n_ms=None,
        description=(
            "ABS snap-detent battery door requiring ~4 N normal pressure on ribbed friction pad "
            "while sliding 12 mm axially past flexible retention tab."
        ),
        human_equivalent_action=(
            "Press thumb pad down onto textured battery door ribs and slide cover off 12 mm."
        ),
        setpoint_unit="m",
        secondary_unit="N",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.018),
        nominal_actuation_force_n=6.5,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.028, 0.018, 0.003),
    ),
    DeviceSpec(
        device_id="off_dslr_lens_focus_ring",
        name="DSLR Prime Lens Helicoid Manual Focus Ring (±0.3 deg)",
        domain="office_electronics",
        mechanism_type="rotary_fine_optical",
        required_adapter="T1",
        target_pos_xyz_m=(0.330, -0.115, 0.175),
        joint_damping=0.025,  # Damped optical helicoid grease
        coulomb_friction=0.085,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.115,
        load_mass_kg=0.190,
        target_setpoint=_deg(45.0),  # 45 deg rack-focus pull
        secondary_setpoint=None,
        tolerance=_deg(0.3),  # ±0.3 deg cinema/macro focus accuracy!
        max_safe_contact_force_n=8.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø72 mm rubber-ribbed DSLR prime lens manual focus ring wrapped by compliant "
            "T1 fingers and driven coaxially by zero-Bowden local L3 J6 (0.088 deg AS5600)."
        ),
        human_equivalent_action=(
            "Cradle damped lens focus barrel softly and pull focus 45 deg ±0.3 deg without shifting tripod."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(90.0), _deg(90.0)),
        nominal_actuation_force_n=3.5,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.036, 0.014, 0.036),
    ),
    DeviceSpec(
        device_id="off_tripod_quick_lock_flip_cam",
        name="Camera Tripod Leg / Quick-Release Over-Center Flip Cam",
        domain="office_electronics",
        mechanism_type="lever_hinge",
        required_adapter="T1",
        target_pos_xyz_m=(0.320, 0.155, 0.195),
        joint_damping=0.045,
        coulomb_friction=0.25,
        stiffness=0.55,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.78,
        load_mass_kg=0.065,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=28.0,
        recoil_impulse_n_ms=None,
        description=(
            "Anodized aluminum quick-lock eccentric flip-cam clamping carbon tripod leg "
            "extension tube with crisp over-center snap."
        ),
        human_equivalent_action=(
            "Pull flip-cam lever outward 90 deg past over-center preload to unlock tripod leg stage."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(100.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.010, 0.025, 0.014),
    ),
]


# =============================================================================
# 7. AGRICULTURE & UTILITY (12 DEVICES)
# =============================================================================

AGRICULTURE_UTILITY_DEVICES: List[DeviceSpec] = [
    DeviceSpec(
        device_id="agr_greenhouse_irrigation_t_valve",
        name="Greenhouse 20 mm HDPE Inline Irrigation T-Valve",
        domain="agriculture_utility",
        mechanism_type="lever_hinge",
        required_adapter="T4",
        target_pos_xyz_m=(0.310, -0.075, 0.155),
        joint_damping=0.06,
        coulomb_friction=0.55,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=0.95,
        load_mass_kg=0.085,
        target_setpoint=_deg(90.0),
        secondary_setpoint=None,
        tolerance=_deg(3.0),
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "UV-stabilized polypropylene quarter-turn inline greenhouse drip-manifold "
            "T-valve with EPDM O-ring seal."
        ),
        human_equivalent_action=(
            "Engage red T-handle and turn 90 deg inline with manifold pipe to open zone irrigation."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(95.0)),
        nominal_actuation_force_n=14.0,
        adapter_composition="T4",
        geom_type="box",
        geom_size_m=(0.032, 0.008, 0.010),
    ),
    DeviceSpec(
        device_id="agr_soil_moisture_probe_insert",
        name="Dual-Prong Soil Moisture Probe Vertical Insertion (15 N)",
        domain="agriculture_utility",
        mechanism_type="peg_in_hole",
        required_adapter="T1",
        target_pos_xyz_m=(0.300, 0.080, 0.165),
        joint_damping=12.0,
        coulomb_friction=10.5,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=15.0,  # 15 N root-zone soil penetration resistance
        load_mass_kg=0.095,
        target_setpoint=0.0650,  # 65 mm vertical insertion into potting substrate
        secondary_setpoint=None,
        tolerance=0.0030,
        max_safe_contact_force_n=30.0,
        recoil_impulse_n_ms=None,
        description=(
            "Capacitive/TDR twin stainless-prong agronomic soil moisture sensor driven "
            "vertically 65 mm into nursery potting substrate at ~15 N axial force."
        ),
        human_equivalent_action=(
            "Hold sensor housing straight and push prongs vertically 65 mm (15 N) into damp soil."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.080),
        nominal_actuation_force_n=15.0,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.016, 0.012, 0.045),
    ),
    DeviceSpec(
        device_id="agr_seedling_plug_pick_place",
        name="Delicate Nursery Seedling Plug Pick-and-Place (1.5 N < 3.0 N)",
        domain="agriculture_utility",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.295, -0.025, 0.115),
        joint_damping=1.8,
        coulomb_friction=0.80,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.50,  # 1.5 N delicate root-plug extraction force!
        load_mass_kg=0.028,
        target_setpoint=0.0550,  # 55 mm vertical extraction from propagation tray cell
        secondary_setpoint=0.140,  # 140 mm lateral transplant move
        tolerance=0.0020,
        max_safe_contact_force_n=3.0,  # Strictly < 3.0 N stem/root-ball crush limit!
        recoil_impulse_n_ms=None,
        description=(
            "72-cell propagation tray seedling plug pinched delicately around coco-peat "
            "collar by compliant T1 Fin-Ray silicone fingers at 1.5 N (<3.0 N bruise limit)."
        ),
        human_equivalent_action=(
            "Pinch seedling root-plug collar gently (1.5 N), lift 55 mm out of tray cell, "
            "and seat into transplant pot."
        ),
        setpoint_unit="m",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.080),
        nominal_actuation_force_n=1.5,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.014, 0.025, 0.014),
    ),
    DeviceSpec(
        device_id="agr_fruit_harvest_suction_twist",
        name="Soft-Fruit Harvest Vacuum Suction & Gentle Abscission Twist (T5)",
        domain="agriculture_utility",
        mechanism_type="suction_pick_place",
        required_adapter="T5",
        target_pos_xyz_m=(0.335, 0.045, 0.245),
        joint_damping=2.5,
        coulomb_friction=1.20,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=3.20,  # Calyx stem separation pull after twist
        load_mass_kg=0.120,  # Ripe greenhouse tomato / citrus fruit
        target_setpoint=0.0450,  # 45 mm harvest detachment pull
        secondary_setpoint=_deg(60.0),  # 60 deg gentle J6 pedicel abscission twist
        tolerance=0.0030,
        max_safe_contact_force_n=6.0,  # Zero fruit-skin bruising limit!
        recoil_impulse_n_ms=None,
        description=(
            "T5 syringe-vacuum Ø30 mm soft silicone cup seals gently against greenhouse "
            "fruit skin (<6.0 N), applies 60 deg coaxial J6 twist to detach pedicel cleanly."
        ),
        human_equivalent_action=(
            "Cup ripe fruit gently without bruising skin, twist 60 deg to snap stem cleanly, and detach."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(-1.0, 0.0, 0.0),
        joint_range=(0.0, 0.070),
        nominal_actuation_force_n=3.2,
        adapter_composition="T5+TSA",
        geom_type="sphere",
        geom_size_m=(0.032, 0.032, 0.032),
    ),
    DeviceSpec(
        device_id="agr_drip_emitter_pressure_dial",
        name="Adjustable Micro-Irrigation Drip Emitter Pressure Dial",
        domain="agriculture_utility",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.320, -0.135, 0.115),
        joint_damping=0.006,
        coulomb_friction=0.035,
        stiffness=0.0,
        detent_torque_nm=0.045,
        breakaway_force_or_torque=0.085,
        load_mass_kg=0.010,
        target_setpoint=_deg(90.0),  # 2 clicks on 8-click cap (2 -> 4 L/h flow)
        secondary_setpoint=None,
        tolerance=_deg(4.0),
        max_safe_contact_force_n=12.0,
        recoil_impulse_n_ms=None,
        description=(
            "8-click ratcheting polypropylene micro-dripper cap adjusting turbulent "
            "labyrinth flow rate from 0 to 40 L/h."
        ),
        human_equivalent_action=(
            "Twist ribbed emitter cap two clicks counterclockwise to double plant drip flow."
        ),
        setpoint_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(270.0)),
        detent_count=8,
        nominal_actuation_force_n=3.5,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.009, 0.009, 0.009),
    ),
    DeviceSpec(
        device_id="agr_padlock_key_insert_turn",
        name="Brass Pin-Tumbler Utility Padlock Key Insert & Turn",
        domain="agriculture_utility",
        mechanism_type="peg_in_hole",
        required_adapter="T1",
        target_pos_xyz_m=(0.310, 0.125, 0.170),
        joint_damping=3.5,
        coulomb_friction=3.50,  # 5 brass spring-loaded pin tumblers
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=5.50,
        load_mass_kg=0.025,
        target_setpoint=0.0220,  # 22 mm full bitted keyway insertion
        secondary_setpoint=_deg(90.0),  # 90 deg plug rotation popping hardened shackle
        tolerance=0.0005,
        max_safe_contact_force_n=18.0,
        recoil_impulse_n_ms=None,
        description=(
            "40 mm brass outdoor utility padlock key inserted 22 mm with T4∘T1 Whitney RCC "
            "compliance across 5 spring pins and turned 90 deg (0.28 N*m) to pop shackle."
        ),
        human_equivalent_action=(
            "Insert brass key smoothly into keyway 22 mm past pin clicks and twist 90 deg to open."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, 0.026),
        nominal_actuation_force_n=5.5,
        adapter_composition="T4oT1",
        geom_type="box",
        geom_size_m=(0.012, 0.002, 0.024),
        stage_params={"unlock_turn_rad": _deg(90.0), "cylinder_torque_nm": 0.28},
    ),
    DeviceSpec(
        device_id="agr_sliding_barrel_bolt_lock",
        name="Galvanized Shed / Gate Sliding Barrel Bolt Lock",
        domain="agriculture_utility",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.055, 0.375, 0.215),
        joint_damping=8.0,
        coulomb_friction=6.50,
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=11.0,
        load_mass_kg=0.145,
        target_setpoint=0.0450,  # 45 mm steel bolt slide throw
        secondary_setpoint=_deg(30.0),  # 30 deg handle drop into locking notch
        tolerance=0.0020,
        max_safe_contact_force_n=35.0,
        recoil_impulse_n_ms=None,
        description=(
            "100 mm galvanized steel tubular barrel bolt positioned in TendoBrick's strong "
            "J2/J3 sagittal plane (+Y azimuth ~81 deg), sliding 45 mm into keeper staple "
            "and rotating 30 deg into retaining slot."
        ),
        human_equivalent_action=(
            "Lift bolt knob out of slot, slide steel rod 45 mm across jamb, and drop into catch."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, 0.055),
        nominal_actuation_force_n=11.0,
        adapter_composition="T1+TSA",
        geom_type="cylinder",
        geom_size_m=(0.007, 0.020, 0.007),
    ),
    DeviceSpec(
        device_id="agr_zipper_seam_linear_pull",
        name="Greenhouse Curtain / Utility Bag Heavy Zipper Linear Pull",
        domain="agriculture_utility",
        mechanism_type="linear_slide",
        required_adapter="T1",
        target_pos_xyz_m=(0.330, 0.000, 0.190),
        joint_damping=5.5,
        coulomb_friction=4.50,  # Interlocking #10 molded Delrin teeth drag
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=7.50,
        load_mass_kg=0.018,
        target_setpoint=0.220,  # 220 mm continuous seam glide
        secondary_setpoint=None,
        tolerance=0.0040,
        max_safe_contact_force_n=20.0,
        recoil_impulse_n_ms=None,
        description=(
            "Heavy-duty #10 molded poly-curtain / tool-bag zipper slider pulled smoothly "
            "220 mm along seam axis without twisting teeth."
        ),
        human_equivalent_action=(
            "Pinch zipper pull tab cleanly and draw 220 mm smoothly along seam line."
        ),
        setpoint_unit="m",
        joint_axis=(0.0, 1.0, 0.0),
        joint_range=(0.0, 0.250),
        nominal_actuation_force_n=7.5,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.014, 0.006, 0.004),
    ),
    DeviceSpec(
        device_id="agr_velcro_strap_peel",
        name="Hook-and-Loop Utility Hose Velcro Strap Angled Peel",
        domain="agriculture_utility",
        mechanism_type="pinch_pull_latch",
        required_adapter="T1",
        target_pos_xyz_m=(0.305, -0.115, 0.165),
        joint_damping=6.0,
        coulomb_friction=5.50,  # Continuous hook-loop progressive peel resistance
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=9.50,
        load_mass_kg=0.016,
        target_setpoint=0.0950,  # 95 mm progressive peel arc
        secondary_setpoint=_deg(60.0),  # 60 deg optimal peel angle (avoids high pure-shear lock)
        tolerance=0.0030,
        max_safe_contact_force_n=22.0,
        recoil_impulse_n_ms=None,
        description=(
            "25 mm woven nylon hook-and-loop retaining strap peeled back at 60 deg angle "
            "where peel force (~9.5 N) stays far below shear lock strength (>60 N)."
        ),
        human_equivalent_action=(
            "Pinch Velcro strap end tab and peel smoothly back along a 60 deg arc for 95 mm."
        ),
        setpoint_unit="m",
        secondary_unit="rad",
        joint_axis=(0.0, 0.500, 0.866025),  # 60 deg upward peel axis
        joint_range=(0.0, 0.120),
        nominal_actuation_force_n=9.5,
        adapter_composition="T1+TSA",
        geom_type="box",
        geom_size_m=(0.015, 0.012, 0.003),
    ),
    DeviceSpec(
        device_id="agr_car_hvac_climate_dial",
        name="Vehicle Cabin Detented HVAC Climate Control Dial",
        domain="agriculture_utility",
        mechanism_type="rotary_detent",
        required_adapter="T2",
        target_pos_xyz_m=(0.345, 0.085, 0.180),
        joint_damping=0.006,
        coulomb_friction=0.025,
        stiffness=0.0,
        detent_torque_nm=0.055,
        breakaway_force_or_torque=0.080,
        load_mass_kg=0.032,
        target_setpoint=_deg(67.5),  # 3 clicks on 16-detent cabin dial
        secondary_setpoint=None,
        tolerance=_deg(2.5),
        max_safe_contact_force_n=15.0,
        recoil_impulse_n_ms=None,
        description=(
            "Ø38 mm knurled automotive tractor/utility-vehicle HVAC blower & temperature "
            "rotary dial with 16 positive tactile detents."
        ),
        human_equivalent_action=(
            "Turn knurled climate dial 3 detents clockwise to raise cab airflow/temperature."
        ),
        setpoint_unit="rad",
        joint_axis=(1.0, 0.0, 0.0),
        joint_range=(-_deg(180.0), _deg(180.0)),
        detent_count=16,
        nominal_actuation_force_n=3.0,
        adapter_composition="T2+TSA",
        geom_type="cylinder",
        geom_size_m=(0.019, 0.011, 0.019),
    ),
    DeviceSpec(
        device_id="agr_piano_key_velocity_strike",
        name="Weighted Hammer-Action Piano Key Controlled Velocity Strike (1.2 N)",
        domain="agriculture_utility",
        mechanism_type="push_button",
        required_adapter="T3",
        target_pos_xyz_m=(0.315, 0.000, 0.100),
        joint_damping=2.8,  # Escapement & felt keybed damping
        coulomb_friction=0.25,
        stiffness=75.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=1.20,  # Exact 1.2 N graded hammer-action key dip!
        load_mass_kg=0.055,  # Effective hammer-action key inertia
        target_setpoint=0.0100,  # 10.0 mm standard full key dip
        secondary_setpoint=0.120,  # 0.12 m/s controlled mezzo-forte strike velocity
        tolerance=0.0005,
        max_safe_contact_force_n=6.0,
        recoil_impulse_n_ms=None,
        description=(
            "Graded weighted-hammer acoustic/digital piano key requiring controlled "
            "1.2 N / 0.12 m/s downward stroke across 10.0 mm key dip to strike consistent mezzo-forte."
        ),
        human_equivalent_action=(
            "Strike piano key down 10.0 mm at controlled 0.12 m/s velocity (~1.2 N) for even tone."
        ),
        setpoint_unit="m",
        secondary_unit="m/s",
        joint_axis=(0.0, 0.0, -1.0),
        joint_range=(0.0, 0.0115),
        nominal_actuation_force_n=1.2,
        adapter_composition="T3",
        geom_type="box",
        geom_size_m=(0.065, 0.0115, 0.009),
    ),
    DeviceSpec(
        device_id="agr_water_filter_bayonet_cartridge",
        name="Under-Sink / Utility Bayonet Water Filter Cartridge Twist",
        domain="agriculture_utility",
        mechanism_type="rotary_smooth",
        required_adapter="T4",
        target_pos_xyz_m=(0.285, 0.035, 0.165),
        joint_damping=0.14,
        coulomb_friction=1.15,  # Twin pressurized Buna-N O-ring friction
        stiffness=0.0,
        detent_torque_nm=0.0,
        breakaway_force_or_torque=2.20,
        load_mass_kg=0.480,
        target_setpoint=_deg(90.0),  # 90 deg quarter-turn bayonet unlock
        secondary_setpoint=0.0250,  # 25 mm downward cartridge extraction drop
        tolerance=_deg(3.5),
        max_safe_contact_force_n=45.0,
        recoil_impulse_n_ms=None,
        description=(
            "Quick-change pressurized carbon/sediment water filter canister sealed by "
            "dual O-rings requiring 2.2 N*m quarter-turn bayonet twist and 25 mm drop."
        ),
        human_equivalent_action=(
            "Grip filter canister firmly, twist 90 deg counterclockwise to break O-ring seal, "
            "and pull straight down 25 mm."
        ),
        setpoint_unit="rad",
        secondary_unit="m",
        joint_axis=(0.0, 0.0, 1.0),
        joint_range=(0.0, _deg(95.0)),
        nominal_actuation_force_n=18.0,
        adapter_composition="T4",
        geom_type="cylinder",
        geom_size_m=(0.036, 0.060, 0.036),
    ),
]


# =============================================================================
# COMPLETE 112-DEVICE REGISTRY & QUERY HELPERS
# =============================================================================

DEVICES: List[DeviceSpec] = (
    SCIENTIFIC_LAB_DEVICES
    + CASCADED_TOOLS_DEVICES
    + HOME_APPLIANCES_DEVICES
    + INDUSTRIAL_WORKSHOP_DEVICES
    + MEDICAL_ASSISTIVE_DEVICES
    + OFFICE_ELECTRONICS_DEVICES
    + AGRICULTURE_UTILITY_DEVICES
)

DEVICES_BY_ID: Dict[str, DeviceSpec] = {dev.device_id: dev for dev in DEVICES}
DEVICES_AS_DICTS: List[Dict[str, Any]] = [dev.to_dict() for dev in DEVICES]


def get_device(device_id: str) -> DeviceSpec:
    """Lookup a DeviceSpec by its unique device_id."""
    if device_id not in DEVICES_BY_ID:
        raise KeyError(f"Unknown device_id: {device_id!r}")
    return DEVICES_BY_ID[device_id]


def get_devices_by_domain(domain: str) -> List[DeviceSpec]:
    """Return all DeviceSpec entries belonging to a domain."""
    if domain not in EXPECTED_DOMAIN_COUNTS:
        raise ValueError(f"Unknown domain: {domain!r}")
    return [d for d in DEVICES if d.domain == domain]


def get_devices_by_adapter(adapter: str) -> List[DeviceSpec]:
    """Return all DeviceSpec entries requiring K-DOCK adapter T1..T5."""
    if adapter not in ADAPTER_CATALOG:
        raise ValueError(f"Unknown adapter: {adapter!r}; expected one of {tuple(ADAPTER_CATALOG)}")
    return [d for d in DEVICES if d.required_adapter == adapter]


def get_devices_by_mechanism(mechanism_type: str) -> List[DeviceSpec]:
    """Return all DeviceSpec entries with a given mechanism_type."""
    if mechanism_type not in VALID_MECHANISM_TYPES:
        raise ValueError(f"Unknown mechanism_type: {mechanism_type!r}")
    return [d for d in DEVICES if d.mechanism_type == mechanism_type]


# =============================================================================
# MUJOCO 4.1.0 RIGID-BODY MECHANISM INSTANTIATION BUILDERS
# =============================================================================


def _format_geom_size(geom_type: str, size: Tuple[float, float, float]) -> str:
    if geom_type == "box":
        return f"{size[0]:.5f} {size[1]:.5f} {size[2]:.5f}"
    if geom_type in ("cylinder", "capsule"):
        return f"{size[0]:.5f} {size[1]:.5f}"
    if geom_type == "sphere":
        return f"{size[0]:.5f}"
    raise ValueError(f"Unsupported geom_type: {geom_type!r}")


def _compute_diag_inertia(dev: DeviceSpec) -> Tuple[float, float, float]:
    """Compute realistic positive-definite diagonal inertia tensor for MuJoCo 4.1.0."""
    m = max(dev.load_mass_kg, 0.001)
    sx, sy, sz = dev.geom_size_m
    if dev.geom_type == "box":
        ixx = m * ((2 * sy) ** 2 + (2 * sz) ** 2) / 12.0
        iyy = m * ((2 * sx) ** 2 + (2 * sz) ** 2) / 12.0
        izz = m * ((2 * sx) ** 2 + (2 * sy) ** 2) / 12.0
    elif dev.geom_type in ("cylinder", "capsule"):
        r, h = sx, 2.0 * sy
        ixx = m * (3.0 * r * r + h * h) / 12.0
        iyy = ixx
        izz = 0.5 * m * r * r
    else:  # sphere
        r = sx
        i_val = 0.4 * m * r * r
        ixx = iyy = izz = i_val
    floor_i = 1.0e-7
    return (max(ixx, floor_i), max(iyy, floor_i), max(izz, floor_i))


def build_device_mjcf_body(dev: DeviceSpec) -> str:
    """
    Generate a clean, collision-enabled MuJoCo 4.1.0 `<body ...>` XML block for
    instantiating `dev` inside any TendoBrick worldbody scene.

    - Primary DOF matches `setpoint_unit` (`hinge` for `"rad"`, `slide` for `"m"`).
    - Compound `push_and_turn` mechanisms include a real second coaxial slide joint.
    - `cascaded_recoil` mechanisms include an explicit preloaded recoil slide + target
      workpiece fastener slide joint so full recoil & flush-drive physics run natively.
    """
    px, py, pz = dev.target_pos_xyz_m
    ax, ay, az = dev.joint_axis
    r_lo, r_hi = dev.joint_range
    ixx, iyy, izz = _compute_diag_inertia(dev)
    size_str = _format_geom_size(dev.geom_type, dev.geom_size_m)
    jtype = "hinge" if dev.setpoint_unit == "rad" else "slide"
    # Give every primary joint realistic positive armature for RK4 numerical stability
    armature = 1.0e-4 if jtype == "hinge" else 5.0e-3

    # Domain color palette for clean MuJoCo visual inspection
    rgba_by_domain = {
        "scientific_lab": "0.20 0.55 0.85 1",
        "cascaded_tools": "0.90 0.45 0.12 1",
        "home_appliances": "0.30 0.72 0.45 1",
        "industrial_workshop": "0.82 0.22 0.22 1",
        "medical_assistive": "0.18 0.75 0.78 1",
        "office_electronics": "0.52 0.42 0.82 1",
        "agriculture_utility": "0.55 0.70 0.20 1",
    }
    rgba = rgba_by_domain[dev.domain]

    extra_joints: List[str] = []
    if dev.mechanism_type == "push_and_turn" and dev.secondary_setpoint is not None:
        sec_max = max(abs(dev.secondary_setpoint) * 1.5, 0.010)
        extra_joints.append(
            f'      <joint name="{dev.device_id}_axial_j" type="slide" '
            f'axis="{ax:.5f} {ay:.5f} {az:.5f}" limited="true" '
            f'range="0.0 {sec_max:.5f}" damping="3.0" frictionloss="1.0" '
            f'stiffness="1200.0" armature="0.005"/>'
        )
    elif dev.mechanism_type == "cascaded_recoil":
        extra_joints.append(
            f'      <joint name="{dev.device_id}_recoil_slide_j" type="slide" '
            f'axis="{-ax:.5f} {-ay:.5f} {-az:.5f}" limited="true" '
            f'range="-0.004 0.030" damping="{dev.joint_damping:.4f}" '
            f'frictionloss="{dev.coulomb_friction:.4f}" '
            f'stiffness="{dev.stiffness:.4f}" armature="0.01"/>'
        )

    extra_xml = ("\n" + "\n".join(extra_joints)) if extra_joints else ""

    return (
        f'    <body name="{dev.device_id}_mount" pos="{px:.5f} {py:.5f} {pz:.5f}">\n'
        f'      <geom name="{dev.device_id}_base_geom" type="box" pos="0 0 -0.020" '
        f'size="0.025 0.025 0.008" rgba="0.35 0.35 0.38 1" contype="1" conaffinity="1"/>\n'
        f'      <body name="{dev.device_id}_body" pos="0 0 0">\n'
        f'        <inertial pos="0 0 0" mass="{dev.load_mass_kg:.5f}" '
        f'diaginertia="{ixx:.6e} {iyy:.6e} {izz:.6e}"/>\n'
        f'        <joint name="{dev.device_id}_j" type="{jtype}" '
        f'axis="{ax:.5f} {ay:.5f} {az:.5f}" limited="true" '
        f'range="{r_lo:.6f} {r_hi:.6f}" damping="{dev.joint_damping:.6f}" '
        f'frictionloss="{dev.coulomb_friction:.6f}" stiffness="{dev.stiffness:.6f}" '
        f'armature="{armature:.6f}"/>{extra_xml}\n'
        f'        <geom name="{dev.device_id}_geom" type="{dev.geom_type}" '
        f'size="{size_str}" rgba="{rgba}" condim="3" friction="0.8 0.01 0.001" '
        f'contype="1" conaffinity="1"/>\n'
        f'        <site name="{dev.device_id}_interact_site" pos="0 0 0" size="0.004" '
        f'rgba="1.0 0.85 0.1 1"/>\n'
        f'      </body>\n'
        f'    </body>'
    )


def build_standalone_device_mjcf(dev: DeviceSpec, timestep: float = 0.0005) -> str:
    """Wrap `build_device_mjcf_body(dev)` into a complete MuJoCo 4.1.0 MJCF XML document."""
    body_xml = build_device_mjcf_body(dev)
    return (
        f'<mujoco model="{dev.device_id}">\n'
        f'  <compiler angle="radian" autolimits="true"/>\n'
        f'  <option timestep="{timestep}" integrator="RK4" gravity="0 0 -9.81"/>\n'
        f'  <worldbody>\n'
        f'    <geom name="floor" type="plane" pos="0 0 0" size="1.0 1.0 0.05" '
        f'contype="1" conaffinity="1"/>\n'
        f'{body_xml}\n'
        f'  </worldbody>\n'
        f'</mujoco>\n'
    )


# =============================================================================
# SELF-AUDIT & PHYSICAL VALIDATION
# =============================================================================


def validate_device_zoo(devices: Sequence[DeviceSpec] = DEVICES) -> Dict[str, Any]:
    """
    Exhaustively validate counts, uniqueness, domain quotas, adapter coverage,
    mechanism coverage, TendoBrick v1.3.1 500 mm workspace reachability, and
    physical parameter consistency across all 112 devices.
    """
    errors: List[str] = []

    if len(devices) != 112:
        errors.append(f"Expected 112 devices, found {len(devices)}")

    ids = [d.device_id for d in devices]
    if len(set(ids)) != len(ids):
        dups = [k for k, v in Counter(ids).items() if v > 1]
        errors.append(f"Duplicate device_ids found: {dups}")

    names = [d.name for d in devices]
    if len(set(names)) != len(names):
        dups = [k for k, v in Counter(names).items() if v > 1]
        errors.append(f"Duplicate device names found: {dups}")

    domain_counts = Counter(d.domain for d in devices)
    if dict(domain_counts) != EXPECTED_DOMAIN_COUNTS:
        errors.append(
            f"Domain count mismatch: got {dict(domain_counts)}, expected {EXPECTED_DOMAIN_COUNTS}"
        )

    adapter_counts = Counter(d.required_adapter for d in devices)
    missing_adapters = set(ADAPTER_CATALOG) - set(adapter_counts)
    if missing_adapters:
        errors.append(f"Missing required adapters: {sorted(missing_adapters)}")

    mech_counts = Counter(d.mechanism_type for d in devices)
    missing_mechs = set(VALID_MECHANISM_TYPES) - set(mech_counts)
    if missing_mechs:
        errors.append(f"Missing mechanism_types: {sorted(missing_mechs)}")

    mandatory_ids = {
        # All 6 optical microscope mechanisms
        "sci_microscope_coarse_focus",
        "sci_microscope_fine_focus",
        "sci_microscope_xy_stage_x",
        "sci_microscope_xy_stage_y",
        "sci_microscope_objective_turret",
        "sci_microscope_illumination_dimmer",
        # All 12 cascaded tools
        "cas_nail_gun_into_machine_frame",
        "cas_cordless_drill_drive_screw",
        "cas_micropipette_aspirate_dispense",
        "cas_adjustable_wrench_hex_nut",
        "cas_multimeter_probe_pcb",
        "cas_medical_syringe_vial_inject",
        "cas_soldering_iron_pcb_joint",
        "cas_vernier_caliper_measure_part",
        "cas_trigger_spray_bottle_clean",
        "cas_torque_screwdriver_trimpot",
        "cas_heat_gun_shrink_tubing",
        "cas_staple_gun_fasten_tag",
    }
    missing_mandatory = mandatory_ids - set(ids)
    if missing_mandatory:
        errors.append(f"Missing mandatory device IDs: {sorted(missing_mandatory)}")

    max_shoulder_dist = 0.0
    min_shoulder_dist = 1e9

    for d in devices:
        # Enum checks
        if d.domain not in EXPECTED_DOMAIN_COUNTS:
            errors.append(f"{d.device_id}: invalid domain {d.domain!r}")
        if d.mechanism_type not in VALID_MECHANISM_TYPES:
            errors.append(f"{d.device_id}: invalid mechanism_type {d.mechanism_type!r}")
        if d.required_adapter not in ADAPTER_CATALOG:
            errors.append(f"{d.device_id}: invalid required_adapter {d.required_adapter!r}")
        if d.arm_tier not in VALID_ARM_TIERS:
            errors.append(f"{d.device_id}: invalid arm_tier {d.arm_tier!r}")
        if d.setpoint_unit not in ("rad", "m"):
            errors.append(f"{d.device_id}: invalid setpoint_unit {d.setpoint_unit!r}")

        # Workspace reachability inside TendoBrick v1.3.1 500 mm envelope
        x, y, z = d.target_pos_xyz_m
        r_xy = math.hypot(x, y)
        r_origin = math.sqrt(x * x + y * y + z * z)
        r_shoulder = d.shoulder_distance_m
        max_shoulder_dist = max(max_shoulder_dist, r_shoulder)
        min_shoulder_dist = min(min_shoulder_dist, r_shoulder)

        if not (0.18 <= r_shoulder <= 0.47):
            errors.append(
                f"{d.device_id}: shoulder distance {r_shoulder:.4f} m outside [0.18, 0.47] m"
            )
        if not (0.18 <= r_origin <= 0.49):
            errors.append(
                f"{d.device_id}: origin distance {r_origin:.4f} m outside [0.18, 0.49] m"
            )
        if r_xy < 0.16:
            errors.append(
                f"{d.device_id}: horizontal radius {r_xy:.4f} m too close to Ø190 mm carousel"
            )
        if z < MIN_FLOOR_CLEARANCE_Z_M:
            errors.append(
                f"{d.device_id}: z={z:.4f} m below floor clearance {MIN_FLOOR_CLEARANCE_Z_M} m"
            )
        az_deg = abs(math.degrees(math.atan2(y, x)))
        if az_deg > 165.0:
            errors.append(f"{d.device_id}: J1 azimuth {az_deg:.1f} deg exceeds ±165 deg safe band")

        # Joint axis normalization & range validity
        ax_norm = math.sqrt(sum(c * c for c in d.joint_axis))
        if abs(ax_norm - 1.0) > 1e-3:
            errors.append(f"{d.device_id}: joint_axis not unit length ({ax_norm:.5f})")
        lo, hi = d.joint_range
        if not (lo <= 0.0 <= hi and lo <= d.target_setpoint <= hi and lo < hi):
            errors.append(
                f"{d.device_id}: joint_range {d.joint_range} does not contain 0 and target {d.target_setpoint}"
            )

        # Physical dynamics validity
        if d.joint_damping <= 0.0:
            errors.append(f"{d.device_id}: joint_damping must be > 0")
        if d.coulomb_friction < 0.0:
            errors.append(f"{d.device_id}: coulomb_friction must be >= 0")
        if d.stiffness < 0.0:
            errors.append(f"{d.device_id}: stiffness must be >= 0")
        if d.detent_torque_nm < 0.0:
            errors.append(f"{d.device_id}: detent_torque_nm must be >= 0")
        if d.mechanism_type == "rotary_detent" and d.detent_torque_nm <= 0.0:
            errors.append(f"{d.device_id}: rotary_detent must have detent_torque_nm > 0")
        if d.breakaway_force_or_torque <= 0.0:
            errors.append(f"{d.device_id}: breakaway_force_or_torque must be > 0")
        if d.breakaway_force_or_torque < d.coulomb_friction - 1e-9:
            errors.append(
                f"{d.device_id}: breakaway ({d.breakaway_force_or_torque}) < coulomb ({d.coulomb_friction})"
            )
        if d.load_mass_kg <= 0.0:
            errors.append(f"{d.device_id}: load_mass_kg must be > 0")
        if d.target_setpoint == 0.0:
            errors.append(f"{d.device_id}: target_setpoint must be non-zero")
        if d.tolerance <= 0.0 or d.tolerance >= abs(d.target_setpoint):
            errors.append(
                f"{d.device_id}: tolerance {d.tolerance} invalid for target {d.target_setpoint}"
            )
        if d.max_safe_contact_force_n <= 0.0:
            errors.append(f"{d.device_id}: max_safe_contact_force_n must be > 0")
        if not (0.0 < d.nominal_actuation_force_n <= d.max_safe_contact_force_n):
            errors.append(
                f"{d.device_id}: nominal_actuation_force_n ({d.nominal_actuation_force_n}) "
                f"exceeds max_safe_contact_force_n ({d.max_safe_contact_force_n})"
            )

        # Recoil checks
        if d.mechanism_type == "cascaded_recoil":
            if d.recoil_impulse_n_ms is None:
                errors.append(f"{d.device_id}: cascaded_recoil requires recoil_impulse_n_ms")
            else:
                peak_n, dur_ms = d.recoil_impulse_n_ms
                if peak_n <= 0.0 or dur_ms <= 0.0:
                    errors.append(f"{d.device_id}: invalid recoil_impulse_n_ms {d.recoil_impulse_n_ms}")
        elif d.recoil_impulse_n_ms is not None:
            errors.append(f"{d.device_id}: unexpected recoil_impulse_n_ms on {d.mechanism_type}")

        # Description & human action non-empty
        if len(d.description.strip()) < 20:
            errors.append(f"{d.device_id}: description too short")
        if len(d.human_equivalent_action.strip()) < 15:
            errors.append(f"{d.device_id}: human_equivalent_action too short")

    # Spot-check critical physics constraints from TendoBrick v1.3.1 spec
    fine_focus = DEVICES_BY_ID["sci_microscope_fine_focus"]
    fine_z_tol_m = fine_focus.tolerance / (2.0 * math.pi) * fine_focus.stage_params["optical_pitch_m_per_rev"]
    if fine_z_tol_m >= 0.5e-6:
        errors.append(f"sci_microscope_fine_focus optical Z tolerance {fine_z_tol_m*1e6:.4f} um >= 0.5 um")

    bal = DEVICES_BY_ID["sci_analytical_balance_draft_shield"]
    if bal.max_safe_contact_force_n >= 3.0:
        errors.append(f"sci_analytical_balance_draft_shield ceiling {bal.max_safe_contact_force_n} N >= 3.0 N")

    ind_touch = DEVICES_BY_ID["home_induction_capacitive_touch"]
    if not (ind_touch.nominal_actuation_force_n < 1.5 and ind_touch.max_safe_contact_force_n <= 1.5):
        errors.append("home_induction_capacitive_touch violates < 1.5 N fragile ceiling")

    phone = DEVICES_BY_ID["off_smartphone_touchscreen_tap_swipe"]
    if not (phone.nominal_actuation_force_n < 1.5 and phone.max_safe_contact_force_n <= 1.5):
        errors.append("off_smartphone_touchscreen_tap_swipe violates < 1.5 N fragile ceiling")

    seedling = DEVICES_BY_ID["agr_seedling_plug_pick_place"]
    if not (seedling.nominal_actuation_force_n < 3.0 and seedling.max_safe_contact_force_n <= 3.0):
        errors.append("agr_seedling_plug_pick_place violates < 3.0 N fragile ceiling")

    if errors:
        raise ValueError("Device zoo validation failed:\n  - " + "\n  - ".join(errors))

    return {
        "total_devices": len(devices),
        "domains": dict(domain_counts),
        "adapters": dict(sorted(adapter_counts.items())),
        "mechanisms": dict(sorted(mech_counts.items())),
        "arm_tiers": dict(Counter(d.arm_tier for d in devices)),
        "shoulder_distance_range_m": [round(min_shoulder_dist, 4), round(max_shoulder_dist, 4)],
        "microscope_fine_focus_optical_z_tol_um": round(fine_z_tol_m * 1e6, 4),
    }


if __name__ == "__main__":
    import json

    report = validate_device_zoo(DEVICES)
    print(json.dumps(report, indent=2))
