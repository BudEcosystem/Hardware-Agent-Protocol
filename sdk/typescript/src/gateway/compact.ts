/**
 * BHMS-Compact v2/v3 wire codec & CompactBridge (COBS + CRC-16 + multi-drop + HOLD + challenge + u64/i64/bytes).
 */
import { createHash } from "node:crypto";
import { BhmsError } from "../errors.js";

export const COMPACT_MAGIC = Buffer.from("BH", "ascii");
export const COMPACT_VERSION_V2 = 2;
export const COMPACT_VERSION_V3 = 3;

export const COMPACT_CHANNEL_CMD = 0;
export const COMPACT_CHANNEL_EVT = 1;
export const COMPACT_CHANNEL_MULTIDROP = 2;

export const COMPACT_MSG = {
  HELLO: 0x01,
  HELLO_ACK: 0x02,
  READ: 0x10,
  VALUE: 0x11,
  ACT: 0x12,
  ACT_RESULT: 0x13,
  STATUS: 0x14,
  STOP: 0x15,
  STOP_ACK: 0x16,
  EVENT: 0x17,
  KEEPALIVE: 0x18,
  KEEPALIVE_ACK: 0x19,
  HOLD: 0x1a,
  HOLD_ACK: 0x1b,
} as const;

export const COMPACT_TAG = {
  BOOL_FALSE: 0,
  BOOL_TRUE: 1,
  I8: 2,
  U8: 3,
  I16: 4,
  U16: 5,
  I32: 6,
  U32: 7,
  F32: 8,
  F64: 9,
  STR: 10,
  NULL: 11,
  ARR: 12,
  MAP: 13,
  Q16: 14,
  Q32: 15,
  U64: 16,
  I64: 17,
  BYTES: 18,
} as const;

/** CRC-16-CCITT (poly 0x1021, init 0xFFFF). */
export function crc16Ccitt(data: Uint8Array): number {
  let crc = 0xffff;
  for (const b of data) {
    crc ^= b << 8;
    for (let i = 0; i < 8; i++) {
      crc = (crc & 0x8000) !== 0 ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff;
    }
  }
  return crc;
}

