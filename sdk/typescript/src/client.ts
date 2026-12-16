/**
 * BHMS client: connect, discover, a typed method for every entry of the schema's `x-bhms-methods`, and subscriptions.
 *
 * `Client.connect("stdio:node server.js")` opens a transport, runs `server/discover` (there is no handshake,
 * BHMS-LIF-022), selects a protocol version (retrying once on `UNSUPPORTED_VERSION`, BHMS-LIF-019) and from then on
 * injects `params._meta` (`bhms/protocolVersion` and `bhms/clientInfo`) into every request.
 *
 * Targets: `stdio:<command and args>`, `unix:<path>`, `tcp://host:port`, `ws://host:port[/path]`.
 *
 * Errors: an error response rejects with {@link BhmsError} (or {@link JsonRpcError} for plain JSON-RPC errors); a request
 * that times out rejects with `BhmsError(DEADLINE_EXCEEDED, mayHaveActed: true)`: the outcome is unknown, so use
 * `operationsGet` or read the original key with `operationsLookup` (BHMS-LIF-053); a dropped connection rejects with
 * {@link TransportClosed}. A result whose `resultType` is not `"complete"` is a {@link ProtocolViolation}
 * (BHMS-LIF-012). With `strict: true` every result is also validated against its schema definition.
 *
 * Example:
 * ```ts
 * const client = await Client.connect("unix:/tmp/bhms.sock");
 * const listing = await client.devicesList();
 * const { operation } = await client.actionsInvoke("pump-1", "dispense", { volume: { value: 5, unit: "uL" } },
 *   { operationKey: "k-1", waitMs: 2000 });
 * await client.close();
 * ```
 *
 * Thread-safety: requests are multiplexed on one connection and may be awaited concurrently.
 */
import { JOURNAL_METHODS, LOOKUP_EXTENSION, LOOKUP_METHOD } from "./operation-lookup.js";
import { CATALOG_METHOD, catalogPage, supportsCatalogSearch } from "./catalog-search.js";
import { SEARCH_METHOD, searchPage, supportsSearch } from "./registry.js";
import { BhmsError, type BhmsCode } from "./errors.js";
import { STOP_SCOPE, cannotBoundStop, supportsExactTargets } from "./stop-scope.js";
import { readConsistent, type ConsistentRead, type SampleRef } from "./consistent.js";
export type { ConsistentRead, SampleRef } from "./consistent.js";
import { checkChallenge } from "./observationChallenge.js";
import type {
  ActionsDryRunResult, ActionsInvokeResult, BlobsDeleteResult, BlobsReadResult, BlobsWriteResult, DevicesDescribeResult, DevicesListFilter, DevicesListResult, DiscoverResult, EventsReadResult,
  LeasesAcquireResult, LeasesReleaseResult, LeasesRenewResult, Observation, Operation, OperationsCancelResult, OperationsGetResult,
  OperationsListResult, OperationsResolveResult, OperationsWaitResult, OperatorResolution, Program, ProgramsGetResult, ProgramsListResult, ProgramsRegisterResult,
  ProgramsRunResult, PropertiesReadResult, StopResult, StreamsCloseResult, StreamsOpenResult, StreamsPullResult, StreamsStatsResult, SubscriptionFilter,
} from "./generated/types.js";
import { METHODS } from "./generated/types.js";
import { supportsStreamCleanup } from "./stream-support.js";
import { SDK_PROTOCOL_VERSION as PROTOCOL_VERSION, SUPPORTED_VERSIONS } from "./version.js";
import { Session, type ClientStream, type Notification, type Transport } from "./jsonrpc/session.js";
import { loadSchema, validateDef } from "./schema.js";
import { spawnServer } from "./transport/stdio.js";
import { BEARER_KEY, connectSocket } from "./transport/socket.js";
import { connectTls, type TlsClientOptions } from "./transport/tls.js";
import { connectWebSocket } from "./transport/websocket.js";
import { BrowserHttpTransport } from "./browser/client.js";

export { SUPPORTED_VERSIONS } from "./version.js";
export const DEFAULT_CLIENT_INFO = { name: "bhms-typescript", version: "0.1.0" } as const;

