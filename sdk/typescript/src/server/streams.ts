/**
 * BHMS v0.3 binary blobs, zero-copy/low-copy streams, WebSocket binary framing, and HTTP-octet sideband.
 */
import { createHash, randomUUID } from "node:crypto";
import { createServer as createHttpServer, type IncomingMessage, type ServerResponse, type Server } from "node:http";
import { createServer as createHttpsServer } from "node:https";
import { BhmsError } from "../errors.js";
import type { Session } from "../jsonrpc/session.js";
import type { BlobDescriptor, StreamDescriptor, StreamFrame, StreamStats } from "../generated/types.js";
import type { Principal } from "./authority.js";
import { iso, mono } from "./time.js";

export type DeliveryMode = "inline-base64" | "blob-ref" | "ws-binary" | "http-octet" | "unix-shm";
export type DropPolicy = "drop-oldest" | "drop-newest" | "block-producer";
export type StreamDirection = "source" | "sink" | "duplex";

export type SinkConsumer = (frame: StreamFrame, raw: Buffer) => Promise<void> | void;
export type SinkStopHook = (deviceId: string, sinkName: string) => Promise<void> | void;

interface StoredBlob {
  desc: BlobDescriptor;
  data: Buffer;
  expiresAtMono?: number;
  lastAccessMono: number;
  creator?: string;
}

export class BlobStore {
  readonly maxBytes: number;
  readonly defaultTtlMs: number;
  private readonly blobs = new Map<string, StoredBlob>();
  private totalBytes = 0;

  constructor(options: { maxBytes?: number; defaultTtlMs?: number } = {}) {
    this.maxBytes = options.maxBytes ?? 16 * 1024 * 1024;
    this.defaultTtlMs = options.defaultTtlMs ?? 300_000;
  }

  get capability(): { maxBytes: number; defaultTtlMs: number } {
    return { maxBytes: this.maxBytes, defaultTtlMs: this.defaultTtlMs };
  }

  prune(): void {
    const now = mono();
    for (const [id, entry] of this.blobs) {
      if (entry.expiresAtMono !== undefined && now >= entry.expiresAtMono) {
        this.blobs.delete(id);
        this.totalBytes -= entry.data.length;
      }
    }
  }

  write(data: Buffer, mediaType = "application/octet-stream", ttlMs?: number, creator?: string): BlobDescriptor {
    this.prune();
    if (data.length > this.maxBytes) {
      throw new BhmsError("OUT_OF_RANGE", `blob size ${data.length} exceeds maxBytes ${this.maxBytes}`, {
        field: "dataBase64", bound: { maximum: this.maxBytes }, hint: `keep blobs at most ${this.maxBytes} bytes`,
      });
    }
    const effectiveTtl = ttlMs ?? this.defaultTtlMs;
    if (effectiveTtl !== undefined && (!Number.isFinite(effectiveTtl) || effectiveTtl <= 0)) {
      throw new BhmsError("INVALID_ARGUMENT", "ttlMs must be positive", { field: "ttlMs" });
    }
    // Evict oldest blobs first if adding exceeds budget.
    while (this.totalBytes + data.length > this.maxBytes && this.blobs.size > 0) {
      let oldestId: string | undefined;
      let oldestAt = Number.POSITIVE_INFINITY;
      for (const [id, entry] of this.blobs) {
        if (entry.lastAccessMono < oldestAt) {
          oldestAt = entry.lastAccessMono;
          oldestId = id;
        }
      }
      if (!oldestId) break;
      const evicted = this.blobs.get(oldestId)!;
      this.blobs.delete(oldestId);
      this.totalBytes -= evicted.data.length;
    }
    const blobId = `blob-${randomUUID().replace(/-/g, "").slice(0, 16)}`;
    const nowMs = Date.now();
    const nowMono = mono();
    const digest = "sha256:" + createHash("sha256").update(data).digest("hex");
    const desc: BlobDescriptor = {
      blobId,
      mediaType,
      byteLength: data.length,
      digest,
      createdAt: iso(nowMs),
      ...(effectiveTtl > 0 ? { expiresAt: iso(nowMs + effectiveTtl) } : {}),
    };
    this.blobs.set(blobId, {
      desc,
      data: Buffer.from(data),
      expiresAtMono: effectiveTtl > 0 ? nowMono + effectiveTtl : undefined,
      lastAccessMono: nowMono,
      creator,
    });
    this.totalBytes += data.length;
    return desc;
  }

