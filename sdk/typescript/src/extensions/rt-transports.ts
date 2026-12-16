/**
 * Hard Real-Time Binary Transports for BHMS `io.bhms/realtime.v1` (TypeScript / Node.js).
 *
 * Mirrors Python `sdk/python/src/bhms/extensions/rt_transports.py` and C11 `sdk/c/include/bhms_rt.h`:
 *  - Castagnoli CRC32C (bit-exact across C11 / Python / TypeScript)
 *  - BHRT v2 PROFIsafe-style black-channel binary UDP frames (CRC32C + 16-byte HMAC-SHA256)
 *  - `UdpRealtimeEndpoint` / `UdpRealtimeClient` (`node:dgram`)
 *  - `BHMS_RT_SHM_V1` shared-memory header/slot encoder & reader (`node:fs` pread/pwrite on SHM file)
 */
import crypto from "node:crypto";
import dgram from "node:dgram";
import fs from "node:fs";
import type { DecodedRtFrame, RealtimeExtension } from "./realtime.js";

export const RT_VER_V2 = 2;
export const RT_FLAG_ACK = 0x01;
export const RT_FLAG_ACK_REQ = 0x02;
export const RT_FLAG_CLAMPED = 0x04;
export const RT_FLAG_FAILSAFE = 0x08;

export const SHM_MAGIC = Buffer.from("BRSH", "ascii");
export const SHM_VERSION = 1;
export const SHM_HEADER_SIZE = 512;
export const SHM_SLOT_SIZE = 128;
export const SHM_MAX_AXES = 8;

const CRC32C_TABLE = new Uint32Array(256);
for (let i = 0; i < 256; i++) {
  let c = i >>> 0;
  for (let b = 0; b < 8; b++) {
    c = (c & 1) ? ((c >>> 1) ^ 0x82f63b78) >>> 0 : (c >>> 1);
  }
  CRC32C_TABLE[i] = c >>> 0;
}

/** Bit-exact Castagnoli CRC32C matching C `bhms_rt_crc32c` and Python `crc32c`. */
export function crc32c(data: Uint8Array): number {
  let crc = 0xffffffff;
  for (let i = 0; i < data.length; i++) {
    crc = CRC32C_TABLE[(crc ^ data[i]!) & 0xff]! ^ (crc >>> 8);
  }
  return (~crc) >>> 0;
}

/** Pack an authenticated BHRT v2 frame (CRC32C + 16-byte truncated HMAC-SHA256). */
export function encodeRtFrameV2(
  channelId: string,
  sequence: number | bigint,
  fence: number | bigint,
  values: readonly number[],
  sessionKey: Buffer | Uint8Array,
  opts: { executeAtNs?: number | bigint; flags?: number } = {},
): Buffer {
  if (sessionKey.length < 16) throw new RangeError("sessionKey must be at least 16 bytes");
  const cidBuf = Buffer.from(channelId, "ascii");
  if (cidBuf.length < 1 || cidBuf.length > 255) throw new RangeError("channelId must be 1..255 ASCII bytes");
  if (values.length > 64) throw new RangeError("at most 64 float64 values per BHRT v2 frame");
  const coreLen = 30 + cidBuf.length + 8 * values.length;
  const out = Buffer.allocUnsafe(coreLen + 20);
  out[0] = 0x42; // 'B'
  out[1] = 0x52; // 'R'
  out[2] = RT_VER_V2;
  out[3] = (opts.flags ?? 0) & 0xff;
  out.writeBigUInt64BE(BigInt(sequence), 4);
  out.writeBigUInt64BE(BigInt(fence), 12);
  out.writeBigUInt64BE(BigInt(opts.executeAtNs ?? 0), 20);
  out[28] = cidBuf.length;
  out[29] = values.length;
  cidBuf.copy(out, 30);
  let pos = 30 + cidBuf.length;
  for (const v of values) {
    if (!Number.isFinite(v)) throw new RangeError("BHRT v2 values must be finite numbers");
    out.writeDoubleBE(v, pos);
    pos += 8;
  }
  const crc = crc32c(out.subarray(0, coreLen));
  out.writeUInt32BE(crc, coreLen);
  const tag = crypto.createHmac("sha256", sessionKey).update(out.subarray(0, coreLen + 4)).digest().subarray(0, 16);
  tag.copy(out, coreLen + 4);
  return out;
}

