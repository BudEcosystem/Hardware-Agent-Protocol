/**
 * Opt-in Extension `io.bhms/realtime.v1` — Sub-Millisecond System-1 Control Plane for BHMS.
 *
 * TypeScript mirror of Python `bhms.extensions.realtime`:
 * - Lease & Fence Bound: opening a real-time channel requires an active BHMS lease on the device's
 *   exclusive resources and pins the lease's monotonic `fence`. Lease expiry, revocation, or `stop`
 *   immediately disarms the channel and triggers the deterministic hardware failsafe.
 * - Zero-Fsync Hot Path: setpoints and VLA action chunks run strictly in-memory with finite validation,
 *   fence checks, and deterministic Safety Barrier (CBF) filtering.
 * - PX4-Style Pre-Arm Warmup: channels start in `pre_arm` and promote to `armed` only after receiving
 *   steady valid setpoints for `preArmDurationMs` and `preArmMinFrames`.
 * - Monotonic Deadman Watchdog: continuously monitors monotonic elapsed time since the last valid
 *   setpoint and triggers `failsafeAction` if `deadmanMs` is exceeded.
 * - Post-Stop Safety Lockout & Re-arm: wired into `DeviceServer.registerStopHook` and
 *   `DeviceServer.registerLeaseEndHook` so `stop` immediately halts all channels and latches lockout
 *   until explicitly re-armed with `confirmSafe: true`.
 */
import { randomBytes } from "node:crypto";
import { BhmsError } from "../errors.js";
import type { Principal } from "../server/authority.js";
import type { DeviceServer } from "../server/server.js";
import { RT_FLAG_ACK, RT_FLAG_ACK_REQ, RT_FLAG_CLAMPED, UdpRealtimeEndpoint } from "./rt-transports.js";
import { iso } from "../server/time.js";

export const REALTIME_EXT_ID = "io.bhms.realtime.v1";
export const REALTIME_EXT_KEY = "io.bhms/realtime.v1";

export const FAILSAFE_ACTIONS = ["hover", "land", "rtl", "hold", "settle_then_cut", "cut"] as const;
export type FailsafeAction = (typeof FAILSAFE_ACTIONS)[number];

export const CLOCK_DOMAINS = ["monotonic_ns", "ptp_tai_ns", "ntp_utc_ns", "device_tick"] as const;
export type ClockDomain = (typeof CLOCK_DOMAINS)[number];

export type RealtimeChannelState = "pre_arm" | "armed" | "failsafe" | "closed";

const RT_MAGIC = Buffer.from("BR", "ascii");
const RT_VER = 1;

function monoNs(): bigint {
  return process.hrtime.bigint();
}

function toBigU64(n: bigint | number, name: string): bigint {
  const b = typeof n === "bigint" ? n : BigInt(Math.trunc(n));
  if (typeof n === "number" && !Number.isSafeInteger(n)) {
    throw new RangeError(`${name} must be a safe integer or bigint`);
  }
  if (b < 0n || b > 0xffffffffffffffffn) {
    throw new RangeError(`${name} must be an unsigned 64-bit integer`);
  }
  return b;
}

/**
 * Pack a compact binary real-time setpoint frame (`30 + channelId.length + 8 * values.length` bytes),
 * wire-compatible with Python `encode_rt_frame`:
 * `[magic:2="BR"][ver:1=1][flags:1][seq:8][fence:8][exec_at_ns:8][cid_len:1][n_vals:1][cid][f64 * n_vals]`
 */
export function encodeRtFrame(
  channelId: string,
  sequence: bigint | number,
  fence: bigint | number,
  values: readonly number[],
  opts: { executeAtNs?: bigint | number; flags?: number } = {},
): Buffer {
  const cidBuf = Buffer.from(channelId, "ascii");
  if (cidBuf.length < 1 || cidBuf.length > 255) {
    throw new RangeError("channelId must be 1..255 ASCII bytes");
  }
  if (values.length > 64) {
    throw new RangeError("at most 64 float64 values per compact real-time frame");
  }
  const buf = Buffer.alloc(30 + cidBuf.length + values.length * 8);
  RT_MAGIC.copy(buf, 0);
  buf[2] = RT_VER;
  buf[3] = (opts.flags ?? 0) & 0xff;
  buf.writeBigUInt64BE(toBigU64(sequence, "sequence"), 4);
  buf.writeBigUInt64BE(toBigU64(fence, "fence"), 12);
  buf.writeBigUInt64BE(toBigU64(opts.executeAtNs ?? 0n, "executeAtNs"), 20);
  buf[28] = cidBuf.length;
  buf[29] = values.length;
  cidBuf.copy(buf, 30);
  let off = 30 + cidBuf.length;
  for (const v of values) {
    if (!Number.isFinite(v)) throw new RangeError("real-time frame values must be finite numbers");
    buf.writeDoubleBE(v, off);
    off += 8;
  }
  return buf;
}

export interface DecodedRtFrame {
  channelId: string;
  sequence: bigint;
  fence: bigint;
  executeAtNs: bigint;
  flags: number;
  values: number[];
}

