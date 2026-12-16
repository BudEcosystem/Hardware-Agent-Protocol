/**
 * Leases with TTL and per-resource fences (spec/bhms/07-leases-and-authority.md §7.2-7.3).
 *
 * - `acquire` is all-or-nothing and never holds a subset while it waits (BHMS-LSE-001); a conflict that outlasts `waitMs`
 *   is `LEASE_CONFLICT` naming the conflicting resources in `bound` and when the blocking lease expires in the hint,
 *   never the holder (BHMS-LSE-002).
 * - Every grant takes the next value of the server-wide fence counter, committed with fsync before the lease exists, so
 *   fences strictly increase across restarts; `renew` keeps the fence (BHMS-LSE-003).
 * - TTL and waits are range-checked (`OUT_OF_RANGE`) and unknown resources are `INVALID_ARGUMENT` at `resources[i]`
 *   (BHMS-LSE-004). A lease belongs to its principal (BHMS-LSE-005). Expiry runs on the monotonic clock with one timer per
 *   lease plus a lazy check on every use (BHMS-LSE-006). Unknown ids read as expired (BHMS-LSE-007).
 * - {@link LeaseManager.check} is the lease check of BHMS-LSE-010 with its exact codes; {@link LeaseManager.admit} is what every
 *   enforcement point calls (action admission, pre-dispatch, program steps): it validates any lease that was supplied
 *   (BHMS-LSE-005/007 are unconditional) and refuses a request that presents no lease while one of its resources is leased
 *   (BHMS-LSE-014), whoever asks.
 * - {@link LeaseManager.revokeCovering} (stop) revokes active leases and raises the fence of their resources so a
 *   superseded holder is `FENCED`.
 *
 * Leases are not persisted: after a restart every earlier lease id is unknown (`LEASE_EXPIRED`), while the fence counter
 * continues. `onEnd(lease, reason)` lets the server apply `onLeaseLoss` to running operations (BHMS-LSE-012).
 *
 * Thread-safety: single event loop.
 */
import { BhmsError } from "../errors.js";
import { LeaseWaiter } from "../lease-waiter.js";
import type { Lease as WireLease } from "../generated/types.js";
import { StoreError, type Store } from "./store.js";
import { iso, mono, newId, setLongTimeout, type LongTimer } from "./time.js";
import { ResourceTopology } from "./topology.js";

export type LeaseState = "active" | "released" | "expired" | "revoked";

export interface Lease {
  leaseId: string;
  principal: string;
  resources: string[];
  fence: number;
  state: LeaseState;
  acquiredMs: number;
  ttlMs: number;
  expiresMono: number;
  expiresMs: number;
  timer?: LongTimer;
  parentLeaseId?: string;
  mode?: "exclusive" | "shared";
  allowedActions?: string[];
}

export interface LeaseConfig {
  minTtlMs: number;
  maxTtlMs: number;
  maxWaitMs: number;
}

export function leaseWire(l: Lease): WireLease & { parentLeaseId?: string; mode?: string; allowedActions?: string[] } {
  return {
    leaseId: l.leaseId, resources: [...l.resources], fence: l.fence, state: l.state,
    acquiredAt: iso(l.acquiredMs), expiresAt: iso(l.expiresMs), ttlMs: l.ttlMs,
    ...(l.parentLeaseId !== undefined ? { parentLeaseId: l.parentLeaseId } : {}),
    ...(l.mode && l.mode !== "exclusive" ? { mode: l.mode } : {}),
    ...(l.allowedActions !== undefined ? { allowedActions: [...l.allowedActions] } : {}),
  };
}

const MAX_DELEGATION_DEPTH = 8;
const MAX_ENDED_LEASES = 1024;

export class LeaseManager {
  private readonly leases = new Map<string, Lease>();
  private readonly resourceFence = new Map<string, number>();
  private readonly children = new Map<string, Set<string>>();
  private readonly endedOrder: string[] = [];
  private waiters: LeaseWaiter[] = [];
  private waiterSeq = 0;

