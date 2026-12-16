import { BhmsError } from "../errors.js";
import type { DiscoverResult, Lease, Operation } from "../generated/types.js";
import type { RpcCaller } from "./index.js";
import { SDK_PROTOCOL_VERSION } from "../version.js";

const settled = new Set(["completed", "failed", "rejected", "canceled", "unknown"]);
type Payload = Record<string, unknown>;
type DispatchGuard = { check(): void; verify(op?: Operation): void };

export function sameOperation(actual: Operation, original: Operation): boolean {
  return actual.operationId === original.operationId && actual.operationKey === original.operationKey &&
    actual.requestDigest === original.requestDigest && actual.keyOrigin === original.keyOrigin;
}
type Held = { lease: Lease; timer?: NodeJS.Timeout; lost?: boolean };

function matches(current: Lease, reply: Lease, ended = false): boolean {
  return (ended ? ["released", "expired", "revoked"].includes(reply?.state) : reply?.state === "active") &&
    current.leaseId === reply.leaseId && current.fence === reply.fence &&
    Number.isSafeInteger(reply.ttlMs) && reply.ttlMs > 0 && Array.isArray(reply.resources) &&
    current.resources.length === reply.resources.length && current.resources.every(r => reply.resources.includes(r));
}

/** One manager per bridge. Tool arguments never select a lease for a command. */
export class AgentLeases {
  private readonly held = new Set<Held>();
  private session?: Held;
  private sessionQueue = Promise.resolve();
  private closed = false;

  constructor(private rpc: RpcCaller, private peer: () => DiscoverResult | undefined,
              private checkPeer: () => void) {}

  private ttl(): number {
    const limits = this.peer()?.capabilities.leases;
    return Math.min(limits?.maxTtlMs ?? 30000, Math.max(limits?.minTtlMs ?? 1, 10000));
  }

  private forget(entry: Held) {
    this.held.delete(entry);
    if (this.session === entry) this.session = undefined;
    clearTimeout(entry.timer);
  }

  // Serialize only changes to the explicit session. Stops and operation lookups
  // must never wait for a pending lease, including a slow renewal.
  private serial<T>(work: () => Promise<T>): Promise<T> {
    const next = this.sessionQueue.then(work);
    this.sessionQueue = next.then(() => {}, () => {});
    return next;
  }

  private interrupt(entry: Held) {
    if (entry !== this.session) return this.forget(entry);
    clearTimeout(entry.timer);
    entry.lost = true;
    // Retain the original claim for reconciliation. Removing it here would
    // allow the next command to silently acquire a different lease.
  }

  private checkSession(entry: Held) {
    if (entry.lost) throw new BhmsError("STALE", "session lease no longer confirmed", {
      hint: "Review outstanding effects and release the old session before acquiring a new lease.",
    });
  }

  private async renew(entry: Held, ttlMs: number) {
    this.checkPeer();
    const result = await this.rpc.request<{lease: Lease}>("leases/renew", { leaseId: entry.lease.leaseId, ttlMs });
    this.checkPeer();
    if (!matches(entry.lease, result.lease)) {
      throw new BhmsError("STALE", "renewal did not confirm the same active lease, fence and resources");
    }
    entry.lease = structuredClone(result.lease);
    this.watch(entry);
    return result;
  }

  private watch(entry: Held) {
    if (!this.held.has(entry) || entry.lost || this.closed) return;
    clearTimeout(entry.timer);
    const { ttlMs } = entry.lease;
    const tick = async () => {
      if (entry.timer !== timer || entry.lost || this.closed || !this.held.has(entry)) return;
      try { await this.renew(entry, ttlMs); }
      catch { this.interrupt(entry); }
    };
    const timer = setTimeout(() => {
      if (entry === this.session) void this.serial(tick);
      else void tick();
    }, Math.max(1, Math.floor(ttlMs / 3))).unref();
    entry.timer = timer;
  }