/** Unpack a compact binary real-time setpoint frame produced by `encodeRtFrame` or Python `encode_rt_frame`. */
export function decodeRtFrame(frame: Buffer): DecodedRtFrame {
  if (frame.length < 30 || frame[0] !== RT_MAGIC[0] || frame[1] !== RT_MAGIC[1]) {
    throw new RangeError("invalid real-time frame header");
  }
  const ver = frame[2];
  if (ver !== RT_VER) throw new RangeError(`unsupported real-time frame version ${ver}`);
  const flags = frame[3];
  const sequence = frame.readBigUInt64BE(4);
  const fence = frame.readBigUInt64BE(12);
  const executeAtNs = frame.readBigUInt64BE(20);
  const cidLen = frame[28];
  const nVals = frame[29];
  const expected = 30 + cidLen + nVals * 8;
  if (cidLen < 1 || frame.length !== expected) {
    throw new RangeError(`real-time frame length ${frame.length} != expected ${expected}`);
  }
  const channelId = frame.subarray(30, 30 + cidLen).toString("ascii");
  const values: number[] = [];
  let off = 30 + cidLen;
  for (let i = 0; i < nVals; i += 1) {
    values.push(frame.readDoubleBE(off));
    off += 8;
  }
  return { channelId, sequence, fence, executeAtNs, flags, values };
}

export interface SafetyBarrierOptions {
  limits?: Record<string, readonly [number | null | undefined, number | null | undefined]>;
  normLimits?: ReadonlyArray<readonly [readonly string[], number]>;
  mode?: "clamp" | "reject";
  customFilter?: (setpoint: Record<string, number>) => [Record<string, number>, boolean];
}

/** Deterministic Control Barrier Function (CBF) / envelope filter for real-time setpoints. */
export class SafetyBarrier {
  readonly limits: Record<string, readonly [number | null | undefined, number | null | undefined]>;
  readonly normLimits: ReadonlyArray<readonly [readonly string[], number]>;
  readonly mode: "clamp" | "reject";
  readonly customFilter?: (setpoint: Record<string, number>) => [Record<string, number>, boolean];

  constructor(options: SafetyBarrierOptions = {}) {
    this.limits = { ...(options.limits ?? {}) };
    this.normLimits = [...(options.normLimits ?? [])];
    this.mode = options.mode ?? "clamp";
    this.customFilter = options.customFilter;
  }

  apply(raw: unknown): [Record<string, number>, boolean] {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      throw new BhmsError("INVALID_ARGUMENT", "setpoint must be an object of numeric fields", { field: "setpoint" });
    }
    const clean: Record<string, number> = {};
    for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
      if (typeof v !== "number" || !Number.isFinite(v)) {
        throw new BhmsError("INVALID_ARGUMENT", `setpoint.${k} must be a finite number`, { field: `setpoint.${k}` });
      }
      clean[k] = v;
    }

    let clamped = false;
    for (const [fname, [lo, hi]] of Object.entries(this.limits)) {
      if (!Object.hasOwn(clean, fname)) continue;
      const val = clean[fname];
      if (lo !== null && lo !== undefined && val < lo) {
        if (this.mode === "reject") {
          throw new BhmsError("OUT_OF_RANGE", `setpoint.${fname}=${val} below barrier minimum ${lo}`, {
            field: `setpoint.${fname}`, bound: { minimum: lo },
          });
        }
        clean[fname] = lo;
        clamped = true;
      } else if (hi !== null && hi !== undefined && val > hi) {
        if (this.mode === "reject") {
          throw new BhmsError("OUT_OF_RANGE", `setpoint.${fname}=${val} above barrier maximum ${hi}`, {
            field: `setpoint.${fname}`, bound: { maximum: hi },
          });
        }
        clean[fname] = hi;
        clamped = true;
      }
    }

    for (const [group, maxNorm] of this.normLimits) {
      if (group.every((k) => Object.hasOwn(clean, k))) {
        const norm = Math.hypot(...group.map((k) => clean[k]));
        if (norm > maxNorm && norm > 0) {
          if (this.mode === "reject") {
            throw new BhmsError("OUT_OF_RANGE", `norm(${group.join(",")})=${norm.toFixed(4)} exceeds ${maxNorm}`, {
              field: "setpoint", bound: { maximum: maxNorm },
            });
          }
          const scale = maxNorm / norm;
          for (const k of group) clean[k] *= scale;
          clamped = true;
        }
      }
    }

    if (this.customFilter) {
      const [next, customClamped] = this.customFilter(clean);
      return [next, clamped || customClamped];
    }
    return [clean, clamped];
  }
}

export interface RealtimeChannelSpecOptions {
  deviceId: string;
  channelName: string;
  rateHz: number;
  deadmanMs?: number;
  preArmDurationMs?: number;
  preArmMinFrames?: number;
  failsafeAction?: FailsafeAction;
  fields?: readonly string[];
  units?: Record<string, string>;
  frame?: string;
  clockDomain?: ClockDomain;
  clockUncertaintyNs?: number;
  maxChunkSize?: number;
  resources?: readonly string[];
  barrier?: SafetyBarrier;
  onSetpoint?: (setpoint: Record<string, number>, meta: Record<string, unknown>) => Promise<void> | void;
  onFailsafe?: (action: FailsafeAction, reason: string) => Promise<void> | void;
  onRearm?: () => void;
  stopLockout?: boolean;
}

/** Device-declared profile for a System-1 real-time control channel. */
export class RealtimeChannelSpec {
  readonly deviceId: string;
  readonly channelName: string;
  readonly rateHz: number;
  readonly deadmanMs: number;
  readonly preArmDurationMs: number;
  readonly preArmMinFrames: number;
  readonly failsafeAction: FailsafeAction;
  readonly fields: readonly string[];
  readonly units: Record<string, string>;
  readonly frame?: string;
  readonly clockDomain: ClockDomain;
  readonly clockUncertaintyNs: number;
  readonly maxChunkSize: number;
  readonly resources: readonly string[];
  readonly barrier: SafetyBarrier;
  readonly onSetpoint?: (setpoint: Record<string, number>, meta: Record<string, unknown>) => Promise<void> | void;
  readonly onFailsafe?: (action: FailsafeAction, reason: string) => Promise<void> | void;
  readonly onRearm?: () => void;
  readonly stopLockout: boolean;