/** 32-bit FNV-1a device/member hash matching `bhms_hash32`. */
export function fnv1a32(text: string): number {
  let h = 0x811c9dc5;
  for (const b of Buffer.from(text, "utf8")) {
    h ^= b;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

export function encodeCobs(src: Uint8Array): Buffer {
  const out: number[] = [];
  let codeIndex = 0;
  out.push(0);
  let code = 1;
  for (const b of src) {
    if (b === 0) {
      out[codeIndex] = code;
      codeIndex = out.length;
      out.push(0);
      code = 1;
    } else {
      out.push(b);
      code += 1;
      if (code === 0xff) {
        out[codeIndex] = code;
        codeIndex = out.length;
        out.push(0);
        code = 1;
      }
    }
  }
  out[codeIndex] = code;
  return Buffer.from(out);
}

export function decodeCobs(src: Uint8Array): Buffer {
  const out: number[] = [];
  let i = 0;
  while (i < src.length) {
    const code = src[i++];
    if (code === 0) throw new RangeError("invalid zero byte in COBS frame");
    for (let j = 1; j < code; j++) {
      if (i >= src.length) throw new RangeError("truncated COBS frame");
      out.push(src[i++]);
    }
    if (code < 0xff && i < src.length) out.push(0);
  }
  return Buffer.from(out);
}

export interface CompactPacket {
  version: number;
  channel: number;
  type: number;
  nodeId?: number;
  payload: Buffer;
}

/** Encode one Compact packet into a zero-terminated COBS frame with CRC-16. */
export function encodeCompactFrame(pkt: CompactPacket): Buffer {
  const ver = pkt.version ?? COMPACT_VERSION_V3;
  const bodyPayload = pkt.channel === COMPACT_CHANNEL_MULTIDROP
    ? Buffer.concat([Buffer.from([pkt.nodeId ?? 0]), pkt.payload])
    : pkt.payload;
  const header = Buffer.allocUnsafe(6);
  header[0] = COMPACT_MAGIC[0];
  header[1] = COMPACT_MAGIC[1];
  header[2] = ver & 0xff;
  header[3] = ((pkt.channel & 0x0f) << 4) | (pkt.type & 0x0f) | (pkt.type & 0xf0); // wait: low byte preserves 0x1A/0x1B cleanly!
  // Byte 2: [ver:4][ch:4], Byte 3: msg_type, Byte 4-5: len(u16 BE) matching bhms_codec.c!
  header[2] = ((ver & 0x0f) << 4) | (pkt.channel & 0x0f);
  header[3] = pkt.type & 0xff;
  header.writeUInt16BE(bodyPayload.length, 4);
  const raw = Buffer.concat([header, bodyPayload]);
  const crc = crc16Ccitt(raw);
  const withCrc = Buffer.concat([raw, Buffer.from([(crc >> 8) & 0xff, crc & 0xff])]);
  return Buffer.concat([encodeCobs(withCrc), Buffer.from([0x00])]);
}

/** Decode a COBS frame (with or without trailing 0x00 delimiter). */
export function decodeCompactFrame(frame: Uint8Array): CompactPacket {
  const trimmed = frame.length > 0 && frame[frame.length - 1] === 0 ? frame.subarray(0, frame.length - 1) : frame;
  const raw = decodeCobs(trimmed);
  if (raw.length < 8) throw new RangeError("compact packet too short");
  if (raw[0] !== COMPACT_MAGIC[0] || raw[1] !== COMPACT_MAGIC[1]) throw new RangeError("bad compact magic");
  const expectCrc = raw.readUInt16BE(raw.length - 2);
  const actualCrc = crc16Ccitt(raw.subarray(0, raw.length - 2));
  if (expectCrc !== actualCrc) throw new RangeError("compact CRC-16 mismatch");
  const ver = (raw[2] >> 4) & 0x0f;
  const channel = raw[2] & 0x0f;
  const type = raw[3];
  const len = raw.readUInt16BE(4);
  if (6 + len + 2 !== raw.length) throw new RangeError("compact payload length mismatch");
  let payload = raw.subarray(6, 6 + len);
  let nodeId: number | undefined;
  if (channel === COMPACT_CHANNEL_MULTIDROP) {
    if (payload.length < 1) throw new RangeError("multi-drop packet missing nodeId");
    nodeId = payload[0];
    payload = payload.subarray(1);
  }
  return { version: ver, channel, type, nodeId, payload };
}

export function encodeCompactValue(val: unknown): Buffer {
  if (val === false) return Buffer.from([COMPACT_TAG.BOOL_FALSE]);
  if (val === true) return Buffer.from([COMPACT_TAG.BOOL_TRUE]);
  if (val === null || val === undefined) return Buffer.from([COMPACT_TAG.NULL]);
  if (typeof val === "bigint") {
    const b = Buffer.allocUnsafe(9);
    if (val >= 0n) {
      b[0] = COMPACT_TAG.U64;
      b.writeBigUInt64BE(val, 1);
    } else {
      b[0] = COMPACT_TAG.I64;
      b.writeBigInt64BE(val, 1);
    }
    return b;
  }
  if (typeof val === "number") {
    if (Number.isInteger(val)) {
      if (val >= -0x80000000 && val <= 0x7fffffff) {
        const b = Buffer.allocUnsafe(5);
        b[0] = COMPACT_TAG.I32;
        b.writeInt32BE(val, 1);
        return b;
      }
      const b = Buffer.allocUnsafe(9);
      b[0] = COMPACT_TAG.I64;
      b.writeBigInt64BE(BigInt(val), 1);
      return b;
    }
    const b = Buffer.allocUnsafe(9);
    b[0] = COMPACT_TAG.F64;
    b.writeDoubleBE(val, 1);
    return b;
  }
  if (Buffer.isBuffer(val) || val instanceof Uint8Array) {
    const hdr = Buffer.allocUnsafe(3);
    hdr[0] = COMPACT_TAG.BYTES;
    hdr.writeUInt16BE(val.length, 1);
    return Buffer.concat([hdr, Buffer.from(val)]);
  }
  if (typeof val === "string") {
    const s = Buffer.from(val, "utf8");
    const hdr = Buffer.allocUnsafe(3);
    hdr[0] = COMPACT_TAG.STR;
    hdr.writeUInt16BE(s.length, 1);
    return Buffer.concat([hdr, s]);
  }
  if (Array.isArray(val)) {
    const parts: Buffer[] = [Buffer.from([COMPACT_TAG.ARR, val.length & 0xff])];
    for (const item of val) parts.push(encodeCompactValue(item));
    return Buffer.concat(parts);
  }
  if (typeof val === "object") {
    const entries = Object.entries(val as Record<string, unknown>);
    const parts: Buffer[] = [Buffer.from([COMPACT_TAG.MAP, entries.length & 0xff])];
    for (const [k, v] of entries) {
      const kb = Buffer.from(k, "utf8");
      parts.push(Buffer.from([kb.length & 0xff]), kb, encodeCompactValue(v));
    }
    return Buffer.concat(parts);
  }
  throw new BhmsError("INVALID_ARGUMENT", `cannot encode compact value of type ${typeof val}`);
}

export function decodeCompactValue(buf: Buffer, offset = 0): { value: unknown; next: number } {
  const tag = buf[offset++];
  switch (tag) {
    case COMPACT_TAG.BOOL_FALSE: return { value: false, next: offset };
    case COMPACT_TAG.BOOL_TRUE: return { value: true, next: offset };
    case COMPACT_TAG.NULL: return { value: null, next: offset };
    case COMPACT_TAG.I8: return { value: buf.readInt8(offset), next: offset + 1 };
    case COMPACT_TAG.U8: return { value: buf.readUInt8(offset), next: offset + 1 };
    case COMPACT_TAG.I16: return { value: buf.readInt16BE(offset), next: offset + 2 };
    case COMPACT_TAG.U16: return { value: buf.readUInt16BE(offset), next: offset + 2 };
    case COMPACT_TAG.I32: return { value: buf.readInt32BE(offset), next: offset + 4 };
    case COMPACT_TAG.U32: return { value: buf.readUInt32BE(offset), next: offset + 4 };
    case COMPACT_TAG.F32: return { value: buf.readFloatBE(offset), next: offset + 4 };
    case COMPACT_TAG.F64: return { value: buf.readDoubleBE(offset), next: offset + 8 };
    case COMPACT_TAG.U64: {
      const v = buf.readBigUInt64BE(offset);
      return { value: v <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(v) : v, next: offset + 8 };
    }
    case COMPACT_TAG.I64: {
      const v = buf.readBigInt64BE(offset);
      return { value: v >= BigInt(Number.MIN_SAFE_INTEGER) && v <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(v) : v, next: offset + 8 };
    }
    case COMPACT_TAG.Q16: {
      const raw = buf.readInt16BE(offset);
      const scale = buf.readInt8(offset + 2);
      return { value: raw * 10 ** scale, next: offset + 3 };
    }
    case COMPACT_TAG.Q32: {
      const raw = buf.readInt32BE(offset);
      const scale = buf.readInt8(offset + 4);
      return { value: raw * 10 ** scale, next: offset + 5 };
    }
    case COMPACT_TAG.STR: {
      const len = buf.readUInt16BE(offset);
      return { value: buf.subarray(offset + 2, offset + 2 + len).toString("utf8"), next: offset + 2 + len };
    }
    case COMPACT_TAG.BYTES: {
      const len = buf.readUInt16BE(offset);
      return { value: Buffer.from(buf.subarray(offset + 2, offset + 2 + len)), next: offset + 2 + len };
    }
    case COMPACT_TAG.ARR: {
      const n = buf[offset++];
      const arr: unknown[] = [];
      let cur = offset;
      for (let i = 0; i < n; i++) {
        const dec = decodeCompactValue(buf, cur);
        arr.push(dec.value);
        cur = dec.next;
      }
      return { value: arr, next: cur };
    }
    case COMPACT_TAG.MAP: {
      const n = buf[offset++];
      const obj: Record<string, unknown> = {};
      let cur = offset;
      for (let i = 0; i < n; i++) {
        const kLen = buf[cur++];
        const k = buf.subarray(cur, cur + kLen).toString("utf8");
        cur += kLen;
        const dec = decodeCompactValue(buf, cur);
        obj[k] = dec.value;
        cur = dec.next;
      }
      return { value: obj, next: cur };
    }
    default:
      throw new RangeError(`unknown compact value tag ${tag}`);
  }
}

export interface CompactHello {
  version: number;
  epoch: number;
  uptimeMs: number;
  capFlags: number;
  deviceIdHash: Buffer;
  nodeId: number;
  flags: number;
  schemaDigestPrefix: Buffer;
}

export function encodeHello(h: CompactHello): Buffer {
  if (h.version === COMPACT_VERSION_V2) {
    const buf = Buffer.allocUnsafe(24);
    buf.writeUInt32BE(h.epoch >>> 0, 0);
    buf.writeUInt32BE(h.uptimeMs >>> 0, 4);
    buf.writeUInt32BE(h.capFlags >>> 0, 8);
    h.deviceIdHash.copy(buf, 12, 0, 8);
    buf.writeUInt32BE(h.flags >>> 0, 20);
    return buf;
  }
  const buf = Buffer.allocUnsafe(26);
  buf.writeUInt32BE(h.epoch >>> 0, 0);
  buf.writeUInt32BE(h.uptimeMs >>> 0, 4);
  buf.writeUInt32BE(h.capFlags >>> 0, 8);
  h.deviceIdHash.copy(buf, 12, 0, 8);
  buf[20] = h.nodeId & 0xff;
  buf[21] = h.flags & 0xff;
  h.schemaDigestPrefix.copy(buf, 22, 0, 4);
  return buf;
}

export function decodeHello(version: number, payload: Buffer): CompactHello {
  if (payload.length < 24) throw new RangeError("HELLO payload too short");
  const epoch = payload.readUInt32BE(0);
  const uptimeMs = payload.readUInt32BE(4);
  const capFlags = payload.readUInt32BE(8);
  const deviceIdHash = Buffer.from(payload.subarray(12, 20));
  if (version >= COMPACT_VERSION_V3 && payload.length >= 26) {
    return {
      version,
      epoch,
      uptimeMs,
      capFlags,
      deviceIdHash,
      nodeId: payload[20],
      flags: payload[21],
      schemaDigestPrefix: Buffer.from(payload.subarray(22, 26)),
    };
  }
  return {
    version,
    epoch,
    uptimeMs,
    capFlags,
    deviceIdHash,
    nodeId: 0,
    flags: payload.readUInt32BE(20),
    schemaDigestPrefix: Buffer.alloc(4),
  };
}

/** Bridge between a BHMS-Compact endpoint stream (UART/RS-485/multi-drop) and BHMS calls. */
export class CompactBridge {
  private reqId = 1;
  private rxBuf: Buffer = Buffer.alloc(0);
  readonly pending = new Map<number, { resolve: (pkt: CompactPacket) => void; reject: (err: Error) => void; timer: NodeJS.Timeout }>();
  lastHello?: CompactHello;
  readonly events: CompactPacket[] = [];

  constructor(
    private readonly tx: (chunk: Buffer) => void,
    readonly options: { nodeId?: number; preferV3?: boolean; timeoutMs?: number } = {},
  ) {}

  feed(chunk: Uint8Array): void {
    this.rxBuf = Buffer.concat([this.rxBuf, Buffer.from(chunk)]);
    for (;;) {
      const zero = this.rxBuf.indexOf(0);
      if (zero < 0) break;
      const frame = this.rxBuf.subarray(0, zero);
      this.rxBuf = this.rxBuf.subarray(zero + 1);
      if (frame.length === 0) continue;
      const pkt = decodeCompactFrame(frame);
      if (pkt.type === COMPACT_MSG.HELLO || pkt.type === COMPACT_MSG.HELLO_ACK) {
        this.lastHello = decodeHello(pkt.version, pkt.payload);
      }
      if (pkt.channel === COMPACT_CHANNEL_EVT && pkt.type === COMPACT_MSG.EVENT) {
        this.events.push(pkt);
        continue;
      }
      if (pkt.payload.length >= 2) {
        const rid = pkt.payload.readUInt16BE(0);
        const waiter = this.pending.get(rid);
        if (waiter) {
          clearTimeout(waiter.timer);
          this.pending.delete(rid);
          waiter.resolve(pkt);
        }
      }
    }
  }

  private sendAndWait(type: number, payload: Buffer, expectedReplyType: number): Promise<CompactPacket> {
    const rid = this.reqId;
    this.reqId = this.reqId >= 0xffff ? 1 : this.reqId + 1;
    const version = this.options.preferV3 !== false ? COMPACT_VERSION_V3 : COMPACT_VERSION_V2;
    const channel = this.options.nodeId !== undefined ? COMPACT_CHANNEL_MULTIDROP : COMPACT_CHANNEL_CMD;
    const frame = encodeCompactFrame({ version, channel, nodeId: this.options.nodeId, type, payload });
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(rid);
        reject(new BhmsError("DEADLINE_EXCEEDED", "compact request timed out"));
      }, this.options.timeoutMs ?? 2000);
      timer.unref();
      this.pending.set(rid, {
        resolve: (pkt) => {
          if (pkt.type !== expectedReplyType) reject(new BhmsError("INTERNAL", `unexpected compact reply type 0x${pkt.type.toString(16)}`));
          else resolve(pkt);
        },
        reject,
        timer,
      });
      this.tx(frame);
    });
  }

  async readProperty(propId: number, challenge?: number): Promise<{ quality: number; ageMs: number; challenge?: number; value: unknown }> {
    if (challenge !== undefined && (!Number.isInteger(challenge) || challenge < 0 || challenge > 0xffffffff)) {
      throw new BhmsError("OUT_OF_RANGE", "Compact read challenge must be an unsigned 32-bit integer", { field: "challenge" });
    }
    const rid = this.reqId;
    const hasChallenge = challenge !== undefined;
    const payload = Buffer.allocUnsafe(hasChallenge ? 11 : 7);
    payload.writeUInt16BE(rid, 0);
    payload.writeUInt32BE(propId >>> 0, 2);
    payload[6] = hasChallenge ? 0x80 : 0x00;
    if (hasChallenge) payload.writeUInt32BE(challenge! >>> 0, 7);
    const reply = await this.sendAndWait(COMPACT_MSG.READ, payload, COMPACT_MSG.VALUE);
    if (reply.payload.length < 8 || ((reply.payload[3] & 0x80) !== 0 && reply.payload.length < 12)) {
      throw new BhmsError("STALE", "truncated Compact property response", { mayHaveActed: true, retry: "never" });
    }
    const quality = reply.payload[2];
    const flags = reply.payload[3];
    const ageMs = reply.payload.readUInt32BE(4);
    let pos = 8;
    let echoedChallenge: number | undefined;
    if ((flags & 0x80) !== 0) {
      echoedChallenge = reply.payload.readUInt32BE(pos);
      pos += 4;
    }
    if (echoedChallenge !== challenge) {
      throw new BhmsError("STALE", "Compact value does not match the read challenge",
        { field: "challenge", mayHaveActed: true, retry: "never" });
    }
    const { value } = decodeCompactValue(reply.payload, pos);
    return { quality, ageMs, ...(echoedChallenge !== undefined ? { challenge: echoedChallenge } : {}), value };
  }

  async invokeAction(actionId: number, fence: number, argVal: unknown): Promise<{ status: number; errCode: number; value: unknown }> {
    const rid = this.reqId;
    const argBuf = encodeCompactValue(argVal);
    const hdr = Buffer.allocUnsafe(10);
    hdr.writeUInt16BE(rid, 0);
    hdr.writeUInt32BE(actionId >>> 0, 2);
    hdr.writeUInt32BE(fence >>> 0, 6);
    const reply = await this.sendAndWait(COMPACT_MSG.ACT, Buffer.concat([hdr, argBuf]), COMPACT_MSG.ACT_RESULT);
    const status = reply.payload[2];
    const errCode = reply.payload[3];
    const { value } = reply.payload.length > 4 ? decodeCompactValue(reply.payload, 4) : { value: null };
    return { status, errCode, value };
  }

  async sendHold(fence: number): Promise<{ status: number }> {
    const rid = this.reqId;
    const payload = Buffer.allocUnsafe(6);
    payload.writeUInt16BE(rid, 0);
    payload.writeUInt32BE(fence >>> 0, 2);
    const reply = await this.sendAndWait(COMPACT_MSG.HOLD, payload, COMPACT_MSG.HOLD_ACK);
    return { status: reply.payload[2] };
  }

  async sendStop(): Promise<{ status: number }> {
    const rid = this.reqId;
    const payload = Buffer.allocUnsafe(2);
    payload.writeUInt16BE(rid, 0);
    const reply = await this.sendAndWait(COMPACT_MSG.STOP, payload, COMPACT_MSG.STOP_ACK);
    return { status: reply.payload[2] };
  }

  close(): void {
    for (const p of this.pending.values()) {
      clearTimeout(p.timer);
      p.reject(new BhmsError("INTERNAL", "compact bridge closed"));
    }
    this.pending.clear();
  }
}

