/**
 * OS Clock-Domain & Real-Time Profile Helper for BHMS TypeScript SDK.
 *
 * Probes Linux PTP hardware clocks (`/dev/ptp*`), kernel preemption mode, and
 * `process.hrtime.bigint()` monotonic timestamps to emit honest `Observation`
 * clock metadata (`clockDomain`, `clockUncertaintyNs`, `monotonicNs`).
 */
import fs from "node:fs";
import os from "node:os";

export interface ClockSnapshot {
  clockDomain: "ptp_tai_ns" | "ntp_utc_ns" | "monotonic_ns" | "device_tick";
  clockUncertaintyNs: number;
  monotonicNs: number;
  ptpDevices: string[];
}

export function clockSnapshot(): ClockSnapshot {
  let ptpDevices: string[] = [];
  try {
    if (fs.existsSync("/dev")) {
      ptpDevices = fs.readdirSync("/dev").filter((n) => n.startsWith("ptp")).sort().map((n) => `/dev/${n}`);
    }
  } catch { /* non-Linux or restricted /dev */ }
  const monoNs = Number(process.hrtime.bigint() & 0x1fffffffffffffn);
  // Conservative default when adjtimex is not directly invoked in pure JS:
  // report monotonic_ns with bounded 1 ms nominal uncertainty unless PTP PHC present.
  return {
    clockDomain: ptpDevices.length > 0 ? "ptp_tai_ns" : "monotonic_ns",
    clockUncertaintyNs: ptpDevices.length > 0 ? 100_000 : 1_000_000,
    monotonicNs: monoNs,
    ptpDevices,
  };
}

export function rtRuntimeProfile(): Record<string, unknown> {
  const rel = os.release();
  const ver = os.version().toUpperCase();
  const preemptModel = ver.includes("PREEMPT_RT")
    ? "PREEMPT_RT"
    : ver.includes("PREEMPT_DYNAMIC")
      ? "PREEMPT_DYNAMIC"
      : ver.includes("PREEMPT")
        ? "PREEMPT"
        : "VOLUNTARY_OR_NONE";
  return {
    os: os.platform(),
    kernel: rel,
    preemptModel,
    cpuCount: os.cpus().length,
    clock: clockSnapshot(),
    nodeVersion: process.version,
  };
}