  constructor(opts: RealtimeChannelSpecOptions) {
    if (!Number.isFinite(opts.rateHz) || opts.rateHz <= 0) {
      throw new RangeError("rateHz must be a positive finite number");
    }
    const deadmanMs = opts.deadmanMs ?? 200;
    if (!Number.isFinite(deadmanMs) || deadmanMs < 5) {
      throw new RangeError("deadmanMs must be at least 5 ms");
    }
    const failsafeAction = opts.failsafeAction ?? "hold";
    if (!(FAILSAFE_ACTIONS as readonly string[]).includes(failsafeAction)) {
      throw new RangeError(`failsafeAction must be one of ${FAILSAFE_ACTIONS.join(", ")}`);
    }
    const clockDomain = opts.clockDomain ?? "monotonic_ns";
    if (!(CLOCK_DOMAINS as readonly string[]).includes(clockDomain)) {
      throw new RangeError(`clockDomain must be one of ${CLOCK_DOMAINS.join(", ")}`);
    }
    this.deviceId = opts.deviceId;
    this.channelName = opts.channelName;
    this.rateHz = opts.rateHz;
    this.deadmanMs = Math.floor(deadmanMs);
    this.preArmDurationMs = Math.max(0, Math.floor(opts.preArmDurationMs ?? 250));
    this.preArmMinFrames = Math.max(0, Math.floor(opts.preArmMinFrames ?? 5));
    this.failsafeAction = failsafeAction;
    this.fields = [...(opts.fields ?? [])];
    this.units = { ...(opts.units ?? {}) };
    this.frame = opts.frame;
    this.clockDomain = clockDomain;
    this.clockUncertaintyNs = opts.clockUncertaintyNs ?? 100_000;
    this.maxChunkSize = opts.maxChunkSize ?? 64;
    this.resources = [...(opts.resources ?? [])];
    this.barrier = opts.barrier ?? new SafetyBarrier();
    this.onSetpoint = opts.onSetpoint;
    this.onFailsafe = opts.onFailsafe;
    this.onRearm = opts.onRearm;
    this.stopLockout = opts.stopLockout ?? true;
  }

  wire(): Record<string, unknown> {
    return {
      deviceId: this.deviceId,
      channel: this.channelName,
      rateHz: this.rateHz,
      deadmanMs: this.deadmanMs,
      preArmDurationMs: this.preArmDurationMs,
      preArmMinFrames: this.preArmMinFrames,
      failsafeAction: this.failsafeAction,
      fields: [...this.fields],
      units: { ...this.units },
      ...(this.frame ? { frame: this.frame } : {}),
      clockDomain: this.clockDomain,
      clockUncertaintyNs: this.clockUncertaintyNs,
      maxChunkSize: this.maxChunkSize,
      resources: [...this.resources],
      stopLockout: this.stopLockout,
    };
  }
}

interface ActiveChannel {
  channelId: string;
  spec: RealtimeChannelSpec;
  principalId: string;
  leaseId: string;
  fence: number;
  deadmanMs: number;
  openedMonoNs: bigint;
  openedAt: string;
  state: RealtimeChannelState;
  firstRxMonoNs?: bigint;
  lastRxMonoNs?: bigint;
  lastSeq: number;
  rxFrames: number;
  appliedFrames: number;
  clampedFrames: number;
  rejectedFrames: number;
  lateFrames: number;
  failsafeTriggers: number;
  failsafeReason?: string;
  lastSetpoint?: Record<string, number>;
  chunkQueue: Array<{ dueNs: bigint; setpoint: Record<string, number> }>;
  interArrivalUs: number[];
  dispatchLatencyUs: number[];
  watchdogTimer?: NodeJS.Timeout;
  chunkTimer?: NodeJS.Timeout;
}

const MAX_SAMPLES = 512;

function pushSample(arr: number[], value: number): void {
  arr.push(value);
  if (arr.length > MAX_SAMPLES) arr.shift();
}

function percentiles(samples: readonly number[]): Record<string, number> {
  if (samples.length === 0) return { count: 0, p50Us: 0, p95Us: 0, p99Us: 0, maxUs: 0 };
  const ordered = [...samples].sort((a, b) => a - b);
  const n = ordered.length;
  const r2 = (v: number) => Math.round(v * 100) / 100;
  return {
    count: n,
    p50Us: r2(ordered[Math.floor(0.50 * (n - 1))]),
    p95Us: r2(ordered[Math.floor(0.95 * (n - 1))]),
    p99Us: r2(ordered[Math.floor(0.99 * (n - 1))]),
    maxUs: r2(ordered[n - 1]),
  };
}

