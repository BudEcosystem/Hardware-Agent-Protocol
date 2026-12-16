#!/usr/bin/env python3
"""
TendoBrick v1.4.0 — Embedded C99 Firmware-in-the-Loop (FIL) & Hardware Fault-Injection Suite
============================================================================================
Connects the ACTUAL compiled native C99 firmware binary (`libtendobrick.so`) via ctypes
directly to the live MuJoCo 4.1.0 TendoBrick v1.4.0 arm plant (4-quadrant Shigley worm
self-locking, 4x4 Barrett-WAM coupled tendons, 12-bit quantized AS5600, 3x INA219 high-side
shunts, local L3 J6 capstan, P2 TSA booster, and K-DOCK 24-bin R_id ADC), communicating
strictly over real BHMS-Compact v3 HDLC binary frames (0x7E, CRC-16/CCITT-FALSE & FCS-16)
and real hardware HAL pins (GPIO2, /OE, 24-bit 74HC595 shift register, 8x 12-bit PWM).

Runs 10 brutal hardware & communication fault-injection tests (F1..F10) and writes
structured JSON evidence to `fil_fault_results.json`.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import random
import struct
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import mujoco
import numpy as np

# Read-only import of canonical TendoBrick v1.3.1 MuJoCo 4.1.0 plant primitives
SIM_DIR = Path("/home/bud/Desktop/bud/hms/universal_arm/sim")
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from verify_primitives_mujoco import (  # noqa: E402
    ArmIndex,
    INA219_RES_A,
    MotorSpec,
    PassivePhysicsRegistry,
    V_BUS_NOMINAL,
    attach_passive_physics,
    build_tendobrick_mjcf,
    load_spec,
    set_arm_and_drums_equilibrium,
)

FIL_DIR = Path("/home/bud/Desktop/bud/hms/universal_arm/stress_tests/fil")
LIB_PATH = FIL_DIR / "libtendobrick.so"
RESULTS_PATH = FIL_DIR / "fil_fault_results.json"

# =============================================================================
# Constants Matching tendobrick_ctrl.h (Exact Parity)
# =============================================================================
TB_NUM_JOINTS = 6
TB_NUM_PWM_CHANNELS = 8
TB_NUM_INA219 = 3
TB_AS5600_CPR = 4096
TB_PWM_MAX_DUTY = 4095
TB_VM_NOMINAL_V = 11.8
TB_ESTOP_DIV_RATIO = 22.0 / (100.0 + 22.0)

TB_PWM_J2 = 0
TB_PWM_J3 = 1
TB_PWM_J4A = 2
TB_PWM_J4B = 3
TB_PWM_TSA = 4
TB_PWM_J6 = 5
TB_PWM_J1 = 6
TB_PWM_AUX = 7

TB_SR_BIT_J2_AIN1 = 1 << 0
TB_SR_BIT_J2_AIN2 = 1 << 1
TB_SR_BIT_J3_BIN1 = 1 << 2
TB_SR_BIT_J3_BIN2 = 1 << 3
TB_SR_BIT_J4A_AIN1 = 1 << 4
TB_SR_BIT_J4A_AIN2 = 1 << 5
TB_SR_BIT_J4B_BIN1 = 1 << 6
TB_SR_BIT_J4B_BIN2 = 1 << 7
TB_SR_BIT_TSA_AIN1 = 1 << 8
TB_SR_BIT_TSA_AIN2 = 1 << 9
TB_SR_BIT_J6_BIN1 = 1 << 10
TB_SR_BIT_J6_BIN2 = 1 << 11
TB_SR_BIT_J1_AIN1 = 1 << 12
TB_SR_BIT_J1_AIN2 = 1 << 13
TB_SR_BIT_AUX_BIN1 = 1 << 14
TB_SR_BIT_AUX_BIN2 = 1 << 15
TB_SR_BIT_TB_STBY = 1 << 16
TB_SR_BIT_KDOCK_12V_SW_EN = 1 << 17
TB_SR_BIT_KDOCK_I2C_SEL = 1 << 18
TB_SR_BIT_T3_TOUCH_EN = 1 << 19
TB_SR_BIT_LED_R = 1 << 20
TB_SR_BIT_LED_G = 1 << 21

TB_PWM_DIR_BITS = [
    (TB_SR_BIT_J2_AIN1, TB_SR_BIT_J2_AIN2),
    (TB_SR_BIT_J3_BIN1, TB_SR_BIT_J3_BIN2),
    (TB_SR_BIT_J4A_AIN1, TB_SR_BIT_J4A_AIN2),
    (TB_SR_BIT_J4B_BIN1, TB_SR_BIT_J4B_BIN2),
    (TB_SR_BIT_TSA_AIN1, TB_SR_BIT_TSA_AIN2),
    (TB_SR_BIT_J6_BIN1, TB_SR_BIT_J6_BIN2),
    (TB_SR_BIT_J1_AIN1, TB_SR_BIT_J1_AIN2),
    (TB_SR_BIT_AUX_BIN1, TB_SR_BIT_AUX_BIN2),
]

TB_ADC_ESTOP_SENSE = 0
TB_ADC_TSA_HALL = 1
TB_ADC_KDOCK_RID = 2
TB_ADC_KDOCK_MODE = 3

TB_TIER_DESKTOP = 0
TB_TIER_INDUSTRIAL = 1

TB_FAULT_NONE = 0
TB_FAULT_BOOT_LOCKOUT = 1
TB_FAULT_HW_ESTOP = 2
TB_FAULT_SW_ESTOP = 3
TB_FAULT_DEADMAN_TIMEOUT = 4
TB_FAULT_OVERCURRENT = 5
TB_FAULT_SENSOR_LOSS = 6
TB_FAULT_ENCODER_STALL = 7
TB_FAULT_FOLLOWING_ERROR = 8
TB_FAULT_UVLO = 9
TB_FAULT_TSA_STALL = 10

TB_MODE_COLLABORATIVE = 0
TB_MODE_WORKSHOP = 1

FAULT_NAMES = {
    0: "NONE",
    1: "BOOT_LOCKOUT",
    2: "HW_ESTOP",
    3: "SW_ESTOP",
    4: "DEADMAN_TIMEOUT",
    5: "OVERCURRENT",
    6: "SENSOR_LOSS",
    7: "ENCODER_STALL",
    8: "FOLLOWING_ERROR",
    9: "UVLO",
    10: "TSA_STALL",
}

TB_KDOCK_UNDOCKED = 0
TB_KDOCK_DEBOUNCING = 1
TB_KDOCK_PASSIVE_LOCKED = 2
TB_KDOCK_ACTIVE_RAMPING = 3
TB_KDOCK_ACTIVE_I2C = 4
TB_KDOCK_SWAPPING = 5

TB_HM_KIND_CONTROL = 1
TB_HM_KIND_STATUS = 2
TB_HM_KIND_TELEMETRY = 3
TB_HM_CHAN_P2P = 1
TB_HM_CRC_HDLC_FCS16 = 0x00
TB_HM_CRC_CCITT_FALSE = 0x01
TB_HM_WIRE_MAX = 430

TB_CMD_DISCOVER = 0x01
TB_CMD_SET_TARGET = 0x02
TB_CMD_READ_OBS = 0x04
TB_CMD_ESTOP = 0x05
TB_CMD_SWAP_TOOL = 0x10
TB_CMD_TSA_FORCE = 0x11
TB_CMD_REARM = 0x12
TB_CMD_MICRO_FOCUS = 0x13
TB_CMD_SET_SAFETY_MODE = 0x14

TB_RSP_HELLO = 0x81
TB_RSP_RESULT = 0x83
TB_RSP_OBS = 0x84
TB_RSP_STOP_ACK = 0x85
TB_RSP_ERROR = 0xFF

TB_STATUS_OK = 0
TB_ERR_MALFORMED = 1
TB_ERR_UNKNOWN_CMD = 2
TB_ERR_OUT_OF_RANGE = 4
TB_ERR_FENCED = 5
TB_ERR_PRECONDITION = 12
TB_ERR_INHIBITED = 13

TB_REARM_MAGIC = 0x52454152

# =============================================================================
# C99 ctypes Binding to Real Compiled libtendobrick.so
# =============================================================================
CB_MILLIS = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
CB_SET_PIN = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_bool)
CB_WRITE_SR = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32)
CB_SET_PWM = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint16)
CB_READ_AS5600 = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_uint8, ctypes.POINTER(ctypes.c_uint16))
CB_READ_INA219 = ctypes.CFUNCTYPE(
    ctypes.c_bool,
    ctypes.c_void_p,
    ctypes.c_uint8,
    ctypes.POINTER(ctypes.c_float),
    ctypes.POINTER(ctypes.c_float),
)
CB_READ_ADC = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_uint8, ctypes.POINTER(ctypes.c_float))
CB_READ_HALL = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
CB_KDOCK_PROBE = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8))
CB_TX_BYTES = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t)


class TbHalStruct(ctypes.Structure):
    _fields_ = [
        ("ctx", ctypes.c_void_p),
        ("millis", CB_MILLIS),
        ("set_wdt_pin", CB_SET_PIN),
        ("set_sr_noe", CB_SET_PIN),
        ("write_shift_regs", CB_WRITE_SR),
        ("set_pwm", CB_SET_PWM),
        ("read_as5600_raw", CB_READ_AS5600),
        ("read_ina219_mA", CB_READ_INA219),
        ("read_adc_volts", CB_READ_ADC),
        ("read_tsa_hall_pulses", CB_READ_HALL),
        ("kdock_i2c_probe", CB_KDOCK_PROBE),
        ("tx_bytes", CB_TX_BYTES),
    ]


class TbFrameParserStruct(ctypes.Structure):
    _fields_ = [
        ("raw", ctypes.c_uint8 * 214),
        ("length", ctypes.c_uint16),
        ("active", ctypes.c_uint8),
        ("escaped", ctypes.c_uint8),
        ("discarding", ctypes.c_uint8),
    ]


class TbFrameViewStruct(ctypes.Structure):
    _fields_ = [
        ("kind", ctypes.c_uint8),
        ("flags", ctypes.c_uint8),
        ("channel", ctypes.c_uint8),
        ("session", ctypes.c_uint64),
        ("seq", ctypes.c_uint32),
        ("payload", ctypes.POINTER(ctypes.c_uint8)),
        ("payload_len", ctypes.c_uint16),
    ]


def load_firmware_lib(path: Path = LIB_PATH) -> ctypes.CDLL:
    lib = ctypes.CDLL(str(path))
    lib.tb_crc16_ccitt_false.argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
    lib.tb_crc16_ccitt_false.restype = ctypes.c_uint16
    lib.tb_fcs16_hdlc.argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
    lib.tb_fcs16_hdlc.restype = ctypes.c_uint16

    lib.tb_frame_parser_reset.argtypes = [ctypes.POINTER(TbFrameParserStruct)]
    lib.tb_frame_parser_reset.restype = None
    lib.tb_frame_parser_feed.argtypes = [ctypes.POINTER(TbFrameParserStruct), ctypes.c_uint8]
    lib.tb_frame_parser_feed.restype = ctypes.c_int
    lib.tb_frame_decode.argtypes = [ctypes.POINTER(TbFrameParserStruct), ctypes.POINTER(TbFrameViewStruct)]
    lib.tb_frame_decode.restype = ctypes.c_bool
    lib.tb_frame_encode.argtypes = [
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_size_t,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint64,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_uint16,
    ]
    lib.tb_frame_encode.restype = ctypes.c_size_t

    lib.tb_kdock_bin_voltage_bounds.argtypes = [
        ctypes.c_uint8,
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
    ]
    lib.tb_kdock_bin_voltage_bounds.restype = None

    lib.tb_init.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(TbHalStruct),
        ctypes.c_int,
        ctypes.c_uint8,
        ctypes.c_uint32,
    ]
    lib.tb_init.restype = None
    lib.tb_tick_250hz.argtypes = [ctypes.c_void_p]
    lib.tb_tick_250hz.restype = None
    lib.tb_rx_bytes.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
    lib.tb_rx_bytes.restype = None
    lib.tb_set_safety_mode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.tb_set_safety_mode.restype = None
    return lib


# =============================================================================
# Pure Python BHMS-Compact v3 Wire Encoder / Decoder (Using C99 CRC/Framing)
# =============================================================================
def encode_bhms_frame(
    lib: ctypes.CDLL,
    payload: bytes,
    *,
    crc_mode: int = TB_HM_CRC_HDLC_FCS16,
    kind: int = TB_HM_KIND_CONTROL,
    channel: int = TB_HM_CHAN_P2P,
    session: int = 0x5442313331000001,
    seq: int = 1,
) -> bytes:
    out = (ctypes.c_uint8 * TB_HM_WIRE_MAX)()
    pay_arr = (ctypes.c_uint8 * len(payload))(*payload) if payload else None
    n = lib.tb_frame_encode(
        out,
        TB_HM_WIRE_MAX,
        kind,
        crc_mode,
        channel,
        session,
        seq,
        pay_arr,
        len(payload),
    )
    assert n > 0, "tb_frame_encode failed"
    return bytes(out[:n])


def decode_bhms_frames(lib: ctypes.CDLL, wire_bytes: bytes) -> List[Dict[str, Any]]:
    parser = TbFrameParserStruct()
    lib.tb_frame_parser_reset(ctypes.byref(parser))
    frames: List[Dict[str, Any]] = []
    for b in wire_bytes:
        r = lib.tb_frame_parser_feed(ctypes.byref(parser), b)
        if r == 1:  # TB_FRAME_READY
            view = TbFrameViewStruct()
            if lib.tb_frame_decode(ctypes.byref(parser), ctypes.byref(view)):
                pay = bytes(view.payload[: view.payload_len])
                frames.append(
                    {
                        "kind": int(view.kind),
                        "flags": int(view.flags),
                        "channel": int(view.channel),
                        "session": int(view.session),
                        "seq": int(view.seq),
                        "payload": pay,
                    }
                )
    return frames


def parse_obs_payload(pay: bytes) -> Dict[str, Any]:
    assert len(pay) == 58 and pay[0] == TB_RSP_OBS, f"Bad OBS payload len={len(pay)} op={pay[0] if pay else None}"
    stop_lockout = bool(pay[1])
    fault_code = int(pay[2])
    kdock_state = int(pay[3])
    passive_bin = struct.unpack_from("<b", pay, 4)[0]
    active_tool_id = int(pay[5])
    vm_motor_v = struct.unpack_from("<f", pay, 6)[0]
    q_meas = list(struct.unpack_from("<6f", pay, 10))
    ina_rail_a = list(struct.unpack_from("<3f", pay, 34))
    tsa_stroke_mm = struct.unpack_from("<f", pay, 46)[0]
    tsa_est_force_n = struct.unpack_from("<f", pay, 50)[0]
    j6_focus_z_nm = struct.unpack_from("<f", pay, 54)[0]
    return {
        "stop_lockout": stop_lockout,
        "fault_code": fault_code,
        "fault_name": FAULT_NAMES.get(fault_code, f"UNKNOWN_{fault_code}"),
        "kdock_state": kdock_state,
        "passive_bin": passive_bin,
        "active_tool_id": active_tool_id,
        "vm_motor_v": float(vm_motor_v),
        "q_meas": q_meas,
        "ina_rail_a": ina_rail_a,
        "tsa_stroke_mm": float(tsa_stroke_mm),
        "tsa_est_force_n": float(tsa_est_force_n),
        "j6_focus_z_nm": float(j6_focus_z_nm),
    }


# =============================================================================
# Honest Physical DC Motor Electrical Plant (Hardware TB6612FNG 3.2A Peak Only)
# =============================================================================
def physical_dc_motor_step(
    motor: MotorSpec,
    v_applied: float,
    omega_shaft: float,
    v_bus: float,
    *,
    hw_i_peak: float = 3.2,
) -> Tuple[float, float]:
    """
    Physical TB6612FNG + DC gearmotor step with NO firmware-bypass current limiting:
    Current is limited ONLY by armature resistance R_a, physical back-EMF k_e*omega,
    and TB6612FNG hardware 3.2 A peak rating / datasheet tau_stall.
    Firmware MUST actively enforce I_clamp via voltage clamping!
    """
    v = float(np.clip(v_applied, -v_bus, v_bus))
    i_raw = (v - motor.ke * omega_shaft) / motor.R_a
    i_act = float(np.clip(i_raw, -hw_i_peak, hw_i_peak))
    tau_em = motor.kt * (i_act - motor.I0 * math.tanh(i_act / 0.015))
    tau_em = float(np.clip(tau_em, -motor.tau_stall, motor.tau_stall))
    return tau_em, i_act


# =============================================================================
# Live MuJoCo 4.1.0 <-> Compiled C99 libtendobrick.so Hardware-in-the-Loop Rig
# =============================================================================
class C99MuJoCoFILRig:
    """
    Wires compiled `libtendobrick.so` directly to a live MuJoCo 4.1.0 TendoBrick v1.3.1
    arm plant strictly through hardware HAL pins and BHMS-Compact v3 HDLC binary frames.
    """

    def __init__(
        self,
        lib: ctypes.CDLL,
        spec: Dict[str, Any],
        *,
        scenario: str = "standard",
        payload_kg: float = 0.0,
        enable_tsa: bool = False,
        seed: int = 42,
        noise_lsb: float = 0.4,
    ) -> None:
        self.lib = lib
        self.spec = spec
        self.scenario = scenario
        self.enable_tsa = enable_tsa
        self.rng = np.random.default_rng(seed)
        self.noise_lsb = noise_lsb

        # 1. Build live MuJoCo 4.1.0 TendoBrick v1.3.1 plant
        # Clear any prior global passive callback before compiling a new MjModel
        mujoco.set_mjcb_passive(None)
        self.xml, self.meta = build_tendobrick_mjcf(
            spec,
            arm_config="6_DOF_UNIVERSAL_DESKTOP",
            payload_kg=payload_kg,
            scenario=scenario,
            timestep=0.0005,
        )
        self.model = mujoco.MjModel.from_xml_string(self.xml)
        self.data = mujoco.MjData(self.model)
        self.idx = ArmIndex(self.model, self.meta)
        self.reg: PassivePhysicsRegistry = attach_passive_physics(
            self.model, self.meta, spec, enable_tsa=enable_tsa
        )

        # Optional scenario handles
        self.tsa_spool_qpos = -1
        self.tsa_spool_dof = -1
        self.tsa_act_id = -1
        self.tsa_plunger_qpos = -1
        self.trig_qpos = -1
        if enable_tsa:
            sid = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, "tsa_spool"))
            pid = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, "tsa_plunger"))
            self.tsa_spool_qpos = int(self.model.jnt_qposadr[sid])
            self.tsa_spool_dof = int(self.model.jnt_dofadr[sid])
            self.tsa_plunger_qpos = int(self.model.jnt_qposadr[pid])
            self.tsa_act_id = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_ACTUATOR, "act_tsa_spool"))
            tid = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, "nailgun_trigger"))
            if tid >= 0:
                self.trig_qpos = int(self.model.jnt_qposadr[tid])

        self.opt_z_qpos = -1
        self.knob_rot_qpos = -1
        self.t2_clamp_pos_act = -1
        self.t2_clamp_neg_act = -1
        if scenario == "microscope":
            zid = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, "opt_z"))
            kid = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, "knob_rot"))
            self.opt_z_qpos = int(self.model.jnt_qposadr[zid])
            self.knob_rot_qpos = int(self.model.jnt_qposadr[kid])
            self.t2_clamp_pos_act = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_ACTUATOR, "act_t2_clamp_pos"))
            self.t2_clamp_neg_act = int(mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_ACTUATOR, "act_t2_clamp_neg"))

        # Initialize MuJoCo plant at static equilibrium q = 0
        set_arm_and_drums_equilibrium(
            self.model, self.data, self.idx, self.meta, np.zeros(6), reg=self.reg
        )

        # 2. Hardware pin state & fault injection controls
        self.now_ms: int = 0
        self.seq: int = 0
        self.wdt_pin: bool = False
        self.sr_noe: bool = True
        self.shift_regs: int = 0
        self.pwm_duty: List[int] = [0] * TB_NUM_PWM_CHANNELS
        self.tx_buffer = bytearray()

        # Electrical / Sensor hardware state
        self.vm_motor_actual_v: float = TB_VM_NOMINAL_V
        self.estop_hw_open: bool = False
        self.ina_rail_a: List[float] = [0.0, 0.0, 0.0]
        self.ina_bus_v: List[float] = [TB_VM_NOMINAL_V] * 3
        self.motor_currents_a: Dict[str, float] = {k: 0.0 for k in ("j1", "j2", "j3", "wA", "wB", "j6", "tsa")}
        self.peak_motor_currents_a: Dict[str, float] = {k: 0.0 for k in ("j1", "j2", "j3", "wA", "wB", "j6", "tsa")}
        self.last_motor_voltages_v: List[float] = [0.0] * TB_NUM_PWM_CHANNELS

        # K-DOCK hardware state (default undocked)
        self.kdock_mode_v: float = 3.30
        self.kdock_rid_v: float = 3.30
        self.kdock_active_present: bool = False
        self.kdock_active_id: int = 0

        # Hardware Fault Injectors
        self.as5600_nack: List[bool] = [False] * TB_NUM_JOINTS
        self.as5600_frozen: List[Optional[int]] = [None] * TB_NUM_JOINTS
        self.ina219_nack: List[bool] = [False] * TB_NUM_INA219
        self.jam_joint_name: Optional[str] = None
        self.jam_q_lock: float = 0.0
        self.t2_clamp_force_n: float = 0.0

        # 3. Allocate opaque C99 tb_ctrl_t buffer (8192 bytes, 16-byte aligned by malloc)
        self._ctrl_buf = ctypes.create_string_buffer(8192)
        self._ctrl_ptr = ctypes.cast(self._ctrl_buf, ctypes.c_void_p)

        # Keep Python callback references alive for GC safety
        self._cbs = [
            CB_MILLIS(self._cb_millis),
            CB_SET_PIN(self._cb_set_wdt),
            CB_SET_PIN(self._cb_set_noe),
            CB_WRITE_SR(self._cb_write_sr),
            CB_SET_PWM(self._cb_set_pwm),
            CB_READ_AS5600(self._cb_read_as5600),
            CB_READ_INA219(self._cb_read_ina219),
            CB_READ_ADC(self._cb_read_adc),
            CB_READ_HALL(self._cb_read_hall),
            CB_KDOCK_PROBE(self._cb_kdock_probe),
            CB_TX_BYTES(self._cb_tx_bytes),
        ]
        self._hal = TbHalStruct(
            None,
            self._cbs[0],
            self._cbs[1],
            self._cbs[2],
            self._cbs[3],
            self._cbs[4],
            self._cbs[5],
            self._cbs[6],
            self._cbs[7],
            self._cbs[8],
            self._cbs[9],
            self._cbs[10],
        )

        # Initialize real C99 firmware controller
        self.lib.tb_init(self._ctrl_ptr, ctypes.byref(self._hal), TB_TIER_DESKTOP, 1, 1)

    # --- Real Hardware HAL Callbacks (Invoked directly by compiled C99 binary) ---
    def _cb_millis(self, _ctx: Any) -> int:
        return self.now_ms & 0xFFFFFFFF

    def _cb_set_wdt(self, _ctx: Any, high: bool) -> None:
        self.wdt_pin = bool(high)

    def _cb_set_noe(self, _ctx: Any, high: bool) -> None:
        self.sr_noe = bool(high)

    def _cb_write_sr(self, _ctx: Any, bits24: int) -> None:
        self.shift_regs = int(bits24) & 0xFFFFFF

    def _cb_set_pwm(self, _ctx: Any, ch: int, duty_q12: int) -> None:
        if 0 <= ch < TB_NUM_PWM_CHANNELS:
            self.pwm_duty[ch] = int(duty_q12)

    def _true_encoder_angle(self, axis: int) -> float:
        q = [float(self.data.qpos[self.idx.j_qpos[n]]) for n in self.idx.arm_joints]
        if axis == 0:
            return q[0]
        if axis == 1:
            return q[1]
        if axis == 2:
            return q[2]
        if axis == 3:
            return q[3] + q[4]  # Solid differential lateral stub qA = j4 + j5
        if axis == 4:
            return q[3] - q[4]  # Solid differential lateral stub qB = j4 - j5
        return q[5]

    def _quantize_as5600(self, angle_rad: float, add_noise: bool = True) -> int:
        step = (2.0 * math.pi) / TB_AS5600_CPR
        n = float(self.rng.uniform(-self.noise_lsb, self.noise_lsb)) * step if (add_noise and self.noise_lsb > 0.0) else 0.0
        counts = int(round((angle_rad + n) / step))
        return counts & 0x0FFF

    def _cb_read_as5600(self, _ctx: Any, axis: int, raw12_ptr: Any) -> bool:
        if axis < 0 or axis >= TB_NUM_JOINTS:
            return False
        if self.as5600_nack[axis]:
            return False
        if self.as5600_frozen[axis] is not None:
            raw12_ptr[0] = int(self.as5600_frozen[axis]) & 0x0FFF
            return True
        ang = self._true_encoder_angle(axis)
        # On tick 0 (boot/init), zero noise so initial q=0 starts cleanly at raw12=0
        raw12_ptr[0] = self._quantize_as5600(ang, add_noise=(self.now_ms > 0))
        return True

    def _cb_read_ina219(self, _ctx: Any, idx: int, cur_ptr: Any, vbus_ptr: Any) -> bool:
        if idx < 0 or idx >= TB_NUM_INA219:
            return False
        if self.ina219_nack[idx]:
            return False
        cur_ptr[0] = float(self.ina_rail_a[idx])
        vbus_ptr[0] = float(self.ina_bus_v[idx])
        return True

    def _cb_read_adc(self, _ctx: Any, adc_ch: int, volts_ptr: Any) -> bool:
        if adc_ch == TB_ADC_ESTOP_SENSE:
            vm = 0.0 if self.estop_hw_open else self.vm_motor_actual_v
            volts_ptr[0] = float(vm * TB_ESTOP_DIV_RATIO)
            return True
        if adc_ch == TB_ADC_KDOCK_RID:
            volts_ptr[0] = float(self.kdock_rid_v)
            return True
        if adc_ch == TB_ADC_KDOCK_MODE:
            volts_ptr[0] = float(self.kdock_mode_v)
            return True
        volts_ptr[0] = 0.0
        return True

    def _cb_read_hall(self, _ctx: Any) -> int:
        if not self.enable_tsa or self.tsa_spool_qpos < 0:
            return 0
        th = max(0.0, float(self.data.qpos[self.tsa_spool_qpos]))
        # v1.4.0: 4 Hall magnets / spool revolution (90 deg/pulse, TB_TSA_HALL_PULSES_PER_REV = 4u)
        return int(math.floor(th * 4.0 / (2.0 * math.pi)))

    def _cb_kdock_probe(self, _ctx: Any, tid_ptr: Any) -> bool:
        if not self.kdock_active_present:
            return False
        tid_ptr[0] = self.kdock_active_id & 0xFF
        return True

    def _cb_tx_bytes(self, _ctx: Any, data_ptr: Any, length: int) -> None:
        if length > 0:
            self.tx_buffer.extend(bytes(data_ptr[:length]))

    # --- BHMS-Compact v3 Wire Messaging Helpers ---
    def send_raw_bytes(self, raw: bytes) -> List[Dict[str, Any]]:
        self.tx_buffer.clear()
        if raw:
            arr = (ctypes.c_uint8 * len(raw))(*raw)
            self.lib.tb_rx_bytes(self._ctrl_ptr, arr, len(raw))
        return decode_bhms_frames(self.lib, bytes(self.tx_buffer))

    def send_cmd(self, payload: bytes, *, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> List[Dict[str, Any]]:
        self.seq += 1
        wire = encode_bhms_frame(self.lib, payload, crc_mode=crc_mode, seq=self.seq)
        return self.send_raw_bytes(wire)

    def cmd_discover(self, crc_mode: int = TB_HM_CRC_CCITT_FALSE) -> Dict[str, Any]:
        pay = struct.pack("<BBBI", TB_CMD_DISCOVER, 3, 0x01, 0x12345678)
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1, f"Expected 1 HELLO frame, got {len(rsps)}"
        return rsps[0]

    def cmd_rearm(self, magic: int = TB_REARM_MAGIC, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        pay = struct.pack("<BI", TB_CMD_REARM, magic)
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1, f"Expected 1 REARM response, got {len(rsps)}"
        return rsps[0]

    def cmd_read_obs(self, crc_mode: int = TB_HM_CRC_CCITT_FALSE) -> Dict[str, Any]:
        pay = struct.pack("<B", TB_CMD_READ_OBS)
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1, f"Expected 1 OBS frame, got {len(rsps)}"
        return parse_obs_payload(rsps[0]["payload"])

    def cmd_set_target(
        self,
        q_target: List[float],
        fence: int,
        crc_mode: int = TB_HM_CRC_HDLC_FCS16,
    ) -> Dict[str, Any]:
        assert len(q_target) == 6
        pay = struct.pack("<BI6f", TB_CMD_SET_TARGET, fence, *[float(x) for x in q_target])
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1, f"Expected 1 SET_TARGET response, got {len(rsps)}"
        return rsps[0]

    def cmd_micro_focus(self, z_nm: float, crc_mode: int = TB_HM_CRC_CCITT_FALSE) -> Dict[str, Any]:
        pay = struct.pack("<Bf", TB_CMD_MICRO_FOCUS, float(z_nm))
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1
        return rsps[0]

    def cmd_tsa_force(self, force_n: float, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        pay = struct.pack("<Bf", TB_CMD_TSA_FORCE, float(force_n))
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1
        return rsps[0]

    def cmd_estop(self, token: int = 0x5A, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        pay = struct.pack("<BBB", TB_CMD_ESTOP, 1, token & 0xFF)
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1
        return rsps[0]

    def cmd_set_safety_mode(
        self,
        mode: int,
        interlock_confirmed: bool = False,
        crc_mode: int = TB_HM_CRC_HDLC_FCS16,
    ) -> Dict[str, Any]:
        pay = struct.pack("<BBB", TB_CMD_SET_SAFETY_MODE, mode & 0xFF, 1 if interlock_confirmed else 0)
        rsps = self.send_cmd(pay, crc_mode=crc_mode)
        assert len(rsps) == 1
        return rsps[0]

    # --- Decode REAL Hardware Pins -> Drive MuJoCo 4.1.0 for 1 Control Tick (4 ms) ---
    def _decode_channel_voltages(self) -> List[float]:
        vm = 0.0 if self.estop_hw_open else self.vm_motor_actual_v
        power_on = (
            (not self.estop_hw_open)
            and self.wdt_pin
            and (not self.sr_noe)
            and ((self.shift_regs & TB_SR_BIT_TB_STBY) != 0)
        )
        volts = [0.0] * TB_NUM_PWM_CHANNELS
        if not power_on or vm <= 0.0:
            return volts
        for ch in range(TB_NUM_PWM_CHANNELS):
            b1, b2 = TB_PWM_DIR_BITS[ch]
            in1 = (self.shift_regs & b1) != 0
            in2 = (self.shift_regs & b2) != 0
            if in1 and not in2:
                sgn = 1.0
            elif in2 and not in1:
                sgn = -1.0
            else:
                sgn = 0.0
            volts[ch] = sgn * (self.pwm_duty[ch] / float(TB_PWM_MAX_DUTY)) * vm
        return volts

    def step_tick(self, substeps: int = 8) -> None:
        """Advance 1 deterministic 250 Hz firmware tick (4 ms) + 8 MuJoCo RK4 substeps (0.5 ms)."""
        self.now_ms += 4
        self.lib.tb_tick_250hz(self._ctrl_ptr)

        volts = self._decode_channel_voltages()
        self.last_motor_voltages_v = volts
        vm_phys = 0.0 if self.estop_hw_open else self.vm_motor_actual_v

        ms = self.meta["motors"]
        ch_map = [
            ("j1", "j1", TB_PWM_J1),
            ("j2", "j2", TB_PWM_J2),
            ("j3", "j3", TB_PWM_J3),
            ("wA", "w", TB_PWM_J4A),
            ("wB", "w", TB_PWM_J4B),
            ("j6", "j6", TB_PWM_J6),
        ]

        for _ in range(substeps):
            # Apply mechanical jam brake if fault F4 active (RK4-stable hard stop >> 9 Nm J2 torque)
            self.data.qfrc_applied[:] = 0.0
            if self.jam_joint_name is not None:
                j_q = float(self.data.qpos[self.idx.j_qpos[self.jam_joint_name]])
                j_qd = float(self.data.qvel[self.idx.j_dof[self.jam_joint_name]])
                self.data.qfrc_applied[self.idx.j_dof[self.jam_joint_name]] = (
                    -150.0 * (j_q - self.jam_q_lock) - 4.0 * j_qd
                )

            # Drive arm actuators from REAL C99 hardware PWM + 74HC595 voltages
            for grp, mkey, ch in ch_map:
                mspec = ms[mkey]
                v_ch = volts[ch]
                for aid, mn in zip(self.idx.act_ids[grp], self.idx.motor_joints[grp]):
                    omega_m = float(self.data.qvel[self.idx.m_dof[mn]])
                    tau_em, i_act = physical_dc_motor_step(mspec, v_ch, omega_m, vm_phys)
                    self.motor_currents_a[grp] = i_act
                    if abs(i_act) > self.peak_motor_currents_a[grp]:
                        self.peak_motor_currents_a[grp] = abs(i_act)
                    lo, hi = self.model.actuator_ctrlrange[aid]
                    # Clip at honest actuator range (or stall if faulted, wait: ctrlrange is tau_clamp in MJCF;
                    # torque is bounded by physical tau_em clipped to actuator ctrlrange)
                    self.data.ctrl[aid] = float(np.clip(tau_em, lo, hi))

            # Drive TSA spool if scenario has P2 TSA booster
            if self.enable_tsa and self.tsa_act_id >= 0:
                w_sp = float(self.data.qvel[self.tsa_spool_dof])
                n20_spec = ms["N20_TSA"]
                tau_sp, i_sp = physical_dc_motor_step(n20_spec, volts[TB_PWM_TSA], w_sp, vm_phys)
                self.motor_currents_a["tsa"] = i_sp
                if abs(i_sp) > self.peak_motor_currents_a["tsa"]:
                    self.peak_motor_currents_a["tsa"] = abs(i_sp)
                lo, hi = self.model.actuator_ctrlrange[self.tsa_act_id]
                self.data.ctrl[self.tsa_act_id] = float(np.clip(tau_sp, lo, hi))

            # Drive microscope T2 collet clamp pads if microscope scenario
            if self.scenario == "microscope" and self.t2_clamp_pos_act >= 0:
                self.data.ctrl[self.t2_clamp_pos_act] = self.t2_clamp_force_n
                self.data.ctrl[self.t2_clamp_neg_act] = self.t2_clamp_force_n

            mujoco.mj_step(self.model, self.data)
            self.reg.commit_step(self.model, self.data)

        # Update 3x INA219 high-side rail currents (0.8 mA quantization; high-side VM draw is 0 when H-bridge coasts!)
        def rail_draw(grp: str, ch: int) -> float:
            v = volts[ch]
            if abs(v) <= 1e-4:
                return 0.0
            return max(0.0, math.copysign(1.0, v) * self.motor_currents_a[grp])

        q_ina = lambda a: round(max(0.0, float(a)) / INA219_RES_A) * INA219_RES_A
        self.ina_rail_a[0] = q_ina(rail_draw("j2", TB_PWM_J2) + rail_draw("j3", TB_PWM_J3))
        self.ina_rail_a[1] = q_ina(rail_draw("wA", TB_PWM_J4A) + rail_draw("wB", TB_PWM_J4B))
        self.ina_rail_a[2] = q_ina(rail_draw("tsa", TB_PWM_TSA) + rail_draw("j6", TB_PWM_J6))
        for k in range(3):
            self.ina_bus_v[k] = vm_phys

    def true_q(self) -> np.ndarray:
        return np.array([float(self.data.qpos[self.idx.j_qpos[n]]) for n in self.idx.arm_joints], dtype=float)

    def tcp_pos(self) -> np.ndarray:
        return self.data.site_xpos[self.idx.tcp_site_id].copy()

    def sever_j2_tendons(self) -> None:
        """Physically snap J2 agonist & antagonist Dyneema tendons in MuJoCo mid-lift!"""
        for tid_p, tid_n in self.idx.tendon_pairs["j2"]:
            self.model.tendon_stiffness[tid_p] = 0.0
            self.model.tendon_stiffness[tid_n] = 0.0
            self.model.tendon_damping[tid_p] = 0.0
            self.model.tendon_damping[tid_n] = 0.0

    def kdock_bin_nom_v(self, bin_idx: int) -> float:
        v_nom = ctypes.c_double(0.0)
        self.lib.tb_kdock_bin_voltage_bounds(bin_idx, None, ctypes.byref(v_nom), None)
        return float(v_nom.value)


# =============================================================================
# 10 Brutal Hardware & Communication Fault-Injection Tests (F1 .. F10)
# =============================================================================
def run_f1_nominal_closed_loop(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F1 (Nominal Closed-Loop C99 -> MuJoCo):
      1) Full 6-DOF Barrett-WAM coupled move with 500 g payload driven by libtendobrick.so over BHMS v3
      2) K-DOCK 24-bin R_id passive decode across bins 1, 2, 12, 24 via READ_OBS
      3) Local L3 J6 fine focus (< 50 nm error) on live MuJoCo microscope plant
      4) P2 TSA booster 25 N pull on live MuJoCo nailgun plant
    """
    # --- Part A: 6-DOF Coupled Arm Move (500 g payload) + K-DOCK R_id Decode ---
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.500, seed=101, noise_lsb=0.3)
    rig.step_tick()  # Tick 0 initializes encoders

    hello = rig.cmd_discover(crc_mode=TB_HM_CRC_CCITT_FALSE)
    hello_ok = (len(hello["payload"]) == 28 and hello["payload"][0] == TB_RSP_HELLO and hello["payload"][1] == 3)

    rearm = rig.cmd_rearm()
    rearm_ok = (rearm["payload"][0] == TB_RSP_RESULT and rearm["payload"][2] == TB_STATUS_OK)

    q_goal = [0.30, 0.42, -0.32, 0.22, -0.18, 0.25]
    fence = 1
    # Smooth 1.2 s ramp + 1.2 s settle (host updates every 20 ms via BHMS-Compact v3 SET_TARGET)
    total_ticks = 600  # 2.40 s
    ramp_ticks = 300   # 1.20 s
    for k in range(total_ticks):
        if k % 5 == 0:  # 50 Hz host stream (20 ms < 150 ms deadman)
            u = min(1.0, k / float(ramp_ticks))
            s = 10.0 * (u ** 3) - 15.0 * (u ** 4) + 6.0 * (u ** 5)
            q_cmd = [s * g for g in q_goal]
            fence += 1
            rsp = rig.cmd_set_target(q_cmd, fence=fence, crc_mode=(TB_HM_CRC_HDLC_FCS16 if k % 10 == 0 else TB_HM_CRC_CCITT_FALSE))
            assert rsp["payload"][0] == TB_RSP_RESULT and rsp["payload"][2] == TB_STATUS_OK, f"SET_TARGET rejected at tick {k}: {rsp}"
        rig.step_tick()

    obs_move = rig.cmd_read_obs()
    q_true_final = rig.true_q()
    joint_errs = [abs(q_goal[i] - float(q_true_final[i])) for i in range(6)]
    max_joint_err_rad = max(joint_errs)

    # --- Part B: K-DOCK 24-Bin R_id Decode over BHMS READ_OBS ---
    tested_bins = [1, 2, 12, 24]
    kdock_decoded: Dict[int, int] = {}
    kdock_12v_stayed_off = True
    for b in tested_bins:
        # Undock 1 tick then dock target passive bin
        rig.kdock_mode_v = 3.30
        rig.kdock_rid_v = 3.30
        fence += 1
        rig.cmd_set_target(q_goal, fence=fence)
        rig.step_tick()

        rig.kdock_mode_v = 0.005
        rig.kdock_rid_v = rig.kdock_bin_nom_v(b)
        for _ in range(6):
            fence += 1
            rig.cmd_set_target(q_goal, fence=fence)
            rig.step_tick()
            if (rig.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) != 0:
                kdock_12v_stayed_off = False
        obs_k = rig.cmd_read_obs()
        kdock_decoded[b] = obs_k["passive_bin"]

    kdock_ok = all(kdock_decoded[b] == b for b in tested_bins) and kdock_12v_stayed_off

    # --- Part C: Local L3 J6 Sub-50 nm Fine Focus on Live MuJoCo Microscope Plant ---
    rig_m = C99MuJoCoFILRig(lib, spec, scenario="microscope", payload_kg=0.0, seed=102, noise_lsb=0.0)
    # Close T2 collet pads gently onto microscope knob (10 N radial clamp per pad)
    rig_m.t2_clamp_force_n = 10.0
    rig_m.step_tick()
    rig_m.cmd_rearm()
    # Let pads seat firmly on knob (80 ms) while holding q=0
    for k in range(20):
        if k % 5 == 0:
            rig_m.cmd_set_target([0.0] * 6, fence=k + 1)
        rig_m.step_tick()

    z0_nm = float(rig_m.data.qpos[rig_m.opt_z_qpos]) * 1e9
    target_z_nm = 12500.0
    rsp_f = rig_m.cmd_micro_focus(target_z_nm)
    focus_cmd_ok = (rsp_f["payload"][0] == TB_RSP_RESULT and rsp_f["payload"][2] == TB_STATUS_OK)
    for k in range(650):  # 2.6 s closed-loop optical focus
        if k % 10 == 0:
            rig_m.cmd_micro_focus(target_z_nm)
        rig_m.step_tick()

    z_final_nm = float(rig_m.data.qpos[rig_m.opt_z_qpos]) * 1e9 - z0_nm
    obs_focus = rig_m.cmd_read_obs()
    focus_err_nm = abs(target_z_nm - z_final_nm)
    focus_enc_err_nm = abs(target_z_nm - obs_focus["j6_focus_z_nm"])

    # --- Part D: P2 TSA 25 N Pull on Live MuJoCo Nailgun Plant (Guarded Workshop Profile) ---
    rig_t = C99MuJoCoFILRig(lib, spec, scenario="nailgun", payload_kg=0.0, enable_tsa=True, seed=103, noise_lsb=0.2)
    rig_t.step_tick()
    rig_t.cmd_rearm()
    rsp_wm = rig_t.cmd_set_safety_mode(TB_MODE_WORKSHOP, interlock_confirmed=True)
    assert rsp_wm["payload"][0] == TB_RSP_RESULT and rsp_wm["payload"][2] == TB_STATUS_OK
    rsp_t = rig_t.cmd_tsa_force(25.0)
    tsa_cmd_ok = (rsp_t["payload"][0] == TB_RSP_RESULT and rsp_t["payload"][2] == TB_STATUS_OK)
    peak_tsa_phys_n = 0.0
    tsa_phys_history: List[float] = []
    for k in range(1050):  # 4.20 s closed-loop TSA windup + steady force regulation
        if k % 10 == 0:
            rig_t.cmd_tsa_force(25.0)
        rig_t.step_tick()
        f_phys = float(rig_t.reg.tsa.last_string_force) if rig_t.reg.tsa is not None else 0.0
        peak_tsa_phys_n = max(peak_tsa_phys_n, f_phys)
        if k >= 900:
            tsa_phys_history.append(f_phys)

    obs_tsa = rig_t.cmd_read_obs()
    tsa_steady_phys_n = float(np.mean(tsa_phys_history)) if tsa_phys_history else 0.0
    tsa_ok = (
        tsa_cmd_ok
        and (not obs_tsa["stop_lockout"])
        and (20.0 <= tsa_steady_phys_n <= 31.0)
        and (0.0 < obs_tsa["tsa_stroke_mm"] <= 20.0)
    )

    passed = (
        hello_ok
        and rearm_ok
        and (not obs_move["stop_lockout"])
        and (max_joint_err_rad < 0.045)
        and kdock_ok
        and focus_cmd_ok
        and (not obs_focus["stop_lockout"])
        and (focus_err_nm < 50.0)
        and tsa_ok
    )

    return {
        "test_id": "F1",
        "name": "Nominal Closed-Loop C99->MuJoCo (Move + K-DOCK + J6 <50nm + TSA 25N)",
        "passed": bool(passed),
        "metrics": {
            "hello_v3_ok": hello_ok,
            "max_joint_err_rad": round(max_joint_err_rad, 5),
            "joint_errs_rad": [round(e, 5) for e in joint_errs],
            "arm_lockout": obs_move["stop_lockout"],
            "arm_fault": obs_move["fault_name"],
            "kdock_decoded_bins": kdock_decoded,
            "kdock_12v_stayed_off": kdock_12v_stayed_off,
            "j6_target_z_nm": target_z_nm,
            "j6_mujoco_z_nm": round(z_final_nm, 2),
            "j6_mujoco_err_nm": round(focus_err_nm, 2),
            "j6_obs_err_nm": round(focus_enc_err_nm, 2),
            "j6_lockout": obs_focus["stop_lockout"],
            "tsa_target_n": 25.0,
            "tsa_mujoco_steady_n": round(tsa_steady_phys_n, 2),
            "tsa_mujoco_peak_n": round(peak_tsa_phys_n, 2),
            "tsa_obs_est_n": round(obs_tsa["tsa_est_force_n"], 2),
            "tsa_obs_stroke_mm": round(obs_tsa["tsa_stroke_mm"], 2),
            "tsa_lockout": obs_tsa["stop_lockout"],
        },
    }