export function schemaDigestPrefix(digestHex: string): Buffer {
  const clean = digestHex.replace(/^sha256:/, "");
  return Buffer.from(clean.slice(0, 8), "hex");
}

export function hashDigest8(name: string): Buffer {
  return createHash("sha256").update(name, "utf8").digest().subarray(0, 8);
}

// ================================================================================================
// Wire-exact BHMS-Compact v2/v3 over HDLC "HM" framing (byte-identical to sdk/c & python compact.py)
// ================================================================================================

export const HM_FLAG = 0x7e;
export const HM_ESCAPE = 0x7d;
export const HM_VERSION = 1;
export const HM_MAX_PAYLOAD = 192;
export const HM_HEADER_SIZE = 20; // >2sBBBBQIH
export const HM_MAX_RAW = HM_HEADER_SIZE + HM_MAX_PAYLOAD + 2;

export const HM_CHANNEL = 1;
export const HM_CHANNEL_MULTIDROP = 2;
export const HM_KIND_CONTROL = 1;
export const HM_KIND_STATUS = 2;
export const HM_KIND_TELEMETRY = 3;

export const HM_MSG = {
  HELLO_REQ: 0x01,
  INVOKE: 0x02,
  CANCEL: 0x03,
  READ: 0x04,
  STOP: 0x05,
  QUERY: 0x06,
  HOLD: 0x07,
  RUN_PERMIT: 0x08,
  GUARDED_INVOKE: 0x09,
  HELLO: 0x81,
  STATUS: 0x82,
  RESULT: 0x83,
  VALUE: 0x84,
  STOP_ACK: 0x85,
  HOLD_ACK: 0x86,
  RUN_CHALLENGE: 0x87,
  GUARD_TRIP: 0x88,
  ERROR: 0xff,
} as const;