function channelWire(ch: ActiveChannel): Record<string, unknown> {
  return {
    channelId: ch.channelId,
    deviceId: ch.spec.deviceId,
    channel: ch.spec.channelName,
    state: ch.state,
    leaseId: ch.leaseId,
    fence: ch.fence,
    rateHz: ch.spec.rateHz,
    deadmanMs: ch.deadmanMs,
    preArmDurationMs: ch.spec.preArmDurationMs,
    failsafeAction: ch.spec.failsafeAction,
    clockDomain: ch.spec.clockDomain,
    openedAt: ch.openedAt,
    rxFrames: ch.rxFrames,
    appliedFrames: ch.appliedFrames,
    clampedFrames: ch.clampedFrames,
    failsafeTriggers: ch.failsafeTriggers,
    ...(ch.failsafeReason ? { failsafeReason: ch.failsafeReason } : {}),
  };
}

function channelStats(ch: ActiveChannel): Record<string, unknown> {
  const ageMs = ch.lastRxMonoNs !== undefined
    ? Math.round(Number(monoNs() - ch.lastRxMonoNs) / 1_000) / 1_000
    : null;
  return {
    ...channelWire(ch),
    lastSequence: ch.lastSeq,
    rejectedFrames: ch.rejectedFrames,
    lateFrames: ch.lateFrames,
    bufferedChunkSteps: ch.chunkQueue.length,
    lastRxAgeMs: ageMs,
    interArrival: percentiles(ch.interArrivalUs),
    dispatchLatency: percentiles(ch.dispatchLatencyUs),
  };
}

/** Implements `io.bhms/realtime.v1` on a {@link DeviceServer}. */
export class RealtimeExtension {
  private readonly specs = new Map<string, RealtimeChannelSpec>();
  private readonly channels = new Map<string, ActiveChannel>();
  private readonly stopLocked = new Set<string>();
  private server?: DeviceServer;
  private capInfo?: Record<string, unknown>;
  private udpEndpoint?: UdpRealtimeEndpoint;
  private readonly udpHost: string;
  private readonly udpPort: number;

  constructor(opts: { udpHost?: string; udpPort?: number } = {}) {
    this.udpHost = opts.udpHost ?? "127.0.0.1";
    this.udpPort = opts.udpPort ?? 0;
  }

  private static specKey(deviceId: string, channelName: string): string {
    return `${deviceId}\0${channelName}`;
  }

  get capability(): Record<string, unknown> {
    return {
      version: 1,
      channels: [...this.specs.values()].map((s) => s.wire()),
      actionChunks: true,
      binaryFrame: true,
      transports: ["rpc", "ws-binary", "udp-bhrt", "unix-shm"],
      clockDomains: [...CLOCK_DOMAINS],
    };
  }

  registerChannel(spec: RealtimeChannelSpec): void {
    this.specs.set(RealtimeExtension.specKey(spec.deviceId, spec.channelName), spec);
    if (this.capInfo) {
      this.capInfo.channels = [...this.specs.values()].map((s) => s.wire());
    }
  }

  isStopLocked(deviceId: string): boolean {
    return this.stopLocked.has(deviceId);
  }

  private stopTimers(ch: ActiveChannel): void {
    if (ch.watchdogTimer) { clearInterval(ch.watchdogTimer); ch.watchdogTimer = undefined; }
    if (ch.chunkTimer) { clearInterval(ch.chunkTimer); ch.chunkTimer = undefined; }
  }

  private closeChannelSync(ch: ActiveChannel): void {
    ch.state = "closed";
    ch.chunkQueue.length = 0;
    this.stopTimers(ch);
    this.udpEndpoint?.unregisterKey(ch.channelId);
    this.channels.delete(ch.channelId);
  }

  private triggerFailsafe(ch: ActiveChannel, reason: string, closeAfter = false): void {
    if (ch.state === "closed") return;
    if (ch.state !== "failsafe") {
      ch.state = "failsafe";
      ch.failsafeTriggers += 1;
      ch.failsafeReason = reason;
      ch.chunkQueue.length = 0;
      this.stopTimers(ch);
      if (ch.spec.onFailsafe) {
        try {
          void Promise.resolve(ch.spec.onFailsafe(ch.spec.failsafeAction, reason)).catch(() => undefined);
        } catch { /* failsafe callbacks must never crash core stop/watchdog */ }
      }
      if (this.server?.events) {
        try {
          this.server.events.append("device.fault", {
            severity: "warning",
            deviceId: ch.spec.deviceId,
            message: `realtime channel ${ch.channelId} triggered failsafe '${ch.spec.failsafeAction}': ${reason}`,
            data: {
              code: "REALTIME_FAILSAFE",
              channelId: ch.channelId,
              failsafeAction: ch.spec.failsafeAction,
              reason,
            },
          });
        } catch { /* degraded audit must not block failsafe */ }
      }
    }
    if (closeAfter) this.closeChannelSync(ch);
  }

  /** Immediately halt all real-time channels on `deviceId` and latch post-stop lockout when configured. */
  stopDevice(deviceId: string, reason: string): number {
    const wantsLockout = [...this.specs.values()].some((s) => s.deviceId === deviceId && s.stopLockout);
    if (wantsLockout) this.stopLocked.add(deviceId);
    let count = 0;
    for (const ch of [...this.channels.values()]) {
      if (ch.spec.deviceId === deviceId) {
        this.triggerFailsafe(ch, `stop: ${reason}`, true);
        count += 1;
      }
    }
    return count;
  }

  onLeaseEnded(leaseId: string, reason: string): void {
    for (const ch of [...this.channels.values()]) {
      if (ch.leaseId === leaseId) {
        this.triggerFailsafe(ch, `lease ${reason}`, true);
      }
    }
  }

  closeAll(): void {
    for (const ch of [...this.channels.values()]) {
      this.closeChannelSync(ch);
    }
    this.udpEndpoint?.close();
    this.udpEndpoint = undefined;
  }