/** Protocol method name to the {@link Client} method that exposes it (asserted complete by test/client.test.ts). */
export const METHOD_ATTRS: Readonly<Record<string, string>> = {
  "server/discover": "discover", "devices/list": "devicesList", "devices/describe": "devicesDescribe",
  "properties/read": "propertiesRead", "actions/invoke": "actionsInvoke", "operations/get": "operationsGet",
  "operations/wait": "operationsWait", "operations/list": "operationsList", "operations/cancel": "operationsCancel",
  "operations/resolve": "operationsResolve", stop: "stop", "subscriptions/listen": "subscribe", "leases/acquire": "leasesAcquire", "leases/renew": "leasesRenew",
  "leases/release": "leasesRelease", "events/read": "eventsRead", "programs/run": "programsRun",
  "programs/register": "programsRegister", "programs/get": "programsGet", "programs/list": "programsList",
  "blobs/write": "blobsWrite", "blobs/read": "blobsRead", "blobs/delete": "blobsDelete",
  "manuals/toc": "manualsToc", "manuals/read": "manualsRead", "leases/delegate": "leasesDelegate",
  "leases/list": "leasesList", "programs/validate": "programsValidate", "streams/push": "streamsPush", "streams/pipe": "streamsPipe",
  "streams/open": "streamsOpen", "streams/pull": "streamsPull", "streams/stats": "streamsStats", "streams/close": "streamsClose",
};

/** The peer broke the protocol (for example a result without `resultType: "complete"`). */
export class ProtocolViolation extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ProtocolViolation";
  }
}

export interface ClientOptions {
  clientInfo?: Record<string, unknown>;
  /** Validate every result against its schema definition. */
  strict?: boolean;
  /** Default request timeout in ms (default 30 000; 0 disables). */
  timeoutMs?: number;
  /** Bearer token for WebSocket targets. */
  token?: string;
  /** Bearer token presented in every request `_meta` over raw TCP targets (set by `connect` for `tcp://`). */
  bearer?: string;
  /** Pin the protocol version instead of negotiating. */
  protocolVersion?: string;
  /** TLS options for `tcps://` and `wss://` targets. */
  tls?: TlsClientOptions;
  /** Optional callback for incoming `ws-binary` frames. */
  onBinary?: (data: Buffer) => void;
}

export interface CallOptions {
  timeoutMs?: number;
  signal?: AbortSignal;
}

interface RequestOptions extends CallOptions {
  /** Only authenticated gateways use this after applying the originating caller's stop scope. */
  exactStop?: boolean;
  /** Forward only the distributed trace fields. The client creates its own authentication and version metadata. */
  trace?: { traceparent?: string; tracestate?: string };
}

export interface InvokeOptions extends CallOptions {
  operationKey?: string;
  leaseId?: string;
  deadlineMs?: number;
  waitMs?: number;
  require?: { effect: "verified" };
  descriptionDigest?: string;
}

function advancePage(next: string | undefined, seen: Set<string>): string | undefined {
  if (next !== undefined) {
    if (seen.has(next)) throw new BhmsError("STALE", "list repeated a page cursor",
      { field: "cursor", hint: "Discard the incomplete list and restart discovery." });
    seen.add(next);
  }
  return next;
}

/** Split a command line into arguments, honouring single and double quotes. */
function splitCommand(line: string): string[] {
  const out: string[] = [];
  const re = /"((?:[^"\\]|\\.)*)"|'([^']*)'|(\S+)/g;
  for (let m = re.exec(line); m; m = re.exec(line)) out.push(m[1] !== undefined ? m[1].replace(/\\(.)/g, "$1") : (m[2] ?? m[3]));
  return out;
}

export interface OpenedTransport {
  transport: Transport;
  /** Terminate the underlying child process (stdio targets). */
  dispose?: () => void;
}