export interface HmFrame {
  kind: number;
  channel: number;
  session: bigint;
  sequence: number;
  payload: Buffer;
}

/** Reflected FCS-16 (poly 0x8408), byte-identical to `protocol/serial/frame.c` and `bhms/transport/hm_frame.py`. */
export function hmFcs16(data: Uint8Array): number {
  let crc = 0xffff;
  for (const byte of data) {
    crc ^= byte;
    for (let i = 0; i < 8; i++) {
      crc = (crc & 1) !== 0 ? (crc >>> 1) ^ 0x8408 : crc >>> 1;
    }
  }
  return crc & 0xffff;
}

export function encodeHmFrame(frame: HmFrame): Buffer {
  if (frame.payload.length > HM_MAX_PAYLOAD) {
    throw new RangeError(`HM payload ${frame.payload.length} exceeds ${HM_MAX_PAYLOAD}`);
  }
  const raw = Buffer.allocUnsafe(HM_HEADER_SIZE + frame.payload.length + 2);
  raw[0] = 0x48; // 'H'
  raw[1] = 0x4d; // 'M'
  raw[2] = HM_VERSION;
  raw[3] = frame.kind & 0xff;
  raw[4] = 0; // flags
  raw[5] = frame.channel & 0xff;
  raw.writeBigUInt64BE(BigInt(frame.session), 6);
  raw.writeUInt32BE(frame.sequence >>> 0, 14);
  raw.writeUInt16BE(frame.payload.length, 18);
  frame.payload.copy(raw, HM_HEADER_SIZE);
  const fcs = (hmFcs16(raw.subarray(0, HM_HEADER_SIZE + frame.payload.length)) ^ 0xffff) & 0xffff;
  raw.writeUInt16LE(fcs, HM_HEADER_SIZE + frame.payload.length);

  const out: number[] = [HM_FLAG];
  for (const b of raw) {
    if (b === HM_FLAG || b === HM_ESCAPE) {
      out.push(HM_ESCAPE, b ^ 0x20);
    } else {
      out.push(b);
    }
  }
  out.push(HM_FLAG);
  return Buffer.from(out);
}