/** Verify CRC32C and constant-time HMAC-SHA256-128, then unpack a BHRT v2 frame. */
export function decodeRtFrameV2(
  frame: Uint8Array,
  keyLookup: (channelId: string) => Buffer | Uint8Array | undefined,
): DecodedRtFrame {
  const buf = Buffer.isBuffer(frame) ? frame : Buffer.from(frame.buffer, frame.byteOffset, frame.byteLength);
  if (buf.length < 50 || buf[0] !== 0x42 || buf[1] !== 0x52) {
    throw new RangeError("invalid BHRT v2 frame header");
  }
  const ver = buf[2]!;
  if (ver !== RT_VER_V2) throw new RangeError(`expected BHRT v2, got version ${ver}`);
  const flags = buf[3]!;
  const sequence = buf.readBigUInt64BE(4);
  const fence = buf.readBigUInt64BE(12);
  const executeAtNs = buf.readBigUInt64BE(20);
  const cidLen = buf[28]!;
  const nVals = buf[29]!;
  const coreLen = 30 + cidLen + 8 * nVals;
  if (buf.length !== coreLen + 20) {
    throw new RangeError(`BHRT v2 frame length ${buf.length} != expected ${coreLen + 20}`);
  }
  const channelId = buf.subarray(30, 30 + cidLen).toString("ascii");
  const expectedCrc = buf.readUInt32BE(coreLen);
  if (crc32c(buf.subarray(0, coreLen)) !== expectedCrc) {
    throw new RangeError("BHRT v2 CRC32C mismatch");
  }
  const key = keyLookup(channelId);
  if (!key) throw new Error(`unknown or unauthenticated channel ${channelId}`);
  const rxTag = buf.subarray(coreLen + 4, coreLen + 20);
  const calcTag = crypto.createHmac("sha256", key).update(buf.subarray(0, coreLen + 4)).digest().subarray(0, 16);
  if (!crypto.timingSafeEqual(rxTag, calcTag)) {
    throw new Error("BHRT v2 HMAC authentication failed");
  }
  const values: number[] = [];
  let pos = 30 + cidLen;
  for (let i = 0; i < nVals; i++) {
    values.push(buf.readDoubleBE(pos));
    pos += 8;
  }
  return { channelId, sequence, fence, executeAtNs, flags, values };
}

/** Authenticated UDP BHRT v2 listener attached to a TypeScript {@link RealtimeExtension}. */
export class UdpRealtimeEndpoint {
  private socket?: dgram.Socket;
  private readonly keys = new Map<string, Buffer>();
  rxOk = 0;
  rxBad = 0;

  constructor(
    private readonly rt: RealtimeExtension,
    private readonly host = "127.0.0.1",
    private readonly port = 0,
  ) {}

  async start(): Promise<{ host: string; port: number }> {
    if (this.socket) {
      const a = this.socket.address();
      return { host: a.address, port: a.port };
    }
    const sock = dgram.createSocket("udp4");
    sock.on("message", (msg, rinfo) => {
      let decoded: DecodedRtFrame;
      try {
        decoded = decodeRtFrameV2(msg, (cid) => this.keys.get(cid));
      } catch {
        this.rxBad += 1;
        return;
      }
      this.rxOk += 1;
      void this.rt.dispatchBinaryValues(
        decoded.channelId,
        decoded.sequence,
        decoded.fence,
        decoded.values,
        decoded.executeAtNs,
      ).then((res) => {
        if ((decoded.flags & RT_FLAG_ACK_REQ) && this.socket) {
          const key = this.keys.get(decoded.channelId);
          if (key) {
            const ackFlags = RT_FLAG_ACK | (res.clamped ? RT_FLAG_CLAMPED : 0);
            const ack = encodeRtFrameV2(
              decoded.channelId,
              BigInt(res.sequence as number),
              decoded.fence,
              [],
              key,
              { executeAtNs: BigInt((res.monotonicNs as number) || 0), flags: ackFlags },
            );
            this.socket.send(ack, rinfo.port, rinfo.address);
          }
        }
      }).catch(() => {
        this.rxBad += 1;
      });
    });
    await new Promise<void>((resolve, reject) => {
      sock.once("error", reject);
      sock.bind(this.port, this.host, () => {
        sock.off("error", reject);
        resolve();
      });
    });
    this.socket = sock;
    const a = sock.address();
    return { host: a.address, port: a.port };
  }

