/**
 * BHMS v0.3 Multi-Upstream Gateway (`@bhms/sdk/gateway`).
 */
import { STOP_SCOPE, cannotBoundStop, exactTargets } from "../stop-scope.js";
import { LOOKUP_EXTENSION, LOOKUP_METHOD, checkJournal, lookupOperation } from "../operation-lookup.js";
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { REGISTRY_EXTENSION, SEARCH_METHOD } from "../registry.js";
import { CATALOG_EXTENSION, CATALOG_METHOD } from "../catalog-search.js";
import { STREAM_EXTENSION, streamBinding } from "../stream-support.js";
import { CatalogSearch } from "../server/catalog-search.js";
import { RegistrySearch } from "../server/registry-search.js";
import { BhmsError, JsonRpcError } from "../errors.js";
import { digest } from "../canonical.js";
import type { Client } from "../client.js";
import type { DeviceStop, DevicesListFilter, Operation } from "../generated/types.js";
import { Session, METHOD_NOT_FOUND, type HandlerResult, type RequestContext, type Transport } from "../jsonrpc/session.js";
import { DEFAULT_PROGRAM_LIMITS, grantedPrincipal, type Plan } from "../server/programs.js";
import { BlobStore, StreamManager } from "../server/streams.js";
import { iso, newId } from "../server/time.js";
import { ResourceTopology, type TopologySpec } from "../server/topology.js";
import { summaryMatches, projectDescription, V04_METHODS, type ExtensionHandler } from "../server/server.js";
import { intentDigest } from "../server/executor.js";
import { ManualStore, filterSectionForScope, synthesizeDeviceConstraints, wireManualSection, type ManualDocument, type ManualSection } from "../server/manuals.js";
import { ElicitationManager } from "../server/elicitation.js";
import { listenUnix, type Listener } from "../transport/socket.js";
import { stdioServerTransport } from "../transport/stdio.js";
import { listenTls, type TlsServerOptions } from "../transport/tls.js";
import { listenWebSocket, WsTransport, type WsListener } from "../transport/websocket.js";
import { listenHttp, type HttpListener } from "../transport/http.js";
import { SDK_PROTOCOL_VERSION as PROTOCOL_VERSION, SUPPORTED_VERSIONS } from "../version.js";
import { GatewayCatalog, gatewayTrace, clientUpstream, checkNamespace, type CatalogEntry, type UpstreamTransport } from "./catalog.js";
import { ManagedUpstream, type ManagedMount, type ManagedOptions } from "./managed.js";
import { GatewayStreams } from "./streams.js";
import { GatewayBlobs } from "./blobs.js";
import { validateDef, loadSchema, type JsonSchema } from "../schema.js";
import { GatewayLeases, gatewayLeaseWire, type UpstreamLeaseDriver } from "./leases.js";

import { checkCallerMeta, defaultPolicy, PolicyTable, Principal, tokenDigest, type Policy, type PolicyDocument } from "../server/authority.js";
import { authority, checkpoint, verifyEquipment } from "./checkpoints.js";
import { ProgramRecovery } from "./recovery.js";
import { GatewayRun } from "./run.js";
import { unknownError } from "../server/operations.js";
import { admitArguments } from "../server/validation.js";
import { GatewayJournal, upstreamKey, type GatewayRecord } from "./journal.js";
import { listen } from "../server/listen.js";
import { readBatch } from "../server/observationAge.js";
import { GatewayObservations } from "./observations.js";
import { catalogDevice, planProgram } from "./programs.js";
import { servedDescription } from "./catalog.js";
import { stopBatches, stopIds, stopReports } from "./stop.js";

function need(principal: Principal, scope: string): void {
  if (!principal.has(scope)) throw new BhmsError("UNAUTHORIZED", `missing scope ${scope}`, { hint: `missing scope ${scope}` });
}

export interface GatewayOptions {
  /** Stable gateway identity used in BHMS-AUTH-014. Defaults to the configured name, then the journal epoch. */
  gatewayId?: string;
  /** Exclusive journal directory. Without it this gateway is volatile and changes epoch at every boot. */
  stateDir?: string;
  /** Maximum time after startup for the original program equipment to return. Default 10 seconds. */
  programRecoveryMs?: number;
  policy?: Policy;
  principals?: PolicyDocument;
  name?: string;
  version?: string;
  title?: string;
  token?: string;
  leaseMinTtlMs?: number;
  leaseMaxTtlMs?: number;
  leaseMaxWaitMs?: number;
  maxPageSize?: number;
  maxWaitMs?: number;
  maxMessageBytes?: number;
  maxBlobBytes?: number;
  maxConcurrentStreams?: number;
  tls?: TlsServerOptions;
}

export class Gateway {
  readonly name: string;
  readonly version: string;
  readonly title?: string;
  readonly catalog = new GatewayCatalog();
  readonly leases: GatewayLeases;
  readonly blobs: BlobStore;
  private readonly media: GatewayBlobs;
  readonly streams: StreamManager;
  readonly manuals: ManualStore;
  readonly elicitation: ElicitationManager;
  private readonly runs = new Map<string, GatewayRun>();
  private readonly recovery: ProgramRecovery;
  private readonly preparing = new Set<Set<string>>();
  private readonly closing = new AbortController();
  private readonly observations: GatewayObservations;
  private readonly deviceListeners = new Set<() => void>();
  private readonly managed = new Map<string, ManagedUpstream>();
  private readonly journal: GatewayJournal;
  private readonly policy: Policy;
  private table?: PolicyTable;
  get epoch(): string { return this.journal.store.epoch; }
  get gatewayId(): string { return this.journal.gatewayId; }
  async start(): Promise<void> {
    await this.journal.start();
    this.recovery.start();
  }

  private readonly cursorSecret = randomBytes(32);
  private readonly catalogSearch = new CatalogSearch();
  private readonly registrySearch = new RegistrySearch();
  private readonly maxPageSize: number;
  private readonly maxWaitMs: number;
  private readonly maxMessageBytes: number;
  private token?: string;
  private readonly tls?: TlsServerOptions;
  private readonly routes: GatewayStreams;
  private readonly extensionInfo: Record<string, Record<string, unknown>> = {};
  private readonly extensionMethods = new Map<string, ExtensionHandler>();
  private readonly sessions = new Set<Session>();
  private readonly listeners: Array<Listener | WsListener | HttpListener> = [];
  private closed = false;

  constructor(options: GatewayOptions = {}) {
    if (options.principals && (options.policy || options.token)) throw new RangeError("choose one gateway policy");
    if (options.principals) this.table = new PolicyTable(options.principals);
    this.policy = options.policy ?? defaultPolicy;
    this.blobs = new BlobStore({ maxBytes: options.maxBlobBytes });
    this.media = new GatewayBlobs(this.catalog, this.blobs);
    this.journal = new GatewayJournal(this.catalog, this.media, options.gatewayId ?? options.name, options.stateDir);
    this.name = options.name ?? options.gatewayId ?? "bhms-gateway";
    this.version = options.version ?? "0.4.0";
    this.title = options.title;
    this.token = options.token ?? process.env.BHMS_TOKEN;
    this.maxPageSize = options.maxPageSize ?? 500;
    this.maxWaitMs = options.maxWaitMs ?? 60_000;
    this.maxMessageBytes = options.maxMessageBytes ?? 4 * 1024 * 1024;
    this.tls = options.tls;
    this.streams = new StreamManager(this.blobs, { maxConcurrent: options.maxConcurrentStreams });
    this.manuals = new ManualStore(this.name);
    this.elicitation = new ElicitationManager();

    const driver: UpstreamLeaseDriver = {
      acquire: async (ns, resources, ttlMs) => {
        const up = this.catalog.upstreamFor(ns);
        if (!up) throw new BhmsError("UNKNOWN_DEVICE", `unknown namespace ${ns}`);
        const res = await up.call("leases/acquire", { resources, ttlMs });
        return (res.lease as { leaseId: string }).leaseId;
      },
      renew: async (ns, upstreamLeaseId, ttlMs) => {
        const up = this.catalog.upstreamFor(ns);
        if (!up) throw new BhmsError("DEVICE_UNAVAILABLE", "lease upstream is no longer mounted");
        await up.call("leases/renew", { leaseId: upstreamLeaseId, ttlMs });
      },
      release: async (ns, upstreamLeaseId) => {
        const up = this.catalog.upstreamFor(ns);
        if (up) await up.call("leases/release", { leaseId: upstreamLeaseId });
      },
    };

    this.leases = new GatewayLeases(
      {
        minTtlMs: options.leaseMinTtlMs ?? 50,
        maxTtlMs: options.leaseMaxTtlMs ?? 600_000,
        maxWaitMs: options.leaseMaxWaitMs ?? 30_000,
      },
      () => this.topology(),
      driver,
      (id) => this.routes.end((r) => r.leaseId === id),
      () => this.journal.nextFence(),
    );
    this.recovery = new ProgramRecovery(this.journal, this.catalog, options.programRecoveryMs ?? 10_000,
      ns => this.managed.get(ns)?.state === "mismatch", (rec, plan, runner) => this.launch(rec, plan, runner));
    this.deviceListeners.add(() => this.recovery.changed());
    this.observations = new GatewayObservations(this.catalog, this.leases, this.journal, this.media, () => {
      for (const listener of this.deviceListeners) listener();
    }, (id, reason) => this.interruptPrograms([id], reason), (entries, reason) => {
      // An operator can stop a device at the instrument itself. Never echo that stop upstream.
      const ids = entries.map(e => e.externalId);
      this.interruptPrograms(ids, reason);
      this.routes.end(r => ids.includes(r.entry.externalId));
      this.revokeStopped(entries.flatMap(e => e.description.resources ?? []));
    });
    this.routes = new GatewayStreams(this.catalog, this.leases, this.media, this.streams.maxConcurrent);
  }