  constructor(
    private readonly store: Store,
    private readonly cfg: LeaseConfig,
    private readonly knownResources: () => ReadonlySet<string>,
    private fenceCounter: number,
    private readonly onEnd: (lease: Lease, reason: "expired" | "revoked" | "released") => void,
    private readonly topology: () => ResourceTopology = () => new ResourceTopology(),
  ) {}

  get fence(): number { return this.fenceCounter; }
  get queueDepth(): number { return this.waiters.filter(w => w.pending).length; }

  private nextFence(): number {
    const n = this.fenceCounter + 1;
    try {
      this.store.writeFence(n); // durable before use (BHMS-LSE-003)
    } catch (e) {
      if (e instanceof StoreError) {
        throw new BhmsError("BUSY", "the journal cannot be written, so no fence can be issued", { retry: "same-key", hint: "retry later; stop remains available" });
      }
      throw e;
    }
    this.fenceCounter = n;
    return n;
  }

  private wake(): void {
    const topo = this.topology();
    // Sort highest priority first, then FIFO seq; wake only waiters whose ENTIRE resource set is free (anti-thundering-herd).
    this.waiters.sort((a, b) => (b.priority - a.priority) || (a.seq - b.seq));
    const claimed = new Set<string>();
    const toWake: LeaseWaiter[] = [];
    for (const w of this.waiters) {
      if (!w.pending) continue;
      if (this.conflicts(w.resources).length === 0 && !topo.overlaps(w.resources, claimed)) {
        toWake.push(w);
        for (const r of w.resources) claimed.add(r);
      }
    }
    for (const w of toWake) w.wake();
  }

  private blockedByEarlierWaiter(me: LeaseWaiter): boolean {
    const topo = this.topology();
    for (const other of this.waiters) {
      if (other === me || !other.pending) continue;
      const ahead = other.priority > me.priority || (other.priority === me.priority && other.seq < me.seq);
      if (ahead && topo.overlaps(other.resources, me.resources) && this.conflicts(other.resources).length === 0) {
        return true;
      }
    }
    return false;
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
    const kids = this.children.get(parentId);
    if (!kids) return;
    this.children.delete(parentId);
    for (const cid of kids) {
      const c = this.leases.get(cid);
      if (!c || c.state !== "active") continue;
      c.state = reason === "expired" ? "expired" : "revoked";
      c.timer?.clear();
      this.recordEnded(c.leaseId);
      this.onEnd(c, reason);
      this.cascadeChildren(cid, reason);
    }
  }

  private expire(l: Lease): void {
    if (l.state !== "active") return;
    l.state = "expired";
    l.timer?.clear();
    this.recordEnded(l.leaseId);
    this.cascadeChildren(l.leaseId, "expired");
    this.onEnd(l, "expired");
    this.wake();
  }

  /** Lazy expiry check (BHMS-LSE-006). */
  private refresh(l: Lease): Lease {
    if (l.state === "active" && mono() >= l.expiresMono) this.expire(l);
    return l;
  }

  private arm(l: Lease): void {
    l.timer?.clear();
    l.timer = setLongTimeout(() => { this.expire(l); }, Math.max(0, l.expiresMono - mono()) + 1, true);
  }

  private conflicts(resources: readonly string[], ignoreParentId?: string): Lease[] {
    const topo = this.topology();
    return [...this.leases.values()].filter((l) =>
      this.refresh(l).state === "active"
      && l.parentLeaseId === undefined
      && l.leaseId !== ignoreParentId
      && topo.overlaps(l.resources, resources));
  }

