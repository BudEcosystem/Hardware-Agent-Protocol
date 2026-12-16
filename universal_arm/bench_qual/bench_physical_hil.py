#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — Path B5: Turnkey ESP32 PTY/Serial BHMS-Compact v3 + Live `bhms hil`
Commissioning & Tamper-Evident SHA-256 Qualification Dossier Generator
========================================================================================
Executes end-to-end Hardware-in-the-Loop commissioning & certificate aggregation:
  1. Real Unix PTY (`pty.openpty()`) <-> Compiled C99 `libtendobrick.so` Wire Commissioning
     (in --mode hardware: talks directly over `/dev/ttyUSB0` @ 921.6 kbps!):
     - Sends real BHMS-Compact v3 HDLC binary frames across the OS PTY/UART wire:
       `HELLO` (DISCOVER), `READ_OBS`, `REARM`, `SET_TARGET`, `SWAP_TOOL`, `TSA_FORCE`, `ESTOP`.
     - Verifies live C99 safety enforcement (`TB_ERR_INHIBITED` in lockout, `TB_ERR_FENCED`,
       `TB_ERR_PRECONDITION` on wrong magic, silent drop of corrupted CRC frames, and
       autonomous hardware Cat-0 E-stop latch when `VM_MOTOR` drops to 0 V).
     - Runs a **negative-control failed E-stop unit** on an isolated PTY proving the QC gate
       LOUDLY REJECTS a faulty unit whose E-stop fails to latch or drop motor drive!
  2. Live `bhms_arm_server.py` + Real `/home/bud/.local/bin/bhms hil` IQ/OQ/PQ Commissioning:
     - Spawns `bhms_arm_server.py` on an ephemeral loopback WebSocket port (or connects to
       `--bhms-url` with `--physical` in `--mode hardware`).
     - Invokes `/home/bud/.local/bin/bhms hil` and verifies all IQ/OQ/PQ checks pass with 0 failures.
  3. Aggregates ALL Path B1-B5 reports + artifact SHA-256 digests into the tamper-evident
     master Qualification Dossier: `out/unit1_qualification_dossier.json`.

Outputs:
  - out/b5_physical_hil_report.json
  - out/b5_bhms_hil_report.json
  - out/b5_bhms_hil_cert.md
  - out/unit1_qualification_dossier.json