export function decodeHmFrameRaw(raw: Buffer): HmFrame {
  if (raw.length < HM_HEADER_SIZE + 2 || raw.length > HM_MAX_RAW) {
    throw new RangeError("Invalid HM frame length");
  }
  if (hmFcs16(raw) !== 0xf0b8) {
    throw new RangeError("Invalid HM FCS-16");
  }
  if (raw[0] !== 0x48 || raw[1] !== 0x4d || raw[2] !== HM_VERSION || raw[4] !== 0) {
    throw new RangeError("Unsupported HM header");
  }
  const kind = raw[3];
  const channel = raw[5];
  const session = raw.readBigUInt64BE(6);
  const sequence = raw.readUInt32BE(14);
  const length = raw.readUInt16BE(18);
  if (length > HM_MAX_PAYLOAD || raw.length !== HM_HEADER_SIZE + length + 2) {
    throw new RangeError("HM payload length mismatch");
  }
  return { kind, channel, session, sequence, payload: Buffer.from(raw.subarray(HM_HEADER_SIZE, HM_HEADER_SIZE + length)) };
}

export class HmFrameDecoder {
  private buf: number[] = [];
  private active = false;
  private escaped = false;
  private discarding = false;

  reset(): void {
    this.buf = [];
    this.active = false;
    this.escaped = false;
    this.discarding = false;
  }