  read(blobId: string, offset?: number, length?: number): { blob: BlobDescriptor; data: Buffer } {
    this.prune();
    const entry = this.blobs.get(blobId);
    if (!entry) {
      throw new BhmsError("INVALID_ARGUMENT", `unknown or expired blob ${JSON.stringify(blobId)}`, {
        field: "blobId", hint: "write the blob again before reading",
      });
    }
    entry.lastAccessMono = mono();
    const start = Math.max(0, offset ?? 0);
    if (start > entry.data.length) {
      throw new BhmsError("OUT_OF_RANGE", `offset ${start} exceeds blob byteLength ${entry.data.length}`, { field: "offset" });
    }
    const end = length !== undefined ? Math.min(entry.data.length, start + Math.max(0, length)) : entry.data.length;
    return { blob: entry.desc, data: entry.data.subarray(start, end) };
  }

  delete(blobId: string, opts?: { principalId?: string; isAdmin?: boolean }): boolean {
    const entry = this.blobs.get(blobId);
    if (!entry) return false;
    if (opts && !opts.isAdmin && entry.creator !== undefined && entry.creator !== opts.principalId) {
      throw new BhmsError("UNAUTHORIZED", `blob ${blobId} belongs to another principal`, {
        field: "blobId", hint: "only the blob creator or an admin principal may delete it (BHMS-STR-004)",
      });
    }
    this.blobs.delete(blobId);
    this.totalBytes -= entry.data.length;
    return true;
  }
}

/** §16 ws-binary. The v2 flag byte precedes the stream ID length. */
export function encodeWsBinaryFrame(streamId: string, sequence: bigint | number, mediaType: string,
                                    payload: Buffer, ptsNs?: bigint | number, flags = 0): Buffer {
  const sid = Buffer.from(streamId, "utf8"), mime = Buffer.from(mediaType, "utf8");
  if (!sid.length || !mime.length) throw new RangeError("ws-binary streamId and mediaType are required");
  if (!Number.isInteger(flags) || flags < 0 || flags > 255) throw new RangeError("invalid ws-binary flags");
  const u64 = (n: bigint | number) => {
    if (typeof n === "number" && !Number.isSafeInteger(n)) throw new RangeError("use a bigint for this value");
    return BigInt(n);
  };
  const v2 = ptsNs !== undefined || flags !== 0;
  const header = Buffer.alloc(v2 ? 22 : 13);
  header[0] = v2 ? 2 : 1;
  if (v2) header[1] = flags;
  header.writeUInt16BE(sid.length, v2 ? 2 : 1);
  header.writeBigUInt64BE(u64(sequence), v2 ? 4 : 3);
  if (v2) header.writeBigUInt64BE(u64(ptsNs ?? 0), 12);
  header.writeUInt16BE(mime.length, header.length - 2);
  return Buffer.concat([header, sid, mime, payload]);
}

interface BinaryFrame<T> {
  streamId: string;
  sequence: T;
  mediaType: string;
  payload: Buffer;
  ptsNs?: T;
  flags?: number;
}

/** Lossless decoder for long-running sources and clocks that exceed JavaScript's safe number range. */
export function decodeWsBinaryFrameExact(frame: Buffer): BinaryFrame<bigint> {
  if (frame.length < 13) throw new RangeError("ws-binary frame too short");
  const ver = frame[0];
  if (ver !== 1 && ver !== 2) throw new RangeError("unsupported ws-binary frame version");
  const header = ver === 2 ? 22 : 13;
  if (frame.length < header) throw new RangeError("ws-binary v2 frame too short");
  const sidLen = frame.readUInt16BE(ver === 2 ? 2 : 1);
  const mimeLen = frame.readUInt16BE(header - 2);
  const end = header + sidLen + mimeLen;
  if (!sidLen || !mimeLen || end > frame.length) throw new RangeError("invalid ws-binary string lengths");
  const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  return {
    streamId: utf8.decode(frame.subarray(header, header + sidLen)),
    sequence: frame.readBigUInt64BE(ver === 2 ? 4 : 3),
    mediaType: utf8.decode(frame.subarray(header + sidLen, end)),
    payload: frame.subarray(end),
    ...(ver === 2 ? { ptsNs: frame.readBigUInt64BE(12), flags: frame[1] } : {}),
  };
}

export function decodeWsBinaryFrame(frame: Buffer): BinaryFrame<number> {
  const { sequence, ptsNs, ...rest } = decodeWsBinaryFrameExact(frame);
  if (sequence > Number.MAX_SAFE_INTEGER || (ptsNs !== undefined && ptsNs > Number.MAX_SAFE_INTEGER)) {
    throw new RangeError("use decodeWsBinaryFrameExact for 64-bit timestamps or sequence numbers");
  }
  return { ...rest, sequence: Number(sequence), ...(ptsNs === undefined ? {} : { ptsNs: Number(ptsNs) }) };
}

interface BufferedFrame {
  frame: StreamFrame;
  raw: Buffer;
}

interface StreamRecord {
  owner?: string;
  leaseId?: string;
  desc: StreamDescriptor & { direction?: StreamDirection };
  direction: StreamDirection;
  sequence: number;
  produced: number;
  delivered: number;
  dropped: number;
  closed: boolean;
  buffer: BufferedFrame[];
  waiters: Array<() => void>;
  spaceWaiters: Array<() => void>;
  onFrame?: (frame: StreamFrame, raw: Buffer) => void;
  boundSession?: Session;
}

