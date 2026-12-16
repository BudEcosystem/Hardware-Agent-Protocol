#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — Path B4: Rigol/Siglent SCPI Oscilloscope & Ngspice/CSV EMC/EMI Glitch Analyzer
==================================================================================================
Provides BOTH:
  1. Real Rigol / Siglent SCPI Oscilloscope Client (TCP socket port 5555 & Linux USB-TMC /dev/usbtmc0)
     implementing `*IDN?`, `:WAV:SOUR`, `:WAV:MODE RAW`, `:WAV:FORM BYTE`, `:WAV:PRE?`, and
     IEEE-488.2 definite-length `:WAV:DATA?` block parsing (`#<ndigits><nbytes><payload>`).
  2. Direct Ngspice `.raw` (ASCII `Values:` AND Binary `Binary:`) + CSV waveform analyzer computing:
     - `KDOCK_RID_ADC` peak-to-peak PWM glitch (mV)  [Gate: <= 10.0 mV p-p]
     - `I2C1 SDA V_OL` worst-case peak (V)           [Gate: < 0.99 V (0.3 * 3.3 V CMOS V_IL)]
     - `ESTOP_SENSE` (`GPIO34`, 100k/22k divider) SNR (dB) & false-trip margin [Gate: >= 30.0 dB, min > 1.443 V]

In --mode hil-dry-run:
  - Executes LIVE directly against the real Ngspice-42 crosstalk `.raw` file:
      `/home/bud/.gemini/antigravity/plugin_data/cad/sessions/e1a45426-b95b-4aef-9dae-6c207cd3b45a/
       spice_897451_fa4f1519_8udtcnyl/spice_897451_fa4f1519.raw`
    (with automatic `ngspice -b` fallback on `tendobrick_crosstalk_emi.cir` if absent).
  - Runs real `ngspice -b` on the companion `ESTOP_SENSE` (`GPIO34` 100k/22k divider + 100 nF filter
    vs unmitigated 15 pF ribbon) circuit to verify true solver-computed `ESTOP_SENSE` SNR.
  - Verifies the real Rigol/Siglent SCPI `:WAV:DATA?` client live against a loopback TCP mock SCPI
    server streaming quantized Ngspice waveform frames.
  - Proves:
      * Unmitigated ribbon channels (`v(rid_u)`, `v(i2c_u_sda)`, `v(estop_u)`): LOUD FAIL!
      * Mitigated channels (`v(rid_m)`, `v(i2c_m_sda)`, `v(estop_m)`): PASS!

Output:
  - out/b4_emc_report.json
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bench_common import (  # noqa: E402
    CROSSTALK_CIR_PATH,
    DEFAULT_SPICE_RAW_PATH,
    OUT_DIR,
    TB_ESTOP_DIV_RATIO,
    TB_VM_NOMINAL_V,
    sha256_file,
    stamp_report_metadata,
    write_json_report,
)

# =============================================================================
# EMC/EMI Qualification Gates
# =============================================================================
GATE_MAX_RID_PP_MV = 10.0          # KDOCK_RID_ADC peak-to-peak PWM glitch <= 10.0 mV (vs 24.94 mV bin gap)
GATE_MAX_I2C_VOL_PEAK_V = 0.99     # 0.30 * 3.30 V CMOS V_IL(max) -> strict < 0.99 V
GATE_MIN_ESTOP_SNR_DB = 30.0       # Minimum SNR on GPIO34 ESTOP_SENSE under 20 kHz PWM load
ESTOP_TRIP_VOLT_ADC = 8.0 * TB_ESTOP_DIV_RATIO  # 8.0 V * (22/122) = 1.4426 V hardware Cat-0 threshold
ESTOP_NOMINAL_ADC = TB_VM_NOMINAL_V * TB_ESTOP_DIV_RATIO  # 2.1279 V @ 11.8 V VM_MOTOR