  private async acquire(resources: string[], ttlMs = this.ttl(), waitMs = 0, priority?: number): Promise<Held> {
    if (this.closed) throw new BhmsError("UNSUPPORTED", "bridge closed");
    this.checkPeer();
    const { lease } = await this.rpc.request<{lease: Lease}>("leases/acquire", {
      resources, ttlMs, waitMs, ...(priority !== undefined ? { priority } : {}),
    });
    this.checkPeer();
    if (this.closed) {
      await this.rpc.request("leases/release", { leaseId: lease.leaseId });
      throw new BhmsError("UNSUPPORTED", "bridge closed");
    }
    if (lease?.state !== "active" || !lease.leaseId || !Number.isSafeInteger(lease.fence) || lease.fence <= 0 ||
        !Number.isSafeInteger(lease.ttlMs) || lease.ttlMs <= 0 || !Array.isArray(lease.resources) ||
        !resources.every(r => lease.resources.includes(r))) {
      throw new BhmsError("STALE", "acquisition did not confirm the requested resources", {
        field: "resources", hint: "Check the active grants before continuing.",
      });
    }
    const entry = { lease: structuredClone(lease) };
    this.held.add(entry);
    this.watch(entry);
    return entry;
  }

  private async release(entry: Held) {
    this.forget(entry);
    // A release failure must not obscure the outcome of the original operation.
    try {
      this.checkPeer();
      await this.rpc.request("leases/release", { leaseId: entry.lease.leaseId });
    }
    catch { /* TTL bounds retention */ }
  }

  async close() {
    this.closed = true;
    const session = this.session;
    for (const entry of this.held) this.forget(entry);
    if (session) await this.release(session);
  }

  manage(op: string, args: Payload): Promise<Payload> {
    const snapshot = structuredClone(args);
    return this.serial(() => this.manageSession(op, snapshot));
  }

  private async manageSession(op: string, args: Payload): Promise<Payload> {
    if (this.closed) throw new BhmsError("UNSUPPORTED", "bridge closed");
    this.checkPeer();
    const ttl = (args.ttl_ms ?? this.session?.lease.ttlMs ?? this.ttl()) as number;
    const id = args.lease_id;
    if (op === "acquire") {
      if (this.session) throw new BhmsError("LEASE_CONFLICT", "this bridge already has a session lease");
      const held = await this.acquire(args.resources as string[], ttl, (args.wait_ms ?? 0) as number, args.priority as number | undefined);
      if (this.closed) {
        await this.release(held);
        throw new BhmsError("UNSUPPORTED", "bridge closed");
      }
      this.session = held;
      return { resultType: "complete", lease: structuredClone(held.lease) };
    }
    const entry = this.session;
    if (op === "status") {
      if (!entry) return { active: false, lease: null };
      const version = "protocolVersion" in this.rpc ? this.rpc.protocolVersion : this.peer()?.supportedVersions?.[0];
      if (!entry.lost && version === SDK_PROTOCOL_VERSION) {
        try {
          const result = await this.rpc.request<{ leases: Lease[] }>("leases/list", { resource: entry.lease.resources[0] });
          this.checkPeer();
          const current = result.leases.find(lease => matches(entry.lease, lease));
          if (!current) this.interrupt(entry);
          else entry.lease = structuredClone(current);
        } catch (error) {
          this.interrupt(entry);
          throw error;
        }
      }
      return { active: !entry.lost, leaseId: entry.lease.leaseId, resources: [...entry.lease.resources],
        lease: entry.lost ? null : structuredClone(entry.lease) };
    }
    if (op === "list") return this.rpc.request("leases/list", {});
    if (!entry || (id !== undefined && entry.lease.leaseId !== id)) {
      throw new BhmsError("LEASE_REQUIRED", "no matching lease held by this bridge");
    }
    const leaseId = entry.lease.leaseId;
    if (op === "release") {
      try {
        const result = await this.rpc.request<{ lease: Lease }>("leases/release", { leaseId });
        this.checkPeer();
        if (!matches(entry.lease, result.lease, true)) {
          throw new BhmsError("STALE", "release did not confirm the original grant had ended", {
            field: "leaseId", hint: "Check outstanding effects and inspect the active grants before continuing.",
          });
        }
        this.forget(entry);
        return result;
      } catch (error) {
        if (error instanceof BhmsError && error.bhmsCode === "LEASE_EXPIRED") this.forget(entry);
        else this.interrupt(entry);
        throw error;
      }
    }
    this.checkSession(entry);
    if (op === "renew") {
      try { return await this.renew(entry, ttl); }
      catch (error) {
        this.interrupt(entry);
        throw error;
      }
    }
    if (op === "delegate") {
      return this.rpc.request("leases/delegate", {
        parentLeaseId: leaseId, delegateTo: args.to_principal, ttlMs: ttl,
        ...(args.resources ? { resources: args.resources } : {}),
        ...(args.allowed_actions ? { allowedActions: args.allowed_actions } : {}),
      });
    }
    throw new BhmsError("INVALID_ARGUMENT", "unknown lease operation");
  }