  feedByte(byte: number): { kind: "frame"; frame: HmFrame } | { kind: "error"; reason: string } | undefined {
    if (byte === HM_FLAG) {
      let ev: { kind: "frame"; frame: HmFrame } | { kind: "error"; reason: string } | undefined;
      if (this.active && !this.discarding) {
        if (this.escaped) {
          ev = { kind: "error", reason: "Aborted escape" };
        } else if (this.buf.length > 0) {
          try {
            ev = { kind: "frame", frame: decodeHmFrameRaw(Buffer.from(this.buf)) };
          } catch (e) {
            ev = { kind: "error", reason: e instanceof Error ? e.message : String(e) };
          }
        }
      }
      this.buf = [];
      this.active = true;
      this.escaped = false;
      this.discarding = false;
      return ev;
    }
    if (!this.active || this.discarding) return undefined;
    let b = byte;
    if (this.escaped) {
      b ^= 0x20;
      this.escaped = false;
    } else if (b === HM_ESCAPE) {
      this.escaped = true;
      return undefined;
    }
    if (this.buf.length >= HM_MAX_RAW) {
      this.buf = [];
      this.discarding = true;
      return { kind: "error", reason: "Frame overflow" };
    }
    this.buf.push(b);
    return undefined;
  }

  feed(chunk: Uint8Array): HmFrame[] {
    const out: HmFrame[] = [];
    for (const byte of chunk) {
      const ev = this.feedByte(byte);
      if (ev?.kind === "frame") out.push(ev.frame);
    }
    return out;
  }
}

export interface HmHello {
  version: number;
  flags: number;
  digest8: Buffer;
  epoch: number;
  nonce: number;
  lastHandle: number;
  ring: number;
  maxActive: number;
  maxArgs: number;
  nodeId: number;
  v3Caps: number;
}

export const HM_HELLO_SESSION_TAG = 0x02;
export const HM_V3_SESSION_TAG = 0x10;
export const HM_V3_HOLD = 0x01;
export const HM_V3_HOLD_HANDLE = 0x20;
export const HM_V3_RUN_GUARD = 0x40;
export const HM_GUARD_EXPIRED = 0xfe;
export const HM_HOLD_UNCONFIRMED = 0;
export const HM_HOLD_REPORTED = 1;

/** Expected frame session for this HELLO. Verify its nonce and the received header before using it. */
export function hmHelloSession(hello: HmHello): bigint {
  if (hello.version !== COMPACT_VERSION_V3 || !(hello.v3Caps & HM_V3_SESSION_TAG)) return BigInt(hello.epoch);
  if (!hello.nonce) throw new RangeError("Tagged HELLO needs a nonzero nonce");
  return (BigInt(hello.nonce) << 32n) | BigInt(hello.epoch);
}

