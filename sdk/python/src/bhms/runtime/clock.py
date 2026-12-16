"""OS Clock-Domain Health, Uncertainty Probing & Real-Time Jitter Profiling.

Closes the BHMS v0.1 §1.4 clock-domain weakening by querying the Linux kernel's
``adjtimex(2)`` clock discipline state (``maxerror``, ``esterror``, ``STA_UNSYNC``)
and PTP hardware clocks (``/dev/ptp*``) to populate honest ``Observation`` metadata:

- ``clockDomain``: ``"ptp_tai_ns"`` | ``"ntp_utc_ns"`` | ``"monotonic_ns"`` | ``"device_tick"``
- ``clockUncertaintyNs``: conservative kernel-reported upper bound on UTC error in ns
- ``monotonicNs``: ``CLOCK_MONOTONIC`` timestamp in nanoseconds

Also provides ``rt_runtime_profile()`` (kernel PREEMPT/RT capabilities, CPU count,
memory locking & GC-freeze helper) and a lightweight cyclictest-style loop jitter
benchmark ``measure_loop_jitter()``.
"""

from __future__ import annotations

import ctypes
import gc
import os
import platform
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Linux adjtimex status bits (sys/timex.h)
_STA_PLL = 0x0001
_STA_UNSYNC = 0x0040
_STA_NANO = 0x2000
_TIME_ERROR = 5


class _Timeval(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long)]


class _Timex(ctypes.Structure):
    _fields_ = [
        ("modes", ctypes.c_uint),
        ("offset", ctypes.c_long),
        ("freq", ctypes.c_long),
        ("maxerror", ctypes.c_long),
        ("esterror", ctypes.c_long),
        ("status", ctypes.c_int),
        ("constant", ctypes.c_long),
        ("precision", ctypes.c_long),
        ("tolerance", ctypes.c_long),
        ("time", _Timeval),
        ("tick", ctypes.c_long),
        ("ppsfreq", ctypes.c_long),
        ("jitter", ctypes.c_long),
        ("shift", ctypes.c_int),
        ("stabil", ctypes.c_long),
        ("jitcnt", ctypes.c_long),
        ("calcnt", ctypes.c_long),
        ("errcnt", ctypes.c_long),
        ("stbcnt", ctypes.c_long),
        ("tai", ctypes.c_int),
        ("_pad", ctypes.c_int * 11),
    ]


@dataclass(frozen=True)
class ClockSnapshot:
    clock_domain: str
    clock_uncertainty_ns: int
    monotonic_ns: int
    synced: bool
    maxerror_us: int
    esterror_us: int
    ptp_devices: tuple[str, ...]
    tai_offset_s: int

    def observation_fields(self) -> dict[str, Any]:
        return {
            "clockDomain": self.clock_domain,
            "clockUncertaintyNs": self.clock_uncertainty_ns,
            "monotonicNs": self.monotonic_ns,
        }

    def wire(self) -> dict[str, Any]:
        return {
            "clockDomain": self.clock_domain,
            "clockUncertaintyNs": self.clock_uncertainty_ns,
            "monotonicNs": self.monotonic_ns,
            "synced": self.synced,
            "maxerrorUs": self.maxerror_us,
            "esterrorUs": self.esterror_us,
            "ptpDevices": list(self.ptp_devices),
            "taiOffsetS": self.tai_offset_s,
        }


class ClockMonitor:
    """Caches kernel ``adjtimex()`` probes (default 1 s TTL) with zero-overhead monotonic timestamps."""

    def __init__(self, *, refresh_interval_s: float = 1.0) -> None:
        self._refresh_ns = int(max(0.05, refresh_interval_s) * 1_000_000_000)
        self._last_probe_ns = 0
        self._cached: tuple[str, int, bool, int, int, tuple[str, ...], int] | None = None
        self._libc: Any = None
        if platform.system() == "Linux":
            try:
                libc = ctypes.CDLL("libc.so.6", use_errno=True)
                libc.adjtimex.argtypes = [ctypes.POINTER(_Timex)]
                libc.adjtimex.restype = ctypes.c_int
                self._libc = libc
            except OSError:
                self._libc = None

    def _probe_kernel(self) -> tuple[str, int, bool, int, int, tuple[str, ...], int]:
        ptp_devs = tuple(sorted(str(p) for p in Path("/dev").glob("ptp*"))) if Path("/dev").exists() else ()
        if self._libc is None:
            return ("monotonic_ns", 5_000_000, False, 5_000, 5_000, ptp_devs, 0)
        tx = _Timex()
        tx.modes = 0  # Read-only query
        rc = int(self._libc.adjtimex(ctypes.byref(tx)))
        unsynced = (rc == _TIME_ERROR) or bool(tx.status & _STA_UNSYNC) or rc < 0
        maxerr_us = max(0, int(tx.maxerror))
        esterr_us = max(0, int(tx.esterror))
        tai_off = max(0, int(tx.tai))
        # Conservative upper bound: maxerror_us in nanoseconds (floor 100 us if 0 when synced).
        if unsynced:
            domain = "monotonic_ns"
            unc_ns = max(maxerr_us * 1_000, 50_000_000)  # >= 50 ms honest uncertainty when unsynced
        elif ptp_devs and maxerr_us <= 1_000:
            domain = "ptp_tai_ns"
            unc_ns = max(maxerr_us * 1_000, 10_000)
        else:
            domain = "ntp_utc_ns"
            unc_ns = max(maxerr_us * 1_000, 100_000)
        return (domain, unc_ns, not unsynced, maxerr_us, esterr_us, ptp_devs, tai_off)

    def snapshot(self, *, force: bool = False) -> ClockSnapshot:
        now_m = time.monotonic_ns()
        if force or self._cached is None or (now_m - self._last_probe_ns) >= self._refresh_ns:
            self._cached = self._probe_kernel()
            self._last_probe_ns = now_m
        domain, unc_ns, synced, maxerr_us, esterr_us, ptp_devs, tai_off = self._cached
        return ClockSnapshot(
            clock_domain=domain,
            clock_uncertainty_ns=unc_ns,
            monotonic_ns=now_m,
            synced=synced,
            maxerror_us=maxerr_us,
            esterror_us=esterr_us,
            ptp_devices=ptp_devs,
            tai_offset_s=tai_off,
        )