/** Open a transport from `stdio:<command>`, `unix:<path>`, `tcp://host:port`, `tcps://host:port` or `ws[s]://...`. */
export async function openTransport(target: string, options: { token?: string; maxMessageBytes?: number; tls?: TlsClientOptions; onBinary?: (data: Buffer) => void } = {}): Promise<OpenedTransport> {
  if (options.tls?.spkiFingerprint !== undefined && !/^(tcps|wss):\/\//.test(target)) {
    throw new RangeError("SPKI pinning requires wss:// or tcps://");
  }
  if (target.startsWith("stdio:")) {
    const [command, ...args] = splitCommand(target.slice("stdio:".length).trim());
    if (!command) throw new RangeError("stdio: target needs a command");
    const { transport, child } = spawnServer(command, args, { maxMessageBytes: options.maxMessageBytes });
    return { transport, dispose: () => { if (child.exitCode === null) child.kill(); } };
  }
  if (target.startsWith("unix:")) {
    let path = target.slice("unix:".length);
    if (path.startsWith("//")) path = path.slice(2);
    return { transport: await connectSocket(path, options.maxMessageBytes) };
  }
  if (target.startsWith("tcp://")) {
    return { transport: await connectSocket(`tcp:${target.slice("tcp://".length).replace(/\/$/, "")}`, options.maxMessageBytes) };
  }
  if (target.startsWith("tcps://")) {
    return { transport: await connectTls(target.replace(/\/$/, ""), { ...options.tls, maxMessageBytes: options.maxMessageBytes }) };
  }
  if (target.startsWith("ws://") || target.startsWith("wss://")) {
    return { transport: await connectWebSocket(target, { token: options.token, maxMessageBytes: options.maxMessageBytes, tls: options.tls, onBinary: options.onBinary }) };
  }
  if (target.startsWith("http://") || target.startsWith("https://")) {
    return { transport: new BrowserHttpTransport(target, options.token, options.maxMessageBytes) };
  }
  throw new RangeError(`unsupported target ${JSON.stringify(target)}; use stdio:<command>, unix:<path>, tcp[s]://host:port, ws[s]://host:port or http[s]://host:port`);
}

export class Subscription implements AsyncIterable<Notification> {
  constructor(private readonly stream: ClientStream, readonly acknowledged: Record<string, unknown>) {}
  get id(): number { return this.stream.id; }
  /** `shutdown`, `overflow` or `unauthorized` once the server ended the subscription (BHMS-LIF-044). */
  get endReason(): string | undefined { return this.stream.result?.endReason as string | undefined; }
  next(): Promise<Notification | undefined> { return this.stream.next(); }
  cancel(reason?: string): void { this.stream.cancel(reason); }
  [Symbol.asyncIterator](): AsyncIterator<Notification> { return this.stream[Symbol.asyncIterator](); }
}

export class Client {
  /** Result of the last `server/discover`. */
  discovered?: DiscoverResult;
  private version: string;
  private readonly clientInfo: Record<string, unknown>;
  private readonly strict: boolean;
  private readonly timeoutMs: number;
  private dispose?: () => void;
  private bearer?: string;
  private readonly pinnedVersion: boolean;

  private constructor(readonly session: Session, options: ClientOptions) {
    this.clientInfo = options.clientInfo ?? { ...DEFAULT_CLIENT_INFO };
    this.strict = options.strict ?? false;
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.version = options.protocolVersion ?? PROTOCOL_VERSION;
    this.bearer = options.bearer;
    this.pinnedVersion = options.protocolVersion !== undefined;
  }

  /** Open `target` (see module docs), discover the server and return a ready client. */
  static async connect(target: string, options: ClientOptions = {}): Promise<Client> {
    if ((options.token || options.bearer) && /^(tcp|ws|http):\/\//.test(target)) {
      const host = new URL(target).hostname.replace(/^\[|\]$/g, "").toLowerCase();
      if (!["localhost", "127.0.0.1", "::1"].includes(host)) {
        throw new RangeError("credentials require TLS or a local transport (BHMS-SEC-007)");
      }
    }
    const opened = await openTransport(target, { token: options.token, tls: options.tls, onBinary: options.onBinary });
    try {
      const carryBearer = (target.startsWith("tcp://") || target.startsWith("tcps://")) && options.token ? { bearer: options.token } : {};
      const client = await Client.fromTransport(opened.transport, { ...options, ...carryBearer });
      client.dispose = opened.dispose;
      return client;
    } catch (e) {
      opened.dispose?.();
      await opened.transport.close().catch(() => undefined);
      throw e;
    }
  }

  /** Build a client on an existing transport and run `server/discover`. */
  static async fromTransport(transport: Transport, options: ClientOptions = {}): Promise<Client> {
    const session = new Session(transport, { role: "client", defaultTimeoutMs: options.timeoutMs ?? 30_000 }).start();
    const client = new Client(session, options);
    try {
      await client.discover();
    } catch (e) {
      await session.close();
      throw e;
    }
    return client;
  }

  get protocolVersion(): string { return this.version; }

  async close(): Promise<void> {
    await this.session.close();
    this.dispose?.();
  }

  private meta(): Record<string, unknown> {
    return { "bhms/protocolVersion": this.version, "bhms/clientInfo": this.clientInfo, ...(this.bearer ? { [BEARER_KEY]: `Bearer ${this.bearer}` } : {}) };
  }

