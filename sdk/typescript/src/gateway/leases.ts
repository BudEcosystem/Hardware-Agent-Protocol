/**
 * Gateway cross-device lease manager with ResourceTopology transitive conflict and fence enforcement.
 */
import { BhmsError } from "../errors.js";
import { LeaseWaiter } from "../lease-waiter.js";
import type { Lease as WireLease } from "../generated/types.js";
import { iso, mono, newId } from "../server/time.js";
import { ResourceTopology } from "../server/topology.js";

export interface UpstreamLeaseDriver {
  acquire(namespace: string, resources: string[], ttlMs: number): Promise<string>;
  renew(namespace: string, upstreamLeaseId: string, ttlMs: number): Promise<void>;
  release(namespace: string, upstreamLeaseId: string): Promise<void>;
}

export interface GatewayLease {
  leaseId: string;
  principal: string;
  resources: string[];
  fence: number;
  state: "active" | "released" | "expired" | "revoked";
  acquiredMs: number;
  expiresMs: number;
  expiresMono: number;
  ttlMs: number;
  upstreamLeases: Map<string, string>;
  timer?: NodeJS.Timeout;
  parentLeaseId?: string;
  allowedActions?: string[];
}

export function gatewayLeaseWire(l: GatewayLease): WireLease & { parentLeaseId?: string; allowedActions?: string[] } {
  return {
    leaseId: l.leaseId,
    resources: [...l.resources],
    fence: l.fence,
    state: l.state,
    acquiredAt: iso(l.acquiredMs),
    expiresAt: iso(l.expiresMs),
    ttlMs: l.ttlMs,
    ...(l.parentLeaseId !== undefined ? { parentLeaseId: l.parentLeaseId } : {}),
    ...(l.allowedActions !== undefined ? { allowedActions: [...l.allowedActions] } : {}),
  };
}

const MAX_DELEGATION_DEPTH = 8;
const MAX_ENDED_LEASES = 1024;

export class GatewayLeases {
  private readonly leases = new Map<string, GatewayLease>();
  private readonly children = new Map<string, Set<string>>();
  private readonly endedOrder: string[] = [];
  private readonly acquiring = new Map<readonly string[], AbortController>();
  private closed = false;
  private readonly resourceFence = new Map<string, number>();
  private waiters: LeaseWaiter[] = [];
  private waiterSeq = 0;
  get queueDepth(): number { return this.waiters.filter(w => w.pending).length; }
  private fenceCounter = 0;

  constructor(
    private readonly cfg: { minTtlMs: number; maxTtlMs: number; maxWaitMs: number },
    private readonly topology: () => ResourceTopology,
    private readonly driver?: UpstreamLeaseDriver,
    private readonly onEnd?: (leaseId: string) => void,
    private readonly persistFence?: () => number,
  ) {}

  get limits() { return { ...this.cfg }; }

  private nextFence(): number {
    return this.persistFence ? this.persistFence() : ++this.fenceCounter;
  }

  private recordEnded(leaseId: string): void {
    this.endedOrder.push(leaseId);
    while (this.endedOrder.length > MAX_ENDED_LEASES) {
      const oldId = this.endedOrder.shift()!;
      const old = this.leases.get(oldId);
      if (old && old.state !== "active") {
        this.leases.delete(oldId);
        this.children.delete(oldId);
      }
    }
  }

  private cascadeChildren(parentId: string, reason: "expired" | "revoked" | "released"): void {
    this.onEnd?.(parentId);
    const kids = this.children.get(parentId);
    if (!kids) return;
    this.children.delete(parentId);
    for (const cid of kids) {
      const c = this.leases.get(cid);
      if (!c || c.state !== "active") continue;
      c.state = reason === "expired" ? "expired" : "revoked";
      if (c.timer) clearTimeout(c.timer);
      this.recordEnded(c.leaseId);
      this.cascadeChildren(cid, reason);
    }
  }

  private refresh(l: GatewayLease): GatewayLease {
    if (l.state === "active" && mono() >= l.expiresMono) {
      l.state = "expired";
      if (l.timer) clearTimeout(l.timer);
      this.recordEnded(l.leaseId);
      this.cascadeChildren(l.leaseId, "expired");
      this.wake();
    }
    return l;
  }