interface StreamPipeRecord {
  owner?: string;
  pipeId: string;
  sourceStreamId: string;
  sinkStreamId: string;
  sourceDevice: string;
  sinkDevice: string;
  framesPiped: number;
  bytesPiped: number;
  closed: boolean;
}

type AdmitLease = (principal: Principal, deviceId: string, source: string, leaseId?: string) => void;

export class StreamManager {
  readonly maxConcurrent: number;
  readonly transports: DeliveryMode[];
  private readonly streams = new Map<string, StreamRecord>();
  private readonly sinks = new Map<string, { consumer: SinkConsumer; onStop?: SinkStopHook }>();
  private readonly pipes = new Map<string, StreamPipeRecord>();
  private readonly closedStreams: string[] = [];
  private readonly admitLease?: AdmitLease;

  constructor(private readonly blobs: BlobStore, options: { maxConcurrent?: number; transports?: DeliveryMode[]; admitLease?: AdmitLease } = {}) {
    this.admitLease = options.admitLease;
    this.maxConcurrent = options.maxConcurrent ?? 32;
    this.transports = options.transports ?? [
      "inline-base64",
      "blob-ref",
      "ws-binary",
      "http-octet",
    ];
  }

  get capability(): { maxConcurrent: number; transports: DeliveryMode[] } {
    return { maxConcurrent: this.maxConcurrent, transports: [...this.transports] };
  }

  registerSink(deviceId: string, sinkName: string, consumer: SinkConsumer, onStop?: SinkStopHook): void {
    this.sinks.set(`${deviceId}\0${sinkName}`, { consumer, onStop });
  }

  open(params: {
    deviceId: string;
    source: string;
    delivery?: DeliveryMode;
    maxBuffered?: number;
    dropPolicy?: DropPolicy;
    mimeType?: string;
    direction?: StreamDirection;
    leaseId?: string;
    owner?: string;
  }, onFrame?: (frame: StreamFrame, raw: Buffer) => void, boundSession?: Session): StreamDescriptor {
    const active = [...this.streams.values()].filter((s) => !s.closed).length;
    if (active >= this.maxConcurrent) {
      throw new BhmsError("BUSY", `maximum concurrent streams (${this.maxConcurrent}) reached`, {
        hint: "close an idle stream with streams/close before opening another",
      });
    }
    const delivery = params.delivery ?? "inline-base64";
    if (delivery === "unix-shm" && !this.transports.includes(delivery)) {
      throw new BhmsError("UNSUPPORTED", "this connection cannot transfer a shared memory descriptor",
        { field: "delivery", hint: "use inline-base64 or blob-ref" });
    }
    if (!this.transports.includes(delivery)) {
      throw new BhmsError("INVALID_ARGUMENT", `stream delivery ${JSON.stringify(delivery)} is not supported`, {
        field: "delivery", bound: [...this.transports],
      });
    }
    const dropPolicy = params.dropPolicy ?? "drop-oldest";
    const maxBuffered = Math.max(1, Math.min(4096, params.maxBuffered ?? 8));
    const direction: StreamDirection = params.direction ?? "source";
    const streamId = `str-${randomUUID().replace(/-/g, "").slice(0, 14)}`;
    const desc: StreamDescriptor & { direction?: StreamDirection } = {
      streamId,
      deviceId: params.deviceId,
      source: params.source,
      delivery,
      dropPolicy,
      maxBuffered,
      ...(params.mimeType ? { mediaType: params.mimeType } : {}),
      ...(direction !== "source" ? { direction } : {}),
    };
    this.streams.set(streamId, {
      desc,
      owner: params.owner,
      leaseId: params.leaseId,
      direction,
      sequence: 0,
      produced: 0,
      delivered: 0,
      dropped: 0,
      closed: false,
      buffer: [],
      waiters: [],
      spaceWaiters: [],
      onFrame, boundSession,
    });
    return desc;
  }

  private buildFrame(rec: StreamRecord, data: Buffer, opts: { mediaType?: string; width?: number; height?: number; metadata?: Record<string, unknown>; ptsNs?: number }): StreamFrame {
    const seq = ++rec.sequence;
    const mediaType = opts.mediaType ?? rec.desc.mediaType ?? "application/octet-stream";
    const digest = "sha256:" + createHash("sha256").update(data).digest("hex");
    const frame: StreamFrame & { ptsNs?: number } = {
      streamId: rec.desc.streamId,
      deviceId: rec.desc.deviceId,
      source: rec.desc.source,
      sequence: seq,
      acquiredAt: iso(Date.now()),
      mediaType,
      byteLength: data.length,
      digest,
      delivery: rec.desc.delivery,
    };
    if (opts.width !== undefined) frame.width = opts.width;
    if (opts.height !== undefined) frame.height = opts.height;
    if (opts.metadata !== undefined) frame.metadata = opts.metadata;
    if (opts.ptsNs !== undefined) frame.ptsNs = opts.ptsNs;
    if (rec.desc.delivery === "inline-base64") {
      frame.dataBase64 = data.toString("base64");
    } else if (rec.desc.delivery === "blob-ref") {
      frame.blobId = this.blobs.write(data, mediaType).blobId;
    }
    return frame;
  }