  async acquire(principal: string, resources: readonly string[], ttlMs: number, waitMs: number | undefined, signal?: AbortSignal, priority = 0): Promise<Lease> {
    const known = this.knownResources();
    const topo = this.topology();
    const resolved = resources.map((r, i) => {
      const canon = topo.canonical(r);
      if (!known.has(r) && !known.has(canon)) {
        throw new BhmsError("INVALID_ARGUMENT", `unknown resource ${JSON.stringify(r)}`, { field: `resources[${i}]`, hint: "use resource ids from devices/describe" });
      }
      return known.has(canon) ? canon : r;
    });
    if (ttlMs < this.cfg.minTtlMs || ttlMs > this.cfg.maxTtlMs) {
      throw new BhmsError("OUT_OF_RANGE", `ttlMs ${ttlMs} is outside [${this.cfg.minTtlMs}, ${this.cfg.maxTtlMs}]`, { field: "ttlMs", bound: { minimum: this.cfg.minTtlMs, maximum: this.cfg.maxTtlMs }, hint: `ask for a ttlMs between ${this.cfg.minTtlMs} and ${this.cfg.maxTtlMs}` });
    }
    const wait = waitMs ?? 0;
    if (wait > this.cfg.maxWaitMs) {
      throw new BhmsError("OUT_OF_RANGE", `waitMs ${wait} is above the maximum ${this.cfg.maxWaitMs}`, { field: "waitMs", bound: { maximum: this.cfg.maxWaitMs }, hint: `use waitMs of at most ${this.cfg.maxWaitMs}` });
    }
    const unique = [...new Set(resolved)].sort();
    const deadline = mono() + wait;
    const waiter = new LeaseWaiter(++this.waiterSeq, priority, principal, unique);
    for (;;) {
      if (signal?.aborted) waiter.interrupt();
      if (!waiter.pending) this.wake(); // the selected waiter can lose authority before it resumes
      waiter.check();
      const blocking = this.conflicts(unique);
      if (blocking.length === 0 && !this.blockedByEarlierWaiter(waiter)) break;
      const remaining = deadline - mono();
      if (remaining <= 0) {
        const bound = blocking.length > 0
          ? [...new Set(blocking.flatMap((l) => l.resources).filter((r) => unique.includes(r)))].sort()
          : unique;
        const soonest = blocking.length > 0 ? Math.min(...blocking.map((l) => l.expiresMono)) : mono() + 50;
        throw new BhmsError("LEASE_CONFLICT", `resources ${bound.join(", ")} are leased`, {
          field: "resources", bound, hint: `the blocking lease expires in about ${Math.max(0, Math.ceil(soonest - mono()))} ms; retry then, or pass waitMs`,
        });
      }
      this.waiters.push(waiter);
      await waiter.wait(remaining, signal);
      // A release can wake us just before a stop in the same turn.
      const idx = this.waiters.indexOf(waiter);
      if (idx >= 0) this.waiters.splice(idx, 1);
    }
    const fence = this.nextFence();
    const now = Date.now();
    const lease: Lease = {
      leaseId: newId("lease"), principal, resources: unique, fence, state: "active", acquiredMs: now, ttlMs,
      expiresMono: mono() + ttlMs, expiresMs: now + ttlMs, mode: "exclusive",
    };
    for (const r of [...unique, ...this.topology().canonicalize(unique)]) {
      this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
    }
    this.leases.set(lease.leaseId, lease);
    this.arm(lease);
    return lease;
  }