  async mount(namespace: string, upstream: UpstreamTransport): Promise<ReturnType<GatewayCatalog["mount"]> extends Promise<infer R> ? R : never> {
    await this.start();
    const check = () => {
      if (this.closed || this.managed.has(namespace)) throw new RangeError("gateway closed or namespace already managed");
    };
    check();
    const initial = new Map<CatalogEntry, CatalogEntry["status"]>();
    const entries = await this.catalog.mount(namespace, upstream, undefined, added => {
      check();
      // A restored coordinator must not see the instrument online before its retained stops.
      if (this.journal.store.durable && upstream.recoveryId && upstream.subscribe) {
        for (const entry of added) {
          initial.set(entry, entry.status);
          entry.status = entry.summary.status = "offline";
        }
      }
    });
    try {
      await this.observations.monitor(namespace, upstream, () => {
        for (const [entry, status] of initial) entry.status = entry.summary.status = status;
      });
      if (this.catalog.upstreamFor(namespace) !== upstream) throw new RangeError("mount changed");
    } catch (error) {
      if (this.catalog.upstreamFor(namespace) === upstream) await this.catalog.unmount(namespace);
      throw error;
    }
    for (const listener of this.deviceListeners) listener();
    return entries;
  }

  mountClient(namespace: string, client: Client): ReturnType<GatewayCatalog["mount"]> {
    return this.mount(namespace, clientUpstream(client));
  }

  /** Keep a namespace connected using host-supplied credentials. Returns even if the equipment is offline. */
  async manage(namespace: string, options: ManagedOptions): Promise<ManagedMount> {
    checkNamespace(namespace);
    await this.start();
    if (this.closed || this.managed.has(namespace) || this.catalog.upstreamFor(namespace)) {
      throw new RangeError("gateway closed or namespace already mounted");
    }
    const changed = () => { for (const listener of this.deviceListeners) listener(); };
    const mount = new ManagedUpstream(namespace, options, {
      catalog: this.catalog, journal: this.journal, observations: this.observations, changed,
      lost: async (entries) => {
        this.interruptPrograms(entries.map(e => e.externalId), "gateway disconnected");
        this.routes.end(r => r.entry.namespace === namespace);
        const revoked = this.leases.revokeCovering(entries.flatMap(e => e.description.resources));
        const releasing = revoked.map(lease => this.leases.releaseUpstream(lease));
        for (const lease of revoked) {
          this.journal.events.append("lease.revoked", { severity: "warning", data: { leaseId: lease.leaseId } });
        }
        for (const entry of entries) this.journal.events.append("device.offline", { deviceId: entry.externalId, severity: "warning" });
        changed();
        await Promise.all(releasing);
      },
    });
    this.managed.set(namespace, mount);
    mount.start();
    return mount;
  }

  async unmount(namespace: string): Promise<boolean> {
    const managed = this.managed.get(namespace);
    if (managed) await managed.close();
    const entries = this.catalog.all().filter((entry) => entry.namespace === namespace);
    this.interruptPrograms(entries.map((entry) => entry.externalId), "gateway unmount");
    const revoked = this.leases.revokeCovering(entries.flatMap((entry) => entry.description.resources));
    this.routes.end((r) => r.entry.namespace === namespace);
    await Promise.all(revoked.map((lease) => this.leases.releaseUpstream(lease)));
    await this.routes.drain();
    this.observations.unmonitor(namespace);
    const removed = await this.catalog.unmount(namespace);
    if (managed) this.managed.delete(namespace);
    if (removed) for (const listener of this.deviceListeners) listener();
    return removed || !!managed;
  }

  setManual(manual: ManualDocument | string): this {
    this.manuals.setServerManual(manual);
    return this;
  }

  extension(key: string, info: Record<string, unknown>, methods: Record<string, ExtensionHandler>): void {
    this.extensionInfo[key] = info;
    for (const [m, h] of Object.entries(methods)) this.extensionMethods.set(m, h);
  }

  addTopology(spec: TopologySpec): void {
    this.catalog.addTopology(spec);
  }

  topology(): ResourceTopology {
    return this.catalog.topology();
  }

  serve(transport: Transport): Session {
    const session = new Session(transport, { role: "server", handler: (ctx) => this.dispatch(ctx) });
    this.sessions.add(session);
    session.onClose = () => {
      this.sessions.delete(session);
      this.routes.end(r => r.boundSession === session);
    };
    return session.start();
  }

  /** Atomically replace a named policy after validating it against the mounted devices. */
  reloadPrincipals(document: PolicyDocument): void {
    if (!this.table || !this.journal.events) throw new RangeError("start a gateway with named principals before reloading");
    const next = new PolicyTable(document);
    next.checkBounds((id) => this.catalog.get(id)?.description);
    this.journal.events.append("policy.changed", { message: "gateway policy changed" });
    this.table = next;
  }

  async run(url?: string, options: { tls?: TlsServerOptions } = {}): Promise<string | undefined> {
    await this.start();
    this.table?.checkBounds((id) => this.catalog.get(id)?.description);
    const tls = options.tls ?? this.tls;
    const verifyToken = this.table ? (token: string) => {
      const p = this.table!.byToken(token);
      return p ? { principal: p.id, scopes: [...p.scopes] } : false;
    } : undefined;
    if (this.table && url?.startsWith("tcps://")) throw new RangeError("named bearer principals require a WebSocket or HTTP binding");
    if (url && /^(wss|https|tcps):/.test(url) && !tls) {
      throw new RangeError("TLS listeners require TLS options");
    }
    if (url === undefined || url === "stdio") {
      const s = this.serve(stdioServerTransport(this.maxMessageBytes));
      await s.waitClosed();
      await this.close();
      return undefined;
    }
    let listener: Listener | WsListener | HttpListener;
    if (url.startsWith("unix:")) {
      listener = await listenUnix(url.slice(5), (t) => { this.serve(t); }, this.maxMessageBytes);
    } else if (url.startsWith("tcps://")) {
      const u = new URL(url.replace(/^tcps:/, "https:"));
      if (!tls?.requestCert) this.token ??= randomBytes(18).toString("base64url");
      listener = await listenTls(u.hostname.replace(/^\[|\]$/g, ""), Number(u.port || 8443), (t) => { this.serve(t); }, {
        ...tls!, token: this.token, maxMessageBytes: this.maxMessageBytes,
      });
    } else if (url.startsWith("ws://") || url.startsWith("wss://")) {
      const u = new URL(url);
      if (!this.table && !tls?.requestCert) this.token ??= randomBytes(18).toString("base64url");
      listener = await listenWebSocket(u.hostname.replace(/^\[|\]$/g, ""), Number(u.port || (url.startsWith("wss://") ? 443 : 80)), (t) => { this.serve(t); }, {
        allowAnonymousLoopback: true, token: this.table ? undefined : this.token, verifyToken, maxMessageBytes: this.maxMessageBytes, tls,
      });
    } else if (url.startsWith("http://") || url.startsWith("https://")) {
      const u = new URL(url);
      if (!this.table && !tls?.requestCert) this.token ??= randomBytes(18).toString("base64url");
      listener = await listenHttp(u.hostname.replace(/^\[|\]$/g, ""), Number(u.port || (url.startsWith("https://") ? 443 : 80)), (ctx) => this.dispatch(ctx), {
        allowAnonymousLoopback: true, token: this.table ? undefined : this.token, verifyToken, maxMessageBytes: this.maxMessageBytes, tls, path: u.pathname && u.pathname !== "/" ? u.pathname : "/bhms",
      });
    } else {
      throw new RangeError(`unsupported gateway listen url ${url}`);
    }
    this.listeners.push(listener);
    return listener.address;
  }