  requireOwner(id: string, principal: string, pipe = false): void {
    const owner = (pipe ? this.pipes : this.streams).get(id)?.owner;
    if (owner !== undefined && principal !== owner) {
      throw new BhmsError("UNAUTHORIZED", (pipe ? "pipe" : "stream") + " belongs to another principal");
    }
  }

  admitSink(id: string, principal: Principal): void {
    this.requireOwner(id, principal.id);
    const { deviceId, source, leaseId } = this.target(id);
    if (!principal.canRead || !(principal.has("streams:write") || principal.canInvoke(deviceId, source, []))) {
      throw new BhmsError("UNAUTHORIZED", "streams/push needs read and write permission on this sink");
    }
    if (leaseId && !this.admitLease) throw new BhmsError("UNAUTHORIZED", "cannot verify the stream lease");
    this.admitLease?.(principal, deviceId, source, leaseId);
  }

  target(id: string): { deviceId: string; source: string; leaseId?: string } {
    const rec = this.requireStream(id);
    return { deviceId: rec.desc.deviceId, source: rec.desc.source, leaseId: rec.leaseId };
  }

  onLeaseEnded(leaseId: string): void {
    for (const pipe of this.pipes.values()) {
      if (!pipe.closed && this.streams.get(pipe.sinkStreamId)?.leaseId === leaseId) this.closePipe(pipe.pipeId);
    }
    for (const rec of this.streams.values()) {
      if (!rec.closed && rec.leaseId === leaseId) this.close(rec.desc.streamId);
    }
  }

  async pushSink(
    streamId: string,
    data: Buffer,
    opts: { eos?: boolean; mediaType?: string; width?: number; height?: number; metadata?: Record<string, unknown>; ptsNs?: number } = {},
  ): Promise<{ frame: StreamFrame; creditsRemaining: number }> {
    const rec = this.requireStream(streamId);
    if (rec.closed) throw new BhmsError("INVALID_ARGUMENT", `stream ${streamId} is closed`, { field: "streamId" });
    if (rec.direction !== "sink" && rec.direction !== "duplex") {
      throw new BhmsError("INVALID_ARGUMENT", `stream ${streamId} has direction=${rec.direction}; cannot push`, { field: "streamId" });
    }
    rec.produced += 1;
    const frame = this.buildFrame(rec, data, opts);
    if (opts.eos) frame.eos = true;
    const sink = this.sinks.get(`${rec.desc.deviceId}\0${rec.desc.source}`);
    if (sink) {
      await sink.consumer(frame, data);
      rec.delivered += 1;
    } else {
      rec.buffer.push({ frame, raw: Buffer.from(data) });
      while (rec.buffer.length > rec.desc.maxBuffered) { rec.buffer.shift(); rec.dropped += 1; }
      while (rec.waiters.length > 0) rec.waiters.shift()!();
    }
    if (opts.eos) this.finish(streamId, true, true);
    return { frame, creditsRemaining: Math.max(0, rec.desc.maxBuffered - rec.buffer.length) };
  }

  /** Directly pipe frames from a source stream into a sink stream (`streams/pipe`, v0.4). */
  pipe(sourceDevice: string, sourceName: string, sinkDevice: string, sinkName: string, opts: { maxBuffered?: number; leaseId?: string; owner?: string } = {}): Record<string, unknown> {
    const pipeId = `pipe-${randomUUID().replace(/-/g, "").slice(0, 12)}`;
    if ([...this.streams.values()].filter((s) => !s.closed).length + 2 > this.maxConcurrent) {
      throw new BhmsError("BUSY", "a stream pipe requires two available streams");
    }
    const sinkDesc = this.open({ deviceId: sinkDevice, leaseId: opts.leaseId, owner: opts.owner, source: sinkName, direction: "sink", delivery: "inline-base64", maxBuffered: opts.maxBuffered ?? 8 });
    const recPipe: StreamPipeRecord = {
      owner: opts.owner,
      pipeId,
      sourceStreamId: "",
      sinkStreamId: sinkDesc.streamId,
      sourceDevice,
      sinkDevice,
      framesPiped: 0,
      bytesPiped: 0,
      closed: false,
    };
    const srcDesc = this.open(
      { deviceId: sourceDevice, owner: opts.owner, source: sourceName, direction: "source", delivery: "ws-binary", maxBuffered: opts.maxBuffered ?? 8 },
      (frame, raw) => {
        if (recPipe.closed) return;
        recPipe.framesPiped += 1;
        recPipe.bytesPiped += raw.length;
        void this.pushSink(sinkDesc.streamId, raw, { mediaType: frame.mediaType, width: frame.width, height: frame.height, metadata: frame.metadata }).catch(() => undefined);
      },
    );
    recPipe.sourceStreamId = srcDesc.streamId;
    this.pipes.set(pipeId, recPipe);
    return {
      pipeId,
      sourceStreamId: srcDesc.streamId,
      sinkStreamId: sinkDesc.streamId,
      source: { deviceId: sourceDevice, stream: sourceName },
      sink: { deviceId: sinkDevice, stream: sinkName },
    };
  }