ESTOP_COMPANION_CIR = """\
* TendoBrick v1.3.1 — GPIO34 ESTOP_SENSE (100k/22k) PWM Crosstalk & SNR Audit (Ngspice-42)
* Compares unmitigated high-Z ribbon pickup vs mitigated 100 nF bypass cap + twisted return
V_pwm pwm_src 0 PULSE(0 11.8 10u 50n 50n 25u 50u)
R_pwm_s pwm_src pwm_line 0.35
L_pwm pwm_line pwm_end 220n
R_mot_load pwm_end 0 11.8

V_vm vm_rail 0 DC 11.8

* Unmitigated GPIO34 ESTOP_SENSE (no bypass cap, C_adc=12 pF, C_mut=15 pF from adjacent PWM)
R_top_u vm_rail estop_u 100000
R_bot_u estop_u 0 22000
C_adc_u estop_u 0 12p
C_mut_u pwm_line estop_u 15p

* Mitigated GPIO34 ESTOP_SENSE (100 nF ceramic cap right at GPIO34 + separated GND return C_mut=2.5 pF)
R_top_m vm_rail estop_m 100000
R_bot_m estop_m 0 22000
C_filt_m estop_m 0 100n
C_mut_m pwm_line estop_m 2.5p

.tran 20n 120u uic
.ic v(estop_u)=2.127869 v(estop_m)=2.127869
.end
"""


# =============================================================================
# Direct Ngspice .raw (ASCII + Binary) & CSV Waveform Parsers
# =============================================================================
def parse_ngspice_raw(raw_path: Path) -> Dict[str, np.ndarray]:
    """
    Parses an Ngspice `.raw` transient file (supports BOTH ASCII `Values:` and
    Binary `Binary:` double-precision formats). Returns dict mapping variable name
    (e.g. 'time', 'v(rid_u)', 'v(i2c_m_sda)') to 1D float64 NumPy array.
    """
    raw_bytes = raw_path.read_bytes()
    # Locate end of header ('Values:\n' or 'Binary:\n')
    val_idx = raw_bytes.find(b"\nValues:\n")
    bin_idx = raw_bytes.find(b"\nBinary:\n")
    if val_idx != -1 and (bin_idx == -1 or val_idx < bin_idx):
        mode = "ascii"
        header_end = val_idx + len(b"\nValues:\n")
    elif bin_idx != -1:
        mode = "binary"
        header_end = bin_idx + len(b"\nBinary:\n")
    else:
        raise ValueError(f"Could not find Values: or Binary: marker in {raw_path}")

    header_text = raw_bytes[:header_end].decode("ascii", errors="replace")
    n_vars = 0
    n_pts = 0
    var_names: List[str] = []
    in_vars = False
    for line in header_text.splitlines():
        s = line.strip()
        if s.startswith("No. Variables:"):
            n_vars = int(s.split(":", 1)[1].strip())
        elif s.startswith("No. Points:"):
            n_pts = int(s.split(":", 1)[1].strip())
        elif s == "Variables:":
            in_vars = True
        elif s in ("Values:", "Binary:"):
            in_vars = False
        elif in_vars and s:
            parts = s.split()
            if len(parts) >= 2 and parts[0].isdigit():
                var_names.append(parts[1].lower())

    if len(var_names) != n_vars or n_vars == 0 or n_pts == 0:
        raise ValueError(f"Malformed Ngspice .raw header: n_vars={n_vars}, parsed={len(var_names)}, n_pts={n_pts}")

    payload = raw_bytes[header_end:]
    if mode == "binary":
        expected_bytes = n_pts * n_vars * 8
        arr = np.frombuffer(payload[:expected_bytes], dtype="<f8").reshape((n_pts, n_vars))
    else:
        # ASCII format: ` <pt_idx>\t<val0>\n\t<val1>\n...`
        data = np.empty((n_pts, n_vars), dtype=np.float64)
        lines = payload.decode("ascii", errors="replace").splitlines()
        pt = -1
        col = 0
        for line in lines:
            s = line.strip()
            if not s:
                continue
            parts = s.split()
            if len(parts) >= 2 and parts[0].isdigit():
                pt = int(parts[0])
                data[pt, 0] = float(parts[1])
                col = 1
            elif pt >= 0 and col < n_vars:
                data[pt, col] = float(parts[0])
                col += 1
        if pt + 1 != n_pts:
            raise ValueError(f"ASCII Ngspice .raw truncated: expected {n_pts} points, parsed {pt + 1}")
        arr = data

    return {name: arr[:, i].copy() for i, name in enumerate(var_names)}


