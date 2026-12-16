/** Routes streams through mounted servers, keeping control of both ends of each pipe. */
import { createHash } from "node:crypto";
import { BhmsError } from "../errors.js";
import type { Session } from "../jsonrpc/session.js";
import { encodeWsBinaryFrame } from "../server/streams.js";
import type { GatewayBlobs } from "./blobs.js";
import { newId } from "../server/time.js";
import type { CatalogEntry, GatewayCatalog } from "./catalog.js";
import type { GatewayLeases } from "./leases.js";
import type { Principal } from "../server/authority.js";

type Payload = Record<string, unknown>;
interface Route {
  entry: CatalogEntry;
  principal: string;
  source: string;
  leaseId?: string;
  sink: boolean;
  streamId: string;
  boundSession?: Session;
  binary?: boolean;
}
interface Pipe {
  source: Route;
  sink: Route;
}

function checkProducer(data: Payload, route: Route): void {
  if (data.streamId !== route.streamId || data.deviceId !== route.entry.localId || data.source !== route.source) {
    throw new BhmsError("INTERNAL", "upstream returned a different stream producer");
  }
}

function checkedInline(frame: Payload, route: Route): Buffer {
  checkProducer(frame, route);
  if (typeof frame.dataBase64 !== "string" || typeof frame.mediaType !== "string") {
    throw new BhmsError("INTERNAL", "upstream returned an invalid stream frame");
  }
  const raw = Buffer.from(frame.dataBase64, "base64");
  if (raw.length !== frame.byteLength || raw.toString("base64") !== frame.dataBase64 ||
      "sha256:" + createHash("sha256").update(raw).digest("hex") !== frame.digest) {
    throw new BhmsError("INTERNAL", "upstream frame failed integrity checks");
  }
  return raw;
}

export class GatewayStreams {
  private readonly routes = new Map<string, Route>();
  private readonly bindings = new WeakMap<CatalogEntry["upstream"], Set<string>>();
  private readonly pipes = new Map<string, Pipe>();
  private readonly closing = new Set<Promise<unknown>>();
  private occupied = 0;

  constructor(private readonly catalog: GatewayCatalog, private readonly leases: GatewayLeases,
              private readonly blobs: GatewayBlobs, private readonly maxConcurrent: number) {}

  private admit(r: Route): string | undefined {
    if (!r.sink) return undefined;
    const e = r.entry;
    return this.leases.upstreamLeaseFor(r.principal, r.leaseId, e.namespace, e.description.resources ?? [],
      false, e.externalId + "/" + r.source);
  }

  private requireSink(owner: Principal, device: string, source: string): void {
    if (!owner.has("streams:write") && !owner.canInvoke(device, source, [])) {
      throw new BhmsError("UNAUTHORIZED", "writing a stream requires permission on its sink",
        { hint: "missing scope streams:write or invoke on the sink" });
    }
  }

  private async connect(principal: string, p: Payload, bind = false): Promise<{ stream: Payload; route: Route }> {
    const entry = this.catalog.resolveDevice(p.deviceId as string);
    const route: Route = {
      entry, principal, source: p.source as string, leaseId: p.leaseId as string | undefined,
      sink: p.direction === "sink" || p.direction === "duplex", streamId: "",
    };
    const { _meta, leaseId, closeOnDisconnect, ...args } = p;
    const bindUpstream = bind && entry.upstream.supportsStreamCleanup;
    const upstreamId = this.admit(route);
    if (this.occupied >= this.maxConcurrent) {
      throw new BhmsError("BUSY", `maximum concurrent streams (${this.maxConcurrent}) reached`,
        { hint: "close an idle stream with streams/close before opening another" });
    }
    // In-flight opens and both endpoints of a pipe share the advertised budget.
    this.occupied++;
    let stream: Payload;
    try {
      const opened = await entry.upstream.call("streams/open", {
        ...args, deviceId: entry.localId, ...(upstreamId ? { leaseId: upstreamId } : {}),
        ...(bindUpstream ? { closeOnDisconnect: true } : {}),
      });
      stream = { ...opened.stream as Payload };
      if (typeof stream.streamId !== "string" || !stream.streamId.length || stream.streamId.length > 128) {
        throw new BhmsError("INTERNAL", "upstream returned an invalid stream ID");
      }
      route.streamId = stream.streamId;
      // A mismatched descriptor might name someone else's stream. Do not close it.
      checkProducer(stream, route);
      const bound = this.bindings.get(entry.upstream) ?? new Set<string>();
      if (bound.has(route.streamId)) throw new BhmsError("INTERNAL", "upstream stream ID is already in use");
      bound.add(route.streamId);
      this.bindings.set(entry.upstream, bound);
    } catch (err) {
      this.occupied--;
      throw err;
    }
    try {
      this.admit(route); // The lease can end while opening the remote stream.
      if (bindUpstream && stream.closeOnDisconnect !== true) {
        throw new BhmsError("INTERNAL", "upstream did not confirm stream cleanup");
      }
      if (this.catalog.get(entry.externalId)?.upstream !== entry.upstream) {
        throw new BhmsError("DEVICE_UNAVAILABLE", "upstream changed during stream setup");
      }
    } catch (err) {
      await this.disconnect(route);
      throw err;
    }
    stream.deviceId = entry.externalId;
    delete stream.closeOnDisconnect;
    delete stream.leaseId;
    if (leaseId) stream.leaseId = leaseId;
    return { stream, route };
  }

