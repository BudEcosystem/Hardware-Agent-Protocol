/**
 * Browser-safe BHMS client entry point (`@bhms/sdk/client`).
 *
 * Contains ZERO `node:*` or CommonJS dependencies so it bundles directly for browsers, Workers,
 * Deno, and Webviews using standard WebSocket, fetch, TextEncoder/TextDecoder, and WebCrypto.
 */
import { BhmsError } from "../errors.js";
import { checkChallenge } from "../observationChallenge.js";
import type {
  ActionDescription,
  BlobDescriptor,
  DeviceDescription,
  DeviceSummary,
  DiscoverResult,
  Event,
  Lease,
  Operation,
  StreamDescriptor,
  StreamFrame,
  StreamStats,
} from "../generated/types.js";
import { ClientStream, Notification, Peer, Session, Transport, TransportClosed, TransportSink } from "../jsonrpc/session.js";
import { supportsStreamCleanup } from "../stream-support.js";
import { SDK_PROTOCOL_VERSION } from "../version.js";

export { BhmsError, ClientStream, Session, TransportClosed, SDK_PROTOCOL_VERSION };
export type { Notification, Peer, Transport, TransportSink };

const DEFAULT_CLIENT_INFO = { name: "bhms-browser", version: "0.4.0" };
const DEFAULT_MAX_MESSAGE_BYTES = 4 * 1024 * 1024;
const PROTOCOL_VERSIONS = ["2027-01-15", "2026-12-15", "2026-11-15", "2026-11-13"] as const;
const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);

function assertSecureCredentialUrl(url: string, credential: string | undefined): void {
  if (!credential) return;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return;
  }
  if (parsed.protocol === "http:" || parsed.protocol === "ws:") {
    const host = parsed.hostname.replace(/^\[|\]$/g, "").toLowerCase();
    if (!LOOPBACK_HOSTS.has(host)) {
      throw new RangeError("credentials require TLS or a local transport (BHMS-SEC-007)");
    }
  }
}

export interface BrowserClientOptions {
  clientInfo?: Record<string, unknown>;
  timeoutMs?: number;
  bearer?: string;
  protocolVersion?: string;
}

export class BrowserWebSocketTransport implements Transport {
  readonly peer: Peer;
  readonly maxMessageBytes: number;
  private readonly ws: WebSocket;
  private sink?: TransportSink;
  onBinary?: (data: Uint8Array) => void;

  constructor(url: string, options: { protocols?: string | string[]; maxMessageBytes?: number } = {}) {
    this.peer = { principal: `ws:${url}`, kind: "ws" };
    this.maxMessageBytes = options.maxMessageBytes ?? DEFAULT_MAX_MESSAGE_BYTES;
    const WS = globalThis.WebSocket;
    if (!WS) throw new Error("WebSocket global is not available in this environment");
    this.ws = new WS(url, options.protocols ?? "bhms");
    this.ws.binaryType = "arraybuffer";
  }

  async ready(): Promise<void> {
    if (this.ws.readyState === 1) return;
    await new Promise<void>((resolve, reject) => {
      const onOpen = () => { cleanup(); resolve(); };
      const onErr = () => { cleanup(); reject(new TransportClosed("WebSocket connection failed")); };
      const cleanup = () => {
        this.ws.removeEventListener("open", onOpen);
        this.ws.removeEventListener("error", onErr);
      };
      this.ws.addEventListener("open", onOpen);
      this.ws.addEventListener("error", onErr);
    });
  }

  start(sink: TransportSink): void {
    this.sink = sink;
    this.ws.addEventListener("message", (ev: MessageEvent) => {
      if (typeof ev.data === "string") {
        sink.message(ev.data);
      } else if (ev.data instanceof ArrayBuffer) {
        this.onBinary?.(new Uint8Array(ev.data));
      }
    });
    this.ws.addEventListener("close", () => sink.closed());
    this.ws.addEventListener("error", () => sink.closed(new Error("WebSocket error")));
  }