  private wake(): void {
    const topo = this.topology();
    this.waiters.sort((a, b) => (b.priority - a.priority) || (a.seq - b.seq));
    const claimed = new Set<string>();
    const toWake: LeaseWaiter[] = [];
    for (const w of this.waiters) {
      if (!w.pending) continue;
      if (!this.isBlocked(w.resources) && !topo.overlaps(w.resources, claimed)) {
        toWake.push(w);
        for (const r of w.resources) claimed.add(r);
      }
    }
    for (const w of toWake) w.wake();
  }

  private arm(l: GatewayLease): void {
    if (l.timer) clearTimeout(l.timer);
    l.timer = setTimeout(() => {
      this.refresh(l);
      if (l.state === "active") this.arm(l);
    }, Math.max(1, Math.ceil(l.expiresMono - mono())));
    l.timer.unref();
  }

  private conflicts(resources: readonly string[]): GatewayLease[] {
    const topo = this.topology();
    return [...this.leases.values()].filter((l) => this.refresh(l).state === "active" && l.parentLeaseId === undefined && topo.overlaps(l.resources, resources));
  }

  private isBlocked(resources: readonly string[]): boolean {
    if (this.conflicts(resources).length > 0) return true;
    return [...this.acquiring.keys()].some((active) => this.topology().overlaps(resources, active));
  }

  async acquire(principal: string, resources: readonly string[], ttlMs: number, waitMs?: number, priority = 0, signal?: AbortSignal): Promise<GatewayLease> {
    if (ttlMs < this.cfg.minTtlMs || ttlMs > this.cfg.maxTtlMs) {
      throw new BhmsError("OUT_OF_RANGE", `ttlMs ${ttlMs} is outside [${this.cfg.minTtlMs}, ${this.cfg.maxTtlMs}]`, {
        field: "ttlMs", hint: `set ttlMs between ${this.cfg.minTtlMs} and ${this.cfg.maxTtlMs}`, bound: { minimum: this.cfg.minTtlMs, maximum: this.cfg.maxTtlMs },
      });
    }
    const wait = waitMs ?? 0;
    if (wait > this.cfg.maxWaitMs) {
      throw new BhmsError("OUT_OF_RANGE", `waitMs ${wait} is above ${this.cfg.maxWaitMs}`, { field: "waitMs", hint: `use waitMs up to ${this.cfg.maxWaitMs}`, bound: { maximum: this.cfg.maxWaitMs } });
    }
    const unique = [...new Set(resources)].sort();
    const deadline = mono() + wait;
    const waiter = new LeaseWaiter(++this.waiterSeq, priority, principal, unique);
    for (;;) {
      if (this.closed) throw new BhmsError("DEVICE_UNAVAILABLE", "gateway closed", { hint: "reconnect before acquiring a lease" });
      if (signal?.aborted) waiter.interrupt();
      if (!waiter.pending) this.wake(); // the selected waiter can lose authority before it resumes
      waiter.check();
      if (!this.isBlocked(unique)) break;
      const hit = this.conflicts(unique);
      const rem = deadline - mono();
      if (rem <= 0) {
        const soonest = hit.length > 0 ? Math.min(...hit.map((l) => l.expiresMono)) : mono() + 50;
        throw new BhmsError("LEASE_CONFLICT", `resources ${unique.join(", ")} are leased`, {
          field: "resources", bound: unique, hint: `blocking lease expires in ${Math.max(0, Math.ceil(soonest - mono()))} ms`,
        });
      }
      this.waiters.push(waiter);
      await waiter.wait(rem, signal, true);
      // A release can wake us just before a stop in the same turn.
      const idx = this.waiters.indexOf(waiter);
      if (idx >= 0) this.waiters.splice(idx, 1);
    }

    // A stop may arrive between two grants. Keep the reservation until every granted part is released.
    const reservation = new AbortController();
    this.acquiring.set(unique, reservation);
    const acquiredMs = Date.now();
    const expiresMono = mono() + ttlMs;
    const upstreamLeases = new Map<string, string>();
    try {
      if (this.driver) {
        const byNs = new Map<string, string[]>();
        for (const r of unique) {
          const idx = r.indexOf("/");
          if (idx > 0) {
            const ns = r.slice(0, idx);
            const local = r.slice(idx + 1);
            (byNs.get(ns) ?? (() => { const a: string[] = []; byNs.set(ns, a); return a; })()).push(local);
          }
        }
        try {
          for (const [ns, list] of byNs) {
            const uId = await this.driver.acquire(ns, list, ttlMs);
            upstreamLeases.set(ns, uId);
            if (reservation.signal.aborted || signal?.aborted || this.closed) {
              throw new BhmsError("FENCED", "lease acquisition interrupted", { field: "resources", hint: "check the device state before acquiring a new lease" });
            }
            if (mono() >= expiresMono) throw new BhmsError("LEASE_EXPIRED", "upstream acquisition exceeded ttlMs",
              { field: "ttlMs", hint: "acquire again with a longer ttlMs" });
          }
        } catch (e) {
          for (const [ns, uId] of upstreamLeases) {
            await this.driver.release(ns, uId).catch(() => undefined);
          }
          throw e;
        }
      }

      let fence: number;
      try { fence = this.nextFence(); }
      catch (error) {
        for (const [ns, id] of upstreamLeases) await this.driver!.release(ns, id).catch(() => undefined);
        throw error;
      }
      const lease: GatewayLease = {
        leaseId: newId("glease"),
        principal,
        resources: unique,
        fence,
        state: "active",
        acquiredMs,
        expiresMs: acquiredMs + ttlMs,
        expiresMono,
        ttlMs,
        upstreamLeases,
      };
      const topo = this.topology();
      for (const r of [...unique, ...topo.canonicalize(unique)]) {
        this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
      }
      this.leases.set(lease.leaseId, lease);
      this.arm(lease);
      return lease;
    } finally {
      this.acquiring.delete(unique);
      this.wake();
    }
  }