  async close(): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    this.closing.abort();
    this.recovery.close();
    this.preparing.clear();
    for (const run of this.runs.values()) run.shutdown();
    await Promise.all([...this.managed.values()].map(m => m.close()));
    this.managed.clear();
    await Promise.allSettled([...this.runs.values()].map((r) => r.done));
    for (const ns of this.catalog.namespaces()) this.observations.unmonitor(ns);
    await Promise.all(this.listeners.map((l) => l.close()));
    await Promise.all([...this.sessions].map((s) => s.close()));
    this.routes.end(() => true);
    await this.routes.drain();
    this.streams.closeAll();
    this.elicitation.cancelAllFor();
    const grants = this.leases.listLeases("", true);
    this.leases.close();
    await Promise.all(grants.map((lease) => this.leases.releaseUpstream(lease)));
    try { await this.catalog.close(); } finally { await this.journal.close(); }
  }

  private capabilities(version?: string, persistent = false): Record<string, unknown> {
    const isV04 = version === undefined || version === PROTOCOL_VERSION;
    const isV03Plus = isV04 || version === "2026-12-15";
    return {
      devices: { listChanged: true },
      observations: { subscribe: true, minIntervalMs: 20 },
      operations: { durable: this.journal.store.durable, cancel: true, resolve: true, keyRetentionS: this.journal.store.durable ? 86400 : 0 },
      authority: isV03Plus || version === "2026-11-15" ? { budgets: true } : {},
      stop: {},
      subscriptions: { maxObservations: 256, maxOperationIds: 256 },
      leases: { ...this.leases.limits },
      events: { retentionS: 86_400, maxPageSize: this.maxPageSize },
      programs: {
        registry: true,
        limits: DEFAULT_PROGRAM_LIMITS,
        ...(version !== "2026-11-13" ? { grants: true } : {}),
        ...(isV03Plus ? { v3: true, ...(this.journal.store.durable ? { resumable: true } : {}) } : {}),
      },
      gateway: { crossDeviceLeases: true, upstreams: this.catalog.mountCount },
      ...(isV03Plus ? { topology: true, blobs: this.blobs.capability, streams: this.streams.capability } : {}),
      ...(isV04 ? { manuals: { scopes: ["server", "device"] }, elicitation: this.elicitation.capability } : {}),
      extensions: { ...this.extensionInfo, [STOP_SCOPE]: { exactTargets: true, ownerEpoch: this.epoch },
        [LOOKUP_EXTENSION]: { lookup: true, bindIdentity: true },
        ...(isV04 && persistent ? { [STREAM_EXTENSION]: { closeOnDisconnect: true, ownerEpoch: this.epoch } } : {}),
        [REGISTRY_EXTENSION]: { search: true, ownerEpoch: this.epoch }, [CATALOG_EXTENSION]: { search: true, ownerEpoch: this.epoch } },
    };
  }

  private deviceSummary(entry: CatalogEntry, owner: Principal) {
    const desc = servedDescription(entry, owner);
    return { ...entry.summary, status: entry.status, digest: desc.digest, actions: Object.keys(desc.actions).sort() };
  }

  private page<T>(owner: Principal, method: string, params: Record<string, unknown>, items: T[], id: (item: T) => string) {
    const { _meta, cursor, limit, ...filter } = params;
    const mint = (item: T) => createHmac("sha256", this.cursorSecret)
      .update(JSON.stringify([owner.id, method, digest(filter), id(item)])).digest("base64url");
    const start = cursor === undefined ? 0 : items.findIndex((item) => mint(item) === cursor) + 1;
    if (cursor !== undefined && start === 0) {
      throw new BhmsError("INVALID_ARGUMENT", "invalid or foreign cursor", { field: "cursor", hint: "pass the last nextCursor unchanged" });
    }
    const end = start + Math.min((limit as number | undefined) ?? 100, this.maxPageSize);
    return { items: items.slice(start, end), ...(end < items.length ? { nextCursor: mint(items[end - 1]) } : {}) };
  }

  async dispatch(ctx: RequestContext): Promise<HandlerResult> {
    const meta = (ctx.params as { _meta?: Record<string, unknown> } | undefined)?._meta;
    const trace = {
      ...(typeof meta?.traceparent === "string" ? { traceparent: meta.traceparent } : {}),
      ...(typeof meta?.tracestate === "string" ? { tracestate: meta.tracestate } : {}),
    };
    try {
      return await gatewayTrace.run(trace, () => this.handle(ctx));
    } catch (error) {
      if (!(error instanceof BhmsError) || error.hint.trim()) throw error;
      // Older peers and extension handlers can omit the required next step (BHMS-ERR-003).
      const hint = error.mayHaveActed ? "check operations/get and reconcile the device state before retrying"
        : error.field ? `review ${error.field} against the limits and description before retrying ${ctx.method}`
        : `review the current device description and permissions for ${ctx.method} before retrying`;
      throw new BhmsError(error.bhmsCode, error.message, { ...error.data(), hint });
    }
  }

  private async handle(ctx: RequestContext): Promise<HandlerResult> {
    const method = ctx.method;
    if (typeof ctx.params !== "object" || ctx.params === null || Array.isArray(ctx.params)) {
      throw new BhmsError("INVALID_ARGUMENT", "params must be an object carrying _meta.bhms/protocolVersion", {
        field: "_meta.bhms/protocolVersion", hint: "send a supported protocol version in params._meta",
      });
    }
    const p = ctx.params as Record<string, unknown>;
    const rawMeta = p._meta;
    if (typeof rawMeta !== "object" || rawMeta === null || Array.isArray(rawMeta) || !Object.hasOwn(rawMeta, "bhms/protocolVersion")) {
      throw new BhmsError("INVALID_ARGUMENT", "missing protocol version", {
        field: "_meta.bhms/protocolVersion", hint: "send a supported protocol version in params._meta",
      });
    }
    const meta = rawMeta as Record<string, unknown>;
    // Authenticate BEFORE protocol version checks, startup, or schema diagnostics so unauthenticated
    // callers never receive echoed values or probe internal state.
    const authenticate = (): Principal => {
      const peer = ctx.peer;
      if (Object.hasOwn(meta, "bhms/authorization")) {
        if (peer.kind === "unix" || ((peer.kind === "ws" || peer.kind === "tcp") && peer.token !== undefined)) {
          throw new BhmsError("UNAUTHORIZED", "ambiguous credential", { hint: "use only the transport credential" });
        }
        const value = meta["bhms/authorization"];
        const token = typeof value === "string" && value.length <= 4096 ? /^Bearer ([A-Za-z0-9._~+/=-]+)$/.exec(value)?.[1] : undefined;
        if (!token) {
          throw new BhmsError("UNAUTHORIZED", "invalid request credential", { hint: "supply a valid Bearer credential" });
        }
        if (this.table) {
          const found = this.table.byToken(token);
          if (!found) {
            throw new BhmsError("UNAUTHORIZED", "invalid request credential", { hint: "supply a valid Bearer credential" });
          }
          return found;
        }
        if (this.token && timingSafeEqual(Buffer.from(tokenDigest(this.token)), Buffer.from(tokenDigest(token)))) {
          return new Principal("token", ["admin"]);
        }
        throw new BhmsError("UNAUTHORIZED", "invalid request credential", { hint: "supply a valid Bearer credential" });
      }
      if (peer.kind === "ws" && !peer.token && !peer.certFingerprint && !peer.scopes?.length) {
        throw new BhmsError("UNAUTHORIZED", "missing credential", { hint: "send a valid Bearer credential with every request" });
      }
      const held = this.table && ["ws", "tcp"].includes(peer.kind) ? this.table.byToken(peer.token) : this.policy(peer);
      if (!held?.id || /[\r\n]/.test(held.id)) {
        throw new BhmsError("UNAUTHORIZED", "unknown gateway principal", { hint: "connect with a valid credential" });
      }
      return held;
    };
    const owner = authenticate();
    const pv = meta["bhms/protocolVersion"] as string;
    if (typeof pv !== "string" || !SUPPORTED_VERSIONS.includes(pv)) {
      throw new BhmsError("UNSUPPORTED_VERSION", `unsupported protocol version ${JSON.stringify(meta["bhms/protocolVersion"])}`, {
        field: "_meta.bhms/protocolVersion", hint: "use a version from server/discover", bound: [...SUPPORTED_VERSIONS],
      });
    }
    await this.start();
    const principal = owner.id;
    const complete = (data: Record<string, unknown>): HandlerResult => ({ resultType: "complete", ...data });

    checkCallerMeta(meta);
    checkJournal(method, meta, this.name, this.epoch, principal);
    if (method === CATALOG_METHOD) {
      return this.catalogSearch.search(owner, p, this.maxPageSize, () => this.catalog.all(), e => this.deviceSummary(e, owner));
    }
    if (method === SEARCH_METHOD) return this.registrySearch.search(owner, p, this.journal.programs, this.maxPageSize);
    if (method === LOOKUP_METHOD) {
      return lookupOperation(p, this.name, this.epoch, owner.id, (key) => this.journal.visibleByKey(owner, key));
    }
    const extHandler = this.extensionMethods.get(method);
    if (extHandler) {
      need(owner, "admin");
      const { "bhms/authorization": credential, ...safeMeta } = meta;
      const safe = { ...p, _meta: safeMeta };
      const { token, ...peer } = ctx.peer;
      const out = await extHandler(safe, { ...ctx, params: safe, peer });
      return out && typeof out === "object" && "resultType" in out ? out : complete(out);
    }

    if (V04_METHODS.has(method) && pv < "2027-01-15") {
      throw new BhmsError("UNSUPPORTED", method + " requires protocol 2027-01-15");
    }
    const defs = loadSchema()["x-bhms-methods"] as Record<string, { params: string }>;
    if (Object.hasOwn(defs, method)) {
      validateDef(defs[method].params.replace("#/$defs/", ""), p);
    }
    if (method.startsWith("leases/") && !(method === "leases/list" && owner.canRead)) need(owner, "lease");
    if (method.startsWith("streams/") || method.startsWith("manuals/") || method === "events/read" ||
        ["blobs/read", "blobs/delete", "programs/list", "programs/get", "programs/validate"].includes(method)) need(owner, "read");
    if (method === "programs/register") need(owner, "programs:register");
    if (method === "blobs/write" && !owner.scopes.some((s) => s.startsWith("invoke:"))) need(owner, "blobs:write");
    if (!owner.canRead && ["devices/describe", "properties/read"].includes(method)) {
      throw new BhmsError("UNKNOWN_DEVICE", "unknown device", { field: "deviceId", hint: "select a device from devices/list" });
    }
    switch (method) {
      case "server/discover":
        return complete({
          supportedVersions: [...SUPPORTED_VERSIONS],
          serverInfo: { name: this.name, version: this.version, ...(this.title ? { title: this.title } : {}) },
          capabilities: this.capabilities(pv, !!ctx.session.transport),
          epoch: this.epoch,
          limits: { maxMessageBytes: ctx.session.maxMessageBytes, maxPageSize: this.maxPageSize, maxWaitMs: this.maxWaitMs },
          principal: { ...owner.wire(pv), ...(pv !== "2026-11-13" && owner.budgets.length ?
            { budgets: owner.budgets.map((b) => this.journal.budgets.state(owner.id, b)) } : {}) },
        });
      case "devices/list": {
        if (!owner.canRead) return complete({ devices: [] });
        const filter = p.filter as DevicesListFilter | undefined;
        const items = this.catalog.all().filter((e) => summaryMatches(filter, e.summary, e.status));
        const { items: page, ...more } = this.page(owner, method, p, items, (e) => e.externalId);
        return complete({ ...more, devices: page.map(e => this.deviceSummary(e, owner)) });
      }
      case "devices/describe": {
        const entry = this.catalog.resolveDevice(p.deviceId as string);
        const description = servedDescription(entry, owner);
        if (p.digest !== undefined && p.digest !== description.digest) {
          throw new BhmsError("STALE", `${entry.externalId} description changed`, { field: "digest", bound: description.digest, hint: "fetch devices/describe again and review the current digest" });
        }
        return complete({ description: projectDescription(description, p) });
      }
      case "properties/read": {
        const entry = this.catalog.resolveDevice(p.deviceId as string);
        const readProperty = (name: string) => this.observations.read(owner, entry, name, p);
        if (!Array.isArray(p.properties)) return complete({ observation: await readProperty(p.property as string) });
        const batch = await readBatch(p.properties, p.maxAgeMs as number | undefined, readProperty,
          name => entry.description.properties[name]);
        return complete({ deviceId: entry.externalId, ...batch });
      }
      case "actions/invoke": {
        if (p.dryRun === true) {
          // A peer that ignores dryRun must never receive an invocation for a preview.
          return this.withPrerequisites(owner, p, true, ({ entry, forward, spec, charges, admitted }) =>
            complete({ dryRun: true, wouldAdmit: true, admitted: true, admittedArguments: admitted,
              deviceId: entry.externalId, action: forward.action, requiredResources: spec.resources,
              requiresLease: spec.requiresLease, effect: spec.effect, maxDurationMs: spec.maxDurationMs,
              projectedCharges: charges.map(({ budgetId, amount }) => ({ budgetId, amount })) }));
        }
        const requestDigest = intentDigest(p);
        // Cover a duplicate waiting for a previous admission that may fail before any intent exists.
        // A real replay still wins the key lookup, including when processing a stop.
        const waiting = new Set([p.deviceId as string]);
        this.preparing.add(waiting);
        try {
          const result = await this.journal.execute(owner, p.operationKey as string | undefined, requestDigest, key => {
            if (!this.preparing.has(waiting)) throw new BhmsError("DEVICE_UNAVAILABLE", "stopped while waiting for admission");
            return this.forwardAction(owner, p, key, requestDigest);
          });
          return this.response(owner, result, p.waitMs as number, ctx.signal);
        } finally { this.preparing.delete(waiting); }
      }
      case "operations/get":
      case "operations/wait":
      case "operations/cancel":
      case "operations/resolve": {
        if (method === "operations/wait") this.checkWait("timeoutMs", p.timeoutMs);
        const rec = this.journal.records.get(p.operationId as string);
        if (method === "operations/resolve") need(owner, "operations:resolve");
        if (method === "operations/cancel" && rec && owner.id !== rec.principal) need(owner, "admin");
        if (!this.journal.visible(rec, owner)) {
          throw new BhmsError("INVALID_ARGUMENT", `unknown operation ${JSON.stringify(p.operationId)}`, { field: "operationId", hint: "use an operationId from operations/list" });
        }
        if (method === "operations/wait") {
          if (rec.op.state === "unknown") await this.journal.refresh(rec);
          await this.journal.wait(rec, p.timeoutMs as number, ctx.signal);
        } else if (method === "operations/cancel" && this.journal.waiting.has(rec)) {
          this.recovery.cancel(rec, String(p.reason ?? "cancelled"));
        } else if (method === "operations/cancel" && this.runs.has(rec.id)) {
          this.runs.get(rec.id)!.cancel(String(p.reason ?? "cancelled"));
        } else await this.journal.refresh(rec, method, p, owner);
        return complete({ operation: this.journal.view(rec, owner) });
      }
      case "operations/list": {
        const records = [...this.journal.records.values()].filter((r) => this.journal.visible(r, owner))
          .filter(({ op }) => (!p.deviceId || op.deviceId === p.deviceId) && (!p.state || op.state === p.state)
            && (!p.parentOperationId || op.parentOperationId === p.parentOperationId)).sort((a, b) =>
            Date.parse(b.op.createdAt) - Date.parse(a.op.createdAt) || (a.id < b.id ? -1 : a.id === b.id ? 0 : 1));
        const { items, ...more } = this.page(owner, method, p, records, (rec) => rec.id);
        return complete({ operations: items.map((r) => this.journal.view(r, owner, false)), ...more });
      }
      case "leases/acquire": {
        const known = this.catalog.resources();
        const bad = (p.resources as string[]).findIndex((r) => !known.has(r));
        if (bad !== -1) throw new BhmsError("INVALID_ARGUMENT", "unknown lease resource",
          { field: `resources[${bad}]`, hint: "use the namespaced resources from devices/describe" });
        const lease = await this.leases.acquire(principal, p.resources as string[], p.ttlMs as number, p.waitMs as number | undefined,
          typeof p.priority === "number" ? p.priority : 0, ctx.signal);
        return complete({ lease: gatewayLeaseWire(lease) });
      }
      case "leases/renew": {
        const lease = await this.leases.renew(principal, p.leaseId as string, p.ttlMs as number);
        return complete({ lease: gatewayLeaseWire(lease) });
      }
      case "leases/release": {
        const lease = await this.leases.release(principal, p.leaseId as string);
        return complete({ lease: gatewayLeaseWire(lease) });
      }
      case "leases/delegate": {
        const lease = this.leases.delegate(principal, p.parentLeaseId as string, p.delegateTo as string, {
          resources: p.resources as string[] | undefined,
          ttlMs: p.ttlMs as number | undefined,
          allowedActions: p.allowedActions as string[] | undefined,
        });
        return complete({ lease: gatewayLeaseWire(lease) });
      }
      case "leases/list": {
        return complete({ leases: this.leases.listLeases(principal, owner.admin, p.resource as string | undefined).map(gatewayLeaseWire) });
      }
      case "manuals/toc":
      case "manuals/read": {
        if (!owner.canRead) need(owner, "read");
        const budgets = owner.budgets.map((b) => this.journal.budgets.state(owner.id, b) as unknown as Record<string, unknown>);
        const topo = this.topology().toWire() as Record<string, unknown>;
        const deviceId = p.deviceId as string | undefined;
        if (deviceId) {
          const entry = this.catalog.resolveDevice(deviceId);
          const desc = structuredClone(servedDescription(entry, owner)) as unknown as Record<string, unknown>;
          const allActionNames = new Set(Object.keys(entry.description.actions ?? {}));
          const allowedActionMap: Record<string, unknown> = {};
          for (const [aname, aspec] of Object.entries((desc.actions as Record<string, Record<string, unknown>> | undefined) ?? {})) {
            if (owner.canInvoke(entry.externalId, aname, entry.description.capabilities, String(aspec.effect ?? "reversible"))) {
              allowedActionMap[aname] = aspec;
            }
          }
          desc.actions = allowedActionMap;
          const allowedActions = new Set(Object.keys(allowedActionMap));
          const mctx = { principalId: principal, scopes: [...owner.scopes], budgets, topology: topo, allActionNames };
          const hasLocalOverride = this.manuals.getDeviceManual(entry.externalId) !== undefined;
          if (method === "manuals/toc") {
            const local = this.manuals.tocDevice(desc, mctx);
            if (!hasLocalOverride) {
              try {
                const upToc = await entry.upstream.call("manuals/toc", { deviceId: entry.localId });
                if (Array.isArray(upToc.sections)) {
                  const localSecs = local.sections as Array<Record<string, unknown>>;
                  const byId = new Map<string, number>();
                  localSecs.forEach((s, i) => byId.set(String(s.id), i));
                  for (const raw of upToc.sections as Array<Record<string, unknown>>) {
                    const sid = String(raw.id ?? "");
                    if (!sid || sid === "enforced_constraints") continue;
                    const idx = byId.get(sid);
                    if (idx !== undefined) {
                      if (raw.source === "authored") localSecs[idx] = raw;
                    } else {
                      byId.set(sid, localSecs.length);
                      localSecs.push(raw);
                    }
                  }
                }
                if (typeof upToc.title === "string" && upToc.title) local.title = upToc.title;
                if (typeof upToc.provenance === "string" && upToc.provenance) local.provenance = upToc.provenance;
                if (upToc.stale === true) local.stale = true;
                if (upToc.format === "device.md/1.0" || upToc.format === "legacy") local.format = upToc.format;
              } catch { /* upstream does not advertise manuals or failed: serve local synthesis */ }
            }
            return complete(local);
          }
          const requested = Array.isArray(p.sections) ? p.sections.map(String) : ["enforced_constraints"];
          if (!hasLocalOverride) {
            const nonEc = requested.filter((s) => s !== "enforced_constraints");
            if (nonEc.length > 0) {
              try {
                const upRes = await entry.upstream.call("manuals/read", {
                  deviceId: entry.localId,
                  sections: nonEc,
                });
                if (Array.isArray(upRes.sections) && upRes.sections.length > 0) {
                  const upMap = new Map<string, Record<string, unknown>>();
                  for (const s of upRes.sections as Array<Record<string, unknown>>) {
                    if (typeof s.id === "string") upMap.set(s.id, s);
                  }
                  const ec = synthesizeDeviceConstraints(desc, mctx);
                  const outSecs: Array<Record<string, unknown>> = [];
                  for (const sid of requested) {
                    if (sid === "enforced_constraints") {
                      outSecs.push(wireManualSection(ec));
                    } else if (upMap.has(sid) && (upMap.get(sid)!.source === "authored" || (sid !== "overview" && sid !== "shutdown_and_stop"))) {
                      const rawS = upMap.get(sid)!;
                      const origSource = rawS.source === "machine-synthesized" ? "machine-synthesized" : "authored";
                      const ms: ManualSection = {
                        id: sid,
                        title: typeof rawS.title === "string" && rawS.title ? rawS.title : sid,
                        content: typeof rawS.content === "string" ? rawS.content : "",
                        source: "authored",
                        ...(rawS.references && typeof rawS.references === "object" ? { references: rawS.references as Record<string, string[]> } : {}),
                      };
                      const filtered = filterSectionForScope(ms, allowedActions, allActionNames);
                      outSecs.push(wireManualSection({ ...filtered, source: origSource }));
                    } else {
                      const fallback = this.manuals.readDevice(desc, [sid], mctx);
                      outSecs.push(...(fallback.sections as Array<Record<string, unknown>>));
                    }
                  }
                  const pinnedTo: Record<string, unknown> = {};
                  if (desc.schemaDigest || desc.digest) pinnedTo.schemaDigest = desc.schemaDigest ?? desc.digest;
                  if (desc.effectiveDigest || desc.digest) pinnedTo.effectiveDigest = desc.effectiveDigest ?? desc.digest;
                  return complete({
                    target: { scope: "device", deviceId: entry.externalId },
                    title: typeof upRes.title === "string" && upRes.title ? upRes.title : `${String(desc.name ?? entry.externalId)} — Agent Manual`,
                    provenance: typeof upRes.provenance === "string" && upRes.provenance ? upRes.provenance : "operator-commissioned",
                    ...(Object.keys(pinnedTo).length > 0 ? { pinnedTo } : {}),
                    stale: Boolean(upRes.stale),
                    ttlMs: typeof upRes.ttlMs === "number" ? upRes.ttlMs : 60_000,
                    cacheScope: typeof upRes.cacheScope === "string" ? upRes.cacheScope : "private",
                    ...(upRes.format === "device.md/1.0" || upRes.format === "legacy" ? { format: upRes.format } : {}),
                    sections: outSecs,
                  });
                }
              } catch { /* fall back to local manual */ }
            }
          }
          return complete(this.manuals.readDevice(desc, requested, mctx));
        }
        const visibleDevs = this.catalog.all().map((e) => ({
          ...this.deviceSummary(e, owner),
          ...(e.description.deviceKind ? { deviceKind: e.description.deviceKind } : {}),
        })) as unknown as Array<Record<string, unknown>>;
        const sctx = { principalId: principal, scopes: [...owner.scopes], budgets, topology: topo };
        if (method === "manuals/toc") return complete(this.manuals.tocServer(visibleDevs, sctx));
        return complete(this.manuals.readServer(visibleDevs, Array.isArray(p.sections) ? p.sections.map(String) : ["enforced_constraints"], sctx));
      }
      case "stop": {
        if (!owner.hasAnyStop) need(owner, "stop");
        const reason = p.reason as string;
        const stops: DeviceStop[] = [];
        const targets: CatalogEntry[] = [];
        const ids = p.scope === "all"
          ? this.catalog.all().map(e => e.externalId).filter(id => owner.canStop(id))
          : p.deviceIds as string[];
        for (const deviceId of new Set(ids)) {
          const entry = this.catalog.get(deviceId);
          if (!entry || !owner.canStop(deviceId)) {
            stops.push({ deviceId, outcome: "failed", evidence: "none", canceledOperations: [], revokedLeases: [],
              error: new BhmsError(entry ? "UNAUTHORIZED" : "UNKNOWN_DEVICE", "cannot stop this device",
                { hint: entry ? `missing scope stop:${deviceId}` : "check devices/list" }).toOperationError() });
          } else targets.push(entry);
        }
        const exact = exactTargets(owner.gateway, p);
        if (!exact && p.scope !== "all" && targets.length > 0) {
          const coupled = this.topology().stopCoupledDevices(targets.map((t) => t.externalId));
          const seen = new Set(targets.map((t) => t.externalId));
          for (const cid of coupled) {
            if (!seen.has(cid)) {
              const extra = this.catalog.get(cid);
              if (extra && owner.canStop(cid)) { targets.push(extra); seen.add(cid); }
            }
          }
        }
        const byNs = new Map<string, typeof targets>();
        const touchedRes: string[] = [];
        for (const e of targets) {
          (byNs.get(e.namespace) ?? (() => { const a: typeof targets = []; byNs.set(e.namespace, a); return a; })()).push(e);
          touchedRes.push(...(e.description.resources ?? []));
        }
        this.routes.end((r) => targets.some((e) => r.entry.externalId === e.externalId));
        for (const e of targets) this.elicitation.cancelAllFor(e.externalId);
        // Send to all affected servers before waiting on any one of them.
        const waitMs = Math.min(Number(p.waitMs ?? 0), this.maxWaitMs);
        const limited = exact || !owner.has("stop");
        const batches = [...byNs].flatMap(([ns, entries]) => {
          const inventory = limited ? this.catalog.all().filter(e => e.namespace === ns) : undefined;
          return stopBatches(entries, inventory).map(batch => ({ ns, ...batch }));
        });
        const seen = new Map(targets.map(e => [e, this.observations.stopRequest(e)]));
        const requests = batches.map(async ({ ns, list, exactStop }) => {
          const upstream = list[0].upstream;
          const confirmationMs = Math.min(waitMs, upstream.maxWaitMs ?? 0);
          let result, error;
          try {
            if (exactStop && !upstream.supportsExactStop) throw cannotBoundStop();
            result = await upstream.call("stop", { deviceIds: stopIds(list), reason, waitMs: confirmationMs },
              { timeoutMs: waitMs + 300, ...(exactStop ? { exactStop } : {}) });
          } catch (e) {
            if (e instanceof BhmsError) error = e;
          }
          return { ns, list, upstream, error, reports: stopReports(result?.stops) };
        });
        const interrupted = this.interruptPrograms([...new Set([...targets.map(e => e.externalId),
          ...ids.filter(id => owner.canStop(id))])], reason, p.scope === "all" && owner.has("stop"));
        const topology = this.topology();
        const revoked = this.revokeStopped(touchedRes);
        for (const { ns, list, upstream, error, reports } of await Promise.all(requests)) {
          const mapped = (ids: string[] = []) => ids.flatMap((id) => this.journal.localId(upstream, ns, id) ?? []);
          for (const entry of list) {
            const deviceId = entry.externalId;
            const st = reports.get(entry.localId);
            const ok = st && (st.outcome !== "confirmed" || ["reported", "measured"].includes(st.evidence));
            const requested = [...mapped(st?.cancelRequestedOperations), ...(interrupted.get(deviceId) ?? [])];
            const stop: DeviceStop = {
              deviceId, outcome: ok ? st.outcome : "failed", evidence: ok ? st.evidence : "none",
              canceledOperations: mapped(st?.canceledOperations),
              ...(requested.length ? { cancelRequestedOperations: requested } : {}),
              revokedLeases: revoked.filter((l) => topology.overlaps(l.resources, entry.description.resources)).map((l) => l.leaseId),
            };
            if (error?.bhmsCode === "DEADLINE_EXCEEDED") stop.outcome = "initiated";
            else if (error?.bhmsCode === "UNSUPPORTED" && !error.mayHaveActed) stop.error = error.toOperationError();
            else if (!ok) stop.error = new BhmsError("DEVICE_UNAVAILABLE", "stop was not confirmed",
              { mayHaveActed: true, hint: "check the device before proceeding" }).toOperationError();
            else if (st.error) stop.error = st.error;
            try {
              if (stop.outcome === "confirmed") this.journal.liftInhibition(deviceId, upstream);
              // A peer with an active event stream may already have delivered
              // this request. A peer without one still needs a local stop record.
              if (this.observations.stopRequest(entry) === seen.get(entry)) {
                this.journal.events.append("stop", { deviceId, severity: "critical", data: { outcome: stop.outcome, reason } });
              }
              if (st?.detail === "degraded-audit" || !this.journal.store.writable) stop.detail = "degraded-audit";
            } catch { stop.detail = "degraded-audit"; }
            stops.push(stop);
          }
        }
        return complete({ stops });
      }
      case "subscriptions/listen":
        return listen({
          policy: this.policy, deviceListeners: this.deviceListeners, closingSignal: this.closing.signal,
          events: this.journal.events, journal: this.journal,
          observations: { subscribe: (...args) => this.observations.subscribe(owner, ...args) },
          devices: {
            has: (id) => !!this.catalog.get(id),
            get: (id) => {
              const entry = this.catalog.get(id);
              return entry && catalogDevice(entry.description);
            },
          },
        }, owner, ctx.peer, p.notifications as never, ctx.signal, authenticate);
      case "events/read":
        return complete(this.journal.events.read({ after: p.after as string | undefined,
          deviceId: p.deviceId as string | undefined, types: p.types as string[] | undefined,
          limit: Math.min((p.limit as number | undefined) ?? 100, this.maxPageSize) }));
      case "programs/register": {
        const prog = p.program as Record<string, unknown>;
        const { digest: progDigest, info } = planProgram(this.catalog, owner, prog, this.journal.store.durable);
        const stored = { digest: progDigest, program: prog, info };
        this.journal.store.writeProgram(stored);
        this.journal.store.sync();
        this.journal.programs.set(progDigest, stored);
        return complete({ info });
      }
      case "programs/get": {
        const stored = this.journal.programs.get(p.digest as string);
        if (!stored) throw new BhmsError("INVALID_ARGUMENT", `unknown program digest ${p.digest}`, { field: "digest", hint: "choose a registered digest from programs/list" });
        return complete({ program: stored.program, info: stored.info });
      }
      case "programs/list": {
        const programs = [...this.journal.programs.values()].sort((a, b) => a.digest.localeCompare(b.digest));
        const { items, ...more } = this.page(owner, method, p, programs, (rec) => rec.digest);
        return complete({ programs: items.map((s) => s.info), ...more });
      }
      case "programs/validate": {
        const prog = p.program as Record<string, unknown> | undefined;
        if (!prog || !Array.isArray(prog.steps)) {
          return complete({ valid: false, error: new BhmsError("INVALID_ARGUMENT", "program must have steps").toOperationError() });
        }
        try {
          const runner = owner.programGrant(digest(prog)) ? grantedPrincipal(owner, prog) : owner;
          const plan = planProgram(this.catalog, runner, prog, this.journal.store.durable);
          if (p.arguments !== undefined) admitArguments(prog.input as JsonSchema, p.arguments as Record<string, unknown>);
          return complete({ valid: true, digest: plan.digest, info: plan.info });
        } catch (error) {
          if (!(error instanceof BhmsError)) throw error;
          return complete({ valid: false, error: error.toOperationError() });
        }
      }
      case "programs/run":
        return this.runProgram(owner, p, ctx.signal);
      case "blobs/write": {
        const cleaned = String(p.dataBase64).replace(/\s+/g, "");
        if (!/^[A-Za-z0-9+/]*={0,2}$/.test(cleaned) || cleaned.length % 4 !== 0) {
          throw new BhmsError("INVALID_ARGUMENT", "invalid base64 payload", { field: "dataBase64", hint: "encode the bytes in dataBase64 using padded base64" });
        }
        const data = Buffer.from(cleaned, "base64");
        if (p.targetDeviceId !== undefined) {
          need(owner, "read");
          return complete({ blob: await this.media.write(owner, p.targetDeviceId as string, data, p.mediaType as string, p.ttlMs as number | undefined) });
        }
        return complete({ blob: this.blobs.write(data, p.mediaType as string, p.ttlMs as number | undefined, principal) });
      }
      case "blobs/read": {
        const { blob, data } = await this.media.read(owner, p.blobId as string, p.offset as number | undefined, p.length as number | undefined);
        return complete({ blob, dataBase64: data.toString("base64") });
      }
      case "blobs/delete":
        return complete({ deleted: await this.media.delete(owner, p.blobId as string) });
      case "streams/open": {
        const bound = streamBinding(ctx, p);
        if (p.delivery === "unix-shm") {
          throw new BhmsError("UNSUPPORTED", "this gateway cannot relay a shared memory descriptor",
            { field: "delivery", hint: "use inline-base64 or blob-ref" });
        }
        if (p.delivery === "ws-binary") {
          const ws = ctx.session.transport;
          if (!(ws instanceof WsTransport) || (p.direction && p.direction !== "source")) {
            throw new BhmsError("UNSUPPORTED", "binary delivery requires a WebSocket source",
              { field: "delivery", hint: "use inline-base64 with streams/push for sinks" });
          }
          return complete(await this.routes.open(owner, p, {
            session: ctx.session, signal: ctx.signal,
            send: frame => {
              const current = authenticate();
              if (current.id !== owner.id || !current.canRead || ctx.session.closed) {
                throw new BhmsError("UNAUTHORIZED", "binary subscription ended");
              }
              return ws.sendBinary(frame);
            },
          }));
        }
        return complete(await this.routes.open(owner, p, bound ? { session: ctx.session, signal: ctx.signal } : undefined));
      }
      case "streams/pipe":
        return complete(await this.routes.pipe(owner, p));
      case "streams/push":
      case "streams/pull":
      case "streams/stats":
      case "streams/close":
        return complete(await this.routes.call(owner, method, p));
      default: {
        // A shared upstream credential cannot delegate an arbitrary extension's effects.
        need(owner, "admin");
        if (typeof p.deviceId === "string") {
          const entry = this.catalog.get(p.deviceId);
          if (entry) {
            const { _meta, ...wire } = p;
            return complete(await entry.upstream.call(method, { ...wire, deviceId: entry.localId }));
          }
        }
        throw new JsonRpcError(METHOD_NOT_FOUND, `Method not found: ${method}`);
      }
    }
  }

  private checkWait(field: string, value: unknown): void {
    if (Number(value) > this.maxWaitMs) throw new BhmsError("OUT_OF_RANGE", `${field} exceeds the server limit`,
      { field, bound: { maximum: this.maxWaitMs }, hint: `use ${field} of at most ${this.maxWaitMs}` });
  }

  private async response(owner: Principal, result: { operation: Operation; replayed: boolean }, waitMs: number, signal?: AbortSignal) {
    const rec = this.journal.records.get(result.operation.operationId)!;
    if (waitMs) await this.journal.wait(rec, Math.min(waitMs, this.maxWaitMs), signal);
    return { resultType: "complete", operation: this.journal.view(rec, owner, false), replayed: result.replayed };
  }

  /** No await between checking a budget here and journal.begin in send. */
  private prepare(owner: Principal, p: Record<string, unknown>) {
    if (!owner.canRead) throw new BhmsError("UNKNOWN_DEVICE", "unknown device", { field: "deviceId", hint: "select a device from devices/list" });
    const entry = this.catalog.resolveDevice(p.deviceId as string);
    const name = p.action as string;
    const desc = servedDescription(entry, owner);
    const spec = entry.description.actions[name];
    if (!Object.hasOwn(entry.description.actions, name)) throw new BhmsError("UNKNOWN_ACTION", "unknown action", { field: "action", hint: `the actions are ${Object.keys(desc.actions).sort().join(", ")}` });
    if (!owner.canInvoke(entry.externalId, name, desc.capabilities, spec.effect) || !desc.actions[name]) {
      throw new BhmsError("UNAUTHORIZED", "action outside the principal's authority",
        { field: "action", hint: `check scope invoke:${entry.externalId}/${name} and policy bounds` });
    }
    if (p.descriptionDigest !== undefined && p.descriptionDigest !== desc.digest) {
      throw new BhmsError("STALE", `${entry.externalId} description changed`, { field: "descriptionDigest", bound: desc.digest, hint: "review the new descriptionDigest from devices/describe" });
    }
    const { admitted } = admitArguments(spec.input, p.arguments as Record<string, unknown>, "arguments",
      owner.boundsFor(entry.externalId, name));
    if (p.require && spec.completionEvidence !== "measured") {
      throw new BhmsError("UNSUPPORTED", "action cannot provide measured verification", { field: "require", hint: "select an action with measured completion evidence" });
    }
    const lease = this.leases.admit(owner.id, p.leaseId as string | undefined, spec.resources, spec.requiresLease,
      `${entry.externalId}/${name}`);
    const upstreamLease = lease?.upstreamLeases.get(entry.namespace);
    if (entry.status === "offline") throw new BhmsError("DEVICE_UNAVAILABLE", "device is offline");
    this.journal.guard(spec.resources, this.topology());
    const charges = this.journal.budgets.charges(owner, entry.externalId, name, admitted, spec.input);
    const forward = {
      deviceId: entry.localId, action: name, arguments: this.media.argumentsFor(owner, entry, p.arguments), descriptionDigest: entry.upstreamDigest,
      ...(upstreamLease !== undefined ? { leaseId: upstreamLease } : {}),
      ...(p.deadlineMs !== undefined ? { deadlineMs: p.deadlineMs } : {}),
      ...(p.require !== undefined ? { require: p.require } : {}),
    };
    return { entry, spec, lease, admitted, charges, forward };
  }

  /** Keep stop tracking live across acquisition up to the synchronous start of send.
   * Recompute the lease, budget and admission after any asynchronous evidence check. */
  private async withPrerequisites<T>(owner: Principal, p: Record<string, unknown>, preview: boolean,
                                     proceed: (plan: ReturnType<Gateway["prepare"]>, verify?: () => void) => T): Promise<T> {
    const plan = this.prepare(owner, p);
    const requirements = plan.spec.requiresFresh ?? [];
    if (!requirements.some(r => preview || r.deviceId)) return proceed(plan);
    const devices = new Set([plan.entry.externalId, ...requirements.flatMap(r => r.deviceId ?? [])]);
    this.preparing.add(devices);
    try {
      const verify = await this.observations.requirements(owner, plan.entry, requirements, preview,
        () => this.closed || !this.preparing.has(devices));
      const ready = this.prepare(owner, p);
      verify();
      // The durable journal can yield before its final verify(). Keep this stop
      // registration live until the send settles, including on a rejected send.
      return await proceed(ready, verify);
    } finally { this.preparing.delete(devices); }
  }

  private async forwardAction(owner: Principal, p: Record<string, unknown>, key: string, requestDigest: string,
                              parentOperationId?: string, deadlineMono?: number): Promise<GatewayRecord> {
    this.checkWait("waitMs", p.waitMs);
    return this.withPrerequisites(owner, p, false, (plan, verify) => {
      if (deadlineMono === undefined) return this.sendAction(owner, p, key, requestDigest, plan, parentOperationId, verify);
      // Evidence acquisition may already have spent the child's remaining time.
      const remaining = () => {
        const ms = Math.floor(deadlineMono - performance.now());
        if (ms < 1) throw new BhmsError("DEADLINE_EXCEEDED", "program child deadline expired before forwarding");
        return ms;
      };
      const deadlineMs = remaining();
      plan.forward.deadlineMs = deadlineMs;
      return this.sendAction(owner, { ...p, deadlineMs }, key, requestDigest, plan, parentOperationId, () => {
        verify?.();
        remaining();
      });
    });
  }

  private async sendAction(owner: Principal, p: Record<string, unknown>, key: string, requestDigest: string,
                     plan: ReturnType<Gateway["prepare"]>, parentOperationId?: string, verify?: () => void) {
    const { entry, spec, lease, admitted, charges, forward } = plan;
    const now = Date.now();
    const id = newId("gop");
    const request = { ...forward, operationKey: upstreamKey(this.gatewayId, owner.id, key), waitMs: 0 };
    const op: Operation = {
      operationId: id, operationKey: key, keyOrigin: parentOperationId ? "derived" : p.operationKey ? "client" : "server",
      kind: "action", deviceId: entry.externalId, action: forward.action, arguments: p.arguments as Record<string, unknown>,
      requestDigest, state: "dispatching", effect: "none", cancel: { state: "none" }, createdAt: iso(now), updatedAt: iso(now),
      ...(parentOperationId ? { parentOperationId } : {}),
      ...(p.require ? { require: p.require as Operation["require"] } : {}),
      ...(lease ? { leaseId: lease.leaseId, fence: lease.fence } : {}),
      ...(typeof p.deadlineMs === "number" ? { deadlineAt: iso(now + p.deadlineMs) } : {}),
    };
    const devices = new Set([entry.externalId, ...(spec.requiresFresh ?? []).flatMap(r => r.deviceId ?? [])]);
    const parent = parentOperationId ? this.journal.records.get(parentOperationId) : undefined;
    const cancel = parent?.op.cancel.state;
    this.preparing.add(devices);
    try {
      return await this.journal.send({
        id, principal: owner.id, op, history: [], admitted, budgetCharges: charges, resources: spec.resources,
        effectClass: spec.effect, completionEvidence: spec.completionEvidence, cancelSupported: spec.cancel === "supported",
        onLeaseLoss: spec.onLeaseLoss ?? "finish", maxDurationMs: spec.maxDurationMs,
        gateway: { namespace: entry.namespace, identity: entry.upstream.identity, request, pending: true },
      }, entry.upstream, () => {
        if (this.closed || !this.preparing.has(devices) || cancel !== parent?.op.cancel.state) {
          return "cancel";
        }
        if (typeof p.deadlineMs === "number" && Date.now() >= now + p.deadlineMs) {
          throw new BhmsError("DEADLINE_EXCEEDED", "the deadline expired before forwarding");
        }
        // The append already reserved the budget under the admitted policy (BHMS-AUTH-013).
        // Only recheck the time-dependent facts. Never charge a second reservation here.
        if (this.catalog.get(entry.externalId) !== entry || entry.status === "offline") {
          throw new BhmsError("DEVICE_UNAVAILABLE", "the instrument changed before forwarding");
        }
        const held = this.leases.admit(owner.id, lease?.leaseId, spec.resources, spec.requiresLease,
          `${entry.externalId}/${forward.action}`);
        if (held?.upstreamLeases.get(entry.namespace) !== forward.leaseId) {
          throw new BhmsError("STALE", "the upstream lease changed before forwarding");
        }
        this.journal.guard(spec.resources, this.topology());
        verify?.();
      });
    } finally { this.preparing.delete(devices); }
  }

  private async runProgram(owner: Principal, p: Record<string, unknown>, signal: AbortSignal): Promise<HandlerResult> {
    const programDigest = p.program ? digest(p.program) : p.digest as string;
    const requestDigest = digest({ method: "programs/run", digest: programDigest, arguments: p.arguments,
      ...(p.deadlineMs !== undefined ? { deadlineMs: p.deadlineMs } : {}) });
    const result = await this.journal.execute(owner, p.operationKey as string | undefined, requestDigest, (key) => {
      this.checkWait("waitMs", p.waitMs);
      if (!owner.canRunProgram(programDigest)) need(owner, "programs:run");
      return this.executeProgram(owner, p, key, programDigest, requestDigest);
    });
    return this.response(owner, result, p.waitMs as number, signal);
  }

  private async executeProgram(owner: Principal, p: Record<string, unknown>, key: string, programDigest: string,
                               requestDigest: string): Promise<GatewayRecord> {
    const principal = owner.id;
    const program = (p.program as Record<string, unknown> | undefined) ?? this.journal.programs.get(p.digest as string)?.program;
    if (!program) throw new BhmsError("INVALID_ARGUMENT", "unknown program digest", { field: "digest", hint: "use a registered digest from programs/list" });
    const runner = owner.programGrant(programDigest) ? grantedPrincipal(owner, program) : owner;
    const plan = planProgram(this.catalog, runner, program, this.journal.store.durable);
    const args = p.arguments as Record<string, unknown>;
    const { admitted } = admitArguments(program.input as JsonSchema, args);
    let checked: Awaited<ReturnType<typeof verifyEquipment>> | undefined;
    if (program.resumable) {
      const devices = new Set<string>(plan.info.devices);
      this.preparing.add(devices);
      try {
        checked = await verifyEquipment(this.catalog, plan);
        if (!this.preparing.has(devices) || this.closed) throw new BhmsError("BUSY", "program stopped before admission");
        checked.check();
      } finally { this.preparing.delete(devices); }
    }
    const opId = newId("gwprog");
    const leaseId = p.leaseId as string | undefined;

    const lease = leaseId || plan.leaseResources.length ? this.leases.check(principal, leaseId, plan.leaseResources) : undefined;
    if (lease) {
      for (const step of plan.sharedSteps) {
        if (this.topology().overlaps(lease.resources, step.resources)) this.leases.check(principal, leaseId, step.resources);
      }
    }
    this.journal.guard(plan.info.resources, this.topology());
    const time = Date.now();
    const maxDurationMs = Math.min(program.maxDurationMs as number, (p.deadlineMs as number | undefined) ?? Infinity);
    const op: Operation = {
      operationId: opId, operationKey: key, keyOrigin: p.operationKey ? "client" : "server", kind: "program",
      programDigest, requestDigest, arguments: args, state: "running", cancel: { state: "none" }, effect: "none",
      progress: { stepsCompleted: 0, stepsTotal: plan.info.maxExecutedSteps },
      ...(p.deadlineMs !== undefined ? { deadlineAt: iso(time + Number(p.deadlineMs)) } : {}),
      createdAt: iso(time), updatedAt: iso(time),
      ...(lease ? { leaseId: lease.leaseId, fence: lease.fence } : {}),
    };
    const record: GatewayRecord = {
      id: opId, principal, op, history: [], admitted, resources: plan.info.resources, effectClass: "none", completionEvidence: "none",
      cancelSupported: true, onLeaseLoss: "finish", maxDurationMs, gateway: {},
    };
    if (checked) {
      record.programContext = { authority: authority(runner), equipment: checked.contracts };
      record.gateway.checkpoint = checkpoint(record, program, checked.cursors, admitted, 0, []);
    }
    this.journal.begin(record);
    this.launch(record, plan, runner);
    return record;
  }

  private launch(record: GatewayRecord, plan: Plan, runner: Principal): void {
    const opId = record.id;
    const run = new GatewayRun(record, plan, runner, this.catalog, this.journal, this.leases, this.observations,
      (params, childKey, deadline) => this.forwardAction(runner, params, childKey, intentDigest(params), opId, deadline));
    this.runs.set(opId, run);
    run.done = run.drive().catch(() => {
      this.journal.update(record, { ...record.op, state: "unknown", effect: "unknown", error: unknownError("program outcome unavailable") });
    }).finally(() => this.runs.delete(opId));
    void run.done.catch(() => undefined); // persistence failure already disabled new work
  }

  private revokeStopped(resources: string[]) {
    const revoked = this.leases.revokeCovering(resources);
    for (const lease of revoked) {
      void this.leases.releaseUpstream(lease);
      try { this.journal.events.append("lease.revoked", { severity: "warning", data: { leaseId: lease.leaseId } }); }
      catch { /* never block stop on an unavailable journal */ }
    }
    return revoked;
  }

  private interruptPrograms(ids: string[], reason: string, all = false): Map<string, string[]> {
    const interrupted = new Map<string, string[]>();
    for (const devices of this.preparing) {
      if (all || ids.some(id => devices.has(id))) this.preparing.delete(devices);
    }
    for (const rec of this.journal.waiting) {
      const hits = ids.filter(id => Object.hasOwn(rec.programContext!.equipment, id));
      if (!all && !hits.length) continue;
      try { this.recovery.cancel(rec, reason, true); } catch { /* any failed persistence blocks new work */ }
      for (const id of hits) interrupted.set(id, [...(interrupted.get(id) ?? []), rec.id]);
    }
    for (const run of this.runs.values()) {
      const hits = ids.filter((id) => run.plan.info.devices.includes(id));
      if (!all && !hits.length) continue;
      try { run.cancel(reason, true); } catch { /* abort still takes effect if the journal failed */ }
      for (const id of hits) interrupted.set(id, [...(interrupted.get(id) ?? []), run.rec.id]);
    }
    return interrupted;
  }
}