  async send(text: string): Promise<void> {
    this.ws.send(text);
  }

  sendBinary(bytes: Uint8Array): void {
    this.ws.send(bytes);
  }

  async close(): Promise<void> {
    try { this.ws.close(); } catch { /* ignore */ }
  }
}

export class BrowserHttpTransport implements Transport {
  readonly peer: Peer;
  readonly maxMessageBytes: number;
  private sink?: TransportSink;
  private closed = false;
  private active = new Map<string | number, AbortController>();

  constructor(readonly url: string, readonly token?: string, maxMessageBytes = DEFAULT_MAX_MESSAGE_BYTES) {
    assertSecureCredentialUrl(url, token);
    this.peer = { principal: `http:${url}`, kind: "ws" };
    this.maxMessageBytes = maxMessageBytes;
  }

  start(sink: TransportSink): void { this.sink = sink; }

  async send(text: string): Promise<void> {
    if (this.closed) throw new TransportClosed("HTTP transport is closed");
    const parsed = JSON.parse(text) as { id?: number | string; method: string;
      params?: { requestId?: number | string; deviceId?: string; _meta?: Record<string, unknown> } };
    if (parsed.method === "notifications/cancelled" && parsed.params?.requestId !== undefined) {
      // A closed response is the HTTP cancellation signal. Never cancel another request sharing this credential.
      this.active.get(parsed.params.requestId)?.abort();
      return;
    }
    const id = parsed.id;
    const controller = new AbortController();
    if (id !== undefined) this.active.set(id, controller);
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      "Accept": "application/json, text/event-stream",
      "BHMS-Method": String(parsed.method ?? ""),
      "BHMS-Protocol-Version": String(parsed.params?._meta?.["bhms/protocolVersion"] ?? SDK_PROTOCOL_VERSION),
    };
    if (typeof parsed.params?.deviceId === "string" && parsed.params.deviceId) {
      headers["BHMS-Target"] = parsed.params.deviceId;
    }
    if (this.token) headers["Authorization"] = `Bearer ${this.token}`;
    // Session serializes sends. A long-lived listen must not hold the send queue behind its response.
    void this.receive(text, headers, controller.signal).catch((error) => {
      if (!controller.signal.aborted && !this.closed) this.sink?.closed(error);
    }).finally(() => { if (id !== undefined && this.active.get(id) === controller) this.active.delete(id); });
  }

  private async receive(text: string, headers: Record<string, string>, signal: AbortSignal): Promise<void> {
    const res = await fetch(this.url, { method: "POST", headers, body: text, signal });
    if (res.status === 401 || res.status === 403) throw new TransportClosed("HTTP credential rejected");
    const ct = (res.headers.get("content-type") ?? "").toLowerCase();
    if (ct.includes("text/event-stream") && res.body) {
      const reader = res.body.getReader();
      const dec = new TextDecoder("utf-8", { fatal: true });
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        for (let idx = buf.indexOf("\n\n"); idx !== -1; idx = buf.indexOf("\n\n")) {
          const block = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          for (const line of block.split("\n")) {
            if (line.startsWith("data:")) this.sink?.message(line.slice(5).trim());
          }
        }
      }
      return;
    }
    const body = await res.text();
    if (body) this.sink?.message(body);
  }

  async close(): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    for (const controller of this.active.values()) controller.abort();
    this.active.clear();
    this.sink?.closed();
  }
}

export class BrowserClient {
  readonly session: Session;
  readonly clientInfo: Record<string, unknown>;
  private readonly bearer?: string;
  private readonly pinnedVersion?: string;
  private _version: string = SDK_PROTOCOL_VERSION;
  server?: DiscoverResult;