  private params(wire: Record<string, unknown>): Record<string, unknown> {
    return { _meta: this.meta(), ...wire };
  }

  private journalIdentity(method: string) {
    const peer = this.discovered;
    if (peer?.principal && JOURNAL_METHODS.has(method) && peer.capabilities.extensions?.[LOOKUP_EXTENSION]?.bindIdentity === true) {
      return { serverName: peer.serverInfo.name, epoch: peer.epoch, principalId: peer.principal.id };
    }
  }

  private async callOnce(method: string, wire: Record<string, unknown>, options: RequestOptions, waitMs: number | undefined,
                         pin?: ReturnType<Client["journalIdentity"]>): Promise<Record<string, unknown>> {
    const params = this.params(wire);
    if (method === "stop" && options.exactStop) {
      if (!supportsExactTargets(this.discovered)) throw cannotBoundStop();
      (params._meta as Record<string, unknown>)[STOP_SCOPE] = { exactTargets: true };
    }
    if (pin) params._meta = { ...(params._meta as Record<string, unknown>), [LOOKUP_EXTENSION]: pin };
    if (options.trace) {
      const meta = params._meta as Record<string, unknown>;
      for (const key of ["traceparent", "tracestate"] as const) {
        if (typeof options.trace[key] === "string") meta[key] = options.trace[key];
      }
    }
    if (method === "actions/invoke" && wire.dryRun === true &&
        (this.version !== PROTOCOL_VERSION || (params._meta as Record<string, unknown>)?.["bhms/protocolVersion"] !== PROTOCOL_VERSION)) {
      throw new BhmsError("UNSUPPORTED", "the negotiated revision does not support action previews", { field: "dryRun" });
    }
    const limit = options.timeoutMs ?? (this.timeoutMs === 0 ? 0 : this.timeoutMs + (waitMs ?? 0));
    const result = await this.session.request(method, params, { timeoutMs: limit, signal: options.signal });
    if (result.resultType !== "complete" && result.resultType !== "input_required") {
      throw new ProtocolViolation(`${method}: result.resultType must be "complete" or "input_required", got ${JSON.stringify(result.resultType)} (BHMS-LIF-012)`);
    }
    if (method === "properties/read") checkChallenge(wire.challenge, result, wire.properties !== undefined);
    if (this.strict && result.resultType === "complete") {
      const defs = (loadSchema()["x-bhms-methods"] as Record<string, { result: string; dryRunResult?: string }>)[method];
      const ref = wire.dryRun === true && defs?.dryRunResult ? defs.dryRunResult : defs?.result;
      if (ref) validateDef(ref.replace("#/$defs/", ""), result);
    }
    return result;
  }

  /**
   * Send any request (including extension methods such as `x-conformance/inject`) and return its result object.
   * On `UNSUPPORTED_VERSION` retries once with a mutually supported version (BHMS-LIF-019).
   */
  async request<T = Record<string, unknown>>(method: string, wire: Record<string, unknown> = {}, options: RequestOptions & { waitMs?: number } = {}): Promise<T> {
    const { waitMs, ...call } = options;
    const pin = this.journalIdentity(method);
    try {
      return (await this.callOnce(method, wire, call, waitMs, pin)) as T;
    } catch (e) {
      if (!this.pinnedVersion && e instanceof BhmsError && !e.mayHaveActed && e.bhmsCode === "UNSUPPORTED_VERSION" && Array.isArray(e.bound) && method !== "server/discover") {
        const common = (e.bound as string[]).filter((v) => SUPPORTED_VERSIONS.includes(v)).sort().pop();
        if (common && common !== this.version) {
          // Concurrent discovery must not retarget an in-flight command to a different journal.
          const current = this.journalIdentity(method);
          if (current?.serverName !== pin?.serverName || current?.epoch !== pin?.epoch || current?.principalId !== pin?.principalId) {
            throw new BhmsError("STALE", "journal identity changed during version negotiation", {
              mayHaveActed: true, retry: "after-reconcile", hint: "Check the original server and account before continuing.",
            });
          }
          this.version = common;
          return (await this.callOnce(method, wire, call, waitMs, pin)) as T;
        }
      }
      throw e;
    }
  }