def parse_waveform_csv(csv_path: Path) -> Dict[str, np.ndarray]:
    """Parses bench oscilloscope or SPICE CSV export with header row (`time_s,rid_v,i2c_sda_v,...`)."""
    cols: Dict[str, List[float]] = {}
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            for k, v in row.items():
                if k is None or v is None or v.strip() == "":
                    continue
                cols.setdefault(k.strip().lower(), []).append(float(v))
    return {k: np.array(v, dtype=np.float64) for k, v in cols.items()}


# =============================================================================
# Real Rigol / Siglent SCPI Oscilloscope Client (TCP Socket + Linux USB-TMC)
# =============================================================================
def parse_ieee4882_block(buf: bytes) -> bytes:
    """Parses IEEE-488.2 definite-length arbitrary block `#<ndigits><length><data>`."""
    hash_pos = buf.find(b"#")
    if hash_pos < 0 or hash_pos + 2 > len(buf):
        raise ValueError("Missing IEEE-488.2 '#' header in :WAV:DATA? response")
    ndigits = int(chr(buf[hash_pos + 1]))
    if ndigits <= 0 or hash_pos + 2 + ndigits > len(buf):
        raise ValueError(f"Invalid IEEE-488.2 ndigits={ndigits}")
    nbytes = int(buf[hash_pos + 2 : hash_pos + 2 + ndigits].decode("ascii"))
    start = hash_pos + 2 + ndigits
    end = start + nbytes
    if end > len(buf):
        raise ValueError(f"Truncated IEEE-488.2 block: expected {nbytes} bytes, got {len(buf) - start}")
    return buf[start:end]


class SCPIOscilloscopeClient:
    """
    Production Rigol (DS1054Z / DHO800 / MSO5000) & Siglent (SDS1104X-E / SDS2000X)
    SCPI client over raw TCP port 5555 OR Linux `/dev/usbtmc0`.
    """

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        port: int = 5555,
        usbtmc_path: Optional[str] = None,
        timeout_s: float = 3.0,
    ) -> None:
        self.host = host
        self.port = port
        self.usbtmc_path = usbtmc_path
        self.timeout_s = timeout_s
        self._sock: Optional[socket.socket] = None
        self._tmc_fd: Optional[int] = None

        if usbtmc_path:
            self._tmc_fd = os.open(usbtmc_path, os.O_RDWR)
        elif host:
            self._sock = socket.create_connection((host, port), timeout=timeout_s)
            self._sock.settimeout(timeout_s)
        else:
            raise ValueError("Provide either host (TCP SCPI) or usbtmc_path (/dev/usbtmc0)")

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self._tmc_fd is not None:
            os.close(self._tmc_fd)
            self._tmc_fd = None

    def write(self, cmd: str) -> None:
        data = (cmd.strip() + "\n").encode("ascii")
        if self._sock is not None:
            self._sock.sendall(data)
        elif self._tmc_fd is not None:
            os.write(self._tmc_fd, data)

    def read_line(self) -> str:
        if self._tmc_fd is not None:
            return os.read(self._tmc_fd, 65536).decode("ascii", errors="replace").strip()
        assert self._sock is not None
        chunks = bytearray()
        while True:
            b = self._sock.recv(4096)
            if not b:
                break
            chunks.extend(b)
            if b"\n" in b:
                break
        return chunks.decode("ascii", errors="replace").strip()

    def read_ieee_block(self) -> bytes:
        if self._tmc_fd is not None:
            raw = os.read(self._tmc_fd, 4 * 1024 * 1024)
            return parse_ieee4882_block(raw)
        assert self._sock is not None
        buf = bytearray()
        # Read header first to know exact payload length
        while b"#" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise EOFError("Socket closed before '#' header")
            buf.extend(chunk)
        hp = buf.find(b"#")
        while len(buf) < hp + 2:
            buf.extend(self._sock.recv(4096))
        ndigits = int(chr(buf[hp + 1]))
        while len(buf) < hp + 2 + ndigits:
            buf.extend(self._sock.recv(4096))
        nbytes = int(buf[hp + 2 : hp + 2 + ndigits].decode("ascii"))
        need_total = hp + 2 + ndigits + nbytes
        while len(buf) < need_total:
            chunk = self._sock.recv(min(65536, need_total - len(buf) + 16))
            if not chunk:
                break
            buf.extend(chunk)
        return parse_ieee4882_block(bytes(buf))

    def query(self, cmd: str) -> str:
        self.write(cmd)
        return self.read_line()

    def idn(self) -> str:
        return self.query("*IDN?")

    def capture_channel(self, chan: str = "CHAN1") -> Tuple[np.ndarray, np.ndarray]:
        """Captures scaled `(time_s, volts)` array via Rigol/Siglent `:WAV:PRE?` + `:WAV:DATA?`."""
        self.write(f":WAV:SOUR {chan}")
        self.write(":WAV:MODE NORM")
        self.write(":WAV:FORM BYTE")
        pre = [float(x) for x in self.query(":WAV:PRE?").split(",")]
        # Standard Rigol preamble: format,type,points,count,xinc,xorig,xref,yinc,yorig,yref
        xinc, xorig, xref = pre[4], pre[5], pre[6]
        yinc, yorig, yref = pre[7], pre[8], pre[9]
        self.write(":WAV:DATA?")
        raw = self.read_ieee_block()
        samples = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        volts = (samples - yorig - yref) * yinc
        t_s = (np.arange(len(samples), dtype=np.float64) - xref) * xinc + xorig
        return t_s, volts