  /** Delegate a narrowed sub-lease from an active parent lease (v0.4 `leases/delegate`). */
  delegate(
    principal: string,
    parentLeaseId: string,
    toPrincipal: string,
    opts: { resources?: readonly string[]; ttlMs?: number; allowedActions?: readonly string[] } = {},
  ): Lease {
    if (typeof toPrincipal !== "string" || !toPrincipal.trim()) {
      throw new BhmsError("INVALID_ARGUMENT", "delegateTo must be a non-empty principal id", { field: "delegateTo" });
    }
    if (opts.ttlMs !== undefined && (!Number.isFinite(opts.ttlMs) || !Number.isInteger(opts.ttlMs) || opts.ttlMs < 1)) {
      throw new BhmsError("INVALID_ARGUMENT", `ttlMs must be a positive integer, got ${opts.ttlMs}`, {
        field: "ttlMs", hint: "pass a positive integer ttlMs in milliseconds",
      });
    }
    if (opts.allowedActions !== undefined && (!Array.isArray(opts.allowedActions) || !opts.allowedActions.every((a) => typeof a === "string" && a.length > 0))) {
      throw new BhmsError("INVALID_ARGUMENT", "allowedActions must be an array of non-empty action references", { field: "allowedActions" });
    }
    const parent = this.mine(principal, parentLeaseId);
    if (parent.state === "revoked") throw new BhmsError("FENCED", `lease ${parentLeaseId} was revoked`, { field: "leaseId" });
    if (parent.state !== "active") throw new BhmsError("LEASE_EXPIRED", `lease ${parentLeaseId} is ${parent.state}`, { field: "leaseId" });

    // Cycle & max-depth guards along the parent delegation chain.
    let depth = 0;
    const seenIds = new Set<string>();
    const ancestorPrincipals = new Set<string>();
    let cur: Lease | undefined = parent;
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
    const parentCover = topo.cover(parent.resources);
    if (opts.resources?.length === 0) throw new BhmsError("INVALID_ARGUMENT", "delegated resources cannot be empty", { field: "resources" });
    const allowed = opts.allowedActions ?? parent.allowedActions;
    if (parent.allowedActions && allowed?.some((a) => !parent.allowedActions!.includes(a))) {
      throw new BhmsError("UNAUTHORIZED", "a sub-lease cannot widen its parent's actions", { field: "allowedActions" });
    }
    const subRes = opts.resources ? [...new Set(opts.resources)].sort() : [...parent.resources];
    const outside = subRes.filter((r) => !parentCover.has(topo.canonical(r)));
    if (outside.length > 0) {
      throw new BhmsError("LEASE_CONFLICT", `parent lease ${parentLeaseId} does not cover ${outside.join(", ")}`, { field: "resources", bound: parent.resources });
    }
    const remainingParentMs = Math.floor(parent.expiresMono - mono());
    if (remainingParentMs < 1) {
      throw new BhmsError("LEASE_EXPIRED", `lease ${parentLeaseId} is expiring`, { field: "parentLeaseId" });
    }
    const ttlMs = Math.min(opts.ttlMs ?? remainingParentMs, remainingParentMs);
    const now = Date.now();
    const child: Lease = {
      leaseId: newId("lease"),
      principal: toPrincipal,
      resources: subRes,
      fence: parent.fence,
      state: "active",
      acquiredMs: now,
      ttlMs,
      expiresMono: Math.min(parent.expiresMono, mono() + ttlMs),
      expiresMs: now + ttlMs,
      parentLeaseId: parent.leaseId,
      mode: "exclusive",
      ...(allowed ? { allowedActions: [...allowed] } : {}),
    };
    this.leases.set(child.leaseId, child);
    let kids = this.children.get(parent.leaseId);
    if (!kids) { kids = new Set(); this.children.set(parent.leaseId, kids); }
    kids.add(child.leaseId);
    this.arm(child);
    return child;
  }

  /** List active leases visible to `principal` (or all if `admin` is true). */
  listLeases(principal: string, isAdmin = false, resource?: string): Lease[] {
    const topo = this.topology();
    const out: Lease[] = [];
    for (const l of this.leases.values()) {
      if (this.refresh(l).state !== "active") continue;
      if (!isAdmin && l.principal !== principal) continue;
      if (resource && !topo.overlaps(l.resources, [resource])) continue;
      out.push(l);
    }
    return out;
  }

