#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — Shared Path B Physical Bench Qualification Utilities
========================================================================
Provides:
  1. Canonical execution-mode & sign-off provenance stamping (STRICT anti-fabrication:
     never stamps PHYSICAL_HARDWARE_UNIT unless actually running in --mode hardware!).
  2. Tamper-evident canonical JSON SHA-256 certificate hashing & file digest helpers.
  3. Zero-dependency POSIX raw serial / PTY transport (with automatic pyserial upgrade
     if installed) so --mode hardware (/dev/ttyUSB0 @ 921600) and --mode hil-dry-run
     (pty.openpty()) share the exact same wire framing layer.
  4. Ctypes bindings to the real compiled C99 firmware binary (`libtendobrick.so`)
     for exact BHMS-Compact v3 HDLC binary framing, CRC-16/CCITT-FALSE, HDLC FCS-16,
     and K-DOCK 24-bin E24 R_id classification.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import os
import platform
import select
import struct
import termios
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Canonical read-only workspace paths
UNIVERSAL_ARM_DIR = Path("/home/bud/Desktop/bud/hms/universal_arm")
BENCH_QUAL_DIR = UNIVERSAL_ARM_DIR / "bench_qual"
OUT_DIR = BENCH_QUAL_DIR / "out"
SPEC_PATH = UNIVERSAL_ARM_DIR / "spec" / "architecture.json"
LIB_TENDOBRICK_PATH = UNIVERSAL_ARM_DIR / "stress_tests" / "fil" / "libtendobrick.so"
BHMS_SERVER_PATH = UNIVERSAL_ARM_DIR / "bhms_arm_server.py"
BHMS_CLI_PATH = Path("/home/bud/.local/bin/bhms")
CROSSTALK_CIR_PATH = UNIVERSAL_ARM_DIR / "stress_tests" / "emc_pcb" / "tendobrick_crosstalk_emi.cir"
DEFAULT_SPICE_RAW_PATH = Path(
    "/home/bud/.gemini/antigravity/plugin_data/cad/sessions/"
    "e1a45426-b95b-4aef-9dae-6c207cd3b45a/spice_897451_fa4f1519_8udtcnyl/"
    "spice_897451_fa4f1519.raw"
)

# =============================================================================
# Constants Matching firmware/tendobrick_ctrl.h (Exact Parity)
# =============================================================================
TB_SPEC_VERSION = "TENDOBRICK-V1.3.1"
TB_NUM_JOINTS = 6
TB_NUM_PWM_CHANNELS = 8
TB_NUM_INA219 = 3
TB_AS5600_CPR = 4096
TB_PWM_MAX_DUTY = 4095
TB_VM_NOMINAL_V = 11.8
TB_ESTOP_DIV_RATIO = 22.0 / (100.0 + 22.0)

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

FAULT_NAMES: Dict[int, str] = {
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
}