  delegate(
    principal: string,
    parentLeaseId: string,
    toPrincipal: string,
    opts: { resources?: readonly string[]; ttlMs?: number; allowedActions?: readonly string[] } = {},
  ): GatewayLease {
    if (typeof toPrincipal !== "string" || !toPrincipal.trim()) {
      throw new BhmsError("INVALID_ARGUMENT", "delegateTo must be a non-empty principal id", { field: "delegateTo" });
    }
    if (opts.ttlMs !== undefined && (!Number.isFinite(opts.ttlMs) || !Number.isInteger(opts.ttlMs) || opts.ttlMs < 1)) {
      throw new BhmsError("INVALID_ARGUMENT", `ttlMs must be a positive integer, got ${opts.ttlMs}`, {
        field: "ttlMs", hint: "pass a positive integer ttlMs in milliseconds",
      });
    }
    const parent = this.mine(principal, parentLeaseId);
    if (parent.state === "revoked") throw new BhmsError("FENCED", `lease ${parentLeaseId} was revoked`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    if (parent.state !== "active") throw new BhmsError("LEASE_EXPIRED", `lease ${parentLeaseId} is ${parent.state}`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    let depth = 0;
    const seenIds = new Set<string>();
    const ancestorPrincipals = new Set<string>();
    let cur: GatewayLease | undefined = parent;
    while (cur) {
      if (seenIds.has(cur.leaseId)) {
        throw new BhmsError("INVALID_ARGUMENT", "delegation lease cycle detected", { field: "parentLeaseId" });
      }
      seenIds.add(cur.leaseId);
      ancestorPrincipals.add(cur.principal);
      if (!cur.parentLeaseId) break;
      depth += 1;
      if (depth >= MAX_DELEGATION_DEPTH) {
        throw new BhmsError("OUT_OF_RANGE", `lease delegation depth exceeds maximum (${MAX_DELEGATION_DEPTH})`, {
          field: "parentLeaseId", bound: { maximum: MAX_DELEGATION_DEPTH }, hint: "delegate from a shallower ancestor lease",
        });
      }
      cur = this.leases.get(cur.parentLeaseId);
    }
    if (toPrincipal !== principal && ancestorPrincipals.has(toPrincipal)) {
      throw new BhmsError("INVALID_ARGUMENT", `delegation cycle detected: ${toPrincipal} is already an ancestor holder of ${parentLeaseId}`, {
        field: "delegateTo", hint: "do not delegate a sub-lease back to an ancestor principal",
      });
    }
    const topo = this.topology();
    const cover = topo.cover(parent.resources);
    if (opts.resources?.length === 0) throw new BhmsError("INVALID_ARGUMENT", "delegated resources cannot be empty", { field: "resources", hint: "choose resources from the parent lease" });
    const allowed = opts.allowedActions ?? parent.allowedActions;
    if (parent.allowedActions && allowed?.some((a) => !parent.allowedActions!.includes(a))) {
      throw new BhmsError("UNAUTHORIZED", "a sub-lease cannot widen its parent's actions", { field: "allowedActions", hint: "delegate a subset of the parent lease actions" });
    }
    const subRes = opts.resources ? [...new Set(opts.resources)].sort() : [...parent.resources];
    const outside = subRes.filter((r) => !cover.has(topo.canonical(r)));
    if (outside.length > 0) throw new BhmsError("LEASE_CONFLICT", `parent lease does not cover ${outside.join(", ")}`, { field: "resources", bound: parent.resources });
    const rem = Math.floor(parent.expiresMono - mono());
    if (rem < 1) throw new BhmsError("LEASE_EXPIRED", `lease ${parentLeaseId} is expiring`, { field: "parentLeaseId" });
    const ttlMs = Math.min(opts.ttlMs ?? rem, rem);
    const now = Date.now();
    const child: GatewayLease = {
      leaseId: newId("glease"),
      principal: toPrincipal,
      resources: subRes,
      fence: parent.fence,
      state: "active",
      acquiredMs: now,
      expiresMs: now + ttlMs,
      expiresMono: Math.min(parent.expiresMono, mono() + ttlMs),
      ttlMs,
      upstreamLeases: new Map(parent.upstreamLeases),
      parentLeaseId: parent.leaseId,
      ...(allowed ? { allowedActions: [...allowed] } : {}),
    };
    this.leases.set(child.leaseId, child);
    let kids = this.children.get(parent.leaseId);
    if (!kids) { kids = new Set(); this.children.set(parent.leaseId, kids); }
    kids.add(child.leaseId);
    this.arm(child);
    return child;
  }

  listLeases(principal: string, isAdmin = true, resource?: string): GatewayLease[] {
    const topo = this.topology();
    const out: GatewayLease[] = [];
    for (const l of this.leases.values()) {
      if (this.refresh(l).state !== "active") continue;
      if (!isAdmin && l.principal !== principal) continue;
      if (resource && !topo.overlaps(l.resources, [resource])) continue;
      out.push(l);
    }
    return out;
  }

  async renew(principal: string, leaseId: string, ttlMs: number): Promise<GatewayLease> {
    const l = this.mine(principal, leaseId);
    if (ttlMs < this.cfg.minTtlMs || ttlMs > this.cfg.maxTtlMs) {
      throw new BhmsError("OUT_OF_RANGE", `ttlMs ${ttlMs} is outside [${this.cfg.minTtlMs}, ${this.cfg.maxTtlMs}]`, { field: "ttlMs", bound: { minimum: this.cfg.minTtlMs, maximum: this.cfg.maxTtlMs }, hint: `set ttlMs between ${this.cfg.minTtlMs} and ${this.cfg.maxTtlMs}` });
    }
    if (l.state === "revoked") throw new BhmsError("FENCED", `lease ${leaseId} was revoked`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    if (l.state !== "active") throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is ${l.state}`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    if (l.parentLeaseId) {
      const parent = this.leases.get(l.parentLeaseId);
      if (!parent || this.refresh(parent).state !== "active") throw new BhmsError("LEASE_EXPIRED", "parent lease ended");
      ttlMs = Math.min(ttlMs, Math.floor(parent.expiresMono - mono()));
      if (ttlMs < 1) throw new BhmsError("LEASE_EXPIRED", "parent lease is expiring");
    }
    const expiresMono = mono() + ttlMs;
    const expiresMs = Date.now() + ttlMs;
    if (this.driver && !l.parentLeaseId) {
      try {
        for (const [ns, uId] of l.upstreamLeases) {
          await this.driver.renew(ns, uId, ttlMs);
          if (this.refresh(l).state !== "active" || mono() >= expiresMono || this.closed) {
            throw new BhmsError("FENCED", "lease ended during renewal", { hint: "acquire a new lease before acting" });
          }
        }
      } catch (error) {
        // A partial renewal cannot guarantee continued ownership of the whole grant.
        if (l.state === "active") this.revokeCovering(l.resources);
        await this.releaseUpstream(l);
        throw error;
      }
    }
    l.ttlMs = ttlMs;
    l.expiresMono = expiresMono;
    l.expiresMs = expiresMs;
    this.arm(l);
    return l;
  }

  async releaseUpstream(l: GatewayLease): Promise<void> {
    if (!this.driver || l.parentLeaseId) return;
    await Promise.allSettled([...l.upstreamLeases].map(([ns, id]) => this.driver!.release(ns, id)));
  }

  async release(principal: string, leaseId: string): Promise<GatewayLease> {
    const l = this.mine(principal, leaseId);
    if (l.state !== "active") return l;
    if (l.parentLeaseId) {
      this.children.get(l.parentLeaseId)?.delete(leaseId);
    } else {
      const fence = this.nextFence();
      for (const r of [...l.resources, ...this.topology().canonicalize(l.resources)]) {
        this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
      }
    }
    l.state = "released";
    if (l.timer) clearTimeout(l.timer);
    this.recordEnded(l.leaseId);
    this.cascadeChildren(l.leaseId, "released");
    await this.releaseUpstream(l);
    this.wake();
    return l;
  }

  private mine(principal: string, leaseId: string): GatewayLease {
    const l = this.leases.get(leaseId);
    if (!l) throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is unknown or ended`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    if (l.principal !== principal) throw new BhmsError("LEASE_CONFLICT", "that lease is not yours", { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    return this.refresh(l);
  }

  check(principal: string, leaseId: string | undefined, resources: readonly string[], actionRef?: string): GatewayLease {
    if (leaseId === undefined) throw new BhmsError("LEASE_REQUIRED", "this operation needs a lease", { field: "leaseId", hint: "pass a current leaseId covering these resources and the requested action", bound: [...resources] });
    const l = this.mine(principal, leaseId);
    if (l.state === "expired" || l.state === "released") throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is ${l.state}`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    if (l.state === "revoked") throw new BhmsError("FENCED", `lease ${leaseId} was revoked`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    if (l.allowedActions !== undefined && actionRef !== undefined && !l.allowedActions.includes(actionRef)) {
      throw new BhmsError("UNAUTHORIZED", `delegated lease ${leaseId} does not permit action ${actionRef}`, { field: "leaseId", hint: "pass a current leaseId covering these resources and the requested action", bound: l.allowedActions });
    }
    const topo = this.topology();
    const held = topo.cover(l.resources);
    const missing = resources.filter((r) => !held.has(topo.canonical(r)));
    if (missing.length > 0) throw new BhmsError("LEASE_CONFLICT", `lease ${leaseId} does not cover ${missing.join(", ")}`, { field: "leaseId", hint: "pass a current leaseId covering these resources and the requested action", bound: [...resources] });
    const checkSet = [...new Set([...resources, ...topo.conflictSet(resources)])];
    const highest = Math.max(0, ...checkSet.map((r) => this.resourceFence.get(r) ?? 0));
    if (l.fence < highest) throw new BhmsError("FENCED", `lease ${leaseId} has fence ${l.fence}, below ${highest}`, { field: "leaseId", hint: "check your active leaseId with leases/list or acquire a new lease" });
    return l;
  }

  admit(principal: string, leaseId: string | undefined, resources: readonly string[], required: boolean, actionRef?: string): GatewayLease | undefined {
    if (leaseId !== undefined || required) return this.check(principal, leaseId, resources, actionRef);
    const leased = resources.filter((r) => this.conflicts([r]).length > 0);
    if (leased.length === 0) return undefined;
    throw new BhmsError("LEASE_CONFLICT", `${leased.join(", ")} ${leased.length === 1 ? "is" : "are"} leased`, { field: "leaseId", hint: "pass a current leaseId covering these resources and the requested action", bound: leased });
  }

  revokeCovering(resources: readonly string[]): GatewayLease[] {
    const topo = this.topology();
    for (const w of this.waiters) if (topo.overlaps(resources, w.resources)) w.interrupt();
    for (const [pending, controller] of this.acquiring) {
      if (this.topology().overlaps(resources, pending)) controller.abort();
    }
    const hit = this.conflicts(resources);
    // Revocation must remain available during journal failure. No new lease can be granted until recovery.
    let fence: number;
    try { fence = this.nextFence(); } catch { fence = Number.MAX_SAFE_INTEGER; }
    for (const r of new Set([...resources, ...this.topology().conflictSet(resources)])) {
      this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
    }
    for (const l of hit) {
      l.state = "revoked";
      if (l.timer) clearTimeout(l.timer);
      this.recordEnded(l.leaseId);
      this.cascadeChildren(l.leaseId, "revoked");
    }
    this.wake();
    return hit;
  }

  upstreamLeaseFor(principal: string, leaseId: string | undefined, namespace: string, resources: readonly string[], required: boolean, actionRef?: string): string | undefined {
    const l = this.admit(principal, leaseId, resources, required, actionRef);
    return l?.upstreamLeases.get(namespace);
  }

  close(): void {
    this.closed = true;
    for (const l of this.leases.values()) if (l.timer) clearTimeout(l.timer);
    this.leases.clear();
    for (const w of [...this.waiters]) w.wake();
    this.waiters = [];
  }
}