  async open(owner: Principal, params: Payload,
             binding?: { session: Session; signal: AbortSignal; send?: (frame: Buffer) => Promise<void> }): Promise<Payload> {
    if (params.direction === "sink" || params.direction === "duplex") {
      this.requireSink(owner, params.deviceId as string, params.source as string);
    }
    const send = binding?.send;
    const { stream, route } = await this.connect(owner.id, send ? { ...params, delivery: "inline-base64" } : params, !!binding);
    // An upstream ID is unique only within a single server.
    const id = newId("stream");
    if (binding) {
      if (binding.session.closed || binding.signal.aborted || (send && stream.delivery !== "inline-base64")) {
        await this.disconnect(route);
        throw new BhmsError("DEVICE_UNAVAILABLE", "cannot start connection-bound stream");
      }
      route.boundSession = binding.session;
      if (params.closeOnDisconnect) stream.closeOnDisconnect = true;
      if (send) {
        route.binary = true;
        stream.delivery = "ws-binary";
      }
    }
    this.routes.set(id, route);
    if (send) void this.forwardFrames(id, route, send);
    return { stream: { ...stream, streamId: id } };
  }

  /** One pull and one send at a time, including for a source behind a Unix socket. */
  private async forwardFrames(id: string, route: Route, send: (frame: Buffer) => Promise<void>): Promise<void> {
    try {
      while (this.routes.get(id) === route) {
        const result = await route.entry.upstream.call("streams/pull", {
          streamId: route.streamId, maxFrames: 1, timeoutMs: 250,
        }, { timeoutMs: 2000 });
        if (this.routes.get(id) !== route || result.closed) return;
        for (const frame of result.frames as Payload[]) {
          if (this.routes.get(id) !== route) return;
          const raw = checkedInline(frame, route);
          await send(encodeWsBinaryFrame(id, frame.sequence as number, frame.mediaType as string, raw, frame.ptsNs as number | undefined));
        }
      }
    } catch {
      // A broken link or revoked read grant ends this connection-bound subscription.
    } finally {
      if (this.routes.get(id) === route) {
        this.routes.delete(id);
        await this.disconnect(route);
      }
    }
  }

  private disconnect(r: Route): Promise<boolean> {
    const work = r.entry.upstream.call("streams/close", { streamId: r.streamId }, { timeoutMs: 2000 })
      .then((v) => v.closed === true, () => false);
    this.closing.add(work);
    void work.finally(() => {
      if (this.bindings.get(r.entry.upstream)?.delete(r.streamId)) this.occupied--;
      this.closing.delete(work);
    });
    return work;
  }