KDOCK_STATE_NAMES: Dict[int, str] = {
    0: "UNDOCKED",
    1: "DEBOUNCING",
    2: "PASSIVE_LOCKED",
    3: "ACTIVE_RAMPING",
    4: "ACTIVE_I2C",
    5: "SWAPPING",
}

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
# Provenance, Hashing & Canonical JSON Output
# =============================================================================
def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def stamp_report_metadata(
    report: Dict[str, Any],
    *,
    mode: str,
    test_id: str,
    test_name: str,
    unit_serial: str = "TB-V131-UNIT-001",
    operator: str = "automated-bench-qual",
    primary_passed: bool = False,
    negative_control_rejected: bool = False,
) -> Dict[str, Any]:
    """
    Applies mandatory Path B provenance & anti-fabrication stamps to every report.
    """
    is_hw = mode == "hardware"
    execution_mode = "PHYSICAL_HARDWARE_UNIT" if is_hw else "HIL_EMULATED_DRY_RUN"
    if not is_hw:
        signoff = "PENDING_PHYSICAL_UNIT_1"
    else:
        signoff = "SIGNED_OFF_PHYSICAL_UNIT" if primary_passed else "FAILED_PHYSICAL_UNIT"

    stamped = {
        "schema": "tendobrick-bench-qual-v1",
        "spec_version": TB_SPEC_VERSION,
        "test_id": test_id,
        "test_name": test_name,
        "timestamp_utc": utc_now_iso(),
        "execution_mode": execution_mode,
        "physical_bench_signoff": signoff,
        "unit_serial": unit_serial,
        "operator": operator,
        "host": {
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "primary_unit_passed": bool(primary_passed),
        "negative_control_properly_rejected": bool(negative_control_rejected),
        **report,
    }
    digest_payload = {k: v for k, v in stamped.items() if k != "report_sha256"}
    stamped["report_sha256"] = f"sha256:{sha256_bytes(canonical_json_bytes(digest_payload))}"
    return stamped


def write_json_report(path: Path, payload: Dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return path


def load_spec(path: Path = SPEC_PATH) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# =============================================================================
# C99 libtendobrick.so ctypes Wrapper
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


def load_libtendobrick(path: Path = LIB_TENDOBRICK_PATH) -> ctypes.CDLL:
    if not path.exists():
        raise FileNotFoundError(f"Compiled C99 firmware library not found at {path}")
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

    lib.tb_kdock_bin_resistance_ohm.argtypes = [ctypes.c_uint8]
    lib.tb_kdock_bin_resistance_ohm.restype = ctypes.c_double
    lib.tb_kdock_bin_voltage_bounds.argtypes = [
        ctypes.c_uint8,
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
    ]
    lib.tb_kdock_bin_voltage_bounds.restype = None
    lib.tb_kdock_classify_rid.argtypes = [ctypes.c_double, ctypes.c_int8]
    lib.tb_kdock_classify_rid.restype = ctypes.c_int8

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
    lib.tb_trip_estop.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.tb_trip_estop.restype = None
    return lib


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
        out, TB_HM_WIRE_MAX, kind, crc_mode, channel, session, seq, pay_arr, len(payload)
    )
    if n <= 0:
        raise RuntimeError("tb_frame_encode returned 0 bytes")
    return bytes(out[:n])


def decode_bhms_frames(lib: ctypes.CDLL, wire_bytes: bytes) -> List[Dict[str, Any]]:
    parser = TbFrameParserStruct()
    lib.tb_frame_parser_reset(ctypes.byref(parser))
    frames: List[Dict[str, Any]] = []
    for b in wire_bytes:
        r = lib.tb_frame_parser_feed(ctypes.byref(parser), b)
        if r == 1:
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
    if len(pay) != 58 or pay[0] != TB_RSP_OBS:
        raise ValueError(f"Bad OBS payload len={len(pay)} op={pay[0] if pay else None}")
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
        "kdock_state_name": KDOCK_STATE_NAMES.get(kdock_state, f"UNKNOWN_{kdock_state}"),
        "passive_bin": int(passive_bin),
        "active_tool_id": active_tool_id,
        "vm_motor_v": float(vm_motor_v),
        "q_meas": [float(x) for x in q_meas],
        "ina_rail_a": [float(x) for x in ina_rail_a],
        "tsa_stroke_mm": float(tsa_stroke_mm),
        "tsa_est_force_n": float(tsa_est_force_n),
        "j6_focus_z_nm": float(j6_focus_z_nm),
    }


def parse_hello_payload(pay: bytes) -> Dict[str, Any]:
    if len(pay) != 28 or pay[0] != TB_RSP_HELLO:
        raise ValueError(f"Bad HELLO payload len={len(pay)} op={pay[0] if pay else None}")
    version = int(pay[1])
    hello_flags = int(pay[2])
    digest8 = pay[3:11].hex()
    boot_epoch, nonce = struct.unpack_from("<II", pay, 11)
    last_handle = struct.unpack_from("<H", pay, 19)[0]
    replay_ring, max_ops, max_args, node_id, v3_caps = struct.unpack_from("<BBBBB", pay, 21)
    cap_crc = struct.unpack_from("<H", pay, 26)[0]
    return {
        "version": version,
        "hello_flags": hello_flags,
        "device_digest8": digest8,
        "boot_epoch": int(boot_epoch),
        "nonce": int(nonce),
        "last_handle": int(last_handle),
        "replay_ring": int(replay_ring),
        "max_concurrent_ops": int(max_ops),
        "max_args": int(max_args),
        "node_id": int(node_id),
        "v3_caps": int(v3_caps),
        "cap_crc": int(cap_crc),
    }