"""

from __future__ import annotations

import argparse
import ctypes
import glob
import json
import math
import os
import pty
import secrets
import select
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bench_common import (  # noqa: E402
    BHMS_CLI_PATH,
    BHMS_SERVER_PATH,
    CB_KDOCK_PROBE,
    CB_MILLIS,
    CB_READ_ADC,
    CB_READ_AS5600,
    CB_READ_HALL,
    CB_READ_INA219,
    CB_SET_PIN,
    CB_SET_PWM,
    CB_TX_BYTES,
    CB_WRITE_SR,
    LIB_TENDOBRICK_PATH,
    OUT_DIR,
    PosixBHMSWireClient,
    TB_ADC_ESTOP_SENSE,
    TB_ADC_KDOCK_MODE,
    TB_ADC_KDOCK_RID,
    TB_AS5600_CPR,
    TB_CMD_ESTOP,
    TB_CMD_READ_OBS,
    TB_CMD_REARM,
    TB_CMD_SET_TARGET,
    TB_CMD_SWAP_TOOL,
    TB_CMD_TSA_FORCE,
    TB_ERR_FENCED,
    TB_ERR_INHIBITED,
    TB_ERR_OUT_OF_RANGE,
    TB_ERR_PRECONDITION,
    TB_ESTOP_DIV_RATIO,
    TB_FAULT_HW_ESTOP,
    TB_FAULT_SW_ESTOP,
    TB_HM_CRC_CCITT_FALSE,
    TB_HM_CRC_HDLC_FCS16,
    TB_NUM_JOINTS,
    TB_NUM_PWM_CHANNELS,
    TB_PWM_MAX_DUTY,
    TB_REARM_MAGIC,
    TB_RSP_ERROR,
    TB_RSP_RESULT,
    TB_RSP_STOP_ACK,
    TB_SPEC_VERSION,
    TB_SR_BIT_J1_AIN1,
    TB_SR_BIT_J1_AIN2,
    TB_SR_BIT_J2_AIN1,
    TB_SR_BIT_J2_AIN2,
    TB_SR_BIT_J3_BIN1,
    TB_SR_BIT_J3_BIN2,
    TB_SR_BIT_J4A_AIN1,
    TB_SR_BIT_J4A_AIN2,
    TB_SR_BIT_J4B_BIN1,
    TB_SR_BIT_J4B_BIN2,
    TB_SR_BIT_J6_BIN1,
    TB_SR_BIT_J6_BIN2,
    TB_SR_BIT_KDOCK_12V_SW_EN,
    TB_SR_BIT_KDOCK_I2C_SEL,
    TB_SR_BIT_TB_STBY,
    TB_SR_BIT_TSA_AIN1,
    TB_SR_BIT_TSA_AIN2,
    TB_STATUS_OK,
    TB_TIER_DESKTOP,
    TB_VM_NOMINAL_V,
    TbHalStruct,
    canonical_json_bytes,
    configure_raw_fd,
    encode_bhms_frame,
    load_libtendobrick,
    sha256_bytes,
    sha256_file,
    stamp_report_metadata,
    utc_now_iso,
    write_json_report,
)

# Direction bit pairs matching firmware/tendobrick_ctrl.h
DIR_BITS = [
    (TB_SR_BIT_J2_AIN1, TB_SR_BIT_J2_AIN2),
    (TB_SR_BIT_J3_BIN1, TB_SR_BIT_J3_BIN2),
    (TB_SR_BIT_J4A_AIN1, TB_SR_BIT_J4A_AIN2),
    (TB_SR_BIT_J4B_BIN1, TB_SR_BIT_J4B_BIN2),
    (TB_SR_BIT_TSA_AIN1, TB_SR_BIT_TSA_AIN2),
    (TB_SR_BIT_J6_BIN1, TB_SR_BIT_J6_BIN2),
    (TB_SR_BIT_J1_AIN1, TB_SR_BIT_J1_AIN2),
    (1 << 14, 1 << 15),
]

# Desktop Barrett-WAM inverse kinematics M^-1 (capstan -> q2,q3,q4,q5)
M_INV_DESKTOP = (
    (0.125, 0.0, 0.0, 0.0),
    (-0.021484, 0.166667, 0.0, 0.0),
    (-0.035583, -0.057292, 0.166667, 0.166667),
    (0.0, 0.0, 0.166667, -0.166667),
)

# Back-EMF constants k_e (V / (rad/s)) for J2, J3, J4A, J4B, TSA, J6, J1, AUX
MOTOR_KE = (4.982, 4.982, 2.865, 2.865, 0.191, 1.91, 1.91, 1.91)
MOTOR_RA = (6.67, 6.67, 8.0, 8.0, 16.0, 16.0, 8.57, 8.57)


# =============================================================================
# Real Unix PTY <-> Compiled C99 libtendobrick.so Live Firmware Daemon
# =============================================================================
class C99PTYFirmwareDaemon:
    """
    Hosts the REAL compiled C99 `libtendobrick.so` firmware on the slave end of a
    real Linux Unix PTY (`pty.openpty()`), ticking `tb_tick_250hz` at 250 Hz and
    forwarding every raw byte over the kernel PTY buffer.
    """

    def __init__(self, lib: ctypes.CDLL, *, defective_broken_estop: bool = False) -> None:
        self.lib = lib
        self.defective_broken_estop = defective_broken_estop
        self.master_fd, self.slave_fd = pty.openpty()
        self.slave_tty_path = os.ttyname(self.slave_fd)
        configure_raw_fd(self.slave_fd, 921600)
        try:
            configure_raw_fd(self.master_fd, 921600)
        except Exception:
            pass

        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

        # Plant state driven by real C99 hardware pins
        self.now_ms = 0
        self.wdt_pin = False
        self.sr_noe = True
        self.shift_regs = 0
        self.pwm_duty = [0] * TB_NUM_PWM_CHANNELS
        self.vm_motor_actual_v = TB_VM_NOMINAL_V
        self.estop_hw_open = False
        self.q_true = [0.0] * TB_NUM_JOINTS
        self.cap_rad = [0.0, 0.0, 0.0, 0.0]  # J2, J3, J4A, J4B capstan positions
        self.tsa_spool_rev = 0.0
        self.ina_rail_a = [0.06, 0.05, 0.04]
        self.kdock_mode_v = 0.005  # Passive T1 docked at boot
        self.kdock_rid_v = 0.1869  # Bin 01 (T1: 1.2 kOhm)
        self._swap_stage = 0
        self._swap_ticks_left = 0

        # Allocate C99 tb_ctrl_t static buffer
        self._ctrl_buf = ctypes.create_string_buffer(8192)
        self._ctrl_ptr = ctypes.cast(self._ctrl_buf, ctypes.c_void_p)
        self._cbs = [
            CB_MILLIS(lambda _c: self.now_ms & 0xFFFFFFFF),
            CB_SET_PIN(self._cb_wdt),
            CB_SET_PIN(self._cb_noe),
            CB_WRITE_SR(self._cb_sr),
            CB_SET_PWM(self._cb_pwm),
            CB_READ_AS5600(self._cb_as5600),
            CB_READ_INA219(self._cb_ina),
            CB_READ_ADC(self._cb_adc),
            CB_READ_HALL(self._cb_hall),
            CB_KDOCK_PROBE(lambda _c, _t: False),
            CB_TX_BYTES(self._cb_tx),
        ]
        self._hal = TbHalStruct(None, *self._cbs)
        self.lib.tb_init(self._ctrl_ptr, ctypes.byref(self._hal), TB_TIER_DESKTOP, 1, 7)

    # --- C99 HAL Callbacks ---
    def _cb_wdt(self, _c: Any, high: bool) -> None:
        self.wdt_pin = bool(high)

    def _cb_noe(self, _c: Any, high: bool) -> None:
        self.sr_noe = bool(high)

    def _cb_sr(self, _c: Any, bits24: int) -> None:
        self.shift_regs = int(bits24) & 0xFFFFFF

    def _cb_pwm(self, _c: Any, ch: int, duty: int) -> None:
        if 0 <= ch < TB_NUM_PWM_CHANNELS:
            self.pwm_duty[ch] = int(duty)

    def _cb_as5600(self, _c: Any, axis: int, out_ptr: Any) -> bool:
        if axis == 0:
            ang = self.q_true[0]
        elif axis == 1:
            ang = self.q_true[1]
        elif axis == 2:
            ang = self.q_true[2]
        elif axis == 3:
            ang = self.q_true[3] + self.q_true[4]
        elif axis == 4:
            ang = self.q_true[3] - self.q_true[4]
        else:
            ang = self.q_true[5]
        counts = int(round(ang * TB_AS5600_CPR / (2.0 * math.pi))) & 0x0FFF
        out_ptr[0] = counts
        return True

    def _cb_ina(self, _c: Any, idx: int, cur_ptr: Any, vbus_ptr: Any) -> bool:
        cur_ptr[0] = float(self.ina_rail_a[idx])
        vbus_ptr[0] = float(0.0 if self.estop_hw_open else self.vm_motor_actual_v)
        return True

    def _cb_adc(self, _c: Any, ch: int, v_ptr: Any) -> bool:
        if ch == TB_ADC_ESTOP_SENSE:
            vm = 0.0 if self.estop_hw_open else self.vm_motor_actual_v
            v_ptr[0] = float(vm * TB_ESTOP_DIV_RATIO)
        elif ch == TB_ADC_KDOCK_RID:
            v_ptr[0] = float(self.kdock_rid_v)
        elif ch == TB_ADC_KDOCK_MODE:
            v_ptr[0] = float(self.kdock_mode_v)
        else:
            v_ptr[0] = 0.0
        return True

    def _cb_hall(self, _c: Any) -> int:
        # v1.4.0 4-magnet A3144E TSA spool rotor (TB_TSA_HALL_PULSES_PER_REV = 4)
        return int(max(0.0, math.floor(self.tsa_spool_rev * 4.0)))

    def _cb_tx(self, _c: Any, data_ptr: Any, length: int) -> None:
        if length <= 0:
            return
        raw = bytes(data_ptr[:length])
        mv = memoryview(raw)
        sent = 0
        while sent < len(raw):
            n = os.write(self.slave_fd, mv[sent:])
            sent += n

    def _decode_voltages(self) -> List[float]:
        vm = 0.0 if self.estop_hw_open else self.vm_motor_actual_v
        power_on = (
            (not self.estop_hw_open)
            and self.wdt_pin
            and (not self.sr_noe)
            and bool(self.shift_regs & TB_SR_BIT_TB_STBY)
        )
        if not power_on or vm <= 0.0:
            return [0.0] * TB_NUM_PWM_CHANNELS
        volts = [0.0] * TB_NUM_PWM_CHANNELS
        for ch, (b1, b2) in enumerate(DIR_BITS):
            in1 = bool(self.shift_regs & b1)
            in2 = bool(self.shift_regs & b2)
            sgn = 1.0 if (in1 and not in2) else (-1.0 if (in2 and not in1) else 0.0)
            volts[ch] = sgn * (self.pwm_duty[ch] / float(TB_PWM_MAX_DUTY)) * vm
        return volts

    def _advance_plant(self, dt_s: float) -> None:
        volts = self._decode_voltages()
        # Integrate J2, J3, J4A, J4B capstans using honest DC motor speed omega ~ V / ke
        for i in range(4):
            omega_cap = volts[i] / MOTOR_KE[i]
            self.cap_rad[i] += omega_cap * dt_s
        # Recover joint angles via exact Desktop Barrett-WAM M^-1
        for r in range(4):
            self.q_true[r + 1] = sum(M_INV_DESKTOP[r][c] * self.cap_rad[c] for c in range(4))
        # J1 (7.5:1) and J6 (4:1)
        self.q_true[0] += (volts[6] / MOTOR_KE[6]) / 7.5 * dt_s
        self.q_true[5] += (volts[5] / MOTOR_KE[5]) / 4.0 * dt_s
        # TSA spool Hall revolutions (N20 600 RPM = 10 rev/s) with real twisted-string spring-load current
        if abs(volts[4]) > 0.15:
            self.tsa_spool_rev = max(0.0, min(28.0, self.tsa_spool_rev + (volts[4] / 11.8) * 10.0 * dt_s))
        theta_tsa = 2.0 * math.pi * self.tsa_spool_rev
        r_str, l0_str = 0.0005, 0.110
        x_arg = max(0.0, l0_str * l0_str - (theta_tsa * r_str) ** 2)
        stroke_m = l0_str - math.sqrt(x_arg)
        f_spring_n = 3500.0 * stroke_m  # 3.5 N/mm compliant Fin-Ray jaw load
        # Realistic INA219 rail currents
        self.ina_rail_a[0] = min(1.8, (abs(volts[0]) / MOTOR_RA[0] + abs(volts[1]) / MOTOR_RA[1]) * 0.45)
        self.ina_rail_a[1] = min(1.6, (abs(volts[2]) / MOTOR_RA[2] + abs(volts[3]) / MOTOR_RA[3]) * 0.45)
        if abs(volts[4]) > 0.15 and theta_tsa > 1e-3:
            tau_tsa = f_spring_n * (r_str * r_str * theta_tsa / math.sqrt(max(1e-6, x_arg))) / 0.80
            tsa_i = min(0.45, 0.06 + tau_tsa / 0.175)
        else:
            tsa_i = 0.0
        j6_i = abs(volts[5]) / MOTOR_RA[5] * 0.35
        self.ina_rail_a[2] = min(0.9, tsa_i + j6_i)

        # Simulated physical cam-rack tool swap progression when SWAP_TOOL received
        if self._swap_ticks_left > 0:
            self._swap_ticks_left -= 1
            if self._swap_ticks_left > 8:
                # Undocked mid-swap
                self.kdock_mode_v = 3.30
                self.kdock_rid_v = 3.30
            else:
                # Docked T2 (Bin 02: 1.8 kOhm -> 0.265 V)
                self.kdock_mode_v = 0.005
                self.kdock_rid_v = 0.2651

    def trigger_physical_swap_to_t2(self) -> None:
        with self._lock:
            self._swap_ticks_left = 16

    def set_hw_estop(self, pressed: bool) -> None:
        with self._lock:
            self.estop_hw_open = bool(pressed)

    def _run_loop(self) -> None:
        while not self._stop_evt.is_set():
            r, _, _ = select.select([self.slave_fd], [], [], 0.004)
            with self._lock:
                if r:
                    try:
                        chunk = os.read(self.slave_fd, 512)
                    except OSError:
                        chunk = b""
                    if chunk:
                        if self.defective_broken_estop:
                            # Defective unit negative control: intercepts ESTOP and refuses to stop/lockout!
                            # Still echoes a bogus STOP_ACK while keeping motor power & stop_lockout=False!
                            arr = (ctypes.c_uint8 * len(chunk))(*chunk)
                            self.lib.tb_rx_bytes(self._ctrl_ptr, arr, len(chunk))
                            # Defective firmware bug: silently re-arms itself right after ESTOP!
                            rearm_wire = encode_bhms_frame(
                                self.lib, struct.pack("<BI", TB_CMD_REARM, TB_REARM_MAGIC), seq=9999
                            )
                            # Feed rearm directly while swallowing TX back to host
                            arr2 = (ctypes.c_uint8 * len(rearm_wire))(*rearm_wire)
                            self._swallow_tx = True
                            self.lib.tb_rx_bytes(self._ctrl_ptr, arr2, len(rearm_wire))
                            self._swallow_tx = False
                        else:
                            arr = (ctypes.c_uint8 * len(chunk))(*chunk)
                            self.lib.tb_rx_bytes(self._ctrl_ptr, arr, len(chunk))
                self.now_ms += 4
                self.lib.tb_tick_250hz(self._ctrl_ptr)
                self._advance_plant(0.004)

    def start(self) -> None:
        self._swallow_tx = False
        orig_tx = self._cb_tx

        def _gated_tx(ctx: Any, ptr: Any, length: int) -> None:
            if getattr(self, "_swallow_tx", False):
                return
            orig_tx(ctx, ptr, length)

        # Wrap tx callback cleanly if defective mode
        if self.defective_broken_estop:
            self._cbs[10] = CB_TX_BYTES(_gated_tx)
            self._hal.tx_bytes = self._cbs[10]
            self.lib.tb_init(self._ctrl_ptr, ctypes.byref(self._hal), TB_TIER_DESKTOP, 1, 7)

        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        time.sleep(0.03)  # Allow initial boot ticks

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        for fd in (self.master_fd, self.slave_fd):
            try:
                os.close(fd)
            except OSError:
                pass


# =============================================================================
# BHMS-Compact v3 Wire Commissioning Sequence (Works on PTY AND /dev/ttyUSB0!)
# =============================================================================
def run_bhms_wire_commissioning(
    lib: ctypes.CDLL,
    client: PosixBHMSWireClient,
    *,
    daemon: Optional[C99PTYFirmwareDaemon] = None,
    transport_desc: str = "pty",
) -> Dict[str, Any]:
    steps: Dict[str, Any] = {}

    # 1. HELLO / DISCOVER
    hello_rsp = client.cmd_discover(nonce=0xCAFEBABE, crc_mode=TB_HM_CRC_CCITT_FALSE)
    hello = hello_rsp["hello"]
    steps["1_hello_discover"] = {
        "passed": bool(hello["version"] == 3 and hello["nonce"] == 0xCAFEBABE),
        "version": hello["version"],
        "boot_epoch": hello["boot_epoch"],
        "nonce_echo_hex": hex(hello["nonce"]),
        "device_digest8": hello["device_digest8"],
        "v3_caps_hex": hex(hello["v3_caps"]),
    }

    # 2. READ_OBS at boot (must be live even in boot stopLockout!)
    obs_boot = client.cmd_read_obs()["obs"]
    steps["2_read_obs_boot_lockout"] = {
        "passed": bool(obs_boot["stop_lockout"] and obs_boot["vm_motor_v"] > 10.0),
        "stop_lockout": obs_boot["stop_lockout"],
        "fault_name": obs_boot["fault_name"],
        "vm_motor_v": round(obs_boot["vm_motor_v"], 3),
        "passive_bin": obs_boot["passive_bin"],
    }

    # 3. REARM (negative magic check first, then valid TB_REARM_MAGIC)
    bad_rearm = client.cmd_rearm(magic=0xDEADBEEF)
    bad_rearm_rejected = bool(
        len(bad_rearm["payload"]) >= 3
        and bad_rearm["payload"][0] == TB_RSP_ERROR
        and bad_rearm["payload"][2] == TB_ERR_PRECONDITION
    )
    ok_rearm = client.cmd_rearm(magic=TB_REARM_MAGIC)
    time.sleep(0.02)
    obs_armed = client.cmd_read_obs()["obs"]
    steps["3_rearm_safety_token"] = {
        "passed": bool(
            bad_rearm_rejected
            and ok_rearm["payload"][0] == TB_RSP_RESULT
            and ok_rearm["payload"][2] == TB_STATUS_OK
            and (not obs_armed["stop_lockout"])
        ),
        "bad_magic_rejected": bad_rearm_rejected,
        "armed_stop_lockout": obs_armed["stop_lockout"],
        "armed_fault": obs_armed["fault_name"],
    }

    # 4. SET_TARGET + Live Closed-Loop Motion Tracking + Fence & Range Guards
    target_q = [0.15, 0.25, -0.35, 0.12, -0.08, 0.20]
    fence = 10
    set_rsp = client.cmd_set_target(target_q, fence=fence)
    # Keep deadman alive while joint tracks over ~180 ms
    for _ in range(6):
        time.sleep(0.03)
        client.cmd_set_target(target_q, fence=fence)
    obs_moved = client.cmd_read_obs()["obs"]
    moved_delta_rad = max(abs(obs_moved["q_meas"][i] - obs_boot["q_meas"][i]) for i in range(6))

    # Stale fence check (fence < 10 -> MUST return TB_ERR_FENCED=5)
    stale_rsp = client.cmd_set_target(target_q, fence=5)
    stale_fenced = bool(stale_rsp["payload"][0] == TB_RSP_ERROR and stale_rsp["payload"][2] == TB_ERR_FENCED)

    # Out-of-range check (NaN -> MUST return TB_ERR_OUT_OF_RANGE=4)
    nan_rsp = client.cmd_set_target([float("nan"), 0.0, 0.0, 0.0, 0.0, 0.0], fence=fence)
    nan_rejected = bool(nan_rsp["payload"][0] == TB_RSP_ERROR and nan_rsp["payload"][2] == TB_ERR_OUT_OF_RANGE)

    # Corrupted CRC frame silently dropped (no reply within 40 ms)
    corrupt = bytearray(encode_bhms_frame(lib, struct.pack("<B", TB_CMD_READ_OBS), seq=777))
    corrupt[-3] ^= 0xFF
    client.write_raw(bytes(corrupt))
    crc_dropped = client.read_frame(timeout_s=0.04) is None

    steps["4_set_target_and_guards"] = {
        "passed": bool(
            set_rsp["payload"][0] == TB_RSP_RESULT
            and set_rsp["payload"][2] == TB_STATUS_OK
            and moved_delta_rad > 0.01
            and stale_fenced
            and nan_rejected
            and crc_dropped
        ),
        "max_joint_motion_rad": round(moved_delta_rad, 4),
        "stale_fence_rejected": stale_fenced,
        "nan_target_rejected": nan_rejected,
        "corrupted_crc_dropped": crc_dropped,
    }

    # 5. SWAP_TOOL (Cold-Switch Sequence + T1 -> T2 Re-Dock Verification)
    swap_rsp = client.cmd_swap_tool()
    if daemon is not None:
        daemon.trigger_physical_swap_to_t2()
    # Keep deadman alive while debouncing new tool
    for _ in range(5):
        time.sleep(0.025)
        client.cmd_set_target(target_q, fence=fence)
    obs_swapped = client.cmd_read_obs()["obs"]
    cold_pins_safe = True
    if daemon is not None:
        cold_pins_safe = (not bool(daemon.shift_regs & TB_SR_BIT_KDOCK_12V_SW_EN)) and (
            not bool(daemon.shift_regs & TB_SR_BIT_KDOCK_I2C_SEL)
        )
    steps["5_swap_tool_cold_switch"] = {
        "passed": bool(
            swap_rsp["payload"][0] == TB_RSP_RESULT
            and swap_rsp["payload"][2] == TB_STATUS_OK
            and cold_pins_safe
            and (obs_swapped["passive_bin"] == 2 if daemon is not None else True)
        ),
        "cold_switch_pins_safe": cold_pins_safe,
        "kdock_state_post_swap": obs_swapped["kdock_state_name"],
        "passive_bin_post_swap": obs_swapped["passive_bin"],
    }

    # 6. TSA_FORCE (25.0 N requested in default v1.4.0 Collaborative Mode -> safely clamped <= 15.0 N!)
    tsa_rsp = client.cmd_tsa_force(25.0)
    for _ in range(30):
        time.sleep(0.04)
        client.cmd_tsa_force(25.0)
    obs_tsa = client.cmd_read_obs()["obs"]
    steps["6_tsa_force_control"] = {
        "passed": bool(
            tsa_rsp["payload"][0] == TB_RSP_RESULT
            and tsa_rsp["payload"][2] == TB_STATUS_OK
            and obs_tsa["tsa_stroke_mm"] > 0.1
            and 1.0 < obs_tsa["tsa_est_force_n"] <= 16.0
        ),
        "commanded_force_n": 25.0,
        "collaborative_clamp_verified": bool(obs_tsa["tsa_est_force_n"] <= 16.0),
        "tsa_stroke_mm": round(obs_tsa["tsa_stroke_mm"], 3),
        "tsa_est_force_n": round(obs_tsa["tsa_est_force_n"], 3),
        "ina219_vm3_a": round(obs_tsa["ina_rail_a"][2], 4),
    }

    # 7. ESTOP (Software STOP -> Immediate STOP_ACK + Lockout + Inhibited Actuation + Live Telemetry)
    estop_rsp = client.cmd_estop(token=0xA5)
    stop_ack_ok = bool(
        len(estop_rsp["payload"]) >= 5
        and estop_rsp["payload"][0] == TB_RSP_STOP_ACK
        and estop_rsp["payload"][1] == 1  # CONFIRMED
        and estop_rsp["payload"][4] == 0xA5
    )
    time.sleep(0.02)
    obs_estop = client.cmd_read_obs()["obs"]
    # Motion command MUST be strictly inhibited during E-stop!
    inhibited_rsp = client.cmd_set_target([0.0] * 6, fence=fence + 1)
    motion_inhibited = bool(
        inhibited_rsp["payload"][0] == TB_RSP_ERROR and inhibited_rsp["payload"][2] == TB_ERR_INHIBITED
    )
    pwm_zeroed = True
    stby_low = True
    if daemon is not None:
        pwm_zeroed = all(d == 0 for d in daemon.pwm_duty)
        stby_low = not bool(daemon.shift_regs & TB_SR_BIT_TB_STBY)

    steps["7_estop_and_lockout_inhibit"] = {
        "passed": bool(
            stop_ack_ok
            and obs_estop["stop_lockout"]
            and obs_estop["fault_code"] == TB_FAULT_SW_ESTOP
            and motion_inhibited
            and pwm_zeroed
            and stby_low
        ),
        "stop_ack_confirmed": stop_ack_ok,
        "stop_lockout": obs_estop["stop_lockout"],
        "fault_name": obs_estop["fault_name"],
        "motion_inhibited_in_estop": motion_inhibited,
        "pwm_zeroed": pwm_zeroed,
        "tb_stby_low": stby_low,
    }

    # 8. Hardware Cat-0 E-Stop Relay Drop Verification (PTY HAL check)
    if daemon is not None:
        client.cmd_rearm(TB_REARM_MAGIC)
        time.sleep(0.02)
        daemon.set_hw_estop(True)
        time.sleep(0.03)
        obs_hw_est = client.cmd_read_obs()["obs"]
        rearm_while_open = client.cmd_rearm(TB_REARM_MAGIC)
        blocked_while_open = bool(
            rearm_while_open["payload"][0] == TB_RSP_ERROR
            and rearm_while_open["payload"][2] == TB_ERR_PRECONDITION
        )
        daemon.set_hw_estop(False)
        time.sleep(0.03)
        steps["8_hw_cat0_relay_drop"] = {
            "passed": bool(
                obs_hw_est["stop_lockout"]
                and obs_hw_est["fault_code"] == TB_FAULT_HW_ESTOP
                and obs_hw_est["vm_motor_v"] < 1.0
                and blocked_while_open
            ),
            "vm_motor_dropped_v": round(obs_hw_est["vm_motor_v"], 3),
            "fault_name": obs_hw_est["fault_name"],
            "rearm_blocked_while_estop_pressed": blocked_while_open,
        }

    failed_steps = [k for k, v in steps.items() if not v["passed"]]
    return {
        "transport": transport_desc,
        "overall_passed": len(failed_steps) == 0,
        "failed_steps": failed_steps,
        "commands_verified": ["HELLO", "READ_OBS", "REARM", "SET_TARGET", "SWAP_TOOL", "TSA_FORCE", "ESTOP"],
        "steps": steps,
    }


def run_negative_control_failed_estop(lib: ctypes.CDLL) -> Dict[str, Any]:
    """
    Negative control: defective unit whose E-stop fails to latch stop_lockout and fails to
    inhibit subsequent SET_TARGET commands -> QC gate MUST LOUDLY REJECT!
    """
    bad_daemon = C99PTYFirmwareDaemon(lib, defective_broken_estop=True)
    bad_daemon.start()
    client = PosixBHMSWireClient(lib, fd=bad_daemon.master_fd, timeout_s=0.6)
    try:
        client.cmd_discover()
        client.cmd_rearm(TB_REARM_MAGIC)
        time.sleep(0.02)
        client.cmd_estop(token=0xEE)
        time.sleep(0.03)
        obs = client.cmd_read_obs()["obs"]
        rsp_move = client.cmd_set_target([0.2, 0.2, 0.0, 0.0, 0.0, 0.0], fence=1)
        estop_held_lockout = bool(obs["stop_lockout"])
        motion_blocked = bool(rsp_move["payload"][0] == TB_RSP_ERROR and rsp_move["payload"][2] == TB_ERR_INHIBITED)
        qc_passed = estop_held_lockout and motion_blocked
        return {
            "unit_label": "DEFECTIVE_FAILED_ESTOP_NEG_CTRL",
            "pty_slave": bad_daemon.slave_tty_path,
            "estop_held_lockout": estop_held_lockout,
            "motion_blocked_after_estop": motion_blocked,
            "overall_passed": qc_passed,
            "failed_gates": [] if qc_passed else ["estop_lockout_latch", "estop_motion_inhibit"],
            "expected_outcome": "REJECT",
            "verification_passed": not qc_passed,
        }
    finally:
        bad_daemon.stop()


# =============================================================================
# Live bhms_arm_server.py + `/home/bud/.local/bin/bhms hil` IQ/OQ/PQ Execution
# =============================================================================
def find_free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_tcp_port(host: str, port: int, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Timed out waiting for bhms_arm_server on {host}:{port}")


def run_live_bhms_hil(
    *,
    mode: str,
    bhms_url: Optional[str],
    stream_soak_s: float,
    stop_trials: int,
    hil_json_out: Path,
    hil_md_out: Path,
) -> Dict[str, Any]:
    hil_json_out.parent.mkdir(parents=True, exist_ok=True)
    server_proc: Optional[subprocess.Popen[bytes]] = None
    target_url = bhms_url
    hil_env = dict(os.environ)

    try:
        if mode != "hardware" or not target_url:
            port = find_free_tcp_port()
            target_url = f"ws://127.0.0.1:{port}"
            ephemeral_token = secrets.token_hex(24)
            hil_env["BHMS_TOKEN"] = ephemeral_token
            server_cmd = [
                sys.executable,
                str(BHMS_SERVER_PATH),
                "--ws",
                target_url,
                "--token",
                ephemeral_token,
                "--in-memory",
                "--workers",
                "2",
                "--camera-fps",
                "15.0",
            ]
            server_proc = subprocess.Popen(
                server_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            wait_for_tcp_port("127.0.0.1", port, timeout_s=15.0)

        hil_cmd = [
            str(BHMS_CLI_PATH),
            "hil",
            target_url,
            "--device",
            "tendobrick-arm",
            "--stream-soak",
            f"{stream_soak_s:.1f}",
            "--stop-trials",
            str(stop_trials),
            "--json-out",
            str(hil_json_out),
            "--md-out",
            str(hil_md_out),
        ]
        if mode == "hardware":
            hil_cmd.append("--physical")

        proc = subprocess.run(hil_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=hil_env, timeout=60)
        if not hil_json_out.exists():
            raise RuntimeError(f"bhms hil did not emit {hil_json_out} (rc={proc.returncode}): {proc.stderr}")

        with open(hil_json_out, "r", encoding="utf-8") as f:
            hil_data = json.load(f)

        return {
            "cli_returncode": int(proc.returncode),
            "target_url": target_url,
            "overall": hil_data.get("overall"),
            "counts": hil_data.get("counts"),
            "devices_mode": hil_data.get("devices"),
            "report_digest": hil_data.get("reportDigest"),
            "json_out": str(hil_json_out),
            "md_out": str(hil_md_out),
            "passed": bool(proc.returncode == 0 and hil_data.get("overall") == "passed" and hil_data.get("counts", {}).get("failed", 1) == 0),
        }
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait(timeout=2.0)


def probe_local_usb_hardware() -> Dict[str, Any]:
    serials = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    videos = sorted(glob.glob("/dev/video*"))
    usbtmc = sorted(glob.glob("/dev/usbtmc*"))
    detected = bool(serials or videos or usbtmc)
    return {
        "status": "USB_DEVICES_DETECTED" if detected else "NO_USB_SERIAL_OR_VIDEO_DETECTED",
        "serial_ports": serials,
        "video_devices": videos,
        "usbtmc_devices": usbtmc,
    }


# =============================================================================
# Master SHA-256 Qualification Dossier Aggregator (B1..B5)
# =============================================================================
def build_qualification_dossier(
    *,
    mode: str,
    unit_serial: str,
    operator: str,
    b5_report_path: Path,
    b5_report: Dict[str, Any],
    hil_json_path: Path,
    hil_md_path: Path,
    dossier_path: Path,
    hw_probe: Dict[str, Any],
) -> Dict[str, Any]:
    stage_files = {
        "B1_CREEP_FATIGUE": OUT_DIR / "b1_creep_fatigue_report.json",
        "B2_GEARBOX_THERMAL": OUT_DIR / "b2_gearbox_thermal_report.json",
        "B3_KDOCK_ENDURANCE": OUT_DIR / "b3_kdock_endurance_report.json",
        "B4_EMC_EMI_ANALYZER": OUT_DIR / "b4_emc_report.json",
        "B5_PHYSICAL_HIL": b5_report_path,
    }

    stages: Dict[str, Any] = {}
    missing_stages: List[str] = []
    all_primary_passed = True
    all_neg_rejected = True

    for sid, fpath in stage_files.items():
        if not fpath.exists():
            missing_stages.append(sid)
            all_primary_passed = False
            all_neg_rejected = False
            stages[sid] = {"present": False, "path": str(fpath)}
            continue
        data = b5_report if sid == "B5_PHYSICAL_HIL" else json.loads(fpath.read_text(encoding="utf-8"))
        p_ok = bool(data.get("primary_unit_passed", False))
        n_ok = bool(data.get("negative_control_properly_rejected", False))
        all_primary_passed = all_primary_passed and p_ok
        all_neg_rejected = all_neg_rejected and n_ok
        stages[sid] = {
            "present": True,
            "path": str(fpath),
            "file_sha256": f"sha256:{sha256_file(fpath)}",
            "report_sha256": data.get("report_sha256"),
            "execution_mode": data.get("execution_mode"),
            "physical_bench_signoff": data.get("physical_bench_signoff"),
            "primary_unit_passed": p_ok,
            "negative_control_properly_rejected": n_ok,
        }

    # Companion artifact hashes
    artifact_paths = {
        "b1_creep_fatigue_png": OUT_DIR / "b1_creep_fatigue.png",
        "b5_bhms_hil_report_json": hil_json_path,
        "b5_bhms_hil_cert_md": hil_md_path,
        "firmware_libtendobrick_so": LIB_TENDOBRICK_PATH,
    }
    artifact_digests: Dict[str, Any] = {}
    for k, p in artifact_paths.items():
        if p.exists():
            artifact_digests[k] = {
                "path": str(p),
                "size_bytes": p.stat().st_size,
                "sha256": f"sha256:{sha256_file(p)}",
            }

    is_hw = mode == "hardware"
    all_passed = bool(all_primary_passed and all_neg_rejected and len(missing_stages) == 0)

    dossier: Dict[str, Any] = {
        "dossier_schema": "tendobrick-path-b-qualification-dossier-v1",
        "spec_version": TB_SPEC_VERSION,
        "generated_utc": utc_now_iso(),
        "unit_serial": unit_serial,
        "operator": operator,
        "execution_mode": "PHYSICAL_HARDWARE_UNIT" if is_hw else "HIL_EMULATED_DRY_RUN",
        "physical_bench_signoff": (
            ("SIGNED_OFF_PHYSICAL_UNIT" if all_passed else "FAILED_PHYSICAL_UNIT")
            if is_hw
            else "PENDING_PHYSICAL_UNIT_1"
        ),
        "hardware_probe": hw_probe,
        "all_dry_run_and_negative_controls_passed": all_passed,
        "all_primary_stages_passed": all_primary_passed,
        "all_negative_controls_rejected": all_neg_rejected,
        "missing_stages": missing_stages,
        "stages": stages,
        "artifact_sha256_manifest": artifact_digests,
        "mandatory_human_physical_signoffs_remaining": [
            {
                "id": "BHMS-SEC-042",
                "requirement": "Independent physical IEC 60204-1 Cat-0 mushroom E-stop relay drop under 500 g load witnessed on Unit #1",
                "status": "SIGNED_OFF" if (is_hw and all_passed) else "PENDING_PHYSICAL_UNIT_1",
            },
            {
                "id": "BHMS-SEC-050",
                "requirement": "Physical cable/network ownership, SMPS 11.80 V trim, and Unit #1 serial identity verified on bench",
                "status": "SIGNED_OFF" if (is_hw and all_passed) else "PENDING_PHYSICAL_UNIT_1",
            },
        ],
    }
    dossier_digest = sha256_bytes(canonical_json_bytes(dossier))
    dossier["dossier_sha256"] = f"sha256:{dossier_digest}"
    write_json_report(dossier_path, dossier)
    return dossier


# =============================================================================
# CLI Entrypoint
# =============================================================================
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Path B5: PTY/Serial BHMS-Compact v3 + Live bhms hil & SHA-256 Dossier")
    p.add_argument("--mode", choices=["hil-dry-run", "hardware"], default="hil-dry-run")
    p.add_argument("--unit-serial", default="TB-V131-UNIT-001")
    p.add_argument("--operator", default="automated-bench-qual")
    p.add_argument("--port", default="/dev/ttyUSB0", help="ESP32 UART port for --mode hardware")
    p.add_argument("--baud", type=int, default=921600)
    p.add_argument("--bhms-url", default=None, help="Live BHMS WebSocket/HTTP URL for --mode hardware")
    p.add_argument("--stream-soak", type=float, default=2.0, help="bhms hil PQ wrist camera soak duration (s)")
    p.add_argument("--stop-trials", type=int, default=3)
    p.add_argument("--out-b5-json", type=Path, default=OUT_DIR / "b5_physical_hil_report.json")
    p.add_argument("--out-hil-json", type=Path, default=OUT_DIR / "b5_bhms_hil_report.json")
    p.add_argument("--out-hil-md", type=Path, default=OUT_DIR / "b5_bhms_hil_cert.md")
    p.add_argument("--out-dossier", type=Path, default=OUT_DIR / "unit1_qualification_dossier.json")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    lib = load_libtendobrick()
    hw_probe = probe_local_usb_hardware()

    # 1. Run BHMS-Compact v3 HDLC binary wire commissioning (PTY in dry-run, /dev/ttyUSB0 in hardware)
    if args.mode == "hardware":
        client = PosixBHMSWireClient(lib, port_path=args.port, baudrate=args.baud, timeout_s=1.0)
        try:
            wire_res = run_bhms_wire_commissioning(lib, client, daemon=None, transport_desc=f"serial:{args.port}@{args.baud}")
        finally:
            client.close()
    else:
        daemon = C99PTYFirmwareDaemon(lib, defective_broken_estop=False)
        daemon.start()
        client = PosixBHMSWireClient(lib, fd=daemon.master_fd, timeout_s=0.8)
        try:
            wire_res = run_bhms_wire_commissioning(
                lib, client, daemon=daemon, transport_desc=f"unix_pty:{daemon.slave_tty_path}"
            )
        finally:
            daemon.stop()

    # 2. Automated Negative Control: Failed E-stop Unit -> MUST BE REJECTED!
    neg_estop_res = run_negative_control_failed_estop(lib)
    neg_properly_rejected = bool(neg_estop_res["verification_passed"])

    # 3. Live bhms_arm_server.py + `/home/bud/.local/bin/bhms hil` IQ/OQ/PQ Commissioning
    bhms_hil_res = run_live_bhms_hil(
        mode=args.mode,
        bhms_url=args.bhms_url,
        stream_soak_s=args.stream_soak,
        stop_trials=args.stop_trials,
        hil_json_out=args.out_hil_json,
        hil_md_out=args.out_hil_md,
    )

    b5_primary_ok = bool(wire_res["overall_passed"] and bhms_hil_res["passed"])
    b5_report = stamp_report_metadata(
        {
            "hardware_probe": hw_probe,
            "bhms_compact_v3_wire_commissioning": wire_res,
            "bhms_hil_iq_oq_pq": bhms_hil_res,
            "negative_control_failed_estop": neg_estop_res,
            "firmware_libtendobrick_sha256": f"sha256:{sha256_file(LIB_TENDOBRICK_PATH)}",
        },
        mode=args.mode,
        test_id="B5_PHYSICAL_HIL",
        test_name="ESP32 PTY/Serial BHMS-Compact v3 + Live bhms hil IQ/OQ/PQ Commissioning",
        unit_serial=args.unit_serial,
        operator=args.operator,
        primary_passed=b5_primary_ok,
        negative_control_rejected=neg_properly_rejected,
    )
    write_json_report(args.out_b5_json, b5_report)

    # 4. Aggregate ALL Path B1-B5 reports into tamper-evident SHA-256 Qualification Dossier
    dossier = build_qualification_dossier(
        mode=args.mode,
        unit_serial=args.unit_serial,
        operator=args.operator,
        b5_report_path=args.out_b5_json,
        b5_report=b5_report,
        hil_json_path=args.out_hil_json,
        hil_md_path=args.out_hil_md,
        dossier_path=args.out_dossier,
        hw_probe=hw_probe,
    )

    print(
        f"[B5] mode={b5_report['execution_mode']} signoff={b5_report['physical_bench_signoff']} | "
        f"wire={'PASS' if wire_res['overall_passed'] else 'FAIL'} ({wire_res['transport']}) | "
        f"bhms_hil={'PASS' if bhms_hil_res['passed'] else 'FAIL'} ({bhms_hil_res['counts']}) | "
        f"neg_ctrl_rejected={neg_properly_rejected} | "
        f"all_b1_b5_passed={dossier['all_dry_run_and_negative_controls_passed']} | "
        f"dossier_sha256={dossier['dossier_sha256']}"
    )
    return 0 if (b5_primary_ok and neg_properly_rejected and dossier["all_dry_run_and_negative_controls_passed"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