  /** `server/discover`: versions, identity, capabilities, limits and epoch. Selects the protocol version (BHMS-LIF-019). */
  async discover(options: CallOptions = {}): Promise<DiscoverResult> {
    let result: DiscoverResult;
    try {
      result = (await this.callOnce("server/discover", {}, options, undefined)) as DiscoverResult;
    } catch (e) {
      if (this.pinnedVersion || !(e instanceof BhmsError) || e.bhmsCode !== "UNSUPPORTED_VERSION" || !Array.isArray(e.bound)) throw e;
      const common = (e.bound as string[]).filter((v) => SUPPORTED_VERSIONS.includes(v)).sort().pop();
      if (!common) throw e;
      this.version = common;
      result = (await this.callOnce("server/discover", {}, options, undefined)) as DiscoverResult;
    }
    if (!result.supportedVersions.includes(this.version)) {
      if (this.pinnedVersion) {
        throw new BhmsError("UNSUPPORTED_VERSION", `pinned protocol version ${this.version} is not supported by server (${result.supportedVersions.join(", ")})`, {
          field: "_meta.bhms/protocolVersion", bound: result.supportedVersions, hint: "use a server-supported version or omit protocolVersion",
        });
      }
      const common = result.supportedVersions.filter((v) => SUPPORTED_VERSIONS.includes(v)).sort().pop();
      if (!common) {
        throw new BhmsError("UNSUPPORTED_VERSION", `the server supports ${result.supportedVersions.join(", ")}; this client speaks ${SUPPORTED_VERSIONS.join(", ")}`, {
          field: "_meta.bhms/protocolVersion", bound: result.supportedVersions, hint: "upgrade or downgrade the client",
        });
      }
      this.version = common;
    }
    this.discovered = result;
    return result;
  }