# =============================================================================
# POSIX Raw Serial / PTY Byte-Stream Transport (Zero Extra Dependencies!)
# =============================================================================
_BAUD_MAP = {
    9600: termios.B9600,
    19200: termios.B19200,
    38400: termios.B38400,
    57600: termios.B57600,
    115200: termios.B115200,
    230400: termios.B230400,
    460800: getattr(termios, "B460800", termios.B230400),
    921600: getattr(termios, "B921600", termios.B230400),
}


def configure_raw_fd(fd: int, baudrate: int = 921600) -> None:
    """Configure a Linux TTY or PTY file descriptor into 8N1 raw binary mode."""
    attrs = termios.tcgetattr(fd)
    # Input flags: disable break, CR-to-NL, parity, strip, XON/XOFF
    attrs[0] &= ~(
        termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP
        | termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IXON
    )
    # Output flags: disable post-processing
    attrs[1] &= ~termios.OPOST
    # Control flags: 8N1, receiver enable, local mode
    attrs[2] &= ~(termios.CSIZE | termios.PARENB)
    attrs[2] |= termios.CS8 | termios.CREAD | termios.CLOCAL
    # Local flags: disable echo, canonical mode, signals, extended processing
    attrs[3] &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
    # Non-blocking read thresholds
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    baud_const = _BAUD_MAP.get(baudrate, termios.B115200)
    attrs[4] = baud_const
    attrs[5] = baud_const
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