  private async waitForSettlement(entry: Held, original: Operation, guard?: DispatchGuard) {
    try {
      while (this.held.has(entry)) {
        const timeoutMs = Math.min(this.peer()?.limits.maxWaitMs ?? 5000, 5000);
        guard?.check();
        const { operation } = await this.rpc.request<{operation: Operation}>("operations/wait", {
          operationId: original.operationId, timeoutMs,
        });
        guard?.check();
        if (!sameOperation(operation, original)) {
          this.forget(entry); // a different completion cannot authorize releasing this operation's lease
          return;
        }
        if (settled.has(operation.state)) {
          await this.release(entry);
          return;
        }
        if (timeoutMs < 100) await new Promise(resolve => setTimeout(resolve, 100));
      }
    } catch {
      this.forget(entry); // leave protection until expiry if the outcome cannot be determined
    }
  }

  async send(method: string, payload: Payload, resources: string[] = [], required = false,
             guard?: DispatchGuard): Promise<Payload> {
    const dispatch = async (params: Payload) => {
      guard?.check();
      const result = await this.rpc.request(method, params);
      guard?.check();
      guard?.verify(result.operation as Operation | undefined);
      return result;
    };
    if (this.closed) throw new BhmsError("UNSUPPORTED", "bridge closed");
    const claim = this.session;
    const session = claim?.lease;
    if (claim && (method === "programs/run" || required && !resources.length ||
                  resources.some(r => claim.lease.resources.includes(r)))) {
      this.checkSession(claim);
      return dispatch({ ...payload, leaseId: claim.lease.leaseId });
    }
    const read = method === "properties/read";
    const preview = payload.dryRun === true;
    // Key lookup comes before lease acquisition. A keyed retry can find an operation that
    // still holds the original lease. Never repeat a batch that may have advanced a FIFO.
    if (!required || payload.operationKey || preview || read) {
      try {
        return await dispatch(payload);
      } catch (error) {
        if (!(error instanceof BhmsError) || error.bhmsCode !== "LEASE_REQUIRED" || error.mayHaveActed
            || preview || (read && (payload.properties || (!payload.fresh && payload.maxAgeMs === undefined && payload.challenge === undefined)))) throw error;
        guard?.check();
        if (!resources.length && Array.isArray(error.bound)) resources = error.bound;
        if (!resources.length || !resources.every(r => typeof r === "string")) throw error;
        if (claim && session && resources.some(r => session.resources.includes(r))) {
          this.checkSession(claim);
          return dispatch({ ...payload, leaseId: session.leaseId });
        }
      }
    }
    guard?.check();
    const entry = await this.acquire(resources);
    let result: Payload;
    try {
      result = await dispatch({ ...payload, leaseId: entry.lease.leaseId });
    } catch (error) {
      if (error instanceof BhmsError && !error.mayHaveActed) await this.release(entry);
      else this.forget(entry);
      throw error;
    }
    const op = result.operation as Operation | undefined;
    if (read || (op && settled.has(op.state))) await this.release(entry);
    else if (op?.operationId) void this.waitForSettlement(entry, { ...op }, guard);
    else this.forget(entry);
    return result;
  }
}