  private static strip(o: Record<string, unknown>): Record<string, unknown> {
    return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined));
  }

  devicesList(args: { filter?: DevicesListFilter; cursor?: string; limit?: number } = {}, o: CallOptions = {}): Promise<DevicesListResult> {
    return this.request("devices/list", Client.strip(args), o);
  }

  /** Rank all matching visible devices before paging (io.bhms/catalog.v1). */
  async devicesSearch(text: string, args: Omit<DevicesListFilter, "text"> & {cursor?: string; limit?: number} = {},
                      o: CallOptions = {}): Promise<DevicesListResult> {
    if (!supportsCatalogSearch(this.discovered)) throw new BhmsError("UNSUPPORTED", "server does not advertise catalog search", { hint: "Use devices/list." });
    const { cursor, limit, ...filters } = args;
    const params = Client.strip({ filter: Client.strip({ ...filters, text }), cursor, limit });
    validateDef("DevicesListParams", this.params(params));
    const page = await this.request<DevicesListResult>(CATALOG_METHOD, params, o);
    return catalogPage(page, this.discovered!.limits.maxPageSize, limit);
  }

  /** Iterate every device summary across pages. */
  async *iterDevices(args: { filter?: DevicesListFilter; limit?: number } = {}): AsyncGenerator<DevicesListResult["devices"][number]> {
    const seen = new Set<string>();
    let cursor: string | undefined;
    do {
      const page = await this.devicesList({ ...args, cursor });
      cursor = advancePage(page.nextCursor, seen);
      yield* page.devices;
    } while (cursor);
  }

  devicesDescribe(deviceId: string, args: { digest?: string; sections?: string[]; names?: string[] } = {}, o: CallOptions = {}): Promise<DevicesDescribeResult> {
    return this.request("devices/describe", Client.strip({ deviceId, ...args }), o);
  }

  /** Read once between fresh observations of a non-reused station-wide revision.
   * Use a read-only connection. Timeouts apply per RPC. Sampling is sequential. */
  readConsistent(revision: SampleRef, samples: readonly SampleRef[],
                 options: CallOptions & { maxAgeMs: number }): Promise<ConsistentRead> {
    return readConsistent(this, revision, samples, options);
  }

  propertiesRead(deviceId: string, property: string, args: { maxAgeMs?: number; fresh?: boolean; leaseId?: string; challenge?: string } = {}, o: CallOptions = {}): Promise<PropertiesReadResult & { observation: Observation }> {
    return this.request("properties/read", Client.strip({ deviceId, property, ...args }), o);
  }

  /** `actions/invoke`. Pass `operationKey` whenever the call may be retried (BHMS-OPS-035). */
  actionsInvoke(deviceId: string, action: string, args: Record<string, unknown>, o: InvokeOptions = {}): Promise<ActionsInvokeResult> {
    const { timeoutMs, signal, ...rest } = o;
    return this.request("actions/invoke", Client.strip({ deviceId, action, arguments: args, ...rest }), { timeoutMs, signal, waitMs: o.waitMs });
  }

  /** Read by owner key without dispatching work. Absence leaves the outcome unknown. */
  async operationsLookup(operationKey: string, options: CallOptions & { original?: DiscoverResult; requestDigest?: string } = {}): Promise<Operation | undefined> {
    const { original, requestDigest, ...o } = options;
    const server = this.discovered;
    if (server?.capabilities.extensions?.[LOOKUP_EXTENSION]?.lookup !== true) {
      throw new BhmsError("UNSUPPORTED", "server does not advertise read-only operation lookup");
    }
    const peer = original ?? server;
    if (!peer.principal || peer.principal.id !== server.principal?.id || peer.epoch !== server.epoch ||
        peer.serverInfo.name !== server.serverInfo.name) throw new BhmsError("STALE", "the original server, epoch and principal are required for lookup");
    const result = await this.request(LOOKUP_METHOD, Client.strip({ serverName: peer.serverInfo.name,
      epoch: peer.epoch, principalId: peer.principal.id, operationKey, requestDigest }), o);
    if (result.resultType === "complete") {
      if (result.found === false && !("operation" in result)) return undefined;
      const op = result.operation as Operation | undefined;
      if (result.found === true && op && op.operationKey === operationKey && (requestDigest === undefined || op.requestDigest === requestDigest)) {
        validateDef("Operation", op);
        return op;
      }
    }
    throw new ProtocolViolation("the lookup result does not match the original request");
  }

  operationsGet(operationId: string, o: CallOptions = {}): Promise<OperationsGetResult> {
    return this.request("operations/get", { operationId }, o);
  }

  operationsWait(operationId: string, timeoutMs: number, o: CallOptions = {}): Promise<OperationsWaitResult> {
    return this.request("operations/wait", { operationId, timeoutMs }, { ...o, waitMs: timeoutMs });
  }

  operationsList(args: { deviceId?: string; state?: string; parentOperationId?: string; cursor?: string; limit?: number } = {}, o: CallOptions = {}): Promise<OperationsListResult> {
    return this.request("operations/list", Client.strip(args), o);
  }

  async *iterOperations(args: { deviceId?: string; state?: string; limit?: number } = {}): AsyncGenerator<OperationsListResult["operations"][number]> {
    const seen = new Set<string>();
    let cursor: string | undefined;
    do {
      const page = await this.operationsList({ ...args, cursor });
      cursor = advancePage(page.nextCursor, seen);
      yield* page.operations;
    } while (cursor);
  }

  operationsCancel(operationId: string, args: { reason?: string } = {}, o: CallOptions = {}): Promise<OperationsCancelResult> {
    return this.request("operations/cancel", Client.strip({ operationId, ...args }), o);
  }

  /**
   * `operations/resolve` (§6.10; needs `operations:resolve` or `admin`): ask the device again about an `unknown` operation and,
   * when it still cannot say and `resolution` is given, record the operator's statement. Device evidence always wins; an
   * operator's resolution is recorded as a report (effect at most `unverified`, evidence `reported`, BHMS-OPS-102).
   *
   * ```ts
   * await client.operationsResolve(id, { state: "failed", basis: "axis inspected at rest by J. Doe" });
   * ```
   */
  operationsResolve(operationId: string, resolution?: OperatorResolution, o: CallOptions = {}): Promise<OperationsResolveResult> {
    return this.request("operations/resolve", Client.strip({ operationId, resolution }), o);
  }

  /** `stop`: name `deviceIds` or pass `scope: "all"`. Stop is not cancel (BHMS-AUTH-020). */
  stop(reason: string, args: { deviceIds?: string[]; scope?: "all"; waitMs?: number } = {}, o: CallOptions = {}): Promise<StopResult> {
    return this.request("stop", Client.strip({ reason, ...args }), { ...o, waitMs: args.waitMs });
  }

  leasesAcquire(resources: string[], ttlMs: number, args: { waitMs?: number; priority?: number } = {}, o: CallOptions = {}): Promise<LeasesAcquireResult> {
    return this.request("leases/acquire", Client.strip({ resources, ttlMs, ...args }), { ...o, waitMs: args.waitMs });
  }

  leasesRenew(leaseId: string, ttlMs: number, o: CallOptions = {}): Promise<LeasesRenewResult> {
    return this.request("leases/renew", { leaseId, ttlMs }, o);
  }

  leasesRelease(leaseId: string, o: CallOptions = {}): Promise<LeasesReleaseResult> {
    return this.request("leases/release", { leaseId }, o);
  }

  eventsRead(args: { after?: string; limit?: number; deviceId?: string; types?: string[] } = {}, o: CallOptions = {}): Promise<EventsReadResult> {
    return this.request("events/read", Client.strip(args), o);
  }

  programsRun(args: { arguments: Record<string, unknown>; program?: Program; digest?: string; operationKey?: string; deadlineMs?: number; waitMs?: number; leaseId?: string }, o: CallOptions = {}): Promise<ProgramsRunResult> {
    return this.request("programs/run", Client.strip(args), { ...o, waitMs: args.waitMs });
  }

  programsRegister(program: Program, o: CallOptions = {}): Promise<ProgramsRegisterResult> {
    return this.request("programs/register", { program }, o);
  }

  programsGet(digest: string, o: CallOptions = {}): Promise<ProgramsGetResult> {
    return this.request("programs/get", { digest }, o);
  }

  programsList(args: { cursor?: string; limit?: number } = {}, o: CallOptions = {}): Promise<ProgramsListResult> {
    return this.request("programs/list", Client.strip(args), o);
  }

  /** Iterate every registered program across pages. */
  async *iterPrograms(args: { limit?: number } = {}): AsyncGenerator<ProgramsListResult["programs"][number]> {
    const seen = new Set<string>();
    let cursor: string | undefined;
    do {
      const page = await this.programsList({ ...args, cursor });
      cursor = advancePage(page.nextCursor, seen);
      yield* page.programs;
    } while (cursor);
  }

  /** Search registered program names and descriptions, ranked before paging (io.bhms/registry.v1). */
  async programsSearch(text: string, args: { cursor?: string; limit?: number } = {}, o: CallOptions = {}): Promise<ProgramsListResult> {
    if (!this.discovered || !supportsSearch(this.discovered)) throw new BhmsError("UNSUPPORTED", "server does not advertise registry search");
    const params = Client.strip({ text, cursor: args.cursor, limit: args.limit });
    validateDef("ProgramsSearchParams", this.params(params));
    const page = await this.request<ProgramsListResult>(SEARCH_METHOD, params, o);
    return searchPage(page, this.discovered.limits.maxPageSize, args.limit);
  }

  blobsWrite(dataBase64: string, mediaType: string, args: { ttlMs?: number; targetDeviceId?: string } = {}, o: CallOptions = {}): Promise<BlobsWriteResult> {
    return this.request("blobs/write", Client.strip({ dataBase64, mediaType, ...args }), o);
  }

  blobsRead(blobId: string, args: { offset?: number; length?: number } = {}, o: CallOptions = {}): Promise<BlobsReadResult> {
    return this.request("blobs/read", Client.strip({ blobId, ...args }), o);
  }

  blobsDelete(blobId: string, o: CallOptions = {}): Promise<BlobsDeleteResult> {
    return this.request("blobs/delete", { blobId }, o);
  }

  get supportsStreamCleanup(): boolean { return supportsStreamCleanup(this.discovered); }

  async streamsOpen(
    deviceId: string,
    source: string,
    args: { closeOnDisconnect?: boolean; delivery?: "inline-base64" | "blob-ref" | "ws-binary" | "http-octet" | "unix-shm"; maxBuffered?: number; dropPolicy?: "drop-oldest" | "drop-newest" | "block-producer"; mimeType?: string; direction?: "source" | "sink" | "duplex"; leaseId?: string; onLeaseLoss?: string } = {},
    o: CallOptions = {},
  ): Promise<StreamsOpenResult> {
    const { closeOnDisconnect, ...rest } = args;
    if (closeOnDisconnect && !this.supportsStreamCleanup) {
      throw new BhmsError("UNSUPPORTED", "server did not advertise stream cleanup", { field: "closeOnDisconnect" });
    }
    const params = { deviceId, source, ...rest, ...(closeOnDisconnect ? { closeOnDisconnect: true } : {}) };
    const opened: StreamsOpenResult = await this.request("streams/open", Client.strip(params), o);
    if (closeOnDisconnect && !opened.stream.closeOnDisconnect) {
      throw new BhmsError("INTERNAL", "server did not confirm stream cleanup");
    }
    return opened;
  }

  streamsPull(streamId: string, args: { maxFrames?: number; timeoutMs?: number } = {}, o: CallOptions = {}): Promise<StreamsPullResult> {
    return this.request("streams/pull", Client.strip({ streamId, ...args }), { ...o, waitMs: args.timeoutMs });
  }

  streamsStats(streamId: string, o: CallOptions = {}): Promise<StreamsStatsResult> {
    return this.request("streams/stats", { streamId }, o);
  }

  streamsClose(streamId: string | { pipeId: string }, o: CallOptions = {}): Promise<StreamsCloseResult> {
    return this.request("streams/close", typeof streamId === "string" ? { streamId } : streamId, o);
  }

  // ---- BHMS v0.4 methods ----

  manualsToc(deviceId?: string, o: CallOptions = {}): Promise<Record<string, unknown>> {
    return this.request("manuals/toc", Client.strip({ deviceId }), o);
  }

  manualsRead(sections: string[], deviceId?: string, o: CallOptions = {}): Promise<Record<string, unknown>> {
    return this.request("manuals/read", Client.strip({ deviceId, sections }), o);
  }

  propertiesReadBatch(deviceId: string, properties: string[], args: { maxAgeMs?: number; fresh?: boolean; leaseId?: string; challenge?: string } = {}, o: CallOptions = {}): Promise<PropertiesReadResult> {
    return this.request("properties/read", Client.strip({ deviceId, properties, ...args }), o);
  }

  actionsDryRun(deviceId: string, action: string, args: Record<string, unknown>, o: InvokeOptions = {}): Promise<ActionsDryRunResult> {
    const { timeoutMs, signal, ...rest } = o;
    return this.request("actions/invoke", Client.strip({ deviceId, action, arguments: args, dryRun: true, ...rest }), { timeoutMs, signal });
  }

  leasesDelegate(leaseId: string, toPrincipal: string, args: { resources?: string[]; ttlMs?: number; allowedActions?: string[] } = {}, o: CallOptions = {}): Promise<Record<string, unknown>> {
    return this.request("leases/delegate", Client.strip({ parentLeaseId: leaseId, delegateTo: toPrincipal, ...args }), o);
  }

  leasesList(args: { resource?: string } = {}, o: CallOptions = {}): Promise<Record<string, unknown>> {
    return this.request("leases/list", Client.strip(args), o);
  }

  programsValidate(program: Record<string, unknown>, o: CallOptions & { arguments?: Record<string, unknown> } = {}): Promise<Record<string, unknown>> {
    const { arguments: args, ...options } = o;
    return this.request("programs/validate", Client.strip({ program, arguments: args }), options);
  }

  streamsPush(streamId: string, args: { dataBase64?: string; blobId?: string; eos?: boolean; mediaType?: string; ptsNs?: number; metadata?: Record<string, unknown> }, o: CallOptions = {}): Promise<Record<string, unknown>> {
    return this.request("streams/push", Client.strip({ streamId, ...args }), o);
  }

  streamsPipe(source: { deviceId: string; stream: string }, sink: { deviceId: string; stream: string }, args: { maxBuffered?: number; leaseId?: string; onSourceLost?: string } = {}, o: CallOptions = {}): Promise<Record<string, unknown>> {
    return this.request("streams/pipe", Client.strip({ source, sink, ...args }), o);
  }

  /**
   * `subscriptions/listen`: resolves after `notifications/subscriptions/acknowledged` (BHMS-LIF-040). Iterate the result
   * for notifications; when iteration ends, `endReason` says why the server ended it (BHMS-LIF-044).
   */
  async subscribe(filter: SubscriptionFilter): Promise<Subscription> {
    const stream = this.session.stream("subscriptions/listen", this.params({ notifications: filter }));
    const first = await stream.next();
    if (first === undefined) throw new ProtocolViolation("the subscription ended before it was acknowledged");
    if (first.method !== "notifications/subscriptions/acknowledged") {
      stream.cancel();
      throw new ProtocolViolation(`the first message of a subscription must be an acknowledgement (BHMS-LIF-040), got ${first.method}`);
    }
    return new Subscription(stream, first.params);
  }
}

/** All BHMS method names this client knows (from the schema): used by tests to assert coverage. */
export const KNOWN_METHODS: readonly string[] = Object.keys(METHODS);
export type { BhmsCode };