  registerKey(channelId: string): string {
    const key = crypto.randomBytes(32);
    this.keys.set(channelId, key);
    return key.toString("base64url");
  }

  unregisterKey(channelId: string): void {
    this.keys.delete(channelId);
  }

  close(): void {
    this.keys.clear();
    if (this.socket) {
      try { this.socket.close(); } catch { /* ignore */ }
      this.socket = undefined;
    }
  }
}

/** Low-jitter UDP BHRT v2 client sender. */
export class UdpRealtimeClient {
  private readonly socket: dgram.Socket;
  private readonly key: Buffer;
  private readonly pending = new Map<bigint, (res: { flags: number; monotonicNs: bigint }) => void>();
  private seq = 0n;

  constructor(
    private readonly host: string,
    private readonly port: number,
    readonly channelId: string,
    readonly fence: number | bigint,
    sessionKeyB64Url: string,
  ) {
    this.key = Buffer.from(sessionKeyB64Url, "base64url");
    this.socket = dgram.createSocket("udp4");
    this.socket.on("message", (msg) => {
      try {
        const dec = decodeRtFrameV2(msg, () => this.key);
        const cb = this.pending.get(dec.sequence);
        if (cb) {
          this.pending.delete(dec.sequence);
          cb({ flags: dec.flags, monotonicNs: dec.executeAtNs });
        }
      } catch { /* drop bad ack */ }
    });
  }

  sendNowait(values: readonly number[], executeAtNs: number | bigint = 0n): bigint {
    this.seq += 1n;
    const pkt = encodeRtFrameV2(this.channelId, this.seq, this.fence, values, this.key, { executeAtNs });
    this.socket.send(pkt, this.port, this.host);
    return this.seq;
  }

  async sendAck(values: readonly number[], timeoutMs = 100): Promise<{ sequence: bigint; acked: boolean; clamped: boolean; monotonicNs: bigint }> {
    this.seq += 1n;
    const seq = this.seq;
    const pkt = encodeRtFrameV2(this.channelId, seq, this.fence, values, this.key, { flags: RT_FLAG_ACK_REQ });
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(seq);
        reject(new Error(`UDP BHRT v2 ACK timeout for seq ${seq}`));
      }, timeoutMs);
      this.pending.set(seq, (r) => {
        clearTimeout(timer);
        resolve({ sequence: seq, acked: true, clamped: Boolean(r.flags & RT_FLAG_CLAMPED), monotonicNs: r.monotonicNs });
      });
      this.socket.send(pkt, this.port, this.host);
    });
  }

  close(): void {
    this.pending.clear();
    try { this.socket.close(); } catch { /* ignore */ }
  }
}

/** File-backed reader/writer compatible with C11 `BHMS_RT_SHM_V1` (sdk/c/include/bhms_rt.h). */
export class ShmRealtimeRing {
  private fd: number;
  readonly capacity: number;
  readonly nAxes: number;
  private readonly mask: bigint;
  private seq = 0n;

  private constructor(readonly path: string, fd: number, capacity: number, nAxes: number) {
    this.fd = fd;
    this.capacity = capacity;
    this.nAxes = nAxes;
    this.mask = BigInt(capacity - 1);
  }