def self_test_scpi_client_over_loopback(t_s: np.ndarray, v_rid_m: np.ndarray) -> Dict[str, Any]:
    """
    Spawns an ephemeral loopback TCP mock Rigol SCPI server streaming real Ngspice
    waveform data encoded as an IEEE-488.2 `:WAV:DATA?` binary block, proving our
    SCPI client parses real oscilloscope wire frames accurately.
    """
    # Downsample to 1000 points and 8-bit ADC quantize like a real Rigol DS1054Z
    idx = np.linspace(0, len(t_s) - 1, 1000).astype(int)
    t_sub = t_s[idx]
    v_sub = v_rid_m[idx]
    v_min, v_max = float(np.min(v_sub)), float(np.max(v_sub))
    span = max(v_max - v_min, 1e-4)
    yinc = span / 200.0
    yref = 127.0
    yorig = -round(((v_min + v_max) * 0.5) / yinc)
    q_bytes = np.clip(np.round(v_sub / yinc + yorig + yref), 0, 255).astype(np.uint8).tobytes()
    xinc = float((t_sub[-1] - t_sub[0]) / max(1, len(t_sub) - 1))
    preamble = f"0,0,{len(q_bytes)},1,{xinc:.9e},{t_sub[0]:.9e},0,{yinc:.9e},{yorig:.6f},{yref:.6f}\n".encode("ascii")
    len_str = str(len(q_bytes))
    ieee_block = f"#{len(len_str)}{len_str}".encode("ascii") + q_bytes + b"\n"

    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    port = srv_sock.getsockname()[1]
    srv_sock.listen(1)

    def _serve() -> None:
        conn, _ = srv_sock.accept()
        with conn:
            f = conn.makefile("rb")
            for raw_line in f:
                cmd = raw_line.decode("ascii").strip().upper()
                if cmd == "*IDN?":
                    conn.sendall(b"RIGOL TECHNOLOGIES,MSO5074,HIL-LOOPBACK-SELFTEST,00.01.03\n")
                elif cmd == ":WAV:PRE?":
                    conn.sendall(preamble)
                elif cmd == ":WAV:DATA?":
                    conn.sendall(ieee_block)
        srv_sock.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()

    client = SCPIOscilloscopeClient(host="127.0.0.1", port=port, timeout_s=2.0)
    try:
        idn_str = client.idn()
        t_rx, v_rx = client.capture_channel("CHAN1")
    finally:
        client.close()
    t.join(timeout=2.0)

    pp_orig_mv = float((np.max(v_sub) - np.min(v_sub)) * 1000.0)
    pp_rx_mv = float((np.max(v_rx) - np.min(v_rx)) * 1000.0)
    return {
        "loopback_idn": idn_str,
        "points_captured": int(len(v_rx)),
        "pp_original_mv": round(pp_orig_mv, 4),
        "pp_scpi_parsed_mv": round(pp_rx_mv, 4),
        "abs_quant_err_mv": round(abs(pp_orig_mv - pp_rx_mv), 4),
        "scpi_parser_verified": bool(len(v_rx) == 1000 and abs(pp_orig_mv - pp_rx_mv) < 0.05),
    }


