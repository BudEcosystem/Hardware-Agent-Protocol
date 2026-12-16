import { REGISTRY_EXTENSION, SEARCH_METHOD } from "../registry.js";
import { CATALOG_EXTENSION, CATALOG_METHOD } from "../catalog-search.js";
import { STREAM_EXTENSION, streamBinding } from "../stream-support.js";
import { CatalogSearch } from "./catalog-search.js";
import { summaryMatches } from "./word-score.js";
export { summaryMatches, textScore, wordScore } from "./word-score.js";
import { STOP_SCOPE, exactTargets } from "../stop-scope.js";
import { LOOKUP_EXTENSION, LOOKUP_METHOD, checkJournal, lookupOperation } from "../operation-lookup.js";
/**
 * `DeviceServer`: a complete, honest BHMS server for devices declared with plain method calls.
 *
 * A working server in about fifteen lines:
 *
 * ```ts
 * import { DeviceServer, range } from "@bhms/sdk";
 *
 * const srv = new DeviceServer("bench-stage");
 * const stage = srv.device("stage-z", { capabilities: ["bhms.axis.linear"], resources: ["stage-z"] });
 * stage.property("position", { unit: "um", evidence: "measured" }, () => encoder.read());
 * stage.action("move_to", {
 *   effect: "reversible", idempotency: "absolute", maxDurationMs: 5000, cancel: "supported",
 *   input: { target: range(0, 200, "um") }, output: { position: "um" },
 * }, async (ctx, { target }) => {
 *   await motor.move(target as number, ctx.cancelled);
 *   return { position: await ctx.verify("position", (v) => Math.abs((v as number) - (target as number)) < 0.5) };
 * });
 * await srv.run();   // stdio by default; srv.run("unix:/run/stage.sock"), srv.run("ws://127.0.0.1:8765")
 * ```
 *
 * It implements every method of the schema's `x-bhms-methods` except `programs/*`: `server/discover`, `devices/*`,
 * `properties/read`, `actions/invoke`, `operations/*`, `stop`, `subscriptions/listen`, `leases/*` and `events/read`, over
 * the durable runtime in this directory (an append-only JSON-lines journal under `stateDir`, recovered before the first
 * request is answered, BHMS-OPS-080). The `programs` capability is not advertised, so `programs/*` answers `UNSUPPORTED`
 * naming it (BHMS-LIF-013).
 *
 * Authentication comes from the transport (BHMS-SEC-001, {@link Policy}): the stdio parent and same-user Unix peers are
 * `admin`; WebSocket clients present a bearer token. TCP listens on loopback only.
 *
 * Thread-safety: one event loop; declare devices before `start()` (later declarations are announced with
 * `notifications/devices/listChanged`).
 */
import { randomBytes, timingSafeEqual } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { BhmsError, JsonRpcError } from "../errors.js";
import type { ActionsInvokeParams, DeviceDescription, DeviceStop, DevicesListFilter, Event } from "../generated/types.js";
import { METHODS } from "../generated/types.js";
import { SDK_PROTOCOL_VERSION as PROTOCOL_VERSION, SUPPORTED_VERSIONS } from "../version.js";
import { Session, type RequestContext, type Transport, type HandlerResult, METHOD_NOT_FOUND } from "../jsonrpc/session.js";
import { loadSchema, validateDef } from "../schema.js";
import { listenUnix, type Listener } from "../transport/socket.js";
import { stdioServerTransport } from "../transport/stdio.js";
import { listenTls, type TlsServerOptions } from "../transport/tls.js";
import { listenWebSocket, WsTransport, type WsListener } from "../transport/websocket.js";
import { listenHttp, type HttpListener } from "../transport/http.js";
import { BudgetLedger, budgetMatches, budgetUnit } from "./budgets.js";
import { Principal, PolicyTable, checkCallerMeta, defaultPolicy, tokenDigest, type Policy, type PolicyDocument } from "./authority.js";
import { Device, DescriptionError, type DeviceOptions } from "./device.js";
import { ElicitationManager } from "./elicitation.js";
import { EventLog } from "./events.js";
import { Executor } from "./executor.js";
import { LeaseManager, leaseWire, type Lease } from "./leases.js";
import { listen } from "./listen.js";
import { ManualStore, type ManualDocument } from "./manuals.js";
import { readBatch } from "./observationAge.js";
import { ObservationHub } from "./observations.js";
import { DEFAULT_PROGRAM_LIMITS, ProgramRunner, type ProgramLimits } from "./programs.js";
import { Journal, type OperationRecord } from "./operations.js";
import type { OperatorResolution } from "./resolution.js";
import { JournalStore, MemoryStore, StoreError, type Store } from "./store.js";
import { BlobStore, encodeWsBinaryFrame, StreamManager, type StreamDirection } from "./streams.js";
import { sleep } from "./time.js";
import { ResourceTopology } from "./topology.js";

export type ExtensionHandler = (params: Record<string, unknown>, ctx: RequestContext) => Promise<Record<string, unknown>>;

export interface DeviceServerOptions {
  version?: string;
  title?: string;
  /** Guidance for models; untrusted text (BHMS-SEC-020). */
  instructions?: string;
  /** Directory of the journal (default `$BHMS_STATE_DIR`, else `$XDG_STATE_HOME/bhms`, else `~/.local/state/bhms`). */
  stateDir?: string;
  /** `"memory"` for a non-durable store (new epoch every start), or a custom {@link Store}. Default: durable journal. */
  store?: "memory" | Store;
  policy?: Policy;
  /**
   * Serve several principals from a policy document (`{"principals": {name: {tokens, scopes, bounds?}}}`): bearer tokens over
   * WebSocket resolve to the named principals, the server advertises `capabilities.authority` when the policy is
   * multi-principal, and {@link DeviceServer.setPolicy} replaces it at run time. Takes precedence over `policy`.
   */
  policyDocument?: PolicyDocument;
  /** Bearer token granting `admin` over WebSocket (default `$BHMS_TOKEN`). */
  token?: string;
  /** How long keys and settled operations are kept (>= 86 400, BHMS-OPS-034). */
  keyRetentionS?: number;
  eventRetentionS?: number;
  maxWaitMs?: number;
  maxPageSize?: number;
  leaseMinTtlMs?: number;
  leaseMaxTtlMs?: number;
  leaseMaxWaitMs?: number;
  /** Queued operations per device before `BUSY`. */
  queueLimit?: number;
  observationMinIntervalMs?: number;
  /** How long a cancelled handler may take to terminate after a duration bound. */
  cancelGraceMs?: number;
  maxMessageBytes?: number;
  /** Serve `programs/*` with a durable registry (default true). */
  programs?: boolean;
  /** Program limits (§8.1); servers may advertise lower values than the defaults, never higher. */
  programLimits?: Partial<ProgramLimits>;
  /** Validate every result against the schema before sending (conformance mode). */
  strict?: boolean;
  /**
   * Seconds between periodic liveness probes of every device that declares a probe without its own `intervalS` (default: off;
   * the probe then runs once at start). A failed probe makes the device `offline` (BHMS-DEV-012).
   */
  livenessIntervalS?: number;
  /** Bound in seconds of one call of a device's reconcile hook (default 10); no answer leaves the operation `unknown`. */
  reconcileTimeoutS?: number;
  maxBlobBytes?: number;
  blobDefaultTtlMs?: number;
  maxConcurrentStreams?: number;
  tls?: TlsServerOptions;
  oauthResourceMetadata?: Record<string, unknown>;
  log?: (message: string) => void;
}

function defaultStateDir(): string {
  if (process.env.BHMS_STATE_DIR) return process.env.BHMS_STATE_DIR;
  return join(process.env.XDG_STATE_HOME || join(homedir(), ".local", "state"), "bhms");
}

const EXTENSION_NAME = /^(x-[a-z0-9-]+\/[a-z0-9_.-]+|[a-z][a-z0-9-]*\.[a-z0-9.-]+(?:\/[a-z0-9_.-]+){1,3})$/;
/** Preserve the required descriptor fields and the full digest for later admission. */
export function projectDescription(description: DeviceDescription, params: Record<string, unknown>): DeviceDescription {
  if (!Array.isArray(params.sections) || !params.sections.length) return description;
  const wanted = new Set(params.sections.map(String));
  const names = Array.isArray(params.names) ? new Set(params.names.map(String)) : undefined;
  const out = { ...description };
  for (const section of ["properties", "actions"] as const) {
    const entries = Object.entries(description[section]);
    out[section] = wanted.has(section)
      ? Object.fromEntries(entries.filter(([name]) => !names || names.has(name))) : {};
  }
  for (const key of ["events", "mediation", "topology"] as const) if (!wanted.has(key)) delete out[key];
  return out;
}

export const V04_METHODS = new Set([
  "manuals/toc",
  "manuals/read",
  "streams/push",
  "streams/pipe",
  "leases/delegate",
  "leases/list",
  "programs/validate",
]);

function limit(requested: number | undefined, max: number, def = 100): number {
  return Math.min(requested ?? Math.min(def, max), max);
}

function encodeCursor(kind: string, value: string): string {
  return Buffer.from(`${kind}:${value}`).toString("base64url");
}