_DEFAULT_CLOCK_MONITOR = ClockMonitor()


def default_clock_monitor() -> ClockMonitor:
    return _DEFAULT_CLOCK_MONITOR


def rt_runtime_profile() -> dict[str, Any]:
    """Inspect OS real-time readiness (PREEMPT kernel, CPU isolation, clock discipline, GC)."""
    uname = platform.uname()
    preempt = "unknown"
    ver = uname.version.upper()
    if "PREEMPT_RT" in ver:
        preempt = "PREEMPT_RT"
    elif "PREEMPT_DYNAMIC" in ver:
        preempt = "PREEMPT_DYNAMIC"
    elif "PREEMPT" in ver:
        preempt = "PREEMPT"
    else:
        preempt = "VOLUNTARY_OR_NONE"

    isolcpus = ""
    cmdline = Path("/proc/cmdline")
    if cmdline.exists():
        try:
            for tok in cmdline.read_text(encoding="utf-8", errors="ignore").split():
                if tok.startswith(("isolcpus=", "nohz_full=", "preempt=")):
                    isolcpus = (isolcpus + " " + tok).strip()
        except OSError:
            pass

    clk = _DEFAULT_CLOCK_MONITOR.snapshot(force=True)
    return {
        "os": uname.system,
        "kernel": uname.release,
        "preemptModel": preempt,
        "kernelBootFlags": isolcpus or None,
        "cpuCount": os.cpu_count() or 1,
        "clock": clk.wire(),
        "pythonGcEnabled": gc.isenabled(),
        "pythonGcFreezeCount": gc.get_freeze_count() if hasattr(gc, "get_freeze_count") else 0,
    }


def gc_freeze_for_rt(*, disable_cyclic_gc: bool = False) -> dict[str, Any]:
    """Freeze long-lived objects out of Python's cyclic GC to cut tail latency spikes."""
    gc.collect()
    frozen = 0
    if hasattr(gc, "freeze"):
        gc.freeze()
        frozen = gc.get_freeze_count() if hasattr(gc, "get_freeze_count") else 0
    if disable_cyclic_gc:
        gc.disable()
    return {"frozenObjects": frozen, "gcEnabled": gc.isenabled()}


def measure_loop_jitter(*, rate_hz: float = 500.0, ticks: int = 250) -> dict[str, Any]:
    """Measure Python periodic wake-up jitter in microseconds (cyclictest-style)."""
    period_ns = int(1_000_000_000 / rate_hz)
    next_ns = time.monotonic_ns()
    jitters_us: list[float] = []
    misses = 0
    for _ in range(ticks):
        next_ns += period_ns
        rem_s = (next_ns - time.monotonic_ns()) / 1e9
        if rem_s > 0.0:
            time.sleep(rem_s)
        actual_ns = time.monotonic_ns()
        jit = max(0, actual_ns - next_ns)
        if jit > period_ns:
            misses += 1
        jitters_us.append(jit / 1000.0)
    jitters_us.sort()
    n = len(jitters_us)
    return {
        "rateHz": rate_hz,
        "ticks": ticks,
        "p50Us": round(jitters_us[int(0.50 * (n - 1))], 2),
        "p95Us": round(jitters_us[int(0.95 * (n - 1))], 2),
        "p99Us": round(jitters_us[int(0.99 * (n - 1))], 2),
        "maxUs": round(jitters_us[-1], 2),
        "deadlineMisses": misses,
    }


__all__ = [
    "ClockMonitor",
    "ClockSnapshot",
    "default_clock_monitor",
    "gc_freeze_for_rt",
    "measure_loop_jitter",
    "rt_runtime_profile",
]