class PosixBHMSWireClient:
    """
    Real BHMS-Compact v3 binary HDLC client over any POSIX serial port
    (`/dev/ttyUSB0`, `/dev/ttyACM0`) OR Unix PTY file descriptor (`/dev/pts/N`).
    Uses pyserial automatically if installed and opening by path; otherwise uses
    zero-dependency POSIX termios + select.
    """

    def __init__(
        self,
        lib: ctypes.CDLL,
        *,
        port_path: Optional[str] = None,
        fd: Optional[int] = None,
        baudrate: int = 921600,
        timeout_s: float = 1.0,
    ) -> None:
        self.lib = lib
        self.timeout_s = timeout_s
        self.seq = 0
        self.session = 0x5442313331000001
        self._owns_fd = False
        self._serial_obj: Any = None
        self._fd: int = -1
        self._parser = TbFrameParserStruct()
        self.lib.tb_frame_parser_reset(ctypes.byref(self._parser))

        if fd is not None:
            self._fd = fd
            configure_raw_fd(self._fd, baudrate)
        elif port_path is not None:
            try:
                import serial  # type: ignore

                self._serial_obj = serial.Serial(port_path, baudrate=baudrate, timeout=0.05)
                self._fd = self._serial_obj.fileno()
            except ImportError:
                self._fd = os.open(port_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                self._owns_fd = True
                configure_raw_fd(self._fd, baudrate)
        else:
            raise ValueError("Provide either port_path or fd")

    def close(self) -> None:
        if self._serial_obj is not None:
            self._serial_obj.close()
            self._serial_obj = None
        elif self._owns_fd and self._fd >= 0:
            os.close(self._fd)
        self._fd = -1

    def write_raw(self, data: bytes) -> None:
        if self._serial_obj is not None:
            self._serial_obj.write(data)
            self._serial_obj.flush()
            return
        mv = memoryview(data)
        total = 0
        while total < len(data):
            _, w, _ = select.select([], [self._fd], [], self.timeout_s)
            if not w:
                raise TimeoutError("Timed out writing BHMS frame to serial/PTY fd")
            n = os.write(self._fd, mv[total:])
            total += n

    def read_frame(self, timeout_s: Optional[float] = None) -> Optional[Dict[str, Any]]:
        deadline = time.monotonic() + (self.timeout_s if timeout_s is None else timeout_s)
        while time.monotonic() < deadline:
            rem = max(0.005, deadline - time.monotonic())
            r, _, _ = select.select([self._fd], [], [], min(0.05, rem))
            if not r:
                continue
            try:
                chunk = os.read(self._fd, 512)
            except BlockingIOError:
                continue
            if not chunk:
                continue
            for b in chunk:
                res = self.lib.tb_frame_parser_feed(ctypes.byref(self._parser), b)
                if res == 1:
                    view = TbFrameViewStruct()
                    if self.lib.tb_frame_decode(ctypes.byref(self._parser), ctypes.byref(view)):
                        pay = bytes(view.payload[: view.payload_len])
                        return {
                            "kind": int(view.kind),
                            "flags": int(view.flags),
                            "channel": int(view.channel),
                            "session": int(view.session),
                            "seq": int(view.seq),
                            "payload": pay,
                        }
        return None

    def send_cmd(
        self,
        payload: bytes,
        *,
        crc_mode: int = TB_HM_CRC_HDLC_FCS16,
        expect_reply: bool = True,
        timeout_s: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        self.seq += 1
        wire = encode_bhms_frame(
            self.lib, payload, crc_mode=crc_mode, session=self.session, seq=self.seq
        )
        self.write_raw(wire)
        if not expect_reply:
            return None
        return self.read_frame(timeout_s=timeout_s)

    def cmd_discover(self, nonce: int = 0x12345678, crc_mode: int = TB_HM_CRC_CCITT_FALSE) -> Dict[str, Any]:
        pay = struct.pack("<BBBI", TB_CMD_DISCOVER, 3, 0x01, nonce)
        rsp = self.send_cmd(pay, crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No HELLO reply over serial/PTY")
        return {**rsp, "hello": parse_hello_payload(rsp["payload"])}

    def cmd_read_obs(self, crc_mode: int = TB_HM_CRC_CCITT_FALSE) -> Dict[str, Any]:
        rsp = self.send_cmd(struct.pack("<B", TB_CMD_READ_OBS), crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No READ_OBS reply over serial/PTY")
        return {**rsp, "obs": parse_obs_payload(rsp["payload"])}

    def cmd_rearm(self, magic: int = TB_REARM_MAGIC, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        rsp = self.send_cmd(struct.pack("<BI", TB_CMD_REARM, magic), crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No REARM reply over serial/PTY")
        return rsp

    def cmd_set_target(
        self, q_target: List[float], fence: int, crc_mode: int = TB_HM_CRC_HDLC_FCS16
    ) -> Dict[str, Any]:
        pay = struct.pack("<BI6f", TB_CMD_SET_TARGET, fence, *[float(x) for x in q_target])
        rsp = self.send_cmd(pay, crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No SET_TARGET reply over serial/PTY")
        return rsp

    def cmd_swap_tool(self, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        rsp = self.send_cmd(struct.pack("<B", TB_CMD_SWAP_TOOL), crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No SWAP_TOOL reply over serial/PTY")
        return rsp

    def cmd_tsa_force(self, force_n: float, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        rsp = self.send_cmd(struct.pack("<Bf", TB_CMD_TSA_FORCE, float(force_n)), crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No TSA_FORCE reply over serial/PTY")
        return rsp

    def cmd_estop(self, token: int = 0x5A, crc_mode: int = TB_HM_CRC_HDLC_FCS16) -> Dict[str, Any]:
        rsp = self.send_cmd(struct.pack("<BBB", TB_CMD_ESTOP, 1, token & 0xFF), crc_mode=crc_mode)
        if rsp is None:
            raise TimeoutError("No ESTOP reply over serial/PTY")
        return rsp


def fk_desktop_tcp_mm(q_rad: List[float], l_tcp_mm: float = 90.0) -> Tuple[float, float, float]:
    """Forward kinematics for TendoBrick v1.3.1 (L1=205, L2=205, L3=90 mm, Z_sh=175 mm)."""
    import math

    j1, j2, j3, j4, j5, _ = q_rad
    L1, L2, Z_sh = 205.0, 205.0, 175.0
    a2 = j2
    a23 = j2 + j3
    a234 = j2 + j3 + j4
    r_w = L1 * math.cos(a2) + L2 * math.cos(a23)
    z_w = Z_sh + L1 * math.sin(a2) + L2 * math.sin(a23)
    r_tip = r_w + l_tcp_mm * math.cos(a234) * math.cos(j5)
    y_lat = l_tcp_mm * math.sin(j5)
    z_tip = z_w + l_tcp_mm * math.sin(a234) * math.cos(j5)
    x = r_tip * math.cos(j1) - y_lat * math.sin(j1)
    y = r_tip * math.sin(j1) + y_lat * math.cos(j1)
    return (x, y, z_tip)