  /** Dispatch a validated binary setpoint vector (used by `ws-binary` & `udp-bhrt`). */
  async dispatchBinaryValues(
    channelId: string,
    sequence: bigint,
    fence: bigint,
    values: readonly number[],
    executeAtNs: bigint,
  ): Promise<Record<string, unknown>> {
    const ch = this.channels.get(channelId);
    if (!ch) throw new BhmsError("STALE", `unknown or closed realtime channel ${channelId}`, { field: "channelId" });
    const fields = ch.spec.fields;
    if (values.length !== fields.length) {
      ch.rejectedFrames += 1;
      throw new BhmsError("INVALID_ARGUMENT", `expected ${fields.length} values, got ${values.length}`);
    }
    const sp: Record<string, number> = {};
    for (let i = 0; i < fields.length; i++) sp[fields[i]!] = values[i]!;
    return this.pushSetpoint({
      principalId: ch.principalId,
      channelId,
      setpoint: sp,
      sequence: Number(sequence),
      fence: Number(fence),
      executeAtNs: executeAtNs > 0n ? executeAtNs : undefined,
    });
  }

  private async applySetpoint(ch: ActiveChannel, sp: Record<string, number>, meta: Record<string, unknown>): Promise<void> {
    ch.lastSetpoint = sp;
    ch.appliedFrames += 1;
    if (ch.spec.onSetpoint) {
      await ch.spec.onSetpoint(sp, meta);
    }
  }

  private startLoops(ch: ActiveChannel): void {
    const wdPeriodMs = Math.max(2, Math.min(20, Math.floor(ch.deadmanMs / 4)));
    const deadmanNs = BigInt(ch.deadmanMs) * 1_000_000n;
    const preArmLimitNs = BigInt(Math.max(ch.deadmanMs * 3, ch.spec.preArmDurationMs * 2)) * 1_000_000n;

    ch.watchdogTimer = setInterval(() => {
      if (ch.state !== "pre_arm" && ch.state !== "armed") {
        this.stopTimers(ch);
        return;
      }
      if (this.server?.leases) {
        const lease = this.server.leases.get(ch.leaseId);
        if (!lease || lease.state !== "active" || lease.fence !== ch.fence) {
          this.triggerFailsafe(ch, "lease expired or fenced", true);
          return;
        }
      }
      const now = monoNs();
      const ref = ch.lastRxMonoNs ?? ch.openedMonoNs;
      const limitNs = ch.state === "armed" ? deadmanNs : preArmLimitNs;
      if (now - ref > limitNs) {
        this.triggerFailsafe(ch, `deadman timeout (${ch.deadmanMs} ms exceeded)`);
      }
    }, wdPeriodMs);
    ch.watchdogTimer.unref();

    const stepMs = Math.max(1, Math.min(10, Math.floor(1000 / ch.spec.rateHz)));
    ch.chunkTimer = setInterval(() => {
      if (ch.state !== "armed" || ch.chunkQueue.length === 0) return;
      const now = monoNs();
      while (ch.chunkQueue.length > 0 && ch.chunkQueue[0].dueNs <= now) {
        const next = ch.chunkQueue.shift()!;
        void this.applySetpoint(ch, next.setpoint, { fromChunk: true, sequence: ch.lastSeq }).catch(() => undefined);
      }
    }, stepMs);
    ch.chunkTimer.unref();
  }

  private validateChannelAccess(ch: ActiveChannel, principalId: string, fence?: number): void {
    if (ch.principalId !== principalId) {
      throw new BhmsError("UNAUTHORIZED", "realtime channel belongs to another principal", { field: "channelId" });
    }
    if (this.stopLocked.has(ch.spec.deviceId)) {
      throw new BhmsError("PRECONDITION_FAILED", `${ch.spec.deviceId} is in post-stop safety lockout`, {
        mayHaveActed: false, hint: `call ${REALTIME_EXT_ID}/rearm after confirming physical safety`,
      });
    }
    if (fence !== undefined && Math.trunc(fence) !== ch.fence) {
      throw new BhmsError("FENCED", `stale fence ${fence}; channel requires ${ch.fence}`, {
        field: "fence", bound: ch.fence, hint: "re-open the channel with a current lease fence",
      });
    }
    if (ch.state === "failsafe") {
      throw new BhmsError("PRECONDITION_FAILED", `channel ${ch.channelId} is in failsafe (${ch.failsafeReason ?? "unknown"})`, {
        field: "channelId", hint: "close and re-open the channel after checking device safety",
      });
    }
    if (ch.state === "closed") {
      throw new BhmsError("STALE", `channel ${ch.channelId} is closed`, { field: "channelId" });
    }
    if (this.server?.leases) {
      const lease = this.server.leases.get(ch.leaseId);
      if (!lease || lease.state !== "active" || lease.fence !== ch.fence) {
        this.triggerFailsafe(ch, "lease no longer active", true);
        throw new BhmsError("LEASE_EXPIRED", `lease ${ch.leaseId} for realtime channel expired or was revoked`, { field: "leaseId" });
      }
    }
  }