function decodeCursor(kind: string, cursor: string): string {
  const text = Buffer.from(cursor, "base64url").toString("utf8");
  if (!text.startsWith(`${kind}:`) || encodeCursor(kind, text.slice(kind.length + 1)) !== cursor) {
    throw new BhmsError("INVALID_ARGUMENT", "malformed or foreign cursor", { field: "cursor", hint: "pass the nextCursor of the previous call unchanged" });
  }
  return text.slice(kind.length + 1);
}

/**
 * The `UNKNOWN_DEVICE` refusal for `deviceId`. `visible` are the ids the caller may read (empty when it may read none,
 * BHMS-DEV-010): ids that equal the request ignoring case, or that end in `/<request>` (the same device behind a gateway
 * namespace), are named in `hint` and listed in `bound` (BHMS-DEV-014).
 */
export function unknownDevice(deviceId: string, visible: Iterable<string>, field: string | undefined = "deviceId"): BhmsError {
  const wanted = deviceId.toLowerCase();
  const candidates = [...visible].filter((v) => v.toLowerCase() === wanted || v.toLowerCase().endsWith("/" + wanted)).sort().slice(0, 5);
  if (candidates.length > 0) {
    return new BhmsError("UNKNOWN_DEVICE", `no device ${JSON.stringify(deviceId)}`, { field, bound: candidates, hint: `did you mean ${candidates.join(" or ")}? devices/list shows the devices you can use` });
  }
  return new BhmsError("UNKNOWN_DEVICE", `no device ${JSON.stringify(deviceId)}`, { field, hint: "devices/list shows the devices you can use" });
}

function waitError(field: string, value: number, max: number): BhmsError {
  return new BhmsError("OUT_OF_RANGE", `${field} ${value} is above the maximum ${max}`, { field, bound: { maximum: max }, hint: `use ${field} of at most ${max}` });
}

export class DeviceServer {
  readonly devices = new Map<string, Device>();
  /** The principal of a peer under the current policy; replaced as a whole by {@link setPolicy}. */
  policy: Policy;
  /** The current policy table when the server was given a `policyDocument`. */
  table?: PolicyTable;
  readonly sessions = new Set<Session>();
  readonly deviceListeners = new Set<() => void>();
  readonly closingController = new AbortController();
  private readonly catalogSearch = new CatalogSearch();
  private readonly extensionInfo: Record<string, Record<string, unknown>> = {};
  private readonly extensionMethods = new Map<string, ExtensionHandler>();
  private readonly stopHooks: Array<(deviceIds: string[], reason: string) => Promise<void> | void> = [];
  private readonly leaseEndHooks: Array<(lease: Lease, reason: "expired" | "revoked" | "released") => void> = [];
  private listeners: Array<Listener | WsListener | HttpListener> = [];
  private started = false;
  /** `start()` finished: a device that returns from now on triggers its reconcile hook (BHMS-OPS-082). */
  private ready = false;
  private closed = false;
  private readonly livenessTimers = new Map<string, NodeJS.Timeout>();
  private readonly returning = new Map<string, Promise<void>>();
  private readonly returnAgain = new Set<string>();
  private journalOk = true;
  readonly opts: Required<Pick<DeviceServerOptions, "version" | "keyRetentionS" | "eventRetentionS" | "maxWaitMs" | "maxPageSize" | "leaseMinTtlMs" | "leaseMaxTtlMs" | "leaseMaxWaitMs" | "queueLimit" | "observationMinIntervalMs" | "cancelGraceMs" | "maxMessageBytes" | "strict" | "reconcileTimeoutS">> & DeviceServerOptions;

  // set by start()
  store!: Store;
  journal!: Journal;
  events!: EventLog;
  observations!: ObservationHub;
  leases!: LeaseManager;
  executor!: Executor;
  programs?: ProgramRunner;
  budgets!: BudgetLedger;
  readonly blobs: BlobStore;
  readonly streams: StreamManager;
  readonly manuals: ManualStore;
  readonly elicitation: ElicitationManager;
  readonly programLimits: ProgramLimits;
  private readonly busQueues = new Map<string, Promise<unknown>>();