  closePipe(pipeId: string, notify = true): boolean {
    const p = this.pipes.get(pipeId);
    if (!p || p.closed) return false;
    p.closed = true;
    this.pipes.delete(pipeId);
    this.close(p.sourceStreamId);
    this.close(p.sinkStreamId, notify);
    return true;
  }

  /** Stop/blank all active streams, pipes, and registered sinks touching `deviceId` (called by `stop`!). */
  async stopDevice(deviceId: string): Promise<void> {
    for (const p of this.pipes.values()) {
      if (!p.closed && (p.sourceDevice === deviceId || p.sinkDevice === deviceId)) this.closePipe(p.pipeId, p.sinkDevice !== deviceId);
    }
    for (const rec of this.streams.values()) {
      if (!rec.closed && rec.desc.deviceId === deviceId) this.close(rec.desc.streamId, false);
    }
    const pending: Promise<void>[] = [];
    for (const [key, sink] of this.sinks) {
      if (key.startsWith(`${deviceId}\0`) && sink.onStop) {
        const sinkName = key.slice(deviceId.length + 1);
        const stop = sink.onStop;
        pending.push(Promise.resolve().then(() => stop(deviceId, sinkName)));
      }
    }
    await Promise.allSettled(pending);
  }

  /** Push one frame synchronously to all active streams matching `(deviceId, source)`. Returns count delivered/buffered. */
  push(deviceId: string, source: string, data: Buffer, opts: { mediaType?: string; width?: number; height?: number; metadata?: Record<string, unknown>; ptsNs?: number } = {}): number {
    let pushed = 0;
    for (const rec of this.streams.values()) {
      if (rec.closed || rec.desc.deviceId !== deviceId || rec.desc.source !== source) continue;
      pushed += this.enqueue(rec, data, opts) ? 1 : 0;
    }
    return pushed;
  }

  /** Push one frame asynchronously, honouring `block-producer` when configured on matching streams. */
  async pushWait(deviceId: string, source: string, data: Buffer, opts: { mediaType?: string; width?: number; height?: number; metadata?: Record<string, unknown>; ptsNs?: number } = {}): Promise<number> {
    let pushed = 0;
    for (const rec of this.streams.values()) {
      if (rec.closed || rec.desc.deviceId !== deviceId || rec.desc.source !== source) continue;
      if (rec.desc.dropPolicy === "block-producer") {
        while (!rec.closed && rec.buffer.length >= rec.desc.maxBuffered) {
          await new Promise<void>((resolve) => rec.spaceWaiters.push(resolve));
        }
        if (rec.closed) continue;
      }
      pushed += this.enqueue(rec, data, opts) ? 1 : 0;
    }
    return pushed;
  }

  private enqueue(rec: StreamRecord, data: Buffer, opts: { mediaType?: string; width?: number; height?: number; metadata?: Record<string, unknown>; ptsNs?: number }): boolean {
    rec.produced += 1;
    if (rec.buffer.length >= rec.desc.maxBuffered) {
      if (rec.desc.dropPolicy === "drop-oldest") {
        rec.buffer.shift();
        rec.dropped += 1;
      } else {
        rec.dropped += 1;
        return false;
      }
    }
    const frame = this.buildFrame(rec, data, opts);
    rec.buffer.push({ frame, raw: Buffer.from(data) });
    if (rec.onFrame) rec.onFrame(frame, data);
    while (rec.waiters.length > 0) rec.waiters.shift()!();
    return true;
  }

  private requireStream(streamId: string): StreamRecord {
    const rec = this.streams.get(streamId);
    if (!rec) {
      throw new BhmsError("INVALID_ARGUMENT", `unknown stream ${JSON.stringify(streamId)}`, {
        field: "streamId", hint: "open a stream with streams/open first",
      });
    }
    return rec;
  }

  async pull(streamId: string, maxFrames = 8, timeoutMs = 1000): Promise<{ frames: StreamFrame[]; dropped: number; closed: boolean }> {
    const items = await this.pullRaw(streamId, maxFrames, timeoutMs);
    const rec = this.requireStream(streamId);
    return { frames: items.map((i) => i.frame), dropped: rec.dropped, closed: rec.closed };
  }