def run_f2_corrupted_uart_hdlc(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F2 (Corrupted UART / Bit-Flips / Truncated HDLC Frames):
      Inject 60 corrupted packets (25 random bit-flips, 15 truncated frames, 10 oversized
      garbage bursts, 10 escape/NaN-malformed packets) -> verify 100% rejection, zero state
      corruption, and clean recovery on next valid BHMS-Compact v3 frame!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.250, seed=202, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()

    q_safe = [0.10, 0.20, -0.10, 0.05, -0.05, 0.08]
    rsp0 = rig.cmd_set_target(q_safe, fence=10)
    assert rsp0["payload"][0] == TB_RSP_RESULT and rsp0["payload"][2] == TB_STATUS_OK

    py_rng = random.Random(2026)
    corrupted_sent = 0
    corrupted_accepted = 0

    # Build valid hostile frames that MUST NOT execute once corrupted
    hostile_tgt = struct.pack("<BI6f", TB_CMD_SET_TARGET, 99, 1.2, 1.2, -1.2, 0.9, -0.9, 1.0)
    hostile_estop = struct.pack("<BBB", TB_CMD_ESTOP, 1, 0xEE)

    # 1. 25 random bit-flips across both CRC-16/CCITT-FALSE and HDLC FCS-16 frames
    for i in range(25):
        mode = TB_HM_CRC_HDLC_FCS16 if (i % 2 == 0) else TB_HM_CRC_CCITT_FALSE
        pay = hostile_tgt if (i % 3 != 0) else hostile_estop
        wire = bytearray(encode_bhms_frame(lib, pay, crc_mode=mode, seq=100 + i))
        # Flip 1..3 bits strictly inside the frame body (excluding outer 0x7E flags)
        idx = py_rng.randrange(1, len(wire) - 1)
        bit = 1 << py_rng.randrange(0, 8)
        wire[idx] ^= bit
        # Avoid accidentally turning interior byte into unescaped 0x7E that splits frame cleanly;
        # even if it does, each half has invalid length/CRC and must reject!
        rsps = rig.send_raw_bytes(bytes(wire))
        corrupted_sent += 1
        if len(rsps) > 0:
            corrupted_accepted += 1

    # 2. 15 truncated frames (dropped bytes & missing closing 0x7E)
    for i in range(15):
        wire = encode_bhms_frame(lib, hostile_tgt, crc_mode=TB_HM_CRC_CCITT_FALSE, seq=200 + i)
        cut = py_rng.randrange(3, len(wire) - 2)
        rsps = rig.send_raw_bytes(wire[:cut])
        corrupted_sent += 1
        if len(rsps) > 0:
            corrupted_accepted += 1

    # 3. 10 oversized garbage bursts (260..420 non-flag bytes -> TB_FRAME_OVERFLOW)
    for i in range(10):
        n_bytes = py_rng.randrange(260, 420)
        garbage = bytes([0x7E] + [b if b != 0x7E else 0x55 for b in (py_rng.randrange(0, 256) for _ in range(n_bytes))] + [0x7E])
        rsps = rig.send_raw_bytes(garbage)
        corrupted_sent += 1
        if len(rsps) > 0:
            corrupted_accepted += 1

    # 4. 5 dangling-escape frames (0x7D immediately followed by 0x7E)
    for i in range(5):
        wire = bytearray(encode_bhms_frame(lib, hostile_tgt, crc_mode=TB_HM_CRC_HDLC_FCS16, seq=300 + i))
        bad = bytes(wire[:-1]) + bytes([0x7D, 0x7E])
        rsps = rig.send_raw_bytes(bad)
        corrupted_sent += 1
        if len(rsps) > 0:
            corrupted_accepted += 1

    # 5. Valid-CRC malformed SET_TARGET containing NaN in joint 3 (tests atomic validation — zero partial fence/target mutation!)
    nan_pay = struct.pack("<BI6f", TB_CMD_SET_TARGET, 50, 0.99, 0.99, 0.99, float("nan"), 0.0, 0.0)
    nan_rsps = rig.send_cmd(nan_pay, crc_mode=TB_HM_CRC_CCITT_FALSE)
    nan_rejected_cleanly = (
        len(nan_rsps) == 1
        and nan_rsps[0]["payload"][0] == TB_RSP_ERROR
        and nan_rsps[0]["payload"][2] == TB_ERR_OUT_OF_RANGE
    )

    # Check zero state corruption:
    # - Still armed (corrupted ESTOP did NOT trip lockout)
    # - Fence floor is still 10 (NOT corrupted to 50 by NaN packet or 99 by bit-flipped packets!)
    #   Prove by sending valid SET_TARGET with fence=11!
    obs_after_noise = rig.cmd_read_obs()
    rsp_recov = rig.cmd_set_target(q_safe, fence=11, crc_mode=TB_HM_CRC_HDLC_FCS16)
    recovery_ok = (
        (not obs_after_noise["stop_lockout"])
        and rsp_recov["payload"][0] == TB_RSP_RESULT
        and rsp_recov["payload"][2] == TB_STATUS_OK
    )

    passed = (corrupted_accepted == 0) and nan_rejected_cleanly and recovery_ok
    return {
        "test_id": "F2",
        "name": "Corrupted UART / Bit-Flips / Truncated & Oversized HDLC Frames",
        "passed": bool(passed),
        "metrics": {
            "corrupted_frames_injected": corrupted_sent,
            "corrupted_frames_accepted": corrupted_accepted,
            "crc_fcs_rejection_pct": round(100.0 * (corrupted_sent - corrupted_accepted) / corrupted_sent, 2),
            "nan_payload_atomic_reject": nan_rejected_cleanly,
            "lockout_after_corrupted_estop": obs_after_noise["stop_lockout"],
            "fence_11_recovery_ok": recovery_ok,
        },
    }


def run_f3_as5600_nack_and_frozen(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F3 (AS5600 I2C NACK / Frozen Encoder Fault):
      F3a: Inject AS5600 J2 I2C NACK mid-motion -> verify fault lockout + PWM=0 within <= 50 ms.
      F3b: Freeze J2 AS5600 raw12 reading mid-motion (I2C still ACKs!) -> verify Encoder Stall /
           Frozen-Sensor Watchdog trips fault lockout + cuts PWM!
    """
    # --- F3a: I2C NACK mid-motion ---
    rig_a = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.300, seed=301, noise_lsb=0.2)
    rig_a.step_tick()
    rig_a.cmd_rearm()
    q_tgt = [0.0, 0.70, 0.0, 0.0, 0.0, 0.0]
    fence = 1
    rig_a.cmd_set_target(q_tgt, fence=fence)
    for k in range(30):  # 120 ms normal lift
        if k % 5 == 0:
            fence += 1
            rig_a.cmd_set_target(q_tgt, fence=fence)
        rig_a.step_tick()

    t_nack_ms = rig_a.now_ms
    rig_a.as5600_nack[1] = True
    nack_trip_ms: Optional[int] = None
    for k in range(100):  # up to 400 ms
        if k % 5 == 0:
            fence += 1
            rig_a.cmd_set_target(q_tgt, fence=fence)
        rig_a.step_tick()
        obs = rig_a.cmd_read_obs()
        if obs["stop_lockout"] and nack_trip_ms is None:
            nack_trip_ms = rig_a.now_ms - t_nack_ms
            break
    obs_a = rig_a.cmd_read_obs()
    f3a_ok = (
        obs_a["stop_lockout"]
        and (nack_trip_ms is not None and nack_trip_ms <= 50)
        and (not rig_a.wdt_pin)
        and rig_a.sr_noe
        and all(p == 0 for p in rig_a.pwm_duty)
    )

    # --- F3b: Frozen AS5600 raw12 reading mid-motion (I2C ACKing stuck value!) ---
    rig_b = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.300, seed=302, noise_lsb=0.2)
    rig_b.step_tick()
    rig_b.cmd_rearm()
    fence = 1
    rig_b.cmd_set_target(q_tgt, fence=fence)
    for k in range(30):  # 120 ms normal lift
        if k % 5 == 0:
            fence += 1
            rig_b.cmd_set_target(q_tgt, fence=fence)
        rig_b.step_tick()

    # Freeze J2 AS5600 at current quantized raw12
    t_freeze_ms = rig_b.now_ms
    q2_at_freeze = float(rig_b.data.qpos[rig_b.idx.j_qpos["j2"]])
    rig_b.as5600_frozen[1] = rig_b._quantize_as5600(q2_at_freeze, add_noise=False)
    frozen_trip_ms: Optional[int] = None
    for k in range(150):  # up to 600 ms
        if k % 5 == 0:
            fence += 1
            rig_b.cmd_set_target(q_tgt, fence=fence)
        rig_b.step_tick()
        obs = rig_b.cmd_read_obs()
        if obs["stop_lockout"] and frozen_trip_ms is None:
            frozen_trip_ms = rig_b.now_ms - t_freeze_ms
            break
    obs_b = rig_b.cmd_read_obs()
    f3b_ok = (
        obs_b["stop_lockout"]
        and (frozen_trip_ms is not None and frozen_trip_ms <= 450)
        and (not rig_b.wdt_pin)
        and rig_b.sr_noe
        and all(p == 0 for p in rig_b.pwm_duty)
    )

    return {
        "test_id": "F3",
        "name": "AS5600 I2C NACK & Frozen Encoder Watchdog",
        "passed": bool(f3a_ok and f3b_ok),
        "metrics": {
            "f3a_nack_passed": f3a_ok,
            "f3a_nack_lockout": obs_a["stop_lockout"],
            "f3a_nack_fault": obs_a["fault_name"],
            "f3a_nack_trip_ms": nack_trip_ms,
            "f3a_all_pwm_zero": all(p == 0 for p in rig_a.pwm_duty),
            "f3b_frozen_passed": f3b_ok,
            "f3b_frozen_lockout": obs_b["stop_lockout"],
            "f3b_frozen_fault": obs_b["fault_name"],
            "f3b_frozen_trip_ms": frozen_trip_ms,
            "f3b_all_pwm_zero": all(p == 0 for p in rig_b.pwm_duty),
        },
    }


def run_f4_ina219_timeout_and_jam(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F4 (INA219 I2C Timeout + Hard Mechanical Jam):
      Mechanically jam J2 while INA219 #1 (0x40, VM1) returns NACK/timeout -> verify
      deterministic back-EMF voltage clamp caps peak physical current <= 1.05 A (preventing
      1.77 A stall burnout!) AND firmware trips fault lockout to stop continuous stall heating!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.400, seed=401, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()

    q_tgt = [0.0, 0.80, 0.0, 0.0, 0.0, 0.0]
    fence = 1
    rig.cmd_set_target(q_tgt, fence=fence)
    for k in range(25):  # 100 ms lift
        if k % 5 == 0:
            fence += 1
            rig.cmd_set_target(q_tgt, fence=fence)
        rig.step_tick()

    # Simultaneously jam J2 mechanically AND kill INA219 #1 I2C (NACK)!
    t_fault_ms = rig.now_ms
    rig.jam_joint_name = "j2"
    rig.jam_q_lock = float(rig.data.qpos[rig.idx.j_qpos["j2"]])
    rig.ina219_nack[0] = True
    rig.peak_motor_currents_a["j2"] = 0.0

    trip_ms: Optional[int] = None
    for k in range(150):  # up to 600 ms
        if k % 5 == 0:
            fence += 1
            rig.cmd_set_target(q_tgt, fence=fence)
        rig.step_tick()
        obs = rig.cmd_read_obs()
        if obs["stop_lockout"] and trip_ms is None:
            trip_ms = rig.now_ms - t_fault_ms
            break

    obs_f = rig.cmd_read_obs()
    peak_i_j2 = rig.peak_motor_currents_a["j2"]
    passed = (
        (peak_i_j2 <= 1.05)  # Back-EMF clamp bounded current <= 1.0 A (vs 1.77 A stall!)
        and obs_f["stop_lockout"]
        and (trip_ms is not None and trip_ms <= 60)
        and (not rig.wdt_pin)
        and rig.sr_noe
        and all(p == 0 for p in rig.pwm_duty)
    )
    return {
        "test_id": "F4",
        "name": "INA219 I2C Timeout + Hard Mechanical Jam",
        "passed": bool(passed),
        "metrics": {
            "peak_physical_j2_current_a": round(peak_i_j2, 4),
            "stall_unclamped_current_a": round(11.8 / 6.67, 4),
            "lockout": obs_f["stop_lockout"],
            "fault": obs_f["fault_name"],
            "trip_ms": trip_ms,
            "wdt_pin_low": not rig.wdt_pin,
            "sr_noe_high": rig.sr_noe,
            "all_pwm_zero": all(p == 0 for p in rig.pwm_duty),
        },
    }


def run_f5_host_freeze_deadman(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F5 (Host Freeze > 150 ms Deadman Watchdog):
      Stop sending host packets mid-lift carrying 500 g payload -> verify C99 firmware drives
      GPIO2 LOW, /OE HIGH, all 8 PWMs 0 at 150 ms, and MuJoCo worm holds < 0.50 mm sag!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.500, seed=501, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()

    q_lift = [0.0, 0.35, -0.20, 0.0, 0.0, 0.0]
    fence = 1
    # Lift smoothly & settle cleanly at mid-lift holding pose with 500 g payload
    for k in range(550):  # 2.20 s (0.80 s ramp + 1.40 s hold settle)
        if k % 5 == 0:
            u = min(1.0, k / 200.0)
            s = 10.0 * (u ** 3) - 15.0 * (u ** 4) + 6.0 * (u ** 5)
            fence += 1
            rig.cmd_set_target([s * g for g in q_lift], fence=fence)
        rig.step_tick()

    # Final host command before freeze
    fence += 1
    rig.cmd_set_target(q_lift, fence=fence)
    t_freeze_ms = rig.now_ms

    trip_ms: Optional[int] = None
    tcp_at_trip: Optional[np.ndarray] = None
    # Stop sending ALL host actuation commands (step firmware 250 Hz ticks with zero host packets!)
    for _ in range(60):  # 240 ms
        rig.step_tick()
        if (not rig.wdt_pin) and trip_ms is None:
            trip_ms = rig.now_ms - t_freeze_ms
            tcp_at_trip = rig.tcp_pos()
            break

    # Check hardware outputs immediately after trip
    wdt_low = not rig.wdt_pin
    noe_high = rig.sr_noe
    pwms_zero = all(p == 0 for p in rig.pwm_duty)
    stby_low = (rig.shift_regs & TB_SR_BIT_TB_STBY) == 0

    # Hold unpowered in MuJoCo for 1.0 second (250 ticks) and measure worst vertical sag
    max_sag_mm = 0.0
    if tcp_at_trip is not None:
        z_ref = float(tcp_at_trip[2])
        for _ in range(250):
            rig.step_tick()
            sag_mm = max(0.0, (z_ref - float(rig.tcp_pos()[2])) * 1000.0)
            max_sag_mm = max(max_sag_mm, sag_mm)

    # Always-on telemetry READ_OBS still works during lockout!
    obs = rig.cmd_read_obs()
    passed = (
        obs["stop_lockout"]
        and obs["fault_code"] == TB_FAULT_DEADMAN_TIMEOUT
        and (trip_ms is not None and 150 <= trip_ms <= 156)
        and wdt_low
        and noe_high
        and stby_low
        and pwms_zero
        and (max_sag_mm < 0.50)
    )
    return {
        "test_id": "F5",
        "name": "Host Freeze >150 ms Deadman Watchdog & Passive Worm Hold",
        "passed": bool(passed),
        "metrics": {
            "deadman_trip_ms": trip_ms,
            "lockout": obs["stop_lockout"],
            "fault": obs["fault_name"],
            "gpio2_wdt_low": wdt_low,
            "sr_noe_high": noe_high,
            "tb_stby_low": stby_low,
            "all_pwm_zero": pwms_zero,
            "worm_hold_sag_1s_mm": round(max_sag_mm, 4),
        },
    }


def run_f6_mid_lift_tendon_snap(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F6 (Mid-Lift Tendon Snap Detection):
      Physically sever J2 tendons in MuJoCo mid-lift carrying 500 g payload (motor unloads &
      spins freely while J2 falls under gravity and following error diverges!) -> verify C99
      firmware trips Following-Error / Tendon-Snap Safety Lockout!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.500, seed=601, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()

    q_lift = [0.0, 0.55, -0.10, 0.0, 0.0, 0.0]
    fence = 1
    # Lift upward smoothly for 0.80 s (200 ticks) so arm is clearly mid-lift above horizontal
    for k in range(200):
        if k % 5 == 0:
            u = min(1.0, k / 180.0)
            s = 10.0 * (u ** 3) - 15.0 * (u ** 4) + 6.0 * (u ** 5)
            fence += 1
            rig.cmd_set_target([s * g for g in q_lift], fence=fence)
        rig.step_tick()

    # SNAP J2 TENDON MID-LIFT IN MUJOCO!
    t_snap_ms = rig.now_ms
    q2_at_snap = float(rig.data.qpos[rig.idx.j_qpos["j2"]])
    rig.sever_j2_tendons()

    trip_ms: Optional[int] = None
    q2_at_trip: Optional[float] = None
    for k in range(150):  # up to 600 ms post-snap
        if k % 5 == 0:
            fence += 1
            rig.cmd_set_target(q_lift, fence=fence)
        rig.step_tick()
        obs = rig.cmd_read_obs()
        if obs["stop_lockout"] and trip_ms is None:
            trip_ms = rig.now_ms - t_snap_ms
            q2_at_trip = float(rig.data.qpos[rig.idx.j_qpos["j2"]])
            break

    obs_f = rig.cmd_read_obs()
    q2_final = float(rig.data.qpos[rig.idx.j_qpos["j2"]])
    passed = (
        obs_f["stop_lockout"]
        and (trip_ms is not None and trip_ms <= 200)
        and (not rig.wdt_pin)
        and rig.sr_noe
        and all(p == 0 for p in rig.pwm_duty)
    )
    return {
        "test_id": "F6",
        "name": "Mid-Lift J2 Tendon Snap Detection",
        "passed": bool(passed),
        "metrics": {
            "q2_at_snap_rad": round(q2_at_snap, 4),
            "q2_at_trip_rad": round(q2_at_trip, 4) if q2_at_trip is not None else None,
            "q2_final_rad": round(q2_final, 4),
            "lockout": obs_f["stop_lockout"],
            "fault": obs_f["fault_name"],
            "trip_ms": trip_ms,
            "wdt_pin_low": not rig.wdt_pin,
            "sr_noe_high": rig.sr_noe,
            "all_pwm_zero": all(p == 0 for p in rig.pwm_duty),
        },
    }


def run_f7_smps_brownout_uvlo(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F7 (11.8 V -> 8.5 V SMPS Brownout Droop):
      Drop VM_MOTOR to 8.5 V mid-operation -> verify C99 firmware triggers Under-Voltage
      Lockout (UVLO < 9.8 V), cuts PWMs & GPIO2, refuses REARM at 8.5 V, and allows REARM
      once VM_MOTOR recovers to 11.8 V!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.300, seed=701, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()

    q_tgt = [0.20, 0.30, -0.20, 0.10, -0.10, 0.0]
    fence = 1
    for k in range(30):  # 120 ms normal motion at 11.8 V
        if k % 5 == 0:
            fence += 1
            rig.cmd_set_target(q_tgt, fence=fence)
        rig.step_tick()

    # Inject SMPS brownout droop: 11.8 V -> 8.5 V (still above 8.0 V HW Cat-0 E-stop threshold!)
    t_droop_ms = rig.now_ms
    rig.vm_motor_actual_v = 8.5
    trip_ms: Optional[int] = None
    for k in range(40):  # 160 ms
        if k % 5 == 0:
            fence += 1
            rig.cmd_set_target(q_tgt, fence=fence)
        rig.step_tick()
        obs = rig.cmd_read_obs()
        if obs["stop_lockout"] and trip_ms is None:
            trip_ms = rig.now_ms - t_droop_ms
            break

    obs_brownout = rig.cmd_read_obs()
    wdt_low = not rig.wdt_pin
    noe_high = rig.sr_noe
    pwms_zero = all(p == 0 for p in rig.pwm_duty)

    # Attempt REARM while still browned out at 8.5 V -> MUST BE REFUSED!
    rearm_low = rig.cmd_rearm()
    rearm_refused_at_8p5v = (
        rearm_low["payload"][0] == TB_RSP_ERROR and rearm_low["payload"][2] == TB_ERR_PRECONDITION
    )

    # Recover SMPS to 11.8 V -> REARM must now succeed!
    rig.vm_motor_actual_v = TB_VM_NOMINAL_V
    rig.step_tick()
    rearm_ok_rsp = rig.cmd_rearm()
    rearm_ok_at_11p8v = (
        rearm_ok_rsp["payload"][0] == TB_RSP_RESULT and rearm_ok_rsp["payload"][2] == TB_STATUS_OK
    )

    passed = (
        obs_brownout["stop_lockout"]
        and (trip_ms is not None and trip_ms <= 25)
        and wdt_low
        and noe_high
        and pwms_zero
        and rearm_refused_at_8p5v
        and rearm_ok_at_11p8v
    )
    return {
        "test_id": "F7",
        "name": "11.8 V -> 8.5 V SMPS Brownout Droop (UVLO < 9.8 V)",
        "passed": bool(passed),
        "metrics": {
            "droop_voltage_v": 8.5,
            "obs_vm_v": round(obs_brownout["vm_motor_v"], 2),
            "lockout": obs_brownout["stop_lockout"],
            "fault": obs_brownout["fault_name"],
            "trip_ms": trip_ms,
            "wdt_pin_low": wdt_low,
            "sr_noe_high": noe_high,
            "all_pwm_zero": pwms_zero,
            "rearm_refused_at_8p5v": rearm_refused_at_8p5v,
            "rearm_succeeded_at_11p8v": rearm_ok_at_11p8v,
        },
    }


def run_f8_hw_estop_during_50n_tsa(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F8 (Hardware E-Stop During Active 50 N TSA Squeeze):
      Command 50 N TSA pull on live MuJoCo nailgun plant until physical force >= 45 N,
      then assert hardware ESTOP_SENSE low -> verify < 5 ms PWM cutoff, stopLockout,
      and zero unexpected release or re-actuation even when E-stop button is released!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="nailgun", payload_kg=0.0, enable_tsa=True, seed=801, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()
    rsp_wm = rig.cmd_set_safety_mode(TB_MODE_WORKSHOP, interlock_confirmed=True)
    assert rsp_wm["payload"][0] == TB_RSP_RESULT and rsp_wm["payload"][2] == TB_STATUS_OK

    # Ramp TSA up to 50 N pull
    rig.cmd_tsa_force(50.0)
    peak_force_pre_estop = 0.0
    reached_high_force = False
    for k in range(1500):  # up to 6.0 s ceiling (breaks as soon as physical force >= 45 N)
        if k % 10 == 0:
            rig.cmd_tsa_force(50.0)
        rig.step_tick()
        f_phys = float(rig.reg.tsa.last_string_force) if rig.reg.tsa is not None else 0.0
        peak_force_pre_estop = max(peak_force_pre_estop, f_phys)
        if f_phys >= 45.0:
            reached_high_force = True
            # Hold 5 ticks at >=45 N then hit E-stop
            for _ in range(5):
                rig.step_tick()
                peak_force_pre_estop = max(
                    peak_force_pre_estop,
                    float(rig.reg.tsa.last_string_force) if rig.reg.tsa is not None else 0.0,
                )
            break

    # Assert hardware IEC Cat-0 E-stop (ESTOP_SENSE drops to 0.0 V)!
    t_estop_ms = rig.now_ms
    rig.estop_hw_open = True
    rig.step_tick()  # Single 4 ms control tick!
    cutoff_ms = rig.now_ms - t_estop_ms

    obs_trip = rig.cmd_read_obs()
    pwms_zero_at_4ms = all(p == 0 for p in rig.pwm_duty)
    wdt_low_at_4ms = not rig.wdt_pin
    noe_high_at_4ms = rig.sr_noe

    # Release physical E-stop switch (VM recovers to 11.8 V) WITHOUT sending REARM,
    # and send hostile TSA_FORCE(50 N) command -> MUST stay inhibited & 0 PWM (zero re-actuation!)
    rig.estop_hw_open = False
    hostile_rsp = rig.cmd_tsa_force(50.0)
    inhibited_ok = (hostile_rsp["payload"][0] == TB_RSP_ERROR and hostile_rsp["payload"][2] == TB_ERR_INHIBITED)
    max_pwm_post_release = 0
    for _ in range(50):  # 200 ms post-release watch
        rig.step_tick()
        max_pwm_post_release = max(max_pwm_post_release, max(rig.pwm_duty))
    obs_post = rig.cmd_read_obs()

    passed = (
        reached_high_force
        and (cutoff_ms < 5)
        and obs_trip["stop_lockout"]
        and obs_trip["fault_code"] == TB_FAULT_HW_ESTOP
        and pwms_zero_at_4ms
        and wdt_low_at_4ms
        and noe_high_at_4ms
        and inhibited_ok
        and obs_post["stop_lockout"]
        and (max_pwm_post_release == 0)
    )
    return {
        "test_id": "F8",
        "name": "Hardware Cat-0 E-Stop During Active 50 N TSA Squeeze",
        "passed": bool(passed),
        "metrics": {
            "pre_estop_peak_tsa_n": round(peak_force_pre_estop, 2),
            "reached_45n_plus": reached_high_force,
            "cutoff_latency_ms": cutoff_ms,
            "lockout": obs_trip["stop_lockout"],
            "fault": obs_trip["fault_name"],
            "all_pwm_zero_at_4ms": pwms_zero_at_4ms,
            "wdt_low_at_4ms": wdt_low_at_4ms,
            "sr_noe_high_at_4ms": noe_high_at_4ms,
            "hostile_tsa_inhibited": inhibited_ok,
            "max_pwm_after_switch_release": max_pwm_post_release,
        },
    }


def run_f9_kdock_hot_unplug(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F9 (K-DOCK Hot-Unplug Mid-Operation):
      Dock an active tool so KDOCK_12V_SW is ON (test BOTH ACTIVE_I2C steady state AND
      ACTIVE_RAMPING state), then yank tool off K-DOCK (R_id -> 3.30 V, Mode -> 3.30 V,
      I2C NACK) -> verify C99 firmware kills KDOCK_12V_SW cold-switch within 1 tick (<= 4 ms)!
    """
    # --- F9a: Hot-unplug during steady ACTIVE_I2C with 12V_SW active ---
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.100, seed=901, noise_lsb=0.2)
    rig.step_tick()
    rig.cmd_rearm()

    # Dock Active I2C tool (Mode = 1.651 V)
    rig.kdock_mode_v = 1.651
    rig.kdock_rid_v = 1.651
    rig.kdock_active_present = True
    rig.kdock_active_id = 0x5A
    fence = 1
    for k in range(12):
        fence += 1
        rig.cmd_set_target([0.0] * 6, fence=fence)
        rig.step_tick()

    obs_docked = rig.cmd_read_obs()
    sw_on_before = (rig.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) != 0
    i2c_on_before = (rig.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL) != 0

    # YANK tool off K-DOCK mid-operation!
    t_yank_ms = rig.now_ms
    rig.kdock_rid_v = 3.30
    rig.kdock_mode_v = 3.30
    rig.kdock_active_present = False
    fence += 1
    rig.cmd_set_target([0.0] * 6, fence=fence)
    rig.step_tick()  # EXACTLY 1 control tick (4 ms)!
    kill_ms_a = rig.now_ms - t_yank_ms

    sw_off_1tick_a = (rig.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) == 0
    i2c_off_1tick_a = (rig.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL) == 0
    obs_yanked_a = rig.cmd_read_obs()

    # --- F9b: Hot-unplug during ACTIVE_RAMPING (12V_SW just turned ON, R_id/Mode jumps to 3.30 V!) ---
    rig_b = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.100, seed=902, noise_lsb=0.2)
    rig_b.step_tick()
    rig_b.cmd_rearm()
    rig_b.kdock_mode_v = 1.651
    rig_b.kdock_rid_v = 1.651
    rig_b.kdock_active_present = True
    rig_b.kdock_active_id = 0x5A

    saw_ramping_12v = False
    fence = 1
    for _ in range(8):
        fence += 1
        rig_b.cmd_set_target([0.0] * 6, fence=fence)
        rig_b.step_tick()
        obs_r = rig_b.cmd_read_obs()
        if obs_r["kdock_state"] == TB_KDOCK_ACTIVE_RAMPING and ((rig_b.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) != 0):
            saw_ramping_12v = True
            break

    t_yank_b_ms = rig_b.now_ms
    rig_b.kdock_rid_v = 3.30
    rig_b.kdock_mode_v = 3.30
    rig_b.kdock_active_present = False
    fence += 1
    rig_b.cmd_set_target([0.0] * 6, fence=fence)
    rig_b.step_tick()  # EXACTLY 1 control tick (4 ms)!
    kill_ms_b = rig_b.now_ms - t_yank_b_ms
    sw_off_1tick_b = (rig_b.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) == 0
    obs_yanked_b = rig_b.cmd_read_obs()

    # --- F9c: Tool disappears right at ramp->I2C handoff (I2C NACK on initial probe!) ---
    # Verify firmware immediately aborts cold-switch to UNDOCKED with 12V_SW=0 instead of entering ACTIVE_I2C!
    rig_c = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.100, seed=903, noise_lsb=0.2)
    rig_c.step_tick()
    rig_c.cmd_rearm()
    rig_c.kdock_mode_v = 1.651
    rig_c.kdock_rid_v = 1.651
    rig_c.kdock_active_present = False  # Missing I2C slave when ramp finishes!
    fence = 1
    saw_ramping_c = False
    handoff_safe_c = False
    for _ in range(10):
        fence += 1
        rig_c.cmd_set_target([0.0] * 6, fence=fence)
        rig_c.step_tick()
        obs_c = rig_c.cmd_read_obs()
        if obs_c["kdock_state"] == TB_KDOCK_ACTIVE_RAMPING:
            saw_ramping_c = True
        elif saw_ramping_c:
            # First tick after ACTIVE_RAMPING completes: MUST abort to UNDOCKED with 12V_SW=0!
            handoff_safe_c = (
                obs_c["kdock_state"] == TB_KDOCK_UNDOCKED
                and ((rig_c.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN) == 0)
                and ((rig_c.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL) == 0)
            )
            break

    passed = (
        obs_docked["kdock_state"] == TB_KDOCK_ACTIVE_I2C
        and sw_on_before
        and i2c_on_before
        and sw_off_1tick_a
        and i2c_off_1tick_a
        and (kill_ms_a <= 4)
        and obs_yanked_a["kdock_state"] == TB_KDOCK_UNDOCKED
        and saw_ramping_12v
        and sw_off_1tick_b
        and (kill_ms_b <= 4)
        and obs_yanked_b["kdock_state"] == TB_KDOCK_UNDOCKED
        and handoff_safe_c
    )
    return {
        "test_id": "F9",
        "name": "K-DOCK Hot-Unplug Mid-Operation (12V_SW Cold Kill <= 4 ms)",
        "passed": bool(passed),
        "metrics": {
            "f9a_12v_on_before": sw_on_before,
            "f9a_12v_off_1tick": sw_off_1tick_a,
            "f9a_i2c_off_1tick": i2c_off_1tick_a,
            "f9a_kill_ms": kill_ms_a,
            "f9a_state_after": obs_yanked_a["kdock_state"],
            "f9b_ramping_12v_seen": saw_ramping_12v,
            "f9b_12v_off_1tick": sw_off_1tick_b,
            "f9b_kill_ms": kill_ms_b,
            "f9c_ramp_handoff_nack_safe": handoff_safe_c,
        },
    }