  constructor(transport: Transport, options: BrowserClientOptions = {}) {
    this.clientInfo = options.clientInfo ?? DEFAULT_CLIENT_INFO;
    this.bearer = options.bearer;
    this.pinnedVersion = options.protocolVersion;
    if (options.protocolVersion) this._version = options.protocolVersion;
    this.session = new Session(transport, { role: "client", defaultTimeoutMs: options.timeoutMs ?? 30_000 }).start();
  }

  get version(): string { return this._version; }

  static async connect(url: string, options: BrowserClientOptions & { token?: string } = {}): Promise<BrowserClient> {
    const cred = options.token ?? options.bearer;
    assertSecureCredentialUrl(url, cred);
    let client: BrowserClient;
    if (url.startsWith("ws://") || url.startsWith("wss://")) {
      const ws = new BrowserWebSocketTransport(url);
      await ws.ready();
      client = new BrowserClient(ws, { ...options, bearer: cred });
    } else if (url.startsWith("http://") || url.startsWith("https://")) {
      const http = new BrowserHttpTransport(url, cred);
      // Over HTTP, Authorization: Bearer header carries the credential (avoid duplicate _meta credential).
      client = new BrowserClient(http, { ...options, bearer: undefined });
    } else {
      throw new RangeError(`BrowserClient.connect supports ws://, wss://, http://, https:// (got ${url})`);
    }
    await client.discover();
    return client;
  }

  private meta(): Record<string, unknown> {
    const m: Record<string, unknown> = { "bhms/protocolVersion": this._version, "bhms/clientInfo": this.clientInfo };
    if (this.bearer && this._version !== "2026-11-13") m["bhms/authorization"] = `Bearer ${this.bearer}`;
    return m;
  }

  private async call<T>(method: string, params: Record<string, unknown> = {}, timeoutMs?: number): Promise<T> {
    const result = await this.session.request(method, { _meta: this.meta(), ...params }, { timeoutMs });
    if (method === "properties/read") checkChallenge(params.challenge, result, params.properties !== undefined);
    return result as T;
  }

  async discover(): Promise<DiscoverResult> {
    const candidates = this.pinnedVersion ? [this.pinnedVersion] : [...PROTOCOL_VERSIONS];
    for (let i = 0; i < candidates.length; i++) {
      this._version = candidates[i];
      try {
        const res = await this.call<DiscoverResult>("server/discover");
        this.server = res;
        return res;
      } catch (e) {
        if (e instanceof BhmsError && e.bhmsCode === "UNSUPPORTED_VERSION" && Array.isArray(e.bound) && !this.pinnedVersion) {
          const match = candidates.slice(i + 1).find((v) => (e.bound as string[]).includes(v));
          if (match) { candidates.splice(i + 1, 0, match); continue; }
        }
        throw e;
      }
    }
    throw new BhmsError("UNSUPPORTED_VERSION", "no compatible BHMS protocol version");
  }

  async devicesList(filter?: Record<string, unknown>, cursor?: string, limit?: number): Promise<{ devices: DeviceSummary[]; nextCursor?: string }> {
    return this.call("devices/list", { ...(filter ? { filter } : {}), ...(cursor ? { cursor } : {}), ...(limit ? { limit } : {}) });
  }

  async devicesDescribe(deviceId: string, digest?: string, opts: { sections?: string[]; names?: string[] } = {}): Promise<{ description: DeviceDescription }> {
    return this.call("devices/describe", {
      deviceId,
      ...(digest ? { digest } : {}),
      ...(opts.sections ? { sections: opts.sections } : {}),
      ...(opts.names ? { names: opts.names } : {}),
    });
  }

  async propertiesRead(deviceId: string, property: string, opts: { maxAgeMs?: number; fresh?: boolean; leaseId?: string; challenge?: string } = {}): Promise<{ observation: Record<string, unknown> }> {
    return this.call("properties/read", { deviceId, property, ...opts });
  }

  async actionsInvoke(deviceId: string, action: string, args: Record<string, unknown> = {}, opts: { operationKey?: string; leaseId?: string; deadlineMs?: number; waitMs?: number; require?: { effect: "verified" }; descriptionDigest?: string } = {}): Promise<{ operation: Operation; replayed: boolean }> {
    return this.call("actions/invoke", { deviceId, action, arguments: args, ...opts });
  }