  async openChannel(opts: {
    principal: Principal;
    deviceId: string;
    channelName: string;
    leaseId: string;
    deadmanMs?: number;
    transportMode?: string;
    wsTransport?: { sendBinary?: (data: Buffer) => Promise<void>; onBinary?: (data: Buffer) => void; _bhmsRtMux?: boolean };
  }): Promise<Record<string, unknown>> {
    const mode = opts.transportMode ?? "rpc";
    if (!["rpc", "ws-binary", "udp-bhrt"].includes(mode)) {
      throw new BhmsError("INVALID_ARGUMENT", `unsupported realtime transport ${JSON.stringify(mode)}`, { field: "transport" });
    }
    const spec = this.specs.get(RealtimeExtension.specKey(opts.deviceId, opts.channelName));
    if (!spec) {
      throw new BhmsError("UNKNOWN_ACTION", `no realtime channel ${opts.deviceId}/${opts.channelName}`, { field: "channel" });
    }
    if (this.stopLocked.has(opts.deviceId)) {
      throw new BhmsError("PRECONDITION_FAILED", `${opts.deviceId} is in post-stop safety lockout`, {
        mayHaveActed: false, hint: `call ${REALTIME_EXT_ID}/rearm after confirming physical safety`,
      });
    }
    if (!this.server) throw new BhmsError("INTERNAL", "RealtimeExtension is not attached to a DeviceServer");
    const dev = this.server.visibleDevice(opts.principal, opts.deviceId);
    if (dev.isStopLatched) {
      throw new BhmsError("PRECONDITION_FAILED", `${opts.deviceId} is stop-latched`, { mayHaveActed: false });
    }
    const allowed = opts.principal.canInvoke(opts.deviceId, opts.channelName, dev.capabilities, "reversible")
      || opts.principal.canInvoke(opts.deviceId, opts.channelName, dev.capabilities, "hazardous");
    if (!allowed) {
      throw new BhmsError("UNAUTHORIZED", `opening realtime channel ${opts.deviceId}/${opts.channelName} requires invoke scope`);
    }
    const reqResources = spec.resources.length > 0 ? spec.resources : dev.resources;
    const lease = this.server.leases.admit(opts.principal.id, opts.leaseId, reqResources, true, `${opts.deviceId}/${opts.channelName}`)!;

    for (const existing of [...this.channels.values()]) {
      if (existing.spec.deviceId === opts.deviceId && existing.spec.channelName === opts.channelName) {
        if (existing.fence < lease.fence) {
          this.triggerFailsafe(existing, "preempted by newer fence", true);
        } else {
          throw new BhmsError("LEASE_CONFLICT", `realtime channel ${opts.deviceId}/${opts.channelName} is already open`, { field: "channel" });
        }
      }
    }

    const effDeadman = opts.deadmanMs === undefined
      ? spec.deadmanMs
      : Math.max(5, Math.min(Math.floor(opts.deadmanMs), spec.deadmanMs));
    const channelId = `rt-${randomBytes(6).toString("hex")}`;
    const extra: Record<string, unknown> = { transport: mode };

    if (mode === "ws-binary") {
      const ws = opts.wsTransport;
      if (!ws || typeof ws.sendBinary !== "function") {
        throw new BhmsError("UNSUPPORTED", "ws-binary realtime transport requires a WebSocket session", { field: "transport" });
      }
      if (!ws._bhmsRtMux) {
        const prev = ws.onBinary;
        ws.onBinary = (data: Buffer) => {
          if (data.length >= 2 && data[0] === 0x42 && data[1] === 0x52) {
            try {
              const dec = decodeRtFrame(data);
              void this.dispatchBinaryValues(dec.channelId, dec.sequence, dec.fence, dec.values, dec.executeAtNs)
                .then((res) => {
                  if ((dec.flags & RT_FLAG_ACK_REQ) && ws.sendBinary) {
                    const ackFlags = RT_FLAG_ACK | (res.clamped ? RT_FLAG_CLAMPED : 0);
                    const ack = encodeRtFrame(dec.channelId, BigInt(res.sequence as number), dec.fence, [], {
                      executeAtNs: BigInt((res.monotonicNs as number) || 0),
                      flags: ackFlags,
                    });
                    void ws.sendBinary(ack).catch(() => undefined);
                  }
                }).catch(() => undefined);
            } catch { /* drop malformed binary frame */ }
            return;
          }
          if (prev) prev(data);
        };
        ws._bhmsRtMux = true;
      }
    } else if (mode === "udp-bhrt") {
      if (!this.udpEndpoint) this.udpEndpoint = new UdpRealtimeEndpoint(this, this.udpHost, this.udpPort);
      const addr = await this.udpEndpoint.start();
      const sessionKey = this.udpEndpoint.registerKey(channelId);
      extra.udpEndpoint = { host: addr.host, port: addr.port, sessionKey, protocol: "bhrt-v2" };
    }

    const ch: ActiveChannel = {
      channelId,
      spec,
      principalId: opts.principal.id,
      leaseId: lease.leaseId,
      fence: lease.fence,
      deadmanMs: effDeadman,
      openedMonoNs: monoNs(),
      openedAt: iso(Date.now()),
      state: spec.preArmDurationMs === 0 && spec.preArmMinFrames === 0 ? "armed" : "pre_arm",
      lastSeq: 0,
      rxFrames: 0,
      appliedFrames: 0,
      clampedFrames: 0,
      rejectedFrames: 0,
      lateFrames: 0,
      failsafeTriggers: 0,
      chunkQueue: [],
      interArrivalUs: [],
      dispatchLatencyUs: [],
    };
    this.channels.set(channelId, ch);
    this.startLoops(ch);
    return { ...channelWire(ch), ...extra };
  }