export function encodeHmHelloReq(nonce: number, opts: { version?: number; flags?: number } = {}): Buffer {
  const b = Buffer.allocUnsafe(7);
  b[0] = HM_MSG.HELLO_REQ;
  b[1] = opts.version ?? COMPACT_VERSION_V3;
  b[2] = opts.flags ?? 0;
  b.writeUInt32LE(nonce >>> 0, 3);
  return b;
}

export function decodeHmHello(payload: Buffer): HmHello {
  if (payload[0] !== HM_MSG.HELLO ||
      !((payload[1] === COMPACT_VERSION_V2 && payload.length === 24) ||
        (payload[1] === COMPACT_VERSION_V3 && payload.length === 26))) throw new RangeError("Invalid HM HELLO payload");
  const version = payload[1];
  const flags = payload[2];
  const digest8 = Buffer.from(payload.subarray(3, 11));
  const epoch = payload.readUInt32LE(11);
  const nonce = payload.readUInt32LE(15);
  const lastHandle = payload.readUInt16LE(19);
  const ring = payload[21];
  const maxActive = payload[22];
  const maxArgs = payload[23];
  const nodeId = version >= 3 && payload.length >= 26 ? payload[24] : 0;
  const v3Caps = version >= 3 && payload.length >= 26 ? payload[25] : 0;
  return { version, flags, digest8, epoch, nonce, lastHandle, ring, maxActive, maxArgs, nodeId, v3Caps };
}

export function encodeHmRead(request: number, prop: number, opts: { fresh?: boolean; challenge?: number } = {}): Buffer {
  const flags = (opts.fresh ? 0x01 : 0) | (opts.challenge !== undefined ? 0x02 : 0);
  if (opts.challenge !== undefined) {
    const b = Buffer.allocUnsafe(9);
    b[0] = HM_MSG.READ;
    b.writeUInt16LE(request & 0xffff, 1);
    b[3] = prop & 0xff;
    b[4] = flags;
    b.writeUInt32LE(opts.challenge >>> 0, 5);
    return b;
  }
  const b = Buffer.allocUnsafe(5);
  b[0] = HM_MSG.READ;
  b.writeUInt16LE(request & 0xffff, 1);
  b[3] = prop & 0xff;
  b[4] = flags;
  return b;
}

export function decodeHmValue(payload: Buffer): { request: number; prop: number; quality: number; evidence: number; sequence: number; ageMs: number; challenge?: number; raw: Buffer } {
  if (payload.length < 14 || payload[0] !== HM_MSG.VALUE) throw new RangeError("Invalid HM VALUE payload");
  const request = payload.readUInt16LE(1);
  const prop = payload[3];
  const quality = payload[4];
  const evByte = payload[5];
  const hasChallenge = (evByte & 0x80) !== 0;
  const evidence = evByte & 0x7f;
  const sequence = payload.readUInt32LE(6);
  const ageMs = payload.readUInt32LE(10);
  let end = payload.length;
  let challenge: number | undefined;
  if (hasChallenge) {
    if (payload.length < 18) throw new RangeError("Truncated HM VALUE challenge");
    challenge = payload.readUInt32LE(payload.length - 4);
    end = payload.length - 4;
  }
  return { request, prop, quality, evidence, sequence, ageMs, ...(challenge !== undefined ? { challenge } : {}), raw: Buffer.from(payload.subarray(14, end)) };
}

export function encodeHmInvoke(handle: number, action: number, args: Buffer = Buffer.alloc(0), opts: { fence?: number; ttlMs?: number; guarded?: boolean } = {}): Buffer {
  const hdr = Buffer.allocUnsafe(10);
  if (opts.guarded && (!positiveUInt(handle, 65535) || !positiveUInt(opts.fence ?? 0, 0xffffffff)
      || !Number.isInteger(action) || action < 0 || action > 255 || !Number.isInteger(opts.ttlMs ?? 0)
      || (opts.ttlMs ?? 0) < 0 || (opts.ttlMs ?? 0) > 65535)) throw new RangeError("Invalid guarded INVOKE fields");
  hdr[0] = opts.guarded ? HM_MSG.GUARDED_INVOKE : HM_MSG.INVOKE;
  hdr.writeUInt16LE(handle & 0xffff, 1);
  hdr[3] = action & 0xff;
  hdr.writeUInt32LE((opts.fence ?? 0) >>> 0, 4);
  hdr.writeUInt16LE((opts.ttlMs ?? 0) & 0xffff, 8);
  return Buffer.concat([hdr, args]);
}