  async operationsGet(operationId: string): Promise<{ operation: Operation }> {
    return this.call("operations/get", { operationId });
  }

  async operationsWait(operationId: string, timeoutMs = 5000): Promise<{ operation: Operation }> {
    return this.call("operations/wait", { operationId, timeoutMs }, timeoutMs + 5000);
  }

  async operationsList(opts: { deviceId?: string; state?: string; parentOperationId?: string; cursor?: string; limit?: number } = {}): Promise<{ operations: Operation[]; nextCursor?: string }> {
    return this.call("operations/list", opts);
  }

  async operationsCancel(operationId: string, reason?: string): Promise<{ operation: Operation }> {
    return this.call("operations/cancel", { operationId, ...(reason ? { reason } : {}) });
  }

  async stop(deviceIds: string[] | "all", reason: string, waitMs?: number): Promise<{ stops: Record<string, unknown>[] }> {
    return this.call("stop", { ...(deviceIds === "all" ? { scope: "all" } : { deviceIds }), reason, ...(waitMs !== undefined ? { waitMs } : {}) });
  }

  async leasesAcquire(resources: string[], ttlMs: number, waitMs?: number, opts: { priority?: number } = {}): Promise<{ lease: Lease }> {
    return this.call("leases/acquire", {
      resources,
      ttlMs,
      ...(waitMs !== undefined ? { waitMs } : {}),
      ...(opts.priority !== undefined ? { priority: opts.priority } : {}),
    });
  }

  async leasesRenew(leaseId: string, ttlMs: number): Promise<{ lease: Lease }> {
    return this.call("leases/renew", { leaseId, ttlMs });
  }

  async leasesRelease(leaseId: string): Promise<{ lease: Lease }> {
    return this.call("leases/release", { leaseId });
  }

  async eventsRead(opts: { after?: string; limit?: number; deviceId?: string; types?: string[] } = {}): Promise<{ events: Event[]; cursor: string; gap: boolean }> {
    return this.call("events/read", opts);
  }

  async programsRegister(program: Record<string, unknown>): Promise<{ info: Record<string, unknown> }> {
    return this.call("programs/register", { program });
  }

  async programsRun(opts: { program?: Record<string, unknown>; digest?: string; arguments?: Record<string, unknown>; operationKey?: string; leaseId?: string; deadlineMs?: number; waitMs?: number }): Promise<{ operation: Operation; replayed: boolean }> {
    return this.call("programs/run", { ...opts, arguments: opts.arguments ?? {} });
  }

  async blobsWrite(dataBase64: string, mediaType: string, ttlMs?: number): Promise<{ blob: BlobDescriptor }> {
    return this.call("blobs/write", { dataBase64, mediaType, ...(ttlMs !== undefined ? { ttlMs } : {}) });
  }

  async blobsRead(blobId: string, offset?: number, length?: number): Promise<{ blob: BlobDescriptor; dataBase64: string }> {
    return this.call("blobs/read", { blobId, ...(offset !== undefined ? { offset } : {}), ...(length !== undefined ? { length } : {}) });
  }

  async blobsDelete(blobId: string): Promise<{ deleted: boolean }> {
    return this.call("blobs/delete", { blobId });
  }

  get supportsStreamCleanup(): boolean { return supportsStreamCleanup(this.server); }