  async call(owner: Principal, method: string, p: Payload): Promise<Payload> {
    const principal = owner.id;
    if (method === "streams/close" && typeof p.pipeId === "string") {
      const pipe = this.pipes.get(p.pipeId);
      if (pipe && pipe.source.principal !== principal) throw new BhmsError("UNAUTHORIZED", "pipe belongs to another principal");
      return { closed: await this.closePipe(p.pipeId) };
    }
    const id = p.streamId as string;
    const route = this.routes.get(id);
    if (!route) throw new BhmsError("INVALID_ARGUMENT", "unknown stream", { field: "streamId", hint: "use the streamId returned by streams/open" });
    if (route.principal !== principal) throw new BhmsError("UNAUTHORIZED", "stream belongs to another principal");
    if (route.binary && method === "streams/pull") {
      throw new BhmsError("UNSUPPORTED", "binary frames are already being sent on this connection");
    }
    if (method === "streams/close") {
      this.routes.delete(id);
      return { closed: await this.disconnect(route) };
    }
    const { _meta, ...args } = p;
    if (method === "streams/push") {
      if (!route.sink) throw new BhmsError("INVALID_ARGUMENT", "a source does not accept writes", { field: "streamId" });
      this.requireSink(owner, route.entry.externalId, route.source);
      this.admit(route);
      if (typeof args.blobId === "string") {
        const { data, blob } = await this.blobs.read(owner, args.blobId);
        if (this.routes.get(id) !== route) throw new BhmsError("DEVICE_UNAVAILABLE", "stream closed during blob read");
        this.admit(route);
        args.dataBase64 = data.toString("base64");
        args.mediaType ??= blob.mediaType;
        delete args.blobId;
      }
    }
    const res = await route.entry.upstream.call(method, { ...args, streamId: route.streamId });
    if (method === "streams/pull" && this.routes.get(id) !== route) {
      throw new BhmsError("STALE", "stream closed while waiting for a frame", { field: "streamId" });
    }
    const rewrite = (frame: Payload) => {
      if (method === "streams/pull" && (frame.delivery === "inline-base64" || "dataBase64" in frame)) {
        checkedInline(frame, route);
      } else {
        checkProducer(frame, route);
      }
      return this.blobs.project({ ...frame, deviceId: route.entry.externalId, streamId: id },
        route.entry.namespace, route.entry.upstream, principal);
    };
    if (res.frame) res.frame = rewrite(res.frame as Payload);
    if (Array.isArray(res.frames)) res.frames = res.frames.map(rewrite);
    return res;
  }

  async pipe(owner: Principal, p: Payload): Promise<Payload> {
    const principal = owner.id;
    const source = p.source as Payload, sink = p.sink as Payload;
    this.requireSink(owner, sink.deviceId as string, sink.stream as string);
    const opts = { delivery: "inline-base64", maxBuffered: p.maxBuffered ?? 8 };
    const from = await this.connect(principal, { ...opts, deviceId: source.deviceId, source: source.stream });
    try {
      const to = await this.connect(principal, { ...opts, deviceId: sink.deviceId, source: sink.stream,
        direction: "sink", leaseId: p.leaseId });
      const pipeId = newId("pipe");
      const pair = { source: from.route, sink: to.route };
      this.pipes.set(pipeId, pair);
      void this.pump(pipeId, pair);
      return { pipe: { pipeId, source, sink } };
    } catch (err) {
      await this.disconnect(from.route);
      throw err;
    }
  }

  private async pump(id: string, { source, sink }: Pipe): Promise<void> {
    try {
      while (this.pipes.has(id)) {
        const res = await source.entry.upstream.call("streams/pull", {
          streamId: source.streamId, maxFrames: 1, timeoutMs: 250,
        }, { timeoutMs: 2000 });
        if (!this.pipes.has(id) || res.closed) break;
        for (const frame of res.frames as Payload[]) {
          if (!this.pipes.has(id)) break;
          checkedInline(frame, source);
          this.admit(sink);
          const { dataBase64, mediaType, ptsNs, metadata } = frame;
          const pushed = await sink.entry.upstream.call("streams/push", {
            streamId: sink.streamId, dataBase64, mediaType, ptsNs, metadata,
          }, { timeoutMs: 2000 });
          if (pushed.frame) checkProducer(pushed.frame as Payload, sink);
        }
      }
    } catch {
      // A lost source, failed sink or stale grant ends the pipe. Never replay an ambiguous write.
    } finally {
      await this.closePipe(id);
    }
  }

  private async closePipe(id: string): Promise<boolean> {
    const pipe = this.pipes.get(id);
    if (!pipe) return false;
    this.pipes.delete(id);
    const closed = await Promise.all([this.disconnect(pipe.source), this.disconnect(pipe.sink)]);
    return closed.every(Boolean);
  }

  end(matches: (route: Route) => boolean): void {
    for (const [id, pipe] of this.pipes) if (matches(pipe.sink) || matches(pipe.source)) void this.closePipe(id);
    for (const [id, r] of this.routes) {
      if (matches(r)) {
        this.routes.delete(id);
        void this.disconnect(r);
      }
    }
  }

  async drain(): Promise<void> {
    await Promise.all([...this.closing]);
  }
}