  constructor(readonly name: string, options: DeviceServerOptions = {}) {
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(name)) throw new RangeError(`server name ${JSON.stringify(name)} must be 1-128 characters of [A-Za-z0-9._-]`);
    if ((options.keyRetentionS ?? 7 * 86400) < 86_400) throw new RangeError("keyRetentionS must be at least 86400 (BHMS-OPS-034)");
    if (options.livenessIntervalS !== undefined && !(options.livenessIntervalS > 0)) throw new RangeError("livenessIntervalS must be positive (leave it out to keep periodic liveness probes off)");
    if (options.reconcileTimeoutS !== undefined && !(options.reconcileTimeoutS > 0)) throw new RangeError("reconcileTimeoutS must be positive");
    this.opts = {
      version: "0.1.0", keyRetentionS: 7 * 86400, eventRetentionS: 7 * 86400, maxWaitMs: 60_000, maxPageSize: 500, leaseMinTtlMs: 1000,
      leaseMaxTtlMs: 600_000, leaseMaxWaitMs: 30_000, queueLimit: 64, observationMinIntervalMs: 50, cancelGraceMs: 1000,
      maxMessageBytes: 4_194_304, strict: false, reconcileTimeoutS: 10, ...options,
    };
    this.blobs = new BlobStore({ maxBytes: options.maxBlobBytes, defaultTtlMs: options.blobDefaultTtlMs });
    this.streams = new StreamManager(this.blobs, {
      maxConcurrent: options.maxConcurrentStreams,
      admitLease: (principal, deviceId, source, leaseId) => {
        const dev = this.visibleDevice(principal, deviceId);
        this.leases.admit(principal.id, leaseId, dev.resources, false, deviceId + "/" + source);
      },
    });
    this.manuals = new ManualStore(name);
    this.elicitation = new ElicitationManager();
    this.programLimits = { ...DEFAULT_PROGRAM_LIMITS, ...options.programLimits };
    const token = options.token ?? process.env.BHMS_TOKEN;
    this.opts.token = token;
    this.policy = options.policy ?? defaultPolicy;
    if (options.policyDocument) this.adoptTable(options.policyDocument);
  }

  /** Install a policy table; a configured bearer token stays an `admin` principal `token` (it is never lost by a reload). */
  private adoptTable(doc: PolicyDocument): void {
    const principals = { ...doc.principals };
    if (this.opts.token && !("token" in principals)) principals.token = { tokens: [tokenDigest(this.opts.token)], scopes: ["admin"] };
    const table = new PolicyTable({ principals });
    this.checkBudgetPolicy(table);
    this.table = table;
    this.policy = (peer) => table.principalFor(peer);
  }

  private checkBudgetPolicy(table: PolicyTable): void {
    for (const principal of table.principals) for (const budget of principal.budgets) {
      for (const dev of this.devices.values()) for (const action of dev.actions.values()) {
        if (budgetMatches(budget, dev.deviceId, action.name) && !budgetUnit(budget, action.input)) {
          throw new RangeError(`budget ${budget.id} cannot measure ${dev.deviceId}/${action.name} (BHMS-AUTH-031)`);
        }
      }
    }
  }

  /**
   * Replace the policy with a new document: bounds that widen a device bound or name unknown actions are refused (the old
   * policy stays, BHMS-SEC-011); otherwise the new policy governs every later request at once (BHMS-SEC-012), leases of a
   * principal that lost the `lease` scope are revoked (BHMS-AUTH-013), `policy.changed` is recorded and subscriptions
   * re-check their principal. Operations already admitted continue.
   */
  setPolicy(doc: PolicyDocument): void {
    const before = this.table?.principals ?? [];
    new PolicyTable(doc).checkBounds((id) => this.devices.get(id)?.description());
    this.adoptTable(doc);
    if (!this.started) return;
    for (const old of before) {
      const now = this.table!.principals.find((p) => p.id === old.id);
      if (old.has("lease") && !now?.has("lease")) this.leases.revokePrincipal(old.id);
    }
    this.events.append("policy.changed", { message: "the authorization policy changed" });
  }

  // ------------------------------------------------------------------------------------------------ declaration

  /** Declare a device (see {@link Device}). */
  device(deviceId: string, options: DeviceOptions = {}): Device {
    if (this.devices.has(deviceId)) throw new RangeError(`device ${JSON.stringify(deviceId)} is already declared (BHMS-DEV-001)`);
    const dev = new Device(this, deviceId, options);
    this.devices.set(deviceId, dev);
    if (this.started) {
      dev.description();
      this.deviceChanged(dev);
    }
    return dev;
  }

  /** Attach a server-level Agent Manual (Markdown string or ManualDocument, v0.4). */
  setManual(manual: ManualDocument | string): this {
    this.manuals.setServerManual(manual);
    return this;
  }

  /** Register a hook notified whenever `stop` runs (used by media/stream/realtime extensions). */
  registerStopHook(hook: (deviceIds: string[], reason: string) => Promise<void> | void): void {
    this.stopHooks.push(hook);
  }

  /** Register a hook notified whenever a lease expires, is revoked, or is released. */
  registerLeaseEndHook(hook: (lease: Lease, reason: "expired" | "revoked" | "released") => void): void {
    this.leaseEndHooks.push(hook);
  }

  /**
   * Advertise extension `key` (`"<prefix>/<name>"`, BHMS-LIF-070) under `capabilities.extensions` and register its methods
   * (`x-<name>/<method>` or `<prefix>/<name>/<method>`; handlers get the raw params). Declare before `start()`. Extensions
   * cannot weaken core guarantees (BHMS-LIF-071).
   */
  extension(key: string, info: Record<string, unknown>, methods: Record<string, ExtensionHandler>): void {
    if (this.started) throw new Error("declare extensions before start()");
    this.extensionInfo[key] = info;
    for (const [m, h] of Object.entries(methods)) {
      if (!EXTENSION_NAME.test(m)) throw new RangeError(`${JSON.stringify(m)} is not a valid extension method name (<prefix>/<name>/<method> or x-<name>/<method>, BHMS-LIF-070)`);
      this.extensionMethods.set(m, h);
    }
  }

  resources(): ReadonlySet<string> {
    return new Set([...this.devices.values()].flatMap((d) => d.resources));
  }

  /** Merged ResourceTopology across all declared devices on this server. */
  topology(): ResourceTopology {
    return ResourceTopology.merge([...this.devices.values()].map((d) => d.topology));
  }

  /** Serialize concurrent acquisitions/actions sharing a physical bus (e.g. `i2c-1`, `ttyUSB0`). */
  async withBusLock<T>(bus: string | undefined, fn: () => Promise<T>): Promise<T> {
    if (!bus) return fn();
    const prev = this.busQueues.get(bus) ?? Promise.resolve();
    const next = prev.catch(() => undefined).then(fn);
    const tail = next.then(() => undefined, () => undefined);
    this.busQueues.set(bus, tail);
    try {
      return await next;
    } finally {
      if (this.busQueues.get(bus) === tail) this.busQueues.delete(bus);
    }
  }

  log(message: string): void {
    (this.opts.log ?? ((m: string) => { process.stderr.write(`[bhms ${this.name}] ${m}\n`); }))(message);
  }

  get closing(): boolean { return this.closed; }
  get closingSignal(): AbortSignal { return this.closingController.signal; }
  get epoch(): string { return this.store.epoch; }

  // ------------------------------------------------------------------------------------------------ lifecycle

  private openStore(): Store {
    const s = this.opts.store;
    if (s === "memory") return new MemoryStore();
    if (s !== undefined) return s;
    return new JournalStore(join(this.opts.stateDir ?? defaultStateDir(), `${this.name}.journal.jsonl`));
  }

  /** Open the store, recover, validate descriptions (idempotent). */
  async start(): Promise<void> {
    if (this.started) return;
    for (const dev of this.devices.values()) dev.description(); // fail fast on invalid declarations
    this.table?.checkBounds((id) => this.devices.get(id)?.description()); // a policy never widens a device bound (BHMS-SEC-011)
    if (this.table) this.checkBudgetPolicy(this.table);
    this.store = this.openStore();
    await this.store.acquire?.();
    const loaded = this.store.load();
    this.budgets = new BudgetLedger(this.store);
    this.journal = new Journal(this.store);
    this.journal.onWriteFailure = (e) => this.journalFailed(e);
    this.journal.adopt(loaded.ops);
    this.events = new EventLog(this.store, this.opts.eventRetentionS, loaded.events);
    this.observations = new ObservationHub(this, this.opts.observationMinIntervalMs);
    this.leases = new LeaseManager(this.store, { minTtlMs: this.opts.leaseMinTtlMs, maxTtlMs: this.opts.leaseMaxTtlMs, maxWaitMs: this.opts.leaseMaxWaitMs }, () => this.resources(), loaded.fence, (l, reason) => this.leaseEnded(l, reason), () => this.topology());
    this.executor = new Executor(this, this.opts.queueLimit, this.opts.cancelGraceMs);
    if (this.opts.programs !== false) this.programs = new ProgramRunner(this, loaded.programs);
    this.started = true;
    // BHMS-OPS-080: before any request is answered
    await this.executor.recover();
    const cutoff = Date.now() - this.opts.keyRetentionS * 1000;
    this.journal.forget(this.store.prune(cutoff));
    this.events.prune(Date.now());
    for (const dev of this.devices.values()) {
      this.events.append("device.epoch", { deviceId: dev.deviceId, data: { epoch: this.observations.epoch }, message: "observation sequences restarted with the server" });
    }
    for (const dev of this.devices.values()) await this.checkLiveness(dev);
    this.ready = true;
    for (const dev of this.devices.values()) this.startLiveness(dev);
    this.executor.resume();
  }

  /** Run `dev`'s liveness probe once (bounded by its `livenessTimeoutS`) and record the evidence either way (BHMS-DEV-012). */
  private async checkLiveness(dev: Device): Promise<void> {
    const probe = dev.livenessHandler;
    if (!probe) return;
    let timer: NodeJS.Timeout | undefined;
    let alive = false;
    try {
      const noAnswer = new Promise<"timeout">((resolve) => { timer = setTimeout(() => resolve("timeout"), dev.livenessTimeoutS * 1000); timer.unref(); });
      const answer = await Promise.race([Promise.resolve().then(probe), noAnswer]);
      if (answer === "timeout") throw new Error(`no answer within ${dev.livenessTimeoutS} s`);
      alive = Boolean(answer);
    } catch (e) {
      if (dev.status !== "offline") this.log(`liveness probe of ${dev.deviceId} failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      if (timer) clearTimeout(timer);
    }
    if (this.closed) return;
    if (alive) dev.reportAlive();
    else dev.reportUnreachable();
  }

  /**
   * Begin the periodic liveness probe of `dev` when it declares one with an interval (its own `intervalS` or the server's
   * `livenessIntervalS`; off when neither is set). Called for every device by {@link start} and by {@link Device.liveness}
   * after it; idempotent.
   */
  startLiveness(dev: Device): void {
    const interval = dev.livenessIntervalS ?? this.opts.livenessIntervalS;
    if (!this.ready || this.closed || !dev.livenessHandler || interval === undefined || this.livenessTimers.has(dev.deviceId)) return;
    const tick = (): void => {
      const timer = setTimeout(() => {
        void this.checkLiveness(dev).finally(() => { if (this.livenessTimers.get(dev.deviceId) === timer) tick(); });
      }, interval * 1000);
      timer.unref();
      this.livenessTimers.set(dev.deviceId, timer);
    };
    tick();
  }

  /**
   * `dev` became `online` again: ask its reconcile hook about its `unknown` operations, once per return (a return during a
   * running pass queues exactly one more pass), BHMS-OPS-082.
   */
  private deviceReturned(dev: Device): void {
    if (!this.ready || this.closed || !dev.reconcileHandler) return;
    if (this.returning.has(dev.deviceId)) {
      this.returnAgain.add(dev.deviceId);
      return;
    }
    const pass = async (): Promise<void> => {
      try {
        for (;;) {
          this.returnAgain.delete(dev.deviceId);
          const changed = await this.executor.reconcileDevice(dev);
          if (changed.length > 0) {
            this.log(`${dev.deviceId} returned: ${changed.length} unknown operation(s) reconciled from device evidence`);
            this.executor.pump();
          }
          if (!this.returnAgain.has(dev.deviceId) || this.closed) return;
        }
      } catch (e) {
        this.log(`reconciliation after ${dev.deviceId} returned failed: ${String(e)}`);
      } finally {
        this.returning.delete(dev.deviceId);
      }
    };
    this.returning.set(dev.deviceId, pass());
  }

  /** Connect a transport to this server; returns its session. */
  serve(transport: Transport): Session {
    if (!this.started) throw new Error("call start() before serve()");
    const session = new Session(transport, { role: "server", handler: (ctx) => this.dispatch(ctx), log: (m) => this.log(m) });
    this.sessions.add(session);
    session.onClose = () => {
      this.sessions.delete(session);
      this.streams.closeSession(session);
    };
    return session.start();
  }

  /**
   * Run the server: `undefined` or `"stdio"` serves this process's stdin/stdout until the parent closes it
   * (BHMS-TRN-011); `unix:<path>` and `ws://127.0.0.1:<port>` listen (TCP has no credential and is refused). Resolves when stdio ends;
   * for listeners resolves with the address once listening (call `close()` to stop).
   */
  async run(url?: string, options: { tls?: TlsServerOptions } = {}): Promise<string | undefined> {
    const tls = options.tls ?? this.opts.tls;
    if (url && /^(wss|https|tcps):/.test(url) && !tls) {
      throw new RangeError("TLS listeners require TLS configuration; pass { tls } or set DeviceServerOptions.tls (BHMS-SEC-007)");
    }
    if (url?.startsWith("tcp://")) {
      throw new RangeError("TCP carries no credential, so a server will not serve it (BHMS-SEC-001); use unix:<path>, tcps://host:port or ws://127.0.0.1:<port> with a bearer token");
    }
    await this.start();
    if (url === undefined || url === "stdio") {
      const session = this.serve(stdioServerTransport(this.opts.maxMessageBytes));
      await session.waitClosed();
      await this.close();
      return undefined;
    }
    let listener: Listener | WsListener | HttpListener;
    if (url.startsWith("unix:")) {
      listener = await listenUnix(url.slice(5), (t) => { this.serve(t); }, this.opts.maxMessageBytes);
    } else if (url.startsWith("tcps://")) {
      const u = new URL(url.replace(/^tcps:/, "https:"));
      if (!this.table && !tls?.requestCert) this.ensureToken();
      listener = await listenTls(u.hostname.replace(/^\[|\]$/g, ""), Number(u.port || 8443), (t) => { this.serve(t); }, {
        ...tls!, token: this.opts.token, maxMessageBytes: this.opts.maxMessageBytes,
      });
    } else if (url.startsWith("ws://") || url.startsWith("wss://")) {
      const u = new URL(url);
      if (!this.table && !tls?.requestCert) this.ensureToken();
      listener = await listenWebSocket(u.hostname.replace(/^\[|\]$/g, ""), Number(u.port || (url.startsWith("wss://") ? 443 : 80)), (t) => { this.serve(t); },
        this.table ? {
          allowAnonymousLoopback: true,
          verifyToken: (token) => {
            const p = this.table!.byToken(token);
            return p ? { principal: p.id, scopes: [...p.scopes] } : false;
          },
          maxMessageBytes: this.opts.maxMessageBytes,
          tls,
        }
          : { allowAnonymousLoopback: true, token: this.opts.token, maxMessageBytes: this.opts.maxMessageBytes, tls });
    } else if (url.startsWith("http://") || url.startsWith("https://")) {
      const u = new URL(url);
      if (!this.table && !tls?.requestCert) this.ensureToken();
      listener = await listenHttp(u.hostname.replace(/^\[|\]$/g, ""), Number(u.port || (url.startsWith("https://") ? 443 : 80)), (ctx) => this.dispatch(ctx),
        this.table
          ? {
            allowAnonymousLoopback: true,
            verifyToken: (token) => {
              const p = this.table!.byToken(token);
              return p ? { principal: p.id, scopes: [...p.scopes] } : false;
            },
            maxMessageBytes: this.opts.maxMessageBytes,
            tls,
            oauthResourceMetadata: this.opts.oauthResourceMetadata,
            path: u.pathname && u.pathname !== "/" ? u.pathname : "/bhms",
          }
          : { allowAnonymousLoopback: true, token: this.opts.token, maxMessageBytes: this.opts.maxMessageBytes, tls, oauthResourceMetadata: this.opts.oauthResourceMetadata, path: u.pathname && u.pathname !== "/" ? u.pathname : "/bhms" });
    } else {
      throw new RangeError(`unsupported url ${JSON.stringify(url)}; use stdio, unix:<path>, tcps://host:port, ws[s]://host:port or http[s]://host:port`);
    }
    this.listeners.push(listener);
    return listener.address;
  }

  /**
   * A WebSocket listener requires a bearer credential, on the upgrade or on each headerless loopback request:
   * one passed as `token`, taken from
   * `$BHMS_TOKEN`, or else generated and written to `<stateDir>/<name>.token` with mode 0600. Tokens are never logged
   * (BHMS-SEC-002); only the file's path is.
   */
  private ensureToken(): void {
    if (this.opts.token) return;
    const dir = this.opts.stateDir ?? defaultStateDir();
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    const path = join(dir, `${this.name}.token`);
    this.opts.token = randomBytes(24).toString("base64url");
    writeFileSync(path, this.opts.token + "\n", { mode: 0o600 });
    this.log(`bearer token written to ${path} (mode 0600); clients pass it as Authorization: Bearer`);
  }

  /** Stop listening and close every connection. Physical work in flight is never cancelled (BHMS-TRN-005); it is awaited
   * for up to `drainMs` and recorded in the journal. */
  async close(drainMs = 2000): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    this.closingController.abort(); // ends subscriptions with endReason "shutdown"
    await Promise.all(this.listeners.map((l) => l.close()));
    await sleep(0); // let subscription generators deliver their endReason
    await Promise.all([...this.sessions].map((s) => s.close()));
    for (const t of this.livenessTimers.values()) clearTimeout(t);
    this.livenessTimers.clear();
    if (this.started) {
      if (this.returning.size > 0) await Promise.race([Promise.allSettled([...this.returning.values()]), sleep(drainMs)]);
      await this.programs?.close();
      await this.executor.idle(drainMs);
      this.streams.closeAll();
      this.elicitation.cancelAllFor();
      this.leases.close();
      this.observations.close();
      await this.store.close();
    }
  }

  // ------------------------------------------------------------------------------------------------ hooks used by the runtime

  private readonly originalAuthContext = new WeakMap<RequestContext, RequestContext>();

  authenticate(ctx: RequestContext): Principal {
    const original = this.originalAuthContext.get(ctx);
    if (original) return this.authenticate(original);
    const params = ctx.params as { _meta?: Record<string, unknown> } | undefined;
    const meta = params?._meta;
    if (meta && Object.hasOwn(meta, "bhms/authorization")) {
      if (ctx.peer.kind === "unix" || (ctx.peer.kind === "ws" && ctx.peer.token !== undefined)) {
        throw new BhmsError("UNAUTHORIZED", "two credentials on one request are ambiguous", { hint: "use only the transport credential" });
      }
      const carrier = meta["bhms/authorization"];
      const token = typeof carrier === "string" && carrier.length <= 4096 ? /^Bearer ([A-Za-z0-9._~+/=-]+)$/.exec(carrier)?.[1] : undefined;
      const principal = this.table?.byToken(token);
      if (principal) return principal;
      if (!this.table && token && this.opts.token) {
        const a = Buffer.from(tokenDigest(token));
        const b = Buffer.from(tokenDigest(this.opts.token));
        if (timingSafeEqual(a, b)) return new Principal("token", ["admin"]);
      }
      throw new BhmsError("UNAUTHORIZED", "the request credential is not valid", { hint: "supply a valid Bearer credential" });
    }
    if (ctx.peer.kind === "ws" && !ctx.peer.token && !ctx.peer.certFingerprint && !ctx.peer.scopes?.length) {
      throw new BhmsError("UNAUTHORIZED", "this connection needs a request credential", { hint: 'send _meta["bhms/authorization"] with a valid Bearer credential' });
    }
    if (ctx.peer.kind === "ws" && ctx.peer.token && this.table && !this.table.byToken(ctx.peer.token)) {
      throw new BhmsError("UNAUTHORIZED", "the transport credential is no longer valid", { hint: "connect with a valid credential" });
    }
    return this.policy(ctx.peer);
  }

  /** The device if the principal may read it; otherwise `UNKNOWN_DEVICE` with the near misses it may read (BHMS-DEV-010/014). */
  visibleDevice(principal: Principal, deviceId: string, field = "deviceId"): Device {
    const dev = this.devices.get(deviceId);
    if (!dev || !principal.canRead) throw unknownDevice(deviceId, principal.canRead ? this.devices.keys() : [], field);
    return dev;
  }

  deviceChanged(_dev: Device): void {
    for (const l of [...this.deviceListeners]) l();
  }

  /** A device's status changed: record `device.<status>` and, on a return to `online`, reconcile its unknown work (BHMS-OPS-082). */
  statusChanged(dev: Device, previous: string): void {
    if (!this.started || this.closed) return;
    const s = dev.status;
    if (s === "online" || s === "offline" || s === "degraded") {
      this.events.append(`device.${s}`, { deviceId: dev.deviceId, severity: s === "online" ? "info" : "warning", message: `${dev.deviceId} is ${s} (was ${previous})` });
    }
    if (s === "online") this.deviceReturned(dev);
  }

  private leaseEnded(lease: Lease, reason: "expired" | "revoked" | "released"): void {
    if (reason === "expired" || reason === "revoked") {
      this.events.append(`lease.${reason}`, { severity: "warning", data: { leaseId: lease.leaseId } });
    }
    for (const hook of this.leaseEndHooks) {
      try { hook(lease, reason); } catch { /* extension hooks must never break core lease cleanup */ }
    }
    this.streams.onLeaseEnded(lease.leaseId);
    this.executor.onLeaseEnded(lease, reason);
    this.programs?.onLeaseEnd(lease);
  }

  /** The journal could not be written: refuse ordinary new operations until it can (BHMS-AUTH-025). */
  journalFailed(e: Error): void {
    if (this.journalOk) this.log(`the journal cannot be written (${e.message}); ordinary operations are refused until it can`);
    this.journalOk = false;
  }

  journalBusy(): BhmsError {
    return new BhmsError("BUSY", "the operation journal cannot be written; new operations are refused until it can", { retry: "same-key", hint: "retry later with the same operationKey; stop remains available" });
  }

  requireJournal(): void {
    if (this.journalOk && this.store.writable) return;
    if (this.store.probeWritable() && this.journal.flushDirty()) {
      this.journalOk = true;
      return;
    }
    throw this.journalBusy();
  }

  get journalHealthy(): boolean {
    return this.journalOk && this.store.writable;
  }

  /** Ask every device's `reconcile` hook about `unknown` operations (BHMS-OPS-005). */
  async reconcile(): Promise<void> {
    await this.executor.reconcileAll();
  }

  /**
   * `operations/resolve` (§6.10): ask the device again about an `unknown` operation and, when it still cannot say and
   * `resolution` is given, record the operator's resolution (BHMS-OPS-100..102).
   *
   * Needs `admin` or `operations:resolve`, on an operation the principal can see. Device evidence wins: the reconcile hook is
   * asked first and its answer, if any, is what is recorded. An operation that is not `unknown` is returned unchanged; a
   * program operation settles when its unknown steps are resolved. Nothing is ever removed from history.
   */
  async resolve(principal: Principal, operationId: string, resolution?: OperatorResolution): Promise<OperationRecord> {
    if (!principal.has("operations:resolve")) {
      throw new BhmsError("UNAUTHORIZED", "operations/resolve needs the operations:resolve scope (or admin)", {
        hint: "missing scope operations:resolve; an operator resolves unknown operations, not the client that started them",
      });
    }
    const rec = this.operationFor(principal, operationId);
    if (rec.op.kind !== "action") {
      throw new BhmsError("INVALID_ARGUMENT", `${operationId} is a program operation; it settles when its unknown step operations are resolved`, {
        field: "operationId", hint: "list its steps with operations/list parentOperationId and resolve the unknown ones (BHMS-PRG-017)",
      });
    }
    if (rec.state !== "unknown") return rec;
    this.requireJournal();
    await this.executor.reconcileOne(rec);
    if (rec.state === "unknown" && resolution !== undefined) this.executor.resolveByOperator(rec, principal.id, resolution);
    if (rec.state !== "unknown") this.executor.pump();
    return rec;
  }

  // ------------------------------------------------------------------------------------------------ discovery

  private capabilities(version?: string, persistent = false): Record<string, unknown> {
    const o = this.opts;
    const isV04 = version === undefined || version === PROTOCOL_VERSION;
    const isV03Plus = isV04 || version === "2026-12-15";
    const programsCap: Record<string, unknown> | undefined = this.programs
      ? {
          registry: true,
          limits: this.programLimits,
          ...(version !== "2026-11-13" ? { grants: true } : {}),
          ...(isV03Plus ? { v3: true, resumable: !!(this.store.durable && this.store.metaGet && this.store.metaSet) } : {}),
        }
      : undefined;
    return {
      devices: { listChanged: true },
      observations: { subscribe: true, minIntervalMs: o.observationMinIntervalMs },
      operations: { durable: this.store.durable, cancel: true, resolve: true, keyRetentionS: this.store.durable ? o.keyRetentionS : 0 },
      stop: {},
      subscriptions: { maxObservations: 256, maxOperationIds: 256 },
      leases: { minTtlMs: o.leaseMinTtlMs, maxTtlMs: o.leaseMaxTtlMs, maxWaitMs: o.leaseMaxWaitMs },
      events: { retentionS: o.eventRetentionS, maxPageSize: o.maxPageSize },
      ...(programsCap ? { programs: programsCap } : {}),
      ...(isV03Plus ? { blobs: this.blobs.capability, streams: this.streams.capability, topology: true } : {}),
      ...(isV04 ? { manuals: { scopes: ["server", "device"] }, elicitation: this.elicitation.capability } : {}),
      ...(this.table?.authorityCapability() ? { authority: this.table.authorityCapability() } : {}),
      extensions: { ...this.extensionInfo, [STOP_SCOPE]: { exactTargets: true, ownerEpoch: this.epoch },
        [LOOKUP_EXTENSION]: { lookup: true, bindIdentity: true },
        ...(isV04 && persistent ? { [STREAM_EXTENSION]: { closeOnDisconnect: true, ownerEpoch: this.epoch } } : {}),
        [CATALOG_EXTENSION]: { search: true, ownerEpoch: this.epoch },
        ...(programsCap ? { [REGISTRY_EXTENSION]: { search: true, ownerEpoch: this.epoch } } : {}) },
    };
  }

  private advertises(capability: string): boolean {
    const [head, member] = capability.split(".", 2);
    const value = (this.capabilities() as Record<string, Record<string, unknown> | undefined>)[head];
    if (value === undefined) return false;
    return member === undefined ? true : Boolean(value[member]);
  }

  // ------------------------------------------------------------------------------------------------ dispatch

  /** The session handler: method lookup, `_meta` and version checks, capability gate, shape validation, then the method. */
  async dispatch(ctx: RequestContext): Promise<HandlerResult> {
    const method = ctx.method;
    const spec = (METHODS as Record<string, { tier: string; capability?: string }>)[method];
    const ext = this.extensionMethods.get(method);
    const isV04Method = V04_METHODS.has(method);
    if (method !== "server/discover" && spec === undefined && ext === undefined && !isV04Method && method !== LOOKUP_METHOD && method !== SEARCH_METHOD && method !== CATALOG_METHOD) throw new JsonRpcError(METHOD_NOT_FOUND, `Method not found: ${method}`);
    const params = ctx.params;
    const metaError = (field: string, message: string): BhmsError => new BhmsError("INVALID_ARGUMENT", message, { field, hint: `send params._meta with "bhms/protocolVersion": "${PROTOCOL_VERSION}" (BHMS-LIF-011)` });
    if (typeof params !== "object" || params === null || Array.isArray(params)) throw metaError("_meta.bhms/protocolVersion", "params must be an object carrying _meta.bhms/protocolVersion");
    const meta = (params as Record<string, unknown>)._meta;
    if (typeof meta !== "object" || meta === null || !("bhms/protocolVersion" in meta)) throw metaError("_meta.bhms/protocolVersion", "missing _meta.bhms/protocolVersion");
    // Authenticate before schema diagnostics: they include invalid values and must never echo credentials.
    const caller = this.authenticate(ctx);
    const version = (meta as Record<string, unknown>)["bhms/protocolVersion"];
    if (typeof version !== "string" || !SUPPORTED_VERSIONS.includes(version)) {
      throw new BhmsError("UNSUPPORTED_VERSION", `protocol version ${JSON.stringify(version)} is not served`, {
        field: "_meta.bhms/protocolVersion", bound: [...SUPPORTED_VERSIONS], hint: `retry with a supported version: ${PROTOCOL_VERSION}`,
      });
    }
    if (spec?.capability !== undefined && !this.advertises(spec.capability)) {
      throw new BhmsError("UNSUPPORTED", `${method} needs the ${JSON.stringify(spec.capability)} capability, which this server does not advertise`, {
        hint: `check server/discover capabilities.${spec.capability} before calling ${method}`,
      });
    }
    checkCallerMeta(meta);
    checkJournal(method, meta as Record<string, unknown>, this.name, this.epoch, caller.id);
    if (method === CATALOG_METHOD) {
      return this.catalogSearch.search(caller, params as Record<string, unknown>, this.opts.maxPageSize,
        () => [...this.devices.values()].sort((a, b) => a.deviceId < b.deviceId ? -1 : a.deviceId > b.deviceId ? 1 : 0),
        dev => dev.summary(dev.status));
    }
    if (method === SEARCH_METHOD) {
      if (!this.programs) throw new BhmsError("UNSUPPORTED", "no program registry");
      return this.programs.search(caller, params as Record<string, unknown>);
    }
    if (method === LOOKUP_METHOD) {
      return lookupOperation(params as Record<string, unknown>, this.name, this.epoch, caller.id,
        (key) => this.journal.visibleByKey(caller.id, key)?.wire(true));
    }
    if (ext) {
      const safeParams = { ...(params as Record<string, unknown>), _meta: { ...(meta as Record<string, unknown>) } };
      delete safeParams._meta["bhms/authorization"];
      const safeContext = { ...ctx, params: safeParams };
      this.originalAuthContext.set(safeContext, ctx);
      const out = await ext(safeParams, safeContext);
      if (out && typeof out === "object" && "resultType" in out) return out;
      return { resultType: "complete", ...out };
    }
    const defs = loadSchema()["x-bhms-methods"] as Record<string, { params: string; result: string }>;
    if (isV04Method && version < "2027-01-15") {
      throw new BhmsError("UNSUPPORTED", method + " requires protocol 2027-01-15");
    }
    const dryRun = method === "actions/invoke" && (params as Record<string, unknown>).dryRun === true;
    if (defs[method]) {
      validateDef(defs[method].params.replace("#/$defs/", ""), params);
    }
    const result = await this.handle(method, params as never, ctx, caller);
    if (!(Symbol.asyncIterator in Object(result)) && this.opts.strict && defs[method]) {
      validateDef(dryRun ? "ActionsDryRunResult" : defs[method].result.replace("#/$defs/", ""), result);
    }
    return result;
  }

  private async handle(method: string, p: Record<string, unknown> & { _meta: unknown }, ctx: RequestContext,
                       principal: Principal): Promise<HandlerResult> {
    const complete = (r: Record<string, unknown>): Record<string, unknown> => ({ resultType: "complete", ...r });
    const max = this.opts.maxPageSize;
    switch (method) {
      case "server/discover": {
        const pv = (p._meta as Record<string, unknown>)["bhms/protocolVersion"] as string;
        const result: Record<string, unknown> = {
          resultType: "complete", supportedVersions: [...SUPPORTED_VERSIONS],
          serverInfo: { name: this.name, version: this.opts.version, ...(this.opts.title ? { title: this.opts.title } : {}) },
          capabilities: this.capabilities(pv, !!ctx.session.transport), epoch: this.epoch,
          limits: { maxMessageBytes: ctx.session.maxMessageBytes, maxPageSize: max, maxWaitMs: this.opts.maxWaitMs },
          principal: principal.wire(pv),
        };
        if (pv !== "2026-11-13") {
          const caps = result.capabilities as Record<string, unknown>;
          if (caps.authority || principal.budgets.length) caps.authority = { budgets: true };
          if (principal.budgets.length) (result.principal as Record<string, unknown>).budgets = principal.budgets.map((b) => this.budgets.state(principal.id, b));
        }
        if (this.opts.instructions) result.instructions = this.opts.instructions;
        return result;
      }
      case "devices/list": {
        if (!principal.canRead) return complete({ devices: [] }); // BHMS-DEV-010: nothing reveals hidden devices
        const lim = limit(p.limit as number | undefined, max);
        const after = p.cursor !== undefined ? decodeCursor("d", p.cursor as string) : undefined;
        const matches = [];
        for (const dev of [...this.devices.values()].sort((a, b) => (a.deviceId < b.deviceId ? -1 : 1))) {
          if (after !== undefined && dev.deviceId <= after) continue;
          const status = dev.status;
          const summary = dev.summary(status);
          if (!summaryMatches(p.filter as DevicesListFilter | undefined, summary, status)) continue;
          matches.push(summary);
          if (matches.length > lim) break;
        }
        const out: Record<string, unknown> = { devices: matches.slice(0, lim) };
        if (matches.length > lim) out.nextCursor = encodeCursor("d", matches[lim - 1].deviceId);
        return complete(out);
      }
      case "devices/describe": {
        const dev = this.visibleDevice(principal, p.deviceId as string);
        const description = dev.description();
        if (p.digest !== undefined && p.digest !== description.digest) {
          throw new BhmsError("STALE", `${dev.deviceId}'s description changed`, { field: "digest", bound: description.digest, hint: "describe again without digest and update your cached copy (BHMS-DEV-022)" });
        }
        return complete({ description: projectDescription(description, p) });
      }
      case "properties/read": {
        const dev = this.visibleDevice(principal, p.deviceId as string);
        const read = (name: string) => this.observations.read(dev, name, {
          maxAgeMs: p.maxAgeMs as number | undefined,
          fresh: p.fresh as boolean | undefined,
          leaseId: p.leaseId as string | undefined,
          challenge: p.challenge as string | undefined,
          principal,
        });
        if (!Array.isArray(p.properties)) return complete({ observation: await read(p.property as string) });
        const batch = await readBatch(p.properties, p.maxAgeMs as number | undefined, read, name => dev.properties.get(name));
        return complete({ deviceId: dev.deviceId, ...batch });
      }
      case "actions/invoke": {
        const params = p as unknown as ActionsInvokeParams;
        if (p.dryRun === true) {
          return complete(await this.executor.dryRun(principal, params));
        }
        const { rec, replayed } = await this.executor.invoke(principal, params); // key lookup first (BHMS-OPS-033)
        if (params.waitMs) await this.journal.wait(rec, Math.min(params.waitMs, this.opts.maxWaitMs), ctx.signal);
        return complete({ operation: rec.wire(), replayed });
      }
      case "operations/get":
        return complete({ operation: this.operationFor(principal, p.operationId as string).wire(true) });
      case "operations/wait": {
        const timeoutMs = p.timeoutMs as number;
        if (timeoutMs > this.opts.maxWaitMs) throw waitError("timeoutMs", timeoutMs, this.opts.maxWaitMs);
        const rec = this.operationFor(principal, p.operationId as string);
        await this.journal.wait(rec, timeoutMs, ctx.signal);
        return complete({ operation: rec.wire(true) });
      }
      case "operations/list": {
        const { page, cursor } = this.journal.list({
          principal: principal.operationsAll ? undefined : principal.id, limit: limit(p.limit as number | undefined, max),
          after: p.cursor as string | undefined, deviceId: p.deviceId as string | undefined, state: p.state as string | undefined, parentId: p.parentOperationId as string | undefined,
        });
        return complete({ operations: page, ...(cursor !== undefined ? { nextCursor: cursor } : {}) });
      }
      case "operations/cancel": {
        const rec = this.journal.get(p.operationId as string);
        if (!rec) {
          throw new BhmsError("INVALID_ARGUMENT", `no operation ${JSON.stringify(p.operationId)}`, { field: "operationId", hint: "use an operationId returned to you" });
        }
        if (rec.principal !== principal.id && !principal.admin) {
          throw new BhmsError("UNAUTHORIZED", "only the principal that created an operation (or admin) may cancel it", { field: "operationId", hint: "ask its owner, or use stop if the device must halt (BHMS-OPS-054)" });
        }
        if (rec.op.kind === "program") this.programs!.cancel(rec, p.reason as string | undefined);
        else this.executor.cancel(rec, p.reason as string | undefined);
        return complete({ operation: rec.wire() });
      }
      case "operations/resolve": {
        const rec = await this.resolve(principal, p.operationId as string, p.resolution as OperatorResolution | undefined);
        return complete({ operation: rec.wire(true) });
      }
      case "stop":
        return complete({ stops: await this.stop(principal, p as unknown as { deviceIds?: string[]; scope?: "all"; reason: string; waitMs?: number }) });
      case "subscriptions/listen":
        return listen(this, principal, ctx.peer, p.notifications as never, ctx.signal, () => this.authenticate(ctx));
      case "leases/acquire":
      case "leases/renew":
      case "leases/release":
      case "leases/delegate":
      case "leases/list": {
        if (method === "leases/list") {
          if (!principal.canRead && !principal.has("lease")) throw new BhmsError("UNAUTHORIZED", "leases/list needs read or lease scope");
          const list = this.leases.listLeases(principal.id, principal.admin, p.resource as string | undefined);
          return complete({ leases: list.map(leaseWire) });
        }
        if (!principal.has("lease")) throw new BhmsError("UNAUTHORIZED", "leases need the lease scope", { hint: "missing scope lease" });
        if (method === "leases/acquire") {
          const lease = await this.leases.acquire(
            principal.id, p.resources as string[], p.ttlMs as number, p.waitMs as number | undefined, ctx.signal,
            typeof p.priority === "number" ? p.priority : 0,
          );
          return complete({ lease: leaseWire(lease) });
        }
        if (method === "leases/delegate") {
          const lease = this.leases.delegate(
            principal.id,
            p.parentLeaseId as string,
            p.delegateTo as string,
            {
              resources: p.resources as string[] | undefined,
              ttlMs: p.ttlMs as number | undefined,
              allowedActions: p.allowedActions as string[] | undefined,
            },
          );
          return complete({ lease: leaseWire(lease) });
        }
        const lease = method === "leases/renew" ? this.leases.renew(principal.id, p.leaseId as string, p.ttlMs as number) : this.leases.release(principal.id, p.leaseId as string);
        return complete({ lease: leaseWire(lease) });
      }
      case "programs/validate": {
        if (!this.programs) throw new BhmsError("UNSUPPORTED", "programs capability is disabled");
        try {
          const plan = this.programs.validateOnly(principal, p.program as Record<string, unknown>,
            p.arguments as Record<string, unknown> | undefined);
          return complete({ valid: true, digest: plan.digest, info: plan.info });
        } catch (e) {
          if (e instanceof BhmsError) return complete({ valid: false, error: e.toOperationError() });
          throw e;
        }
      }
      case "manuals/toc":
      case "manuals/read": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", `${method} needs the read scope`, { hint: "missing scope read" });
        const budgets = principal.budgets.map((b) => this.budgets.state(principal.id, b) as unknown as Record<string, unknown>);
        const topo = this.topology().toWire() as Record<string, unknown>;
        const deviceId = p.deviceId as string | undefined;
        if (deviceId) {
          const dev = this.visibleDevice(principal, deviceId);
          const fullDesc = structuredClone(dev.description()) as unknown as Record<string, unknown>;
          const allActions = new Set(Object.keys((fullDesc.actions as Record<string, unknown>) ?? {}));
          const allowedActions: Record<string, unknown> = {};
          for (const [aname, aspec] of Object.entries((fullDesc.actions as Record<string, Record<string, unknown>>) ?? {})) {
            if (principal.canInvoke(dev.deviceId, aname, dev.capabilities, String(aspec.effect ?? "reversible"))) {
              const pbounds = principal.boundsFor(dev.deviceId, aname);
              if (pbounds && aspec.input && typeof aspec.input === "object") {
                const props = (aspec.input as Record<string, unknown>).properties as Record<string, Record<string, unknown>> | undefined;
                if (props) {
                  for (const [m, b] of Object.entries(pbounds)) {
                    const node = props[m];
                    if (!node) continue;
                    if (typeof b.minimum === "number") node.minimum = typeof node.minimum === "number" ? Math.max(node.minimum, b.minimum) : b.minimum;
                    if (typeof b.maximum === "number") node.maximum = typeof node.maximum === "number" ? Math.min(node.maximum, b.maximum) : b.maximum;
                    if (Array.isArray(b.enum)) node.enum = [...b.enum];
                  }
                }
              }
              allowedActions[aname] = aspec;
            }
          }
          fullDesc.actions = allowedActions;
          const mctx = { principalId: principal.id, scopes: principal.scopes, budgets, topology: topo, allActionNames: allActions };
          if (method === "manuals/toc") return complete(this.manuals.tocDevice(fullDesc, mctx));
          const sections = Array.isArray(p.sections) ? p.sections.map(String) : ["enforced_constraints"];
          return complete(this.manuals.readDevice(fullDesc, sections, mctx));
        }
        const visibleDevs = [...this.devices.values()].sort((a, b) => a.deviceId.localeCompare(b.deviceId)).map((d) => ({
          ...d.summary(d.status),
          ...(d.description().deviceKind ? { deviceKind: d.description().deviceKind } : {}),
        })) as unknown as Array<Record<string, unknown>>;
        const sctx = { principalId: principal.id, scopes: principal.scopes, budgets, topology: topo, instructions: this.opts.instructions };
        if (method === "manuals/toc") return complete(this.manuals.tocServer(visibleDevs, sctx));
        const sections = Array.isArray(p.sections) ? p.sections.map(String) : ["enforced_constraints"];
        return complete(this.manuals.readServer(visibleDevs, sections, sctx));
      }
      case "programs/run": {
        const { rec, replayed } = await this.programs!.run(principal, p);
        if (p.waitMs) await this.journal.wait(rec, Math.min(p.waitMs as number, this.opts.maxWaitMs), ctx.signal);
        return complete({ operation: rec.wire(), replayed });
      }
      case "programs/register":
        return complete({ info: this.programs!.register(principal, p.program as never) });
      case "programs/get": {
        const stored = this.programs!.get(principal, p.digest as string);
        return complete({ program: stored.program, info: stored.info });
      }
      case "programs/list": {
        const after = p.cursor !== undefined ? decodeCursor("p", p.cursor as string) : undefined;
        const { infos, next } = this.programs!.list(principal, after, limit(p.limit as number | undefined, max));
        return complete({ programs: infos, ...(next !== undefined ? { nextCursor: encodeCursor("p", next) } : {}) });
      }
      case "events/read": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "events/read needs the read scope", { hint: "missing scope read" });
        const r = this.events.read({ after: p.after as string | undefined, limit: limit(p.limit as number | undefined, max), deviceId: p.deviceId as string | undefined, types: p.types as string[] | undefined });
        return complete({ events: r.events, cursor: r.cursor, gap: r.gap });
      }
      case "blobs/write": {
        const canWriteBlob = principal.admin || principal.has("blobs:write") || principal.scopes.some((s) => s.startsWith("invoke:"));
        if (!canWriteBlob) throw new BhmsError("UNAUTHORIZED", "blobs/write needs blobs:write, invoke, or admin scope", { hint: "missing scope blobs:write" });
        const cleaned = String(p.dataBase64).replace(/\s+/g, "");
        if (!/^[A-Za-z0-9+/]*={0,2}$/.test(cleaned) || cleaned.length % 4 !== 0) {
          throw new BhmsError("INVALID_ARGUMENT", "invalid base64 payload", { field: "dataBase64", hint: "pass standard base64-encoded bytes" });
        }
        const blob = this.blobs.write(Buffer.from(cleaned, "base64"), p.mediaType as string, p.ttlMs as number | undefined, principal.id);
        return complete({ blob });
      }
      case "blobs/read": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "blobs/read needs the read scope", { hint: "missing scope read" });
        const { blob, data } = this.blobs.read(p.blobId as string, p.offset as number | undefined, p.length as number | undefined);
        return complete({ blob, dataBase64: data.toString("base64") });
      }
      case "blobs/delete": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "blobs/delete needs the read scope", { hint: "missing scope read" });
        return complete({ deleted: this.blobs.delete(p.blobId as string, { principalId: principal.id, isAdmin: principal.admin }) });
      }
      case "streams/open": {
        const bound = streamBinding(ctx, p);
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "streams/open needs the read scope", { hint: "missing scope read" });
        const dev = this.visibleDevice(principal, p.deviceId as string);
        const direction = (p.direction as StreamDirection | undefined) ?? "source";
        if (direction !== "source") {
          const canPush = principal.has("streams:write") || principal.canInvoke(dev.deviceId, p.source as string, []);
          if (!canPush) throw new BhmsError("UNAUTHORIZED", "opening a sink/duplex stream requires invoke, streams:write, or admin scope");
          this.leases.admit(principal.id, p.leaseId as string | undefined, dev.resources, false, dev.deviceId + "/" + p.source);
        }
        const transport = ctx.session.transport;
        if (p.delivery === "ws-binary" && (!(transport instanceof WsTransport) || direction !== "source")) {
          throw new BhmsError("UNSUPPORTED", "binary delivery requires a WebSocket source", {
            field: "delivery", hint: "use inline-base64 with streams/push for sinks",
          });
        }
        const onFrame = p.delivery === "ws-binary" && transport instanceof WsTransport
          ? (frame: { streamId: string; sequence: number; mediaType: string; ptsNs?: number }, raw: Buffer) => {
              try {
                const active = this.authenticate(ctx);
                if (!active.canRead || active.id !== principal.id || ctx.session.closed) {
                  this.streams.close(frame.streamId);
                  return;
                }
                const packet = encodeWsBinaryFrame(frame.streamId, frame.sequence, frame.mediaType, raw, frame.ptsNs);
                void transport.sendBinary(packet).catch(() => this.streams.close(frame.streamId));
              } catch { this.streams.close(frame.streamId); }
            }
          : undefined;
        const stream = this.streams.open({
          deviceId: dev.deviceId,
          owner: principal.id,
          source: p.source as string,
          delivery: p.delivery as never,
          maxBuffered: p.maxBuffered as number | undefined,
          dropPolicy: p.dropPolicy as never,
          mimeType: p.mimeType as string | undefined,
          direction,
          leaseId: p.leaseId as string | undefined,
        }, onFrame, onFrame || bound ? ctx.session : undefined);
        if (bound) stream.closeOnDisconnect = true;
        return complete({ stream });
      }
      case "streams/push": {
        this.streams.admitSink(p.streamId as string, principal);
        let raw: Buffer;
        let mediaType = p.mediaType as string | undefined;
        if (typeof p.blobId === "string") {
          if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "reading a blob requires read scope");
          const rd = this.blobs.read(p.blobId);
          raw = rd.data;
          mediaType ??= rd.blob.mediaType;
        } else if (typeof p.dataBase64 === "string") {
          raw = Buffer.from(p.dataBase64, "base64");
          if (raw.toString("base64") !== p.dataBase64) throw new BhmsError("INVALID_ARGUMENT", "invalid dataBase64");
        } else {
          throw new BhmsError("INVALID_ARGUMENT", "streams/push requires dataBase64 or blobId", { field: "dataBase64" });
        }
        const pushed = await this.streams.pushSink(p.streamId as string, raw, {
          mediaType,
          eos: p.eos === true,
          ptsNs: typeof p.ptsNs === "number" ? p.ptsNs : undefined,
          metadata: p.metadata as Record<string, unknown> | undefined,
        });
        return complete(pushed);
      }
      case "streams/pipe": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "streams/pipe needs read scope on the source");
        const src = p.source as { deviceId: string; stream?: string; source?: string };
        const snk = p.sink as { deviceId: string; stream?: string; source?: string };
        const srcDev = this.visibleDevice(principal, src.deviceId, "source.deviceId");
        const snkDev = this.visibleDevice(principal, snk.deviceId, "sink.deviceId");
        const sinkName = snk.stream ?? snk.source ?? "default";
        if (!principal.has("streams:write") && !principal.canInvoke(snkDev.deviceId, sinkName, [])) {
          throw new BhmsError("UNAUTHORIZED", "streams/pipe requires write access to its sink");
        }
        this.leases.admit(principal.id, p.leaseId as string | undefined, snkDev.resources, false, snkDev.deviceId + "/" + sinkName);
        const pipe = this.streams.pipe(
          srcDev.deviceId,
          src.stream ?? src.source ?? "default",
          snkDev.deviceId,
          snk.stream ?? snk.source ?? "default",
          { maxBuffered: p.maxBuffered as number | undefined, leaseId: p.leaseId as string | undefined, owner: principal.id },
        );
        return complete({ pipe });
      }
      case "streams/pull": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "streams/pull needs the read scope", { hint: "missing scope read" });
        this.streams.requireOwner(p.streamId as string, principal.id);
        const pulled = await this.streams.pull(p.streamId as string, (p.maxFrames as number | undefined) ?? 16, (p.timeoutMs as number | undefined) ?? 0);
        return complete(pulled);
      }
      case "streams/stats": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "streams/stats needs the read scope", { hint: "missing scope read" });
        this.streams.requireOwner(p.streamId as string, principal.id);
        return complete({ stats: this.streams.stats(p.streamId as string) });
      }
      case "streams/close": {
        if (!principal.canRead) throw new BhmsError("UNAUTHORIZED", "streams/close needs the read scope", { hint: "missing scope read" });
        if (typeof p.pipeId === "string") {
          this.streams.requireOwner(p.pipeId, principal.id, true);
          return complete({ closed: this.streams.closePipe(p.pipeId) });
        }
        this.streams.requireOwner(p.streamId as string, principal.id);
        return complete({ closed: this.streams.close(p.streamId as string) });
      }
      default:
        throw new JsonRpcError(METHOD_NOT_FOUND, `Method not found: ${method}`);
    }
  }

  /** The operation if the principal may see it; otherwise `INVALID_ARGUMENT` (BHMS-OPS-062). */
  operationFor(principal: Principal, operationId: string) {
    const rec = this.journal.get(operationId);
    if (!rec || (rec.principal !== principal.id && !principal.operationsAll)) {
      throw new BhmsError("INVALID_ARGUMENT", `no operation ${JSON.stringify(operationId)}`, { field: "operationId", hint: "use an operationId returned to you" });
    }
    return rec;
  }

  // ------------------------------------------------------------------------------------------------ stop (BHMS-AUTH-020..026)

  /**
   * The `stop` fast path: takes no lock, waits for no lease, queue or operation, dispatches each device's commissioned
   * stop procedure first (a synchronous handler has run before anything is written), and only then does the bookkeeping of
   * BHMS-AUTH-021 in order: cancel `accepted` operations, request cancellation of running ones, revoke leases, record a
   * `stop` event.
   */
  async stop(principal: Principal, p: { deviceIds?: string[]; scope?: "all"; reason: string; waitMs?: number }): Promise<DeviceStop[]> {
    if (!principal.hasAnyStop) throw new BhmsError("UNAUTHORIZED", "stop needs the stop scope", { hint: "missing scope stop (or stop:<deviceGlob>)" });
    // scope "all" is every device the principal may stop; expand stopCoupledWith edges for named deviceIds.
    let ids = p.scope === "all" ? [...this.devices.keys()].sort().filter((id) => principal.canStop(id)) : [...new Set(p.deviceIds ?? [])];
    if (!exactTargets(principal.gateway, p) && p.scope !== "all" && ids.length > 0) {
      const coupled = this.topology().stopCoupledDevices(ids);
      const expanded = new Set(ids);
      for (const cid of coupled) {
        if (this.devices.has(cid) && principal.canStop(cid)) expanded.add(cid);
      }
      ids = [...expanded];
    }
    const degraded = !this.journalHealthy;
    type StopOutcome = "done" | "failed" | "bound_exceeded";
    type Pending = { id: string; dev?: Device; done?: Promise<StopOutcome>; stop: DeviceStop; failure?: unknown };
    const pending: Pending[] = [];
    for (const id of ids) {
      const dev = this.devices.get(id);
      if (!dev || !principal.canStop(id)) {
        // stop is its own scope: a principal without `read` may still stop what its scope names (BHMS-SEC-040); it learns
        // nothing about devices it can neither read nor stop (BHMS-DEV-010)
        const refusal = dev && principal.canRead
          ? new BhmsError("UNAUTHORIZED", `you may not stop ${id}`, { field: "deviceIds", hint: `missing scope stop or stop:${id}; nothing was stopped on this device` })
          : new BhmsError("UNKNOWN_DEVICE", `no device ${JSON.stringify(id)}`, { hint: "nothing was stopped on this device; check the id and your stop scope" });
        pending.push({ id, stop: { deviceId: id, outcome: "failed", evidence: "none", canceledOperations: [], revokedLeases: [], error: refusal.toOperationError() } });
        continue;
      }
      // Dispatch every authorized device before any journal writes, sink callbacks or extension hooks.
      dev.latchStop();
      this.observations.interrupt(dev);
      let done: Promise<StopOutcome> | undefined;
      const entry: Pending = { id, dev, stop: { deviceId: id, outcome: "unsupported", evidence: "none", canceledOperations: [], revokedLeases: [] } };
      if (dev.stopSpec) {
        const spec = dev.stopSpec;
        try {
          const raw = spec.handler();
          if (raw && typeof (raw as PromiseLike<void>).then === "function") {
            done = new Promise<StopOutcome>((resolve) => {
              let settled = false;
              let boundTimer: NodeJS.Timeout | undefined;
              const finish = (status: StopOutcome, err?: unknown) => {
                if (settled) return;
                settled = true;
                if (boundTimer) clearTimeout(boundTimer);
                if (err !== undefined) entry.failure = err;
                resolve(status);
              };
              if (spec.maxDurationMs !== undefined) {
                boundTimer = setTimeout(() => {
                  finish("bound_exceeded", new Error(`stop procedure exceeded stopMaxDurationMs (${spec.maxDurationMs} ms)`));
                }, spec.maxDurationMs);
                boundTimer.unref();
              }
              Promise.resolve(raw).then(
                () => finish("done"),
                (err: unknown) => finish("failed", err),
              );
            });
          } else {
            done = Promise.resolve("done");
          }
        } catch (e) {
          entry.failure = e;
          done = Promise.resolve("failed");
        }
        entry.stop.outcome = "initiated";
      }
      entry.done = done;
      pending.push(entry);
    }
    const authorized: string[] = [];
    for (const entry of pending) {
      const { id, dev } = entry;
      if (!dev) continue;
      authorized.push(id);
      entry.stop.canceledOperations = this.executor.cancelAccepted(id, p.reason);
      const requested = this.executor.requestCancelOn(id, p.reason);
      if (requested.length > 0) entry.stop.cancelRequestedOperations = requested;
      this.programs?.stopDevice(id, p.reason);
      this.elicitation.cancelAllFor(id);
      entry.stop.revokedLeases = this.leases.revokeCovering(dev.resources).map((l) => l.leaseId);
      this.events.append("stop", { deviceId: id, severity: "critical", message: p.reason, data: { outcome: dev.stopSpec ? "initiated" : "unsupported", reason: p.reason } });
    }
    // 6. wait up to waitMs for the procedures (stop returns within waitMs plus the time to dispatch, BHMS-AUTH-024)
    const waitMs = Math.min(p.waitMs ?? 0, this.opts.maxWaitMs);
    // Start all cleanup concurrently. A slow sink or throwing extension must not block another
    // device or hold the stop response indefinitely. Only the device procedure supplies evidence.
    const cleanup = authorized.map(id => this.streams.stopDevice(id));
    if (authorized.length) {
      for (const hook of this.stopHooks) cleanup.push(Promise.resolve().then(() => hook([...authorized], p.reason)));
    }
    const cleaning = Promise.allSettled(cleanup);
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<"timeout">(resolve => {
      timer = setTimeout(() => resolve("timeout"), waitMs);
      timer.unref();
    });
    try {
      await Promise.all([Promise.race([cleaning, timeout]), ...pending.map(async (e) => {
        if (!e.done || !e.dev?.stopSpec) return;
        const r = await Promise.race([e.done, timeout]);
        const spec = e.dev.stopSpec;
        if (r === "done") {
          e.stop.outcome = "confirmed";
          e.stop.evidence = spec.evidence;
          this.executor.confirmStop(e.id);
          this.events.append("stop", { deviceId: e.id, severity: "info", data: { outcome: "confirmed", reason: p.reason, phase: "outcome" } });
        } else if (r === "bound_exceeded") {
          e.stop.outcome = "failed";
          e.stop.error = new BhmsError("DEADLINE_EXCEEDED", `the stop procedure of ${e.id} exceeded stopMaxDurationMs (${spec.maxDurationMs} ms)`, { mayHaveActed: true, hint: "treat the device as not stopped; use its hardware emergency stop" }).toOperationError();
          this.log(`stop procedure of ${e.id} exceeded stopMaxDurationMs (${spec.maxDurationMs} ms)`);
          this.events.append("stop", { deviceId: e.id, severity: "error", data: { outcome: "failed", reason: p.reason, phase: "outcome" } });
        } else if (r === "failed") {
          e.stop.outcome = "failed";
          e.stop.error = new BhmsError("INTERNAL", `the stop procedure of ${e.id} failed`, { mayHaveActed: true, hint: "treat the device as not stopped; use its hardware emergency stop" }).toOperationError();
          this.log(`stop procedure of ${e.id} failed: ${String(e.failure)}`);
          this.events.append("stop", { deviceId: e.id, severity: "error", data: { outcome: "failed", reason: p.reason, phase: "outcome" } });
        } else {
          // not finished within waitMs: report initiated now, and record the outcome when it becomes known (BHMS-AUTH-024)
          void e.done.then((v) => {
            if (v === "done") { this.executor.confirmStop(e.id); this.events.append("stop", { deviceId: e.id, severity: "info", data: { outcome: "confirmed", reason: p.reason, phase: "outcome" } }); }
            else this.events.append("stop", { deviceId: e.id, severity: "error", data: { outcome: "failed", reason: p.reason, phase: "outcome" } });
          });
        }
      })]);
    } finally {
      clearTimeout(timer);
    }
    return pending.map((e) => {
      if (degraded || !this.journalHealthy) e.stop.detail = "degraded-audit";
      return e.stop;
    });
  }
}

export { DescriptionError, StoreError };
export type { Event };