  async pullRaw(streamId: string, maxFrames = 8, timeoutMs = 1000): Promise<BufferedFrame[]> {
    const rec = this.requireStream(streamId);
    if (rec.buffer.length === 0 && !rec.closed && timeoutMs > 0) {
      await new Promise<void>((resolve) => {
        const timer = setTimeout(() => {
          const i = rec.waiters.indexOf(done);
          if (i >= 0) rec.waiters.splice(i, 1);
          resolve();
        }, timeoutMs);
        timer.unref();
        function done(): void {
          clearTimeout(timer);
          resolve();
        }
        rec.waiters.push(done);
      });
    }
    const count = Math.max(1, maxFrames);
    const out = rec.buffer.splice(0, count);
    rec.delivered += out.length;
    while (rec.buffer.length < rec.desc.maxBuffered && rec.spaceWaiters.length > 0) {
      rec.spaceWaiters.shift()!();
    }
    return out;
  }

  stats(streamId: string): StreamStats {
    const rec = this.requireStream(streamId);
    return {
      produced: rec.produced,
      delivered: rec.delivered,
      dropped: rec.dropped,
      buffered: rec.buffer.length,
      closed: rec.closed,
    };
  }

  close(streamId: string, notify = true): boolean {
    return this.finish(streamId, notify, false);
  }

  private finish(streamId: string, notify: boolean, eos: boolean): boolean {
    const rec = this.streams.get(streamId);
    if (!rec) return false;
    if (!eos) rec.buffer.length = 0;
    if (rec.closed) return false;
    rec.closed = true;
    // Keep recent stats, without retaining camera frames or evicting an active stream.
    this.closedStreams.push(streamId);
    if (this.closedStreams.length > 64) this.streams.delete(this.closedStreams.shift()!);
    rec.onFrame = undefined;
    rec.boundSession = undefined;
    if (notify && rec.direction !== "source") {
      const { deviceId, source } = rec.desc;
      const sink = this.sinks.get(deviceId + "\0" + source);
      if (sink?.onStop) void Promise.resolve().then(() => sink.onStop!(deviceId, source)).catch(() => undefined);
    }
    while (rec.waiters.length > 0) rec.waiters.shift()!();
    while (rec.spaceWaiters.length > 0) rec.spaceWaiters.shift()!();
    return true;
  }

  closeSession(session: Session): void {
    for (const [id, rec] of this.streams) if (rec.boundSession === session) this.close(id);
  }

  closeAll(): void {
    for (const id of this.pipes.keys()) this.closePipe(id);
    for (const id of this.streams.keys()) this.close(id);
  }
}

export interface OctetListener {
  address: string;
  server: Server;
  close(): Promise<void>;
}

const OCTET_LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);
const MAX_OCTET_PULL_TIMEOUT_MS = 30_000;

function extractOctetHost(header: string | undefined): string {
  if (!header) return "";
  const h = header.trim().toLowerCase();
  if (!h) return "";
  if (h.startsWith("[")) {
    const end = h.indexOf("]");
    return end > 0 ? h.slice(0, end + 1) : "";
  }
  const first = h.indexOf(":");
  if (first >= 0 && first === h.lastIndexOf(":")) return h.slice(0, first);
  return h;
}

function assertOctetCredentialUrl(baseUrl: string, token: string | undefined): void {
  if (!token) return;
  const parsed = new URL(baseUrl);
  if (parsed.protocol === "http:") {
    const host = parsed.hostname.replace(/^\[|\]$/g, "").toLowerCase();
    if (!OCTET_LOOPBACK_HOSTS.has(host)) {
      throw new RangeError("credentials require TLS or a local transport (BHMS-SEC-007)");
    }
  }
}