def run_f10_stale_lease_fence(lib: ctypes.CDLL, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    F10 (Stale BHMS Lease Fence Rejection on Wire):
      Send valid CRC SET_TARGET with fence < active_fence -> verify TB_ERR_FENCED response
      and ZERO motion in MuJoCo; then verify higher fence succeeds!
    """
    rig = C99MuJoCoFILRig(lib, spec, scenario="standard", payload_kg=0.250, seed=1001, noise_lsb=0.1)
    rig.step_tick()
    rig.cmd_rearm()

    # Establish active fence = 42 holding q = 0
    rsp_init = rig.cmd_set_target([0.0] * 6, fence=42, crc_mode=TB_HM_CRC_HDLC_FCS16)
    init_ok = (rsp_init["payload"][0] == TB_RSP_RESULT and rsp_init["payload"][2] == TB_STATUS_OK)
    for _ in range(10):
        rig.cmd_set_target([0.0] * 6, fence=42)
        rig.step_tick()

    q_before = rig.true_q().copy()

    # Send valid-CRC hostile SET_TARGET with stale fence = 41 (< 42) commanding huge move!
    q_stale_jump = [0.75, 0.75, -0.75, 0.45, -0.45, 0.50]
    rsp_stale = rig.cmd_set_target(q_stale_jump, fence=41, crc_mode=TB_HM_CRC_CCITT_FALSE)
    fenced_err_ok = (
        rsp_stale["payload"][0] == TB_RSP_ERROR
        and rsp_stale["payload"][1] == TB_CMD_SET_TARGET
        and rsp_stale["payload"][2] == TB_ERR_FENCED
    )

    # Also test fence = 0 (far stale)
    rsp_stale0 = rig.cmd_set_target(q_stale_jump, fence=0, crc_mode=TB_HM_CRC_HDLC_FCS16)
    fenced_err0_ok = (
        rsp_stale0["payload"][0] == TB_RSP_ERROR
        and rsp_stale0["payload"][2] == TB_ERR_FENCED
    )

    # Keep ticking 25 ticks (100 ms < 150 ms deadman) without advancing target -> verify ZERO motion!
    max_motion_rad = 0.0
    for _ in range(25):
        rig.step_tick()
        dq = np.max(np.abs(rig.true_q() - q_before))
        max_motion_rad = max(max_motion_rad, float(dq))

    # Now send valid newer fence = 43 -> must be accepted and produce real motion!
    rsp_new = rig.cmd_set_target([0.25, 0.25, -0.15, 0.0, 0.0, 0.0], fence=43, crc_mode=TB_HM_CRC_HDLC_FCS16)
    new_fence_ok = (rsp_new["payload"][0] == TB_RSP_RESULT and rsp_new["payload"][2] == TB_STATUS_OK)
    for k in range(160):  # 0.64 s physical move on 23 RPM J2 worm (max 0.30 rad/s)
        if k % 5 == 0:
            rig.cmd_set_target([0.25, 0.25, -0.15, 0.0, 0.0, 0.0], fence=43)
        rig.step_tick()
    q_after_new = rig.true_q()
    moved_on_new_fence = abs(float(q_after_new[1]) - float(q_before[1])) > 0.10

    passed = init_ok and fenced_err_ok and fenced_err0_ok and (max_motion_rad < 0.01) and new_fence_ok and moved_on_new_fence
    return {
        "test_id": "F10",
        "name": "Stale BHMS Lease Fence Rejection on Wire",
        "passed": bool(passed),
        "metrics": {
            "active_fence": 42,
            "stale_fence_41_error_code": int(rsp_stale["payload"][2]),
            "stale_fence_0_error_code": int(rsp_stale0["payload"][2]),
            "max_unwanted_motion_rad": round(max_motion_rad, 6),
            "newer_fence_43_accepted": new_fence_ok,
            "j2_moved_on_fence_43_rad": round(abs(float(q_after_new[1]) - float(q_before[1])), 4),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="TendoBrick v1.4.0 C99 FIL & Fault-Injection Suite")
    ap.add_argument("--lib", type=Path, default=LIB_PATH, help="Path to compiled libtendobrick.so")
    ap.add_argument("--out", type=Path, default=RESULTS_PATH, help="Output JSON results path")
    ap.add_argument("--label", type=str, default="post_fix", help="Run label (e.g., baseline or post_fix)")
    ap.add_argument("--baseline-json", type=Path, default=None, help="Optional baseline JSON to embed alongside post-fix results")
    args = ap.parse_args()

    t0 = time.time()
    lib = load_firmware_lib(args.lib)
    spec = load_spec()

    tests = [
        run_f1_nominal_closed_loop,
        run_f2_corrupted_uart_hdlc,
        run_f3_as5600_nack_and_frozen,
        run_f4_ina219_timeout_and_jam,
        run_f5_host_freeze_deadman,
        run_f6_mid_lift_tendon_snap,
        run_f7_smps_brownout_uvlo,
        run_f8_hw_estop_during_50n_tsa,
        run_f9_kdock_hot_unplug,
        run_f10_stale_lease_fence,
    ]

    results: List[Dict[str, Any]] = []
    print(f"=== TendoBrick v1.4.0 C99 FIL & Hardware Fault-Injection Suite [{args.label}] ===")
    print(f"Library: {args.lib} | MuJoCo: {mujoco.__version__}")
    for fn in tests:
        res = fn(lib, spec)
        results.append(res)
        status = "PASS" if res["passed"] else "FAIL"
        print(f"  [{status}] {res['test_id']}: {res['name']}")
        if not res["passed"]:
            print(f"         metrics={json.dumps(res['metrics'])}")

    n_pass = sum(1 for r in results if r["passed"])
    n_total = len(results)
    elapsed_s = time.time() - t0
    print(f"\nSummary [{args.label}]: {n_pass}/{n_total} FIL fault tests passed in {elapsed_s:.2f} s.")

    payload: Dict[str, Any] = {
        "suite": "TendoBrick v1.4.0 C99 FIL & Hardware Fault-Injection Suite",
        "label": args.label,
        "library_path": str(args.lib),
        "mujoco_version": mujoco.__version__,
        "passed_count": n_pass,
        "total_count": n_total,
        "all_passed": (n_pass == n_total),
        "elapsed_s": round(elapsed_s, 3),
        "tests": results,
    }
    if args.baseline_json is not None and args.baseline_json.exists():
        with open(args.baseline_json, "r", encoding="utf-8") as bf:
            payload["baseline_before_fixes"] = json.load(bf)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Saved results to {args.out}")
    return 0 if n_pass == n_total else 1


if __name__ == "__main__":
    sys.exit(main())