# =============================================================================
# Waveform Metric Computation & Gate Evaluation
# =============================================================================
def analyze_channel_metrics(
    t_s: np.ndarray,
    v_rid: np.ndarray,
    v_i2c_sda: np.ndarray,
    v_estop: np.ndarray,
    *,
    t_dc_window: Tuple[float, float] = (1.0e-6, 9.0e-6),
    t_glitch_window: Tuple[float, float] = (9.5e-6, 65.0e-6),
    label: str = "CHANNEL_SET",
) -> Dict[str, Any]:
    """Computes exact DC baseline, PWM peak-to-peak glitch, I2C V_OL peak, and ESTOP_SENSE SNR."""
    dc_mask = (t_s >= t_dc_window[0]) & (t_s <= t_dc_window[1])
    gl_mask = (t_s >= t_glitch_window[0]) & (t_s <= t_glitch_window[1])
    if not np.any(dc_mask):
        dc_mask = np.ones_like(t_s, dtype=bool)
    if not np.any(gl_mask):
        gl_mask = np.ones_like(t_s, dtype=bool)

    rid_dc = float(np.mean(v_rid[dc_mask]))
    rid_max = float(np.max(v_rid[gl_mask]))
    rid_min = float(np.min(v_rid[gl_mask]))
    rid_pp_mv = (rid_max - rid_min) * 1000.0

    i2c_dc = float(np.mean(v_i2c_sda[dc_mask]))
    i2c_vol_peak = float(np.max(v_i2c_sda[gl_mask]))

    estop_dc = float(np.mean(v_estop[dc_mask]))
    estop_noise = v_estop[gl_mask] - estop_dc
    estop_rms = float(np.sqrt(np.mean(estop_noise ** 2)))
    estop_pp_mv = float((np.max(v_estop[gl_mask]) - np.min(v_estop[gl_mask])) * 1000.0)
    estop_min_v = float(np.min(v_estop[gl_mask]))
    estop_snr_db = 20.0 * math.log10(max(abs(estop_dc), 1e-6) / max(estop_rms, 1e-9))

    gates = {
        "kdock_rid_pp_glitch_mv": {
            "measured": round(rid_pp_mv, 3),
            "dc_v": round(rid_dc, 5),
            "min_v": round(rid_min, 5),
            "max_v": round(rid_max, 5),
            "limit": GATE_MAX_RID_PP_MV,
            "operator": "<=",
            "unit": "mV p-p",
            "passed": bool(rid_pp_mv <= GATE_MAX_RID_PP_MV),
        },
        "i2c1_vol_peak_v": {
            "measured": round(i2c_vol_peak, 5),
            "dc_vol_v": round(i2c_dc, 5),
            "margin_below_vil_v": round(GATE_MAX_I2C_VOL_PEAK_V - i2c_vol_peak, 5),
            "limit": GATE_MAX_I2C_VOL_PEAK_V,
            "operator": "<",
            "unit": "V",
            "passed": bool(i2c_vol_peak < GATE_MAX_I2C_VOL_PEAK_V),
        },
        "estop_sense_snr_db": {
            "measured": round(estop_snr_db, 2),
            "dc_v": round(estop_dc, 5),
            "min_v": round(estop_min_v, 5),
            "ripple_pp_mv": round(estop_pp_mv, 3),
            "trip_threshold_v": round(ESTOP_TRIP_VOLT_ADC, 4),
            "no_false_trip": bool(estop_min_v > ESTOP_TRIP_VOLT_ADC),
            "limit": GATE_MIN_ESTOP_SNR_DB,
            "operator": ">=",
            "unit": "dB",
            "passed": bool(estop_snr_db >= GATE_MIN_ESTOP_SNR_DB and estop_min_v > ESTOP_TRIP_VOLT_ADC),
        },
    }
    failed = [k for k, v in gates.items() if not v["passed"]]
    return {
        "channel_set": label,
        "overall_passed": len(failed) == 0,
        "failed_gates": failed,
        "acceptance_gates": gates,
    }