  async streamsOpen(deviceId: string, source: string, opts: { closeOnDisconnect?: boolean; delivery?: StreamDescriptor["delivery"]; maxBuffered?: number; dropPolicy?: StreamDescriptor["dropPolicy"]; mimeType?: string; direction?: "source" | "sink" | "duplex"; leaseId?: string; onLeaseLoss?: string } = {}): Promise<{ stream: StreamDescriptor }> {
    const { closeOnDisconnect, ...rest } = opts;
    if (closeOnDisconnect && !this.supportsStreamCleanup) {
      throw new BhmsError("UNSUPPORTED", "server did not advertise stream cleanup", { field: "closeOnDisconnect" });
    }
    const params = { deviceId, source, ...rest, ...(closeOnDisconnect ? { closeOnDisconnect: true } : {}) };
    const opened: { stream: StreamDescriptor } = await this.call("streams/open", params);
    if (closeOnDisconnect && !opened.stream.closeOnDisconnect) {
      throw new BhmsError("INTERNAL", "server did not confirm stream cleanup");
    }
    return opened;
  }

  async streamsPull(streamId: string, maxFrames?: number, timeoutMs?: number): Promise<{ frames: StreamFrame[]; dropped: number; closed: boolean }> {
    return this.call("streams/pull", { streamId, ...(maxFrames !== undefined ? { maxFrames } : {}), ...(timeoutMs !== undefined ? { timeoutMs } : {}) });
  }

  async streamsStats(streamId: string): Promise<{ stats: StreamStats }> {
    return this.call("streams/stats", { streamId });
  }

  async streamsClose(streamId: string): Promise<{ closed: boolean }> {
    return this.call("streams/close", { streamId });
  }

  async manualsToc(deviceId?: string): Promise<Record<string, unknown>> {
    return this.call("manuals/toc", deviceId ? { deviceId } : {});
  }

  async manualsRead(sections: string[], deviceId?: string): Promise<Record<string, unknown>> {
    return this.call("manuals/read", { ...(deviceId ? { deviceId } : {}), sections });
  }

  async propertiesReadBatch(deviceId: string, properties: string[], opts: { maxAgeMs?: number; fresh?: boolean; leaseId?: string; challenge?: string } = {}): Promise<Record<string, unknown>> {
    return this.call("properties/read", { deviceId, properties, ...opts });
  }

  async actionsDryRun(deviceId: string, action: string, args: Record<string, unknown> = {}, opts: { leaseId?: string; descriptionDigest?: string; require?: { effect: "verified" } } = {}): Promise<Record<string, unknown>> {
    if (this._version !== SDK_PROTOCOL_VERSION) {
      throw new BhmsError("UNSUPPORTED", "the negotiated revision does not support action previews", { field: "dryRun" });
    }
    return this.call("actions/invoke", { deviceId, action, arguments: args, dryRun: true, ...opts });
  }

  async leasesDelegate(leaseId: string, toPrincipal: string, opts: { resources?: string[]; ttlMs?: number; allowedActions?: string[] } = {}): Promise<Record<string, unknown>> {
    return this.call("leases/delegate", { parentLeaseId: leaseId, delegateTo: toPrincipal, ...opts });
  }

  async leasesList(resource?: string): Promise<Record<string, unknown>> {
    return this.call("leases/list", resource ? { resource } : {});
  }

  async streamsPush(streamId: string, opts: { dataBase64?: string; blobId?: string; mediaType?: string; ptsNs?: number }): Promise<Record<string, unknown>> {
    return this.call("streams/push", { streamId, ...opts });
  }

  async streamsPipe(source: { deviceId: string; stream: string }, sink: { deviceId: string; stream: string }, maxBuffered?: number): Promise<Record<string, unknown>> {
    return this.call("streams/pipe", { source, sink, ...(maxBuffered !== undefined ? { maxBuffered } : {}) });
  }

  listen(opts: { notifications?: Record<string, unknown> } = {}): ClientStream {
    return this.session.stream("subscriptions/listen", { _meta: this.meta(), ...opts });
  }

  async close(): Promise<void> {
    await this.session.close();
  }
}

export { BrowserClient as Client };
export type { ActionDescription, BlobDescriptor, DeviceDescription, DeviceSummary, DiscoverResult, Event, Lease, Operation, StreamDescriptor, StreamFrame, StreamStats };