  private mine(principal: string, leaseId: string): Lease {
    const l = this.leases.get(leaseId);
    if (!l) throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is unknown or ended`, { field: "leaseId", hint: "acquire a new lease" });
    if (l.principal !== principal) throw new BhmsError("LEASE_CONFLICT", "that lease is not yours", { field: "leaseId", hint: "acquire your own lease" });
    return this.refresh(l);
  }

  renew(principal: string, leaseId: string, ttlMs: number): Lease {
    const l = this.mine(principal, leaseId);
    if (ttlMs < this.cfg.minTtlMs || ttlMs > this.cfg.maxTtlMs) {
      throw new BhmsError("OUT_OF_RANGE", `ttlMs ${ttlMs} is outside [${this.cfg.minTtlMs}, ${this.cfg.maxTtlMs}]`, { field: "ttlMs", bound: { minimum: this.cfg.minTtlMs, maximum: this.cfg.maxTtlMs }, hint: `ask for a ttlMs between ${this.cfg.minTtlMs} and ${this.cfg.maxTtlMs}` });
    }
    if (l.state === "revoked") throw new BhmsError("FENCED", `lease ${leaseId} was revoked`, { field: "leaseId", hint: "acquire a new lease" });
    if (l.state !== "active") throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is ${l.state}`, { field: "leaseId", hint: "acquire a new lease" });
    if (l.parentLeaseId) {
      const parent = this.leases.get(l.parentLeaseId);
      if (!parent || this.refresh(parent).state !== "active") throw new BhmsError("LEASE_EXPIRED", "parent lease ended");
      ttlMs = Math.min(ttlMs, Math.floor(parent.expiresMono - mono()));
      if (ttlMs < 1) throw new BhmsError("LEASE_EXPIRED", "parent lease is expiring");
    }
    l.ttlMs = ttlMs;
    l.expiresMono = mono() + ttlMs;
    l.expiresMs = Date.now() + ttlMs;
    this.arm(l);
    return l;
  }

  release(principal: string, leaseId: string): Lease {
    const l = this.mine(principal, leaseId);
    if (l.state !== "active") return l; // BHMS-LSE-006: unchanged
    if (l.parentLeaseId) {
      this.children.get(l.parentLeaseId)?.delete(leaseId);
    } else {
      let fence: number;
      try {
        fence = this.nextFence();
      } catch {
        fence = ++this.fenceCounter;
      }
      for (const r of [...l.resources, ...this.topology().canonicalize(l.resources)]) {
        this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
      }
    }
    l.state = "released";
    l.timer?.clear();
    this.recordEnded(l.leaseId);
    this.cascadeChildren(l.leaseId, "released");
    this.onEnd(l, "released");
    this.wake();
    return l;
  }

  /** The admission and pre-dispatch lease check of BHMS-LSE-010; returns the lease when it is good. */
  check(principal: string, leaseId: string | undefined, resources: readonly string[], actionRef?: string): Lease {
    if (leaseId === undefined) {
      throw new BhmsError("LEASE_REQUIRED", "this action needs a lease", { field: "leaseId", bound: [...resources], hint: `acquire a lease covering ${resources.join(", ")} with leases/acquire and pass its leaseId` });
    }
    const l = this.leases.get(leaseId);
    if (!l) throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is unknown or ended`, { field: "leaseId", hint: "acquire a new lease" });
    if (l.principal !== principal) throw new BhmsError("LEASE_CONFLICT", "that lease is not yours", { field: "leaseId", hint: "acquire your own lease" });
    this.refresh(l);
    if (l.state === "expired" || l.state === "released") throw new BhmsError("LEASE_EXPIRED", `lease ${leaseId} is ${l.state}`, { field: "leaseId", hint: "acquire a new lease" });
    if (l.state === "revoked") throw new BhmsError("FENCED", `lease ${leaseId} was revoked`, { field: "leaseId", hint: "acquire a new lease" });
    if (l.allowedActions !== undefined && actionRef !== undefined && !l.allowedActions.includes(actionRef)) {
      throw new BhmsError("UNAUTHORIZED", `delegated lease ${leaseId} does not permit action ${actionRef}`, {
        field: "leaseId", bound: l.allowedActions, hint: `allowed actions on this delegated lease: ${l.allowedActions.join(", ")}`,
      });
    }
    const topo = this.topology();
    const held = topo.cover(l.resources);
    const missing = resources.filter((r) => !held.has(topo.canonical(r)));
    if (missing.length > 0) {
      throw new BhmsError("LEASE_CONFLICT", `lease ${leaseId} does not cover ${missing.join(", ")}`, { field: "leaseId", bound: [...resources], hint: `acquire a lease covering ${resources.join(", ")}` });
    }
    const checkSet = [...new Set([...resources, ...topo.conflictSet(resources)])];
    const highest = Math.max(0, ...checkSet.map((r) => this.resourceFence.get(r) ?? 0));
    if (l.fence < highest) throw new BhmsError("FENCED", `lease ${leaseId} has fence ${l.fence}, below the resource fence ${highest}`, { field: "leaseId", hint: "acquire a new lease" });
    return l;
  }

  admit(principal: string, leaseId: string | undefined, resources: readonly string[], required: boolean, actionRef?: string): Lease | undefined {
    if (leaseId !== undefined || required) return this.check(principal, leaseId, resources, actionRef);
    const leased = resources.filter((r) => this.conflicts([r]).length > 0);
    if (leased.length === 0) return undefined;
    const names = leased.join(", ");
    throw new BhmsError("LEASE_CONFLICT", `${names} ${leased.length === 1 ? "is" : "are"} leased and this request presents no lease`, {
      field: "leaseId", bound: leased,
      hint: `pass the leaseId of the lease on ${names} if you hold it; otherwise wait until that lease ends and retry (BHMS-LSE-014)`,
    });
  }

  /** Whether `principal` holds an active lease covering every resource (authorizes a transaction read, BHMS-OBS-011). */
  holds(principal: string, resources: readonly string[]): boolean {
    return this.heldBy(principal, resources) !== undefined;
  }

  /** Resolve a transaction's implicit lease once, before it enters a shared bus queue. */
  heldBy(principal: string, resources: readonly string[]): Lease | undefined {
    const topo = this.topology();
    const req = topo.canonicalize(resources);
    return [...this.leases.values()].find((l) => l.principal === principal && this.refresh(l).state === "active" && (() => {
      const held = topo.cover(l.resources);
      return req.every((r) => held.has(r));
    })());
  }

  /** The lease with this id, refreshed (undefined when unknown). */
  get(leaseId: string): Lease | undefined {
    const l = this.leases.get(leaseId);
    return l ? this.refresh(l) : undefined;
  }

  /** Revoke every active lease covering one of `resources`; raises their fence. Returns the revoked leases (BHMS-AUTH-021). */
  revokeCovering(resources: readonly string[]): Lease[] {
    const topo = this.topology();
    for (const w of this.waiters) if (topo.overlaps(resources, w.resources)) w.interrupt();
    const hit = this.conflicts(resources);
    let fence: number;
    try {
      fence = this.nextFence();
    } catch {
      fence = ++this.fenceCounter; // degraded audit: revoke anyway, stop is never blocked (BHMS-AUTH-025)
    }
    for (const r of new Set([...resources, ...this.topology().conflictSet(resources)])) {
      this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
    }
    for (const l of hit) {
      l.state = "revoked";
      l.timer?.clear();
      this.recordEnded(l.leaseId);
      this.cascadeChildren(l.leaseId, "revoked");
      this.onEnd(l, "revoked");
    }
    this.wake();
    return hit;
  }

  /** Revoke the active leases of a principal whose `lease` scope was removed (BHMS-AUTH-013); their resources' fence rises. */
  revokePrincipal(principal: string): Lease[] {
    for (const w of this.waiters) if (w.principal === principal) w.interrupt();
    const hit = [...this.leases.values()].filter((l) => this.refresh(l).state === "active" && l.principal === principal);
    if (hit.length === 0) return hit;
    let fence: number;
    try {
      fence = this.nextFence();
    } catch {
      fence = ++this.fenceCounter;
    }
    for (const l of hit) {
      for (const r of [...l.resources, ...this.topology().canonicalize(l.resources)]) {
        this.resourceFence.set(r, Math.max(this.resourceFence.get(r) ?? 0, fence));
      }
      l.state = "revoked";
      l.timer?.clear();
      this.recordEnded(l.leaseId);
      this.cascadeChildren(l.leaseId, "revoked");
      this.onEnd(l, "revoked");
    }
    this.wake();
    return hit;
  }

  close(): void {
    for (const l of this.leases.values()) l.timer?.clear();
    for (const w of this.waiters) w.interrupt();
    this.waiters = [];
  }
}