def ensure_spice_raw_file(raw_path: Path) -> Tuple[Path, str]:
    """Uses the canonical Ngspice-42 `.raw` file if present; otherwise runs `ngspice -b` on the `.cir`."""
    if raw_path.exists():
        return raw_path, "existing_canonical_ngspice42_raw"
    fallback_raw = OUT_DIR / "b4_crosstalk_ngspice_run.raw"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ngspice", "-b", "-r", str(fallback_raw), str(CROSSTALK_CIR_PATH)],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return fallback_raw, "fresh_ngspice42_batch_run"


def run_estop_companion_ngspice() -> Tuple[Path, Dict[str, np.ndarray]]:
    """Runs real Ngspice-42 on the companion GPIO34 ESTOP_SENSE EMI circuit."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cir_path = OUT_DIR / "b4_estop_sense_emi.cir"
    raw_path = OUT_DIR / "b4_estop_sense_emi.raw"
    cir_path.write_text(ESTOP_COMPANION_CIR, encoding="utf-8")
    subprocess.run(
        ["ngspice", "-b", "-r", str(raw_path), str(cir_path)],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return raw_path, parse_ngspice_raw(raw_path)


# =============================================================================
# CLI Entrypoint
# =============================================================================
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Path B4: Rigol/Siglent SCPI & Ngspice EMC/EMI Glitch Analyzer")
    p.add_argument("--mode", choices=["hil-dry-run", "hardware"], default="hil-dry-run")
    p.add_argument("--unit-serial", default="TB-V131-UNIT-001")
    p.add_argument("--operator", default="automated-bench-qual")
    p.add_argument("--out-json", type=Path, default=OUT_DIR / "b4_emc_report.json")
    p.add_argument("--raw-file", type=Path, default=DEFAULT_SPICE_RAW_PATH, help="Ngspice .raw file path")
    p.add_argument("--csv-file", type=Path, default=None, help="Optional CSV waveform input")
    # Hardware SCPI oscilloscope options
    p.add_argument("--scope-host", default=None, help="Rigol/Siglent SCPI TCP IP address")
    p.add_argument("--scope-port", type=int, default=5555)
    p.add_argument("--scope-usbtmc", default=None, help="Linux USB-TMC device path (e.g. /dev/usbtmc0)")
    p.add_argument("--chan-rid", default="CHAN1")
    p.add_argument("--chan-i2c", default="CHAN2")
    p.add_argument("--chan-estop", default="CHAN3")
    return p.parse_args()


def main() -> int:
    args = parse_args()

    # Always parse real Ngspice-42 crosstalk & ESTOP waveforms (used for primary in dry-run & negative control)
    crosstalk_raw_path, raw_source = ensure_spice_raw_file(args.raw_file)
    ct_waves = parse_ngspice_raw(crosstalk_raw_path)
    estop_raw_path, estop_waves = run_estop_companion_ngspice()

    t_ct = ct_waves["time"]
    t_es = estop_waves["time"]
    # Interpolate companion ESTOP_SENSE onto crosstalk time axis (both 0..120 us @ 20 ns)
    v_estop_u = np.interp(t_ct, t_es, estop_waves["v(estop_u)"])
    v_estop_m = np.interp(t_ct, t_es, estop_waves["v(estop_m)"])

    # Unmitigated ribbon channels (Negative Control -> MUST LOUDLY FAIL!)
    unmitigated_res = analyze_channel_metrics(
        t_ct,
        ct_waves["v(rid_u)"],
        ct_waves["v(i2c_u_sda)"],
        v_estop_u,
        label="UNMITIGATED_RIBBON_NEG_CTRL",
    )
    neg_properly_rejected = (
        (not unmitigated_res["overall_passed"])
        and ("kdock_rid_pp_glitch_mv" in unmitigated_res["failed_gates"])
        and ("i2c1_vol_peak_v" in unmitigated_res["failed_gates"])
    )

    scpi_meta: Dict[str, Any] = {}
    if args.mode == "hardware":
        if args.csv_file and args.csv_file.exists():
            w = parse_waveform_csv(args.csv_file)
            t_hw = w.get("time_s", w.get("time", np.arange(len(next(iter(w.values())))) * 20e-9))
            primary_res = analyze_channel_metrics(
                t_hw,
                w["rid_v"],
                w["i2c_sda_v"],
                w["estop_sense_v"],
                t_dc_window=(float(t_hw[0]), float(t_hw[-1])),
                t_glitch_window=(float(t_hw[0]), float(t_hw[-1])),
                label="PHYSICAL_CSV_BENCH_CAPTURE",
            )
            scpi_meta = {"source": "hardware_csv", "csv_file": str(args.csv_file)}
        else:
            client = SCPIOscilloscopeClient(host=args.scope_host, port=args.scope_port, usbtmc_path=args.scope_usbtmc)
            try:
                idn_str = client.idn()
                t1, v_rid_hw = client.capture_channel(args.chan_rid)
                _, v_i2c_hw = client.capture_channel(args.chan_i2c)
                _, v_est_hw = client.capture_channel(args.chan_estop)
            finally:
                client.close()
            primary_res = analyze_channel_metrics(
                t1,
                v_rid_hw,
                v_i2c_hw,
                v_est_hw,
                t_dc_window=(float(t1[0]), float(t1[-1])),
                t_glitch_window=(float(t1[0]), float(t1[-1])),
                label="PHYSICAL_SCPI_OSCILLOSCOPE_CAPTURE",
            )
            scpi_meta = {"source": "scpi_hardware", "idn": idn_str}
    else:
        # Mitigated channels from real Ngspice-42 `.raw` file!
        primary_res = analyze_channel_metrics(
            t_ct,
            ct_waves["v(rid_m)"],
            ct_waves["v(i2c_m_sda)"],
            v_estop_m,
            label="MITIGATED_100NF_TWISTED_NGSPICE42",
        )
        scpi_meta = self_test_scpi_client_over_loopback(t_ct, ct_waves["v(rid_m)"])

    attenuation = (
        unmitigated_res["acceptance_gates"]["kdock_rid_pp_glitch_mv"]["measured"]
        / max(primary_res["acceptance_gates"]["kdock_rid_pp_glitch_mv"]["measured"], 1e-6)
    )

    report = stamp_report_metadata(
        {
            "primary_unit": primary_res,
            "negative_control_unmitigated_ribbon": {
                **unmitigated_res,
                "expected_outcome": "REJECT",
                "verification_passed": neg_properly_rejected,
            },
            "crosstalk_attenuation_factor": round(attenuation, 1),
            "spice_provenance": {
                "crosstalk_raw_path": str(crosstalk_raw_path),
                "crosstalk_raw_source": raw_source,
                "crosstalk_raw_sha256": f"sha256:{sha256_file(crosstalk_raw_path)}",
                "crosstalk_points": int(len(t_ct)),
                "estop_companion_raw_path": str(estop_raw_path),
                "estop_companion_raw_sha256": f"sha256:{sha256_file(estop_raw_path)}",
            },
            "scpi_client_verification": scpi_meta,
        },
        mode=args.mode,
        test_id="B4_EMC_EMI_ANALYZER",
        test_name="Rigol/Siglent SCPI Oscilloscope & Ngspice-42 EMC/EMI Glitch Qualification",
        unit_serial=args.unit_serial,
        operator=args.operator,
        primary_passed=primary_res["overall_passed"],
        negative_control_rejected=neg_properly_rejected,
    )
    write_json_report(args.out_json, report)

    pg = primary_res["acceptance_gates"]
    ng = unmitigated_res["acceptance_gates"]
    print(
        f"[B4] mode={report['execution_mode']} signoff={report['physical_bench_signoff']} | "
        f"mitigated={'PASS' if primary_res['overall_passed'] else 'FAIL'} "
        f"(rid_pp={pg['kdock_rid_pp_glitch_mv']['measured']}mV, "
        f"i2c_vol={pg['i2c1_vol_peak_v']['measured']}V, "
        f"estop_snr={pg['estop_sense_snr_db']['measured']}dB) | "
        f"unmitigated_rejected={neg_properly_rejected} "
        f"(rid_pp={ng['kdock_rid_pp_glitch_mv']['measured']}mV, "
        f"i2c_vol={ng['i2c1_vol_peak_v']['measured']}V, "
        f"estop_snr={ng['estop_sense_snr_db']['measured']}dB) | "
        f"attenuation={attenuation:.1f}x"
    )
    return 0 if (primary_res["overall_passed"] and neg_properly_rejected) else 1


if __name__ == "__main__":
    raise SystemExit(main())