  async pushSetpoint(opts: {
    principalId: string;
    channelId: string;
    setpoint?: Record<string, unknown>;
    chunk?: Array<Record<string, unknown>>;
    chunkHz?: number;
    sequence?: number;
    fence?: number;
    executeAtNs?: number | bigint;
  }): Promise<Record<string, unknown>> {
    const t0 = monoNs();
    const ch = this.channels.get(opts.channelId);
    if (!ch) {
      throw new BhmsError("STALE", `unknown or closed realtime channel ${JSON.stringify(opts.channelId)}`, { field: "channelId" });
    }
    this.validateChannelAccess(ch, opts.principalId, opts.fence);

    if (opts.sequence !== undefined) {
      const seq = Math.trunc(opts.sequence);
      if (seq <= ch.lastSeq) {
        ch.lateFrames += 1;
        return {
          channelId: opts.channelId,
          state: ch.state,
          applied: false,
          droppedOutOfOrder: true,
          sequence: seq,
          lastSequence: ch.lastSeq,
        };
      }
      ch.lastSeq = seq;
    } else {
      ch.lastSeq += 1;
    }

    if (ch.lastRxMonoNs !== undefined) {
      pushSample(ch.interArrivalUs, Number(t0 - ch.lastRxMonoNs) / 1000);
    }
    if (ch.firstRxMonoNs === undefined) ch.firstRxMonoNs = t0;
    ch.lastRxMonoNs = t0;
    ch.rxFrames += 1;

    // PX4-style pre-arm -> armed promotion
    if (ch.state === "pre_arm") {
      const elapsedMs = Number(t0 - ch.firstRxMonoNs) / 1_000_000;
      if (elapsedMs >= ch.spec.preArmDurationMs && ch.rxFrames >= ch.spec.preArmMinFrames) {
        ch.state = "armed";
      }
    }

    let clampedAny = false;
    let appliedNow: Record<string, number> | undefined;

    if (opts.chunk !== undefined) {
      if (!Array.isArray(opts.chunk) || opts.chunk.length < 1 || opts.chunk.length > ch.spec.maxChunkSize) {
        ch.rejectedFrames += 1;
        throw new BhmsError("OUT_OF_RANGE", `chunk must have 1..${ch.spec.maxChunkSize} setpoints`, { field: "chunk" });
      }
      const hz = opts.chunkHz ?? ch.spec.rateHz;
      if (!Number.isFinite(hz) || hz <= 0) {
        throw new BhmsError("INVALID_ARGUMENT", "chunkHz must be positive", { field: "chunkHz" });
      }
      const stepNs = BigInt(Math.floor(1_000_000_000 / hz));
      const baseNs = opts.executeAtNs !== undefined ? BigInt(opts.executeAtNs) : t0;
      const validated: Array<{ dueNs: bigint; setpoint: Record<string, number> }> = [];
      for (let i = 0; i < opts.chunk.length; i += 1) {
        let safe: Record<string, number>;
        let wasClamped: boolean;
        try {
          [safe, wasClamped] = ch.spec.barrier.apply(opts.chunk[i]);
        } catch (err) {
          ch.rejectedFrames += 1;
          throw err;
        }
        if (wasClamped) {
          clampedAny = true;
          ch.clampedFrames += 1;
        }
        validated.push({ dueNs: baseNs + BigInt(i) * stepNs, setpoint: safe });
      }
      ch.chunkQueue.length = 0;
      if (ch.state === "armed" && validated[0].dueNs <= t0) {
        appliedNow = validated[0].setpoint;
        await this.applySetpoint(ch, appliedNow, { sequence: ch.lastSeq, fromChunk: true, clamped: clampedAny });
        for (let i = 1; i < validated.length; i += 1) ch.chunkQueue.push(validated[i]);
      } else {
        for (const item of validated) ch.chunkQueue.push(item);
      }
    } else if (opts.setpoint !== undefined) {
      let safe: Record<string, number>;
      let wasClamped: boolean;
      try {
        [safe, wasClamped] = ch.spec.barrier.apply(opts.setpoint);
      } catch (err) {
        ch.rejectedFrames += 1;
        throw err;
      }
      if (wasClamped) {
        clampedAny = true;
        ch.clampedFrames += 1;
      }
      ch.chunkQueue.length = 0;
      if (ch.state === "armed") {
        appliedNow = safe;
        await this.applySetpoint(ch, safe, { sequence: ch.lastSeq, fromChunk: false, clamped: wasClamped });
      } else {
        ch.lastSetpoint = safe;
      }
    } else {
      throw new BhmsError("INVALID_ARGUMENT", "either setpoint or chunk is required", { field: "setpoint" });
    }

    const t1 = monoNs();
    const dispatchUs = Math.round((Number(t1 - t0) / 1000) * 100) / 100;
    pushSample(ch.dispatchLatencyUs, dispatchUs);
    return {
      channelId: opts.channelId,
      state: ch.state,
      sequence: ch.lastSeq,
      applied: ch.state === "armed" && appliedNow !== undefined,
      clamped: clampedAny,
      bufferedSteps: ch.chunkQueue.length,
      ...(appliedNow !== undefined ? { effectiveSetpoint: appliedNow } : {}),
      dispatchUs,
      monotonicNs: Number(t1),
    };
  }

  closeChannel(principalId: string, channelId: string, isAdmin = false): boolean {
    const ch = this.channels.get(channelId);
    if (!ch) return false;
    if (ch.principalId !== principalId && !isAdmin) {
      throw new BhmsError("UNAUTHORIZED", "cannot close another principal's realtime channel", { field: "channelId" });
    }
    this.triggerFailsafe(ch, "closed by client", true);
    return true;
  }