export function decodeHmResult(payload: Buffer): { handle: number; state: number; evidence: number; fault: number; fields: Buffer } {
  if (payload.length < 6 || payload[0] !== HM_MSG.RESULT) throw new RangeError("Invalid HM RESULT payload");
  return {
    handle: payload.readUInt16LE(1),
    state: payload[3],
    evidence: payload[4],
    fault: payload[5],
    fields: Buffer.from(payload.subarray(6)),
  };
}

export function encodeHmStop(token = 1, reason = 0): Buffer {
  return Buffer.from([HM_MSG.STOP, reason & 0xff, token & 0xff]);
}

export function decodeHmStopAck(payload: Buffer): { outcome: number; evidence: number; canceled: number; token: number } {
  if (payload.length < 5 || payload[0] !== HM_MSG.STOP_ACK) throw new RangeError("Invalid HM STOP_ACK payload");
  return { outcome: payload[1], evidence: payload[2], canceled: payload[3], token: payload[4] };
}

function positiveUInt(value: number, max: number): boolean {
  return Number.isInteger(value) && value > 0 && value <= max;
}

export interface HmRunRound {
  handle: number;
  fence: number;
  round: number;
  durationMs: number;
}

function checkRunRound(r: HmRunRound): void {
  if (!positiveUInt(r.handle, 65535) || !positiveUInt(r.fence, 0xffffffff)
      || !positiveUInt(r.round, 0xffffffff) || !positiveUInt(r.durationMs, 65535)) {
    throw new RangeError("Invalid HM run guard fields");
  }
}

export function decodeHmRunChallenge(payload: Buffer): HmRunRound {
  if (payload.length !== 13 || payload[0] !== HM_MSG.RUN_CHALLENGE) throw new RangeError("Invalid HM RUN_CHALLENGE");
  const r = { handle: payload.readUInt16LE(1), fence: payload.readUInt32LE(3),
              round: payload.readUInt32LE(7), durationMs: payload.readUInt16LE(11) };
  checkRunRound(r);
  return r;
}

export function encodeHmRunPermit(r: HmRunRound): Buffer {
  checkRunRound(r);
  const b = Buffer.allocUnsafe(13);
  b[0] = HM_MSG.RUN_PERMIT;
  b.writeUInt16LE(r.handle, 1);
  b.writeUInt32LE(r.fence, 3);
  b.writeUInt32LE(r.round, 7);
  b.writeUInt16LE(r.durationMs, 11);
  return b;
}

export function decodeHmGuardTrip(payload: Buffer): { handle: number; fence: number; status: number } {
  if (payload.length !== 8 || payload[0] !== HM_MSG.GUARD_TRIP) throw new RangeError("Invalid HM GUARD_TRIP");
  const trip = { handle: payload.readUInt16LE(1), fence: payload.readUInt32LE(3), status: payload[7] };
  if (!trip.handle || !trip.fence || trip.status > 1) throw new RangeError("Invalid HM GUARD_TRIP fields");
  return trip;
}

export function encodeHmHold(resourceMask: number, fence: number, handle?: number): Buffer {
  if (!Number.isInteger(fence) || fence < 0 || fence > 0xffffffff) throw new RangeError("HOLD fence must fit u32");
  if (handle === undefined) {
    if (!Number.isInteger(resourceMask) || resourceMask < 1 || resourceMask > 255) throw new RangeError("HOLD needs a nonzero byte mask");
  } else if (!Number.isInteger(handle) || handle < 1 || handle > 65535 || resourceMask !== 0) {
    throw new RangeError("Scoped HOLD needs a nonzero u16 handle and mask zero");
  }
  const b = Buffer.allocUnsafe(handle === undefined ? 6 : 8);
  b[0] = HM_MSG.HOLD;
  b[1] = resourceMask;
  b.writeUInt32LE(fence, 2);
  if (handle !== undefined) b.writeUInt16LE(handle, 6);
  return b;
}

export function decodeHmHoldAck(payload: Buffer): { resourceMask: number; status: number; handle?: number } {
  if ((payload.length !== 3 && payload.length !== 5) || payload[0] !== HM_MSG.HOLD_ACK) throw new RangeError("Invalid HM HOLD_ACK payload");
  const ack = { resourceMask: payload[1], status: payload[2] };
  if (payload.length === 3) return ack;
  const handle = payload.readUInt16LE(3);
  if (!handle || !ack.resourceMask) throw new RangeError("Invalid scoped HOLD_ACK");
  return { ...ack, handle };
}

export function encodeCompactBytes(data: Buffer): Buffer {
  if (data.length > 255) throw new RangeError("BHMS_BYTES field length exceeds 255");
  return Buffer.concat([Buffer.from([data.length]), data]);
}

export function decodeCompactBytes(buf: Buffer, offset = 0): { data: Buffer; next: number } {
  const len = buf[offset];
  if (offset + 1 + len > buf.length) throw new RangeError("Truncated BHMS_BYTES field");
  return { data: Buffer.from(buf.subarray(offset + 1, offset + 1 + len)), next: offset + 1 + len };
}