  static attach(path: string): ShmRealtimeRing {
    const fd = fs.openSync(path, "r+");
    const hdr = Buffer.alloc(64);
    fs.readSync(fd, hdr, 0, 64, 0);
    if (!hdr.subarray(0, 4).equals(SHM_MAGIC) || hdr.readUInt32LE(4) !== SHM_VERSION || hdr.readUInt32LE(12) !== SHM_SLOT_SIZE) {
      fs.closeSync(fd);
      throw new RangeError(`invalid BHMS_RT_SHM_V1 header in ${path}`);
    }
    const capacity = hdr.readUInt32LE(8);
    const nAxes = hdr.readUInt32LE(16);
    return new ShmRealtimeRing(path, fd, capacity, nAxes);
  }

  push(values: readonly number[], fence: number | bigint, sequence?: number | bigint): boolean {
    if (values.length !== this.nAxes) throw new RangeError(`expected ${this.nAxes} values`);
    const wBuf = Buffer.alloc(8);
    const rBuf = Buffer.alloc(8);
    fs.readSync(this.fd, wBuf, 0, 8, 64);
    fs.readSync(this.fd, rBuf, 0, 8, 128);
    const w = wBuf.readBigUInt64LE(0);
    const r = rBuf.readBigUInt64LE(0);
    if (w - r >= BigInt(this.capacity)) return false;

    const seq = sequence !== undefined ? BigInt(sequence) : (this.seq + 1n);
    if (seq > this.seq) this.seq = seq;
    const nowNs = process.hrtime.bigint();
    const slot = Buffer.alloc(SHM_SLOT_SIZE);
    slot.writeBigUInt64LE(seq, 0);
    slot.writeBigUInt64LE(BigInt(fence), 8);
    slot.writeBigUInt64LE(nowNs, 16);
    slot.writeBigUInt64LE(0n, 24);
    slot.writeUInt32LE(0, 32);
    slot.writeUInt32LE(this.nAxes, 36);
    for (let i = 0; i < this.nAxes; i++) {
      slot.writeDoubleLE(values[i]!, 48 + i * 8);
    }
    const crcBuf = Buffer.concat([slot.subarray(0, 40), slot.subarray(48, 112)]);
    slot.writeUInt32LE(crc32c(crcBuf), 40);

    const slotOffset = SHM_HEADER_SIZE + Number(w & this.mask) * SHM_SLOT_SIZE;
    fs.writeSync(this.fd, slot, 0, SHM_SLOT_SIZE, slotOffset);
    wBuf.writeBigUInt64LE(w + 1n, 0);
    fs.writeSync(this.fd, wBuf, 0, 8, 64);
    return true;
  }

  latchStop(): void {
    const b = Buffer.alloc(4);
    b.writeUInt32LE(1, 0);
    fs.writeSync(this.fd, b, 0, 4, 88);
  }

  telemetry(): Record<string, unknown> {
    const hdr = Buffer.alloc(SHM_HEADER_SIZE);
    fs.readSync(this.fd, hdr, 0, SHM_HEADER_SIZE, 0);
    const states = ["idle", "pre_arm", "armed", "failsafe", "stop_latched"];
    const out: number[] = [];
    for (let i = 0; i < this.nAxes; i++) out.push(hdr.readDoubleLE(448 + i * 8));
    return {
      state: states[hdr.readUInt32LE(136)] ?? "unknown",
      ticksTotal: Number(hdr.readBigUInt64LE(144)),
      appliedCount: Number(hdr.readBigUInt64LE(152)),
      clampedCount: Number(hdr.readBigUInt64LE(160)),
      rejectedCount: Number(hdr.readBigUInt64LE(168)),
      failsafeTrips: Number(hdr.readBigUInt64LE(176)),
      deadlineMisses: Number(hdr.readBigUInt64LE(184)),
      jitterP50Us: Math.round(Number(hdr.readBigUInt64LE(224)) / 10) / 100,
      jitterP99Us: Math.round(Number(hdr.readBigUInt64LE(232)) / 10) / 100,
      jitterMaxUs: Math.round(Number(hdr.readBigUInt64LE(240)) / 10) / 100,
      lastOutput: out,
    };
  }

  close(): void {
    if (this.fd >= 0) {
      fs.closeSync(this.fd);
      this.fd = -1;
    }
  }
}