  rearmDevice(deviceId: string): Record<string, unknown> {
    this.stopLocked.delete(deviceId);
    this.server?.devices.get(deviceId)?.rearm();
    for (const spec of this.specs.values()) {
      if (spec.deviceId === deviceId && spec.onRearm) spec.onRearm();
    }
    return { deviceId, rearmed: true, stopLocked: false };
  }

  /** Attach `io.bhms/realtime.v1` to a {@link DeviceServer} and wire stop/lease/close safety hooks. */
  attach(server: DeviceServer): void {
    this.server = server;
    server.registerStopHook((deviceIds, reason) => {
      for (const did of deviceIds) this.stopDevice(did, reason);
    });
    server.registerLeaseEndHook((lease, reason) => {
      this.onLeaseEnded(lease.leaseId, reason);
    });
    server.closingSignal.addEventListener("abort", () => this.closeAll(), { once: true });

    this.capInfo = this.capability;
    server.extension(REALTIME_EXT_KEY, this.capInfo, {
      [`${REALTIME_EXT_ID}/channels/list`]: async (_params, ctx) => {
        const p = server.authenticate(ctx);
        if (!p.canRead) throw new BhmsError("UNAUTHORIZED", "listing realtime channels requires read scope");
        return {
          specs: [...this.specs.values()].map((s) => s.wire()),
          active: [...this.channels.values()].filter((c) => p.admin || c.principalId === p.id).map(channelWire),
          stopLockedDevices: [...this.stopLocked].sort(),
        };
      },
      [`${REALTIME_EXT_ID}/channels/open`]: async (params, ctx) => {
        const p = server.authenticate(ctx);
        for (const req of ["deviceId", "channel", "leaseId"] as const) {
          if (typeof params[req] !== "string" || !(params[req] as string)) {
            throw new BhmsError("INVALID_ARGUMENT", `${req} is required`, { field: req });
          }
        }
        const wsTr = (ctx.session as unknown as { transport?: unknown })?.transport as
          { sendBinary?: (data: Buffer) => Promise<void>; onBinary?: (data: Buffer) => void; _bhmsRtMux?: boolean } | undefined;
        const ch = await this.openChannel({
          principal: p,
          deviceId: params.deviceId as string,
          channelName: params.channel as string,
          leaseId: params.leaseId as string,
          deadmanMs: typeof params.deadmanMs === "number" ? params.deadmanMs : undefined,
          transportMode: typeof params.transport === "string" ? params.transport : "rpc",
          wsTransport: wsTr,
        });
        return { channel: ch };
      },
      [`${REALTIME_EXT_ID}/channels/setpoint`]: async (params, ctx) => {
        const p = server.authenticate(ctx);
        if (typeof params.channelId !== "string" || !params.channelId) {
          throw new BhmsError("INVALID_ARGUMENT", "channelId is required", { field: "channelId" });
        }
        return this.pushSetpoint({
          principalId: p.id,
          channelId: params.channelId,
          setpoint: params.setpoint as Record<string, unknown> | undefined,
          chunk: params.chunk as Array<Record<string, unknown>> | undefined,
          chunkHz: typeof params.chunkHz === "number" ? params.chunkHz : undefined,
          sequence: typeof params.sequence === "number" ? params.sequence : undefined,
          fence: typeof params.fence === "number" ? params.fence : undefined,
          executeAtNs: typeof params.executeAtNs === "number" || typeof params.executeAtNs === "bigint"
            ? params.executeAtNs
            : undefined,
        });
      },
      [`${REALTIME_EXT_ID}/channels/stats`]: async (params, ctx) => {
        const p = server.authenticate(ctx);
        if (!p.canRead) throw new BhmsError("UNAUTHORIZED", "reading realtime stats requires read scope");
        const cid = typeof params.channelId === "string" ? params.channelId : "";
        const ch = this.channels.get(cid);
        if (!ch) throw new BhmsError("INVALID_ARGUMENT", `no active realtime channel ${JSON.stringify(cid)}`, { field: "channelId" });
        if (ch.principalId !== p.id && !p.admin) {
          throw new BhmsError("UNAUTHORIZED", "cannot inspect another principal's realtime channel");
        }
        return { stats: channelStats(ch) };
      },
      [`${REALTIME_EXT_ID}/channels/close`]: async (params, ctx) => {
        const p = server.authenticate(ctx);
        if (typeof params.channelId !== "string" || !params.channelId) {
          throw new BhmsError("INVALID_ARGUMENT", "channelId is required", { field: "channelId" });
        }
        return { closed: this.closeChannel(p.id, params.channelId, p.admin) };
      },
      [`${REALTIME_EXT_ID}/rearm`]: async (params, ctx) => {
        const p = server.authenticate(ctx);
        if (typeof params.deviceId !== "string" || !params.deviceId) {
          throw new BhmsError("INVALID_ARGUMENT", "deviceId is required", { field: "deviceId" });
        }
        const did = params.deviceId;
        if (!p.admin && !p.canStop(did)) {
          throw new BhmsError("UNAUTHORIZED", `re-arming ${did} requires admin or stop:${did} scope`);
        }
        if (params.confirmSafe !== true) {
          throw new BhmsError("PRECONDITION_FAILED", "re-arming requires confirmSafe=true after physical inspection", {
            field: "confirmSafe", mayHaveActed: false,
          });
        }
        return this.rearmDevice(did);
      },
    });
  }
}