/** Serve HTTP/HTTPS binary octet sideband endpoints (`/blobs`, `/blobs/:id`, `/streams/:id`). */
export async function serveHttpOctet(
  host: string,
  port: number,
  blobs: BlobStore,
  streams: StreamManager,
  options: {
    authenticate?: (token: string | undefined) => boolean;
    authenticatePrincipal?: (token: string | undefined) => Principal | undefined;
    tls?: { cert: string | Buffer; key: string | Buffer; ca?: string | Buffer; requestCert?: boolean; rejectUnauthorized?: boolean };
  } = {},
): Promise<OctetListener> {
  const isLoop = OCTET_LOOPBACK_HOSTS.has(host);
  if (!isLoop && !options.authenticate && !options.authenticatePrincipal) {
    throw new RangeError("non-loopback http-octet server requires authenticate callback");
  }
  if (!isLoop && !options.tls) throw new RangeError("non-loopback http-octet requires TLS");
  const handle = async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const rawHost = extractOctetHost(req.headers.host);
    if (isLoop && (!rawHost || !OCTET_LOOPBACK_HOSTS.has(rawHost))) {
      res.writeHead(421, { "Content-Type": "text/plain" });
      res.end("DNS rebinding host rejected");
      return;
    }
    const auth = req.headers.authorization;
    const token = auth && auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() || undefined : undefined;
    const principal = options.authenticatePrincipal?.(token);
    if ((options.authenticatePrincipal && !principal) || (options.authenticate && !options.authenticate(token))) {
      res.writeHead(401, { "Content-Type": "text/plain", "WWW-Authenticate": "Bearer" });
      res.end("unauthorized");
      return;
    }
    if (principal && req.method === "GET" && !principal.canRead) {
      throw new BhmsError("UNAUTHORIZED", "reading media requires read scope");
    }
    const url = new URL(req.url ?? "/", "http://localhost");
    const parts = url.pathname.split("/").filter(Boolean);
    if (req.method === "PUT" && parts.length === 1 && parts[0] === "blobs") {
      if (principal && !principal.has("blobs:write") && !principal.scopes.some(s => s.startsWith("invoke:"))) {
        throw new BhmsError("UNAUTHORIZED", "uploading blobs requires blobs:write or invoke");
      }
      const chunks: Buffer[] = [];
      let total = 0;
      for await (const chunk of req) {
        const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
        total += buf.length;
        if (total > blobs.maxBytes) {
          res.writeHead(413, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: { bhmsCode: "OUT_OF_RANGE", message: "blob too large" } }));
          return;
        }
        chunks.push(buf);
      }
      const mediaType = (req.headers["content-type"] ?? "application/octet-stream").split(";")[0].trim();
      const ttlHdr = req.headers["bhms-ttl-ms"];
      const ttl = typeof ttlHdr === "string" && /^\d+$/.test(ttlHdr) ? Number(ttlHdr) : undefined;
      try {
        const blob = blobs.write(Buffer.concat(chunks), mediaType, ttl, principal?.id);
        res.writeHead(201, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ blob }));
      } catch (e) {
        res.writeHead(400, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: e instanceof BhmsError ? e.toOperationError() : { bhmsCode: "INVALID_ARGUMENT", message: String(e) } }));
      }
      return;
    }
    if (parts.length === 2 && parts[0] === "blobs") {
      const blobId = decodeURIComponent(parts[1]);
      if (req.method === "GET") {
        const offset = url.searchParams.has("offset") ? Number(url.searchParams.get("offset")) : undefined;
        const length = url.searchParams.has("length") ? Number(url.searchParams.get("length")) : undefined;
        try {
          const { blob, data } = blobs.read(blobId, offset, length);
          res.writeHead(200, {
            "Content-Type": blob.mediaType,
            "Content-Length": String(data.length),
            "BHMS-Blob-Id": blob.blobId,
            "BHMS-Blob-Digest": blob.digest,
          });
          res.end(data);
        } catch (e) {
          res.writeHead(404, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: e instanceof BhmsError ? e.toOperationError() : { bhmsCode: "INVALID_ARGUMENT", message: String(e) } }));
        }
        return;
      }
      if (req.method === "DELETE") {
        const deleted = blobs.delete(blobId, principal && { principalId: principal.id, isAdmin: principal.admin });
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ deleted }));
        return;
      }
    }
    if (req.method === "POST" && parts.length === 2 && parts[0] === "streams") {
      const streamId = decodeURIComponent(parts[1]);
      if (principal) streams.admitSink(streamId, principal);
      const chunks: Buffer[] = [];
      let total = 0;
      for await (const chunk of req) {
        const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
        total += buf.length;
        if (total > blobs.maxBytes) {
          res.writeHead(413, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: { bhmsCode: "OUT_OF_RANGE", message: "frame too large" } }));
          return;
        }
        chunks.push(buf);
      }
      const mediaType = (req.headers["content-type"] ?? "application/octet-stream").split(";")[0].trim();
      const ptsHdr = req.headers["bhms-pts-ns"];
      const ptsNs = typeof ptsHdr === "string" && /^\d+$/.test(ptsHdr) ? Number(ptsHdr) : undefined;
      if (principal) {
        const current = options.authenticatePrincipal?.(token);
        if (!current || current.id !== principal.id) throw new BhmsError("UNAUTHORIZED", "stream grant changed");
        streams.admitSink(streamId, current);
      }
      try {
        const pushed = await streams.pushSink(streamId, Buffer.concat(chunks), { mediaType, ptsNs });
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(pushed));
      } catch (e) {
        res.writeHead(400, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: e instanceof BhmsError ? e.toOperationError() : { bhmsCode: "INVALID_ARGUMENT", message: String(e) } }));
      }
      return;
    }
    if (req.method === "GET" && parts.length === 2 && parts[0] === "streams") {
      const streamId = decodeURIComponent(parts[1]);
      if (principal) streams.requireOwner(streamId, principal.id);
      const rawTimeout = url.searchParams.get("timeoutMs");
      const parsedTimeout = rawTimeout === null ? 1000 : Number(rawTimeout);
      const timeoutMs = Number.isFinite(parsedTimeout)
        ? Math.max(0, Math.min(MAX_OCTET_PULL_TIMEOUT_MS, Math.floor(parsedTimeout)))
        : 1000;
      try {
        const items = await streams.pullRaw(streamId, 1, timeoutMs);
        if (items.length === 0) {
          res.writeHead(204);
          res.end();
          return;
        }
        const [{ frame, raw }] = items;
        res.writeHead(200, {
          "Content-Type": frame.mediaType,
          "Content-Length": String(raw.length),
          "BHMS-Frame": JSON.stringify({ ...frame, dataBase64: undefined }),
        });
        res.end(raw);
      } catch (e) {
        res.writeHead(404, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: e instanceof BhmsError ? e.toOperationError() : { bhmsCode: "INVALID_ARGUMENT", message: String(e) } }));
      }
      return;
    }
    res.writeHead(404, { "Content-Type": "text/plain" });
    res.end("not found");
  };

  const dispatch = (req: IncomingMessage, res: ServerResponse) => {
    void handle(req, res).catch(error => {
      if (res.headersSent) { res.destroy(); return; }
      const detail = error instanceof BhmsError ? error.toOperationError()
        : { bhmsCode: "INVALID_ARGUMENT", message: "could not process media request" };
      res.writeHead(detail.bhmsCode === "UNAUTHORIZED" ? 403 : 400, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: detail }));
    });
  };
  const server = options.tls ? createHttpsServer(options.tls, dispatch) : createHttpServer(dispatch);
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, host, () => {
      server.off("error", reject);
      resolve();
    });
  });
  const a = server.address() as import("node:net").AddressInfo;
  return {
    address: `${host}:${a.port}`,
    server,
    close: () => new Promise<void>((resolve) => {
      server.close(() => resolve());
      server.closeAllConnections?.();
    }),
  };
}

export async function httpOctetPutBlob(baseUrl: string, data: Buffer, mediaType = "application/octet-stream", options: { token?: string; ttlMs?: number } = {}): Promise<BlobDescriptor> {
  assertOctetCredentialUrl(baseUrl, options.token);
  const headers: Record<string, string> = { "Content-Type": mediaType };
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  if (options.ttlMs !== undefined) headers["BHMS-TTL-Ms"] = String(options.ttlMs);
  const resp = await fetch(`${baseUrl.replace(/\/$/, "")}/blobs`, { method: "PUT", headers, body: new Uint8Array(data) });
  const body = (await resp.json()) as { blob?: BlobDescriptor; error?: { bhmsCode?: string; message?: string } };
  if (!resp.ok) throw new BhmsError((body.error?.bhmsCode as ConstructorParameters<typeof BhmsError>[0]) ?? "INTERNAL", body.error?.message ?? `HTTP ${resp.status}`);
  return body.blob!;
}

export async function httpOctetGetBlob(baseUrl: string, blobId: string, options: { token?: string; offset?: number; length?: number } = {}): Promise<Buffer> {
  assertOctetCredentialUrl(baseUrl, options.token);
  const url = new URL(`${baseUrl.replace(/\/$/, "")}/blobs/${encodeURIComponent(blobId)}`);
  if (options.offset !== undefined) url.searchParams.set("offset", String(options.offset));
  if (options.length !== undefined) url.searchParams.set("length", String(options.length));
  const headers: Record<string, string> = {};
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  const resp = await fetch(url, { method: "GET", headers });
  if (!resp.ok) throw new BhmsError("INVALID_ARGUMENT", `HTTP ${resp.status} reading blob ${blobId}`);
  return Buffer.from(await resp.arrayBuffer());
}

export async function httpOctetPullFrame(baseUrl: string, streamId: string, options: { token?: string; timeoutMs?: number } = {}): Promise<{ frame: StreamFrame; data: Buffer } | undefined> {
  assertOctetCredentialUrl(baseUrl, options.token);
  const url = new URL(`${baseUrl.replace(/\/$/, "")}/streams/${encodeURIComponent(streamId)}`);
  if (options.timeoutMs !== undefined) url.searchParams.set("timeoutMs", String(options.timeoutMs));
  const headers: Record<string, string> = {};
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  const resp = await fetch(url, { method: "GET", headers });
  if (resp.status === 204) return undefined;
  if (!resp.ok) throw new BhmsError("INVALID_ARGUMENT", `HTTP ${resp.status} pulling stream ${streamId}`);
  const headerText = resp.headers.get("BHMS-Frame");
  if (!headerText) throw new BhmsError("INTERNAL", "missing BHMS-Frame response header");
  return { frame: JSON.parse(headerText) as StreamFrame, data: Buffer.from(await resp.arrayBuffer()) };
}
