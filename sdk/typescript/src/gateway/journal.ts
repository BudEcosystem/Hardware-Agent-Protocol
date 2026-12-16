/** Gateway-specific operation identity, admission and recovery on the SDK's locked, fsynced journal. */
import { createHash } from "node:crypto";
import { join } from "node:path";
import { BhmsError } from "../errors.js";
import type { Operation } from "../generated/types.js";
import type { Principal } from "../server/authority.js";
import { BudgetLedger } from "../server/budgets.js";
import { LOOKUP_METHOD } from "../operation-lookup.js";
import { validateDef } from "../schema.js";
import { canonicalString } from "../canonical.js";
import { intentDigest } from "../server/executor.js";
import { canResume, type ProgramCheckpoint } from "./checkpoints.js";
import { programOutcome } from "../server/programs.js";
import { EventLog } from "../server/events.js";
import { OperationRecord, type Listener, type ChangeKind, provesEffect, unknownError } from "../server/operations.js";
import { JournalStore, MemoryStore, StoreError, type StoredOperation, type StoredProgram, type Store } from "../server/store.js";
import { iso, newId } from "../server/time.js";
import type { ResourceTopology } from "../server/topology.js";
import type { GatewayCatalog, UpstreamTransport } from "./catalog.js";
import type { GatewayBlobs, ForwardedBlob } from "./blobs.js";

type Params = Record<string, unknown>;

/** BHMS-AUTH-014. Exactly the first 130 bits, in RFC 4648 lowercase base32. */
export function upstreamKey(gatewayId: string, principal: string, key: string): string {
  const bytes = createHash("sha256").update([gatewayId, principal, key].join("\n")).digest();
  let result = "g-";
  for (let bit = 0; bit < 130; bit += 5) {
    const index = bit >> 3;
    const word = (bytes[index] << 8) | bytes[index + 1];
    result += "abcdefghijklmnopqrstuvwxyz234567"[(word >> (11 - bit % 8)) & 31];
  }
  return result;
}

export interface GatewayRecord extends StoredOperation {
  gateway: {
    /** Private routing data. Never copy the forward or an upstream key into a public Operation. */
    namespace?: string;
    identity?: UpstreamTransport["identity"];
    request?: Params;
    upstreamId?: string;
    blobs?: ForwardedBlob[];
    pending?: boolean;
    discarded?: boolean;
    /** Keep the gateway's own history across a lost reply or process restart. */
    recovering?: boolean;
    mirroredEntries?: number;
    checkpoint?: ProgramCheckpoint;
    transactionRead?: boolean;
    lastCompletedStep?: number;
  };
}

const settled = (op: Operation) => ["completed", "failed", "canceled", "rejected"].includes(op.state);
const slot = (owner: string, key: string) => JSON.stringify([owner, key]);

function initialHistory(op: Operation): GatewayRecord["history"] {
  const entries: GatewayRecord["history"] = [{ seq: 1, kind: "state", at: op.createdAt, state: "accepted" }];
  if (op.state === "accepted") return entries;
  if (!["rejected", "canceled"].includes(op.state) || op.effect !== "none") {
    entries.push({ seq: 2, kind: "state", at: op.createdAt, state: "dispatching" });
  }
  if (op.state !== "dispatching") entries.push({ seq: entries.length + 1, kind: "state", at: op.updatedAt, state: op.state });
  return entries;
}

function uncertain(op: Operation): Operation {
  return { ...op, state: "unknown", effect: "unknown", updatedAt: iso(Date.now()),
    error: unknownError("the gateway cannot confirm the outcome of this operation") };
}

export class GatewayJournal {
  readonly store: Store;
  events!: EventLog;
  readonly listeners = new Set<Listener>();
  private readonly watchers = new Map<string, Promise<void>>();
  readonly budgets: BudgetLedger;
  readonly records = new Map<string, GatewayRecord>();
  readonly programs = new Map<string, StoredProgram>();
  readonly waiting = new Set<GatewayRecord>();
  private readonly keys = new Map<string, GatewayRecord>();
  private readonly admissions = new Map<string, Promise<void>>();
  private readonly original = new WeakMap<GatewayRecord, UpstreamTransport>();
  private readonly refreshing = new Map<string, Promise<void>>();
  private fence = 0;
  private startup?: Promise<void>;
  private failed = false;
  private closed = false;

  constructor(private readonly catalog: GatewayCatalog, private readonly blobs: GatewayBlobs,
              private readonly configuredId?: string, stateDir?: string) {
    if (configuredId !== undefined && (!configuredId || /[\r\n]/.test(configuredId))) throw new RangeError("invalid gateway identity");
    this.store = stateDir ? new JournalStore(join(stateDir, "gateway.jsonl")) : new MemoryStore();
    this.budgets = new BudgetLedger(this.store);
  }

  get gatewayId(): string { return this.configuredId ?? this.store.epoch; }

  start(): Promise<void> {
    if (this.closed) throw new StoreError("the gateway is closed");
    return this.startup ??= this.restore();
  }

  private async restore(): Promise<void> {
    await this.store.acquire?.();
    try {
      const state = this.store.load();
      this.events = new EventLog(this.store, 86_400, state.events);
      for (const program of state.programs) this.programs.set(program.digest, program);
      this.fence = state.fence;
      if (state.meta?.gatewayId !== undefined && state.meta.gatewayId !== this.gatewayId) {
        throw new StoreError("the journal belongs to a different gateway identity");
      }
      if (state.meta?.gatewayId === undefined) {
        this.store.metaSet?.("gatewayId", this.gatewayId);
        this.store.sync();
      }
      for (const row of state.ops) {
        const rec = row as GatewayRecord;
        if (!rec.gateway) throw new StoreError("expected a gateway operation journal");
        if (rec.gateway.discarded) continue;
        if (rec.op.kind === "program" && rec.op.state === "running" && rec.gateway.checkpoint) {
          // Decide after indexing every child, regardless of journal compaction order.
          this.waiting.add(rec);
        } else if (!settled(rec.op) && rec.op.state !== "unknown") {
          // No replay on boot. A completed step or a sent request may have outlived this process.
          if (!rec.history.length) rec.history = initialHistory(rec.op);
          if (rec.history.at(-1)?.state === "accepted") {
            rec.history.push({ seq: rec.history.length + 1, kind: "state", at: iso(Date.now()), state: "dispatching",
              detail: "gateway lost contact after forwarding" });
          }
          rec.op = uncertain(rec.op);
          rec.gateway.pending = false;
          rec.gateway.recovering = true;
          rec.history.push({ seq: rec.history.length + 1, kind: "state", state: "unknown", at: rec.op.updatedAt,
            detail: "gateway restarted" });
          this.store.writeOp(rec, true);
          this.events.append("operation.state", { operationId: rec.id, deviceId: rec.op.deviceId,
            severity: "warning", data: { state: "unknown" } });
        }
        this.index(rec);
        for (const ref of rec.gateway.blobs ?? []) this.blobs.register(ref);
      }
      for (const rec of this.waiting) {
        if (!canResume(rec, this.children(rec))) this.abandon(rec);
      }
      for (const rec of this.records.values()) if (rec.op.kind === "program") this.settleInterrupted(rec);
    } catch (error) {
      await this.store.close();
      throw error;
    }
  }

  children(parent: GatewayRecord): GatewayRecord[] {
    return [...this.records.values()].filter(r => r.op.parentOperationId === parent.id);
  }

  /** Fall back to ordinary restart settlement. Unknown children keep their parent unresolved. */
  abandon(rec: GatewayRecord): void {
    if (!this.waiting.delete(rec)) return;
    this.update(rec, uncertain(rec.op));
    this.settleInterrupted(rec);
  }

  private settleInterrupted(rec: GatewayRecord): void {
    if (!rec.gateway.recovering || rec.op.state !== "unknown") return;
    const children = this.children(rec).map((r) => new OperationRecord(r));
    if (children.some((child) => !child.terminal)) return;
    const outcome = programOutcome(children);
    // Only older journals need to infer the last step from start order.
    const last = rec.gateway.lastCompletedStep ??
      rec.history.filter((h) => h.kind === "step")[Number(rec.op.progress?.stepsCompleted ?? 0) - 1]?.stepIndex;
    const now = iso(Date.now());
    this.update(rec, { ...rec.op, ...outcome, state: "failed", updatedAt: now,
      error: new BhmsError("INTERNAL", "server restarted during the program", {
        mayHaveActed: outcome.effect !== "none" || !!rec.gateway.transactionRead, hint: last !== undefined ? `last completed stepIndex ${last}` : "no step completed",
      }).toOperationError(),
      history: [...rec.history, { seq: rec.history.length + 1, at: now, kind: "reconciliation", state: "failed", detail: "server restarted, child records are settled" }],
    }, { recovering: false });
  }

  private index(rec: GatewayRecord): void {
    this.records.set(rec.id, rec);
    this.keys.set(slot(rec.principal, rec.op.operationKey), rec);
  }

  private writable(): void {
    if (this.closed || this.failed || !this.store.writable) {
      throw new BhmsError("BUSY", "gateway journal unavailable", { hint: "restore the journal before dispatch" });
    }
  }

  nextFence(): number {
    this.writable();
    this.store.writeFence(++this.fence);
    return this.fence;
  }

  guard(resources: readonly string[], topology: ResourceTopology): void {
    this.writable();
    for (const rec of this.waiting) {
      if (topology.overlaps(resources, rec.resources)) {
        throw new BhmsError("BUSY", "waiting for an interrupted program to recover", { operationId: rec.id });
      }
    }
    for (const rec of this.records.values()) {
      if (rec.op.state === "unknown" && rec.effectClass !== "none" && !rec.inhibitionLifted
          && topology.overlaps(resources, rec.resources)) {
        throw new BhmsError("STALE", "an unresolved operation uses these resources",
          { operationId: rec.id, field: "operationId", hint: "reconcile its outcome before starting new work" });
      }
    }
  }

  /** Reserve a key before the first await in admission. A refusal frees it, including for a different intent. */
  async execute(principal: Principal, supplied: string | undefined, requestDigest: string,
                create: (key: string) => Promise<GatewayRecord>): Promise<{ operation: Operation; replayed: boolean }> {
    if (supplied?.startsWith("d-") || (supplied?.startsWith("g-") && !principal.gateway)) {
      throw new BhmsError("INVALID_ARGUMENT", "reserved operation key prefix", { field: "operationKey", hint: "use a client operationKey without the g- or d- prefix" });
    }
    const key = supplied ?? newId("gkey");
    const id = slot(principal.id, key);
    for (;;) {
      const pending = this.admissions.get(id);
      if (!pending) break;
      await pending;
    }
    const existing = this.keys.get(id);
    if (existing) {
      if (existing.op.requestDigest !== requestDigest) {
        throw new BhmsError("KEY_CONFLICT", "operationKey reused with a different intent", {
          field: "operationKey", hint: "check the original operation before issuing a new intent with a fresh operationKey", operationId: existing.id, mayHaveActed: existing.op.error?.mayHaveActed ?? existing.op.effect !== "none",
        });
      }
      await this.refresh(existing);
      return { operation: this.view(existing, principal), replayed: true };
    }
    this.writable();
    let release!: () => void;
    this.admissions.set(id, new Promise<void>((resolve) => { release = resolve; }));
    try {
      const rec = await create(key);
      return { operation: this.view(rec, principal), replayed: false };
    } finally {
      this.admissions.delete(id);
      release();
    }
  }

  begin(rec: GatewayRecord, upstream?: UpstreamTransport): void {
    this.writable();
    if (rec.op.kind === "program") rec.history = initialHistory(rec.op);
    try {
      // Sync the request, owner, key, resources and budget reservation together BEFORE the send.
      this.store.writeOp(rec, true);
    } catch {
      this.failed = true;
      throw new BhmsError("BUSY", "gateway intent could not be recorded. Nothing was sent.");
    }
    if (upstream) this.original.set(rec, upstream);
    this.index(rec);
    if (!rec.gateway.pending) this.publish(rec);
  }

  get(id: string): OperationRecord | undefined {
    const rec = this.records.get(id);
    return rec && !rec.gateway.pending ? new OperationRecord(rec) : undefined;
  }

  localId(upstream: UpstreamTransport, namespace: string, upstreamId: string): string | undefined {
    for (const rec of this.records.values()) {
      if (rec.gateway.upstreamId === upstreamId && rec.gateway.namespace === namespace && this.samePeer(rec, upstream)) return rec.id;
    }
    return undefined;
  }

  private publish(rec: GatewayRecord, previous?: Operation): void {
    const changes: ChangeKind[] = [];
    if (previous?.state !== rec.op.state) changes.push("state");
    if (previous?.cancel.state !== rec.op.cancel.state) changes.push("cancel");
    if (previous?.effect !== rec.op.effect) changes.push("effect");
    if (!changes.length || rec.gateway.discarded) return;
    if (changes.includes("state")) {
      this.events.append("operation.state", { deviceId: rec.op.deviceId, operationId: rec.id,
        data: { state: rec.op.state, ...(previous ? { previousState: previous.state } : {}) } });
    }
    for (const listener of this.listeners) listener(new OperationRecord(rec), changes);
  }

  update(rec: GatewayRecord, op: Operation, changes: GatewayRecord["gateway"] = {}): void {
    const previous = rec.gateway.pending ? undefined : rec.op;
    let { history = rec.history, ...snapshot } = op;
    if (snapshot.state === "unknown" && previous?.state !== "unknown" && !changes.upstreamId) {
      if (!history.length) history = initialHistory(rec.op);
      if (rec.op.state === "accepted") history = [...history, { seq: history.length + 1, at: snapshot.updatedAt, kind: "state", state: "dispatching" }];
      history = [...history, { seq: history.length + 1, at: snapshot.updatedAt, kind: "state", state: "unknown" }];
      changes.recovering = true;
    }
    if (op.kind === "program" && previous && previous.state !== op.state && history.at(-1)?.state !== op.state) {
      history = [...history, { seq: history.length + 1, at: op.updatedAt, kind: "state", state: op.state }];
    }
    const next = { ...rec, op: snapshot, history, gateway: { ...rec.gateway, ...changes, pending: false } };
    if (snapshot.state !== "running" || snapshot.cancel.state !== "none") delete next.gateway.checkpoint;
    try {
      this.store.writeOp(next, true);
      Object.assign(rec, next);
    } catch {
      // The pending record is durable. Never expose success or free the key on a failed commit.
      this.failed = true;
      rec.op = uncertain(rec.op);
      rec.gateway.pending = false;
      throw new BhmsError("INTERNAL", "gateway could not persist the outcome",
        { operationId: rec.id, mayHaveActed: true, retry: "after-reconcile" });
    }
    this.publish(rec, previous);
    if (rec.op.parentOperationId && settled(rec.op)) {
      const parent = this.records.get(rec.op.parentOperationId);
      if (parent) this.settleInterrupted(parent);
    }
  }

  async send(rec: GatewayRecord, upstream: UpstreamTransport, beforeSend?: () => void | "cancel"): Promise<GatewayRecord> {
    if (this.store.syncAsync) {
      this.writable();
      try {
        // Reserve the budget in the same append, before yielding. The per-key admission
        // stays held and no reader can discover the intent until its barrier returns.
        this.store.writeOp(rec, false);
        await this.store.syncAsync();
      } catch {
        this.failed = true;
        throw new BhmsError("BUSY", "gateway intent could not be recorded. Nothing was sent.");
      }
      this.original.set(rec, upstream);
      this.index(rec);
    } else this.begin(rec, upstream);
    let answer: Params;
    try {
      if (beforeSend?.() === "cancel") {
        // The intent was admitted. Keep its key so a concurrent retry cannot become a fresh command after stop.
        const at = iso(Date.now());
        const history = initialHistory(rec.op);
        history.push({ seq: history.length + 1, kind: "state", state: "canceled", cancel: "confirmed", at,
          detail: "interrupted before forwarding the action" });
        this.update(rec, { ...rec.op, state: "canceled", updatedAt: at, effect: "none", cancel: { state: "confirmed" }, history });
        return rec;
      }
      answer = await upstream.call("actions/invoke", rec.gateway.request!);
    } catch (error) {
      if (!rec.gateway.pending) throw error; // a failed local outcome write already marked it unknown
      if (error instanceof BhmsError && !error.mayHaveActed && error.bhmsCode !== "KEY_CONFLICT") {
        this.update(rec, { ...rec.op, state: "rejected", effect: "none", error: error.toOperationError() }, { discarded: true });
        this.keys.delete(slot(rec.principal, rec.op.operationKey));
        this.records.delete(rec.id);
        throw error;
      }
      this.update(rec, uncertain(rec.op));
      return rec;
    }
    if (!this.samePeer(rec, upstream) || !this.mirror(rec, answer.operation as Operation)) this.update(rec, uncertain(rec.op));
    this.watch(rec);
    return rec;
  }

  // One bounded upstream waiter per live operation. Client wait cancellation only detaches that caller.
  private watch(rec: GatewayRecord): void {
    if (this.watchers.has(rec.id) || !rec.gateway.upstreamId || settled(rec.op) || rec.op.state === "unknown") return;
    const task = (async () => {
      while (!this.closed && !this.failed && !settled(rec.op) && rec.op.state !== "unknown") {
        const before = performance.now();
        await this.refresh(rec, "operations/wait", { timeoutMs: 1000 });
        if (!settled(rec.op) && performance.now() - before < 10) await new Promise((done) => setTimeout(done, 20));
      }
    })();
    this.watchers.set(rec.id, task);
    void task.catch(() => { this.failed = true; }).finally(() => this.watchers.delete(rec.id));
  }

  async wait(rec: GatewayRecord, timeoutMs: number, signal?: AbortSignal): Promise<void> {
    if (!timeoutMs || settled(rec.op) || rec.op.state === "unknown" || signal?.aborted) return;
    await new Promise<void>((resolve) => {
      const finish = () => {
        clearTimeout(timer);
        this.listeners.delete(listener);
        signal?.removeEventListener("abort", finish);
        resolve();
      };
      const timer = setTimeout(finish, timeoutMs);
      const listener: Listener = (r) => { if (r.id === rec.id && r.settled) finish(); };
      this.listeners.add(listener);
      signal?.addEventListener("abort", finish, { once: true });
    });
  }

  private mirror(rec: GatewayRecord, op?: Operation): boolean {
    const route = rec.gateway;
    try {
      validateDef("Operation", op);
      if (canonicalString(op?.arguments) !== canonicalString(route.request?.arguments)) return false;
    } catch { return false; }
    if (!op || !route.request || op.kind !== "action" || op.keyOrigin !== "client" || !op.operationId ||
        op.deviceId !== route.request.deviceId || op.action !== route.request.action ||
        (op.effect === "verified" && !provesEffect(op.evidence)) ||
        (rec.op.require && op.state === "completed" && op.effect !== "verified") ||
        op.operationKey !== route.request.operationKey || op.requestDigest !== intentDigest(route.request) ||
        (route.upstreamId && op.operationId !== route.upstreamId)) return false;
    const local = rec.op;
    const copy = { ...op, operationId: rec.id, deviceId: local.deviceId, operationKey: local.operationKey, arguments: local.arguments,
      requestDigest: local.requestDigest, keyOrigin: local.keyOrigin, createdAt: local.createdAt };
    delete copy.upstream;
    delete copy.leaseId;
    delete copy.fence;
    delete copy.parentOperationId;
    if (local.parentOperationId) copy.parentOperationId = local.parentOperationId;
    if (local.leaseId) { copy.leaseId = local.leaseId; copy.fence = local.fence; }
    if (copy.error?.operationId) copy.error = { ...copy.error, operationId: rec.id };
    if (settled(local)) return true; // a wait response can cross a cancel
    if (!op.history?.length && (!rec.history.length || local.state !== op.state)) copy.history = initialHistory(copy);
    const count = op.history?.length ?? route.mirroredEntries ?? 0;
    if (route.recovering) {
      const history = [...rec.history];
      if (local.state === "unknown" && op.state !== "unknown") {
        if (op.state === "accepted" || op.state === "dispatching" || op.state === "rejected") return false;
        const proof = op.history?.slice().reverse().find((h) => h.kind === "reconciliation");
        history.push({ ...proof, kind: "reconciliation", state: op.state, seq: history.length + 1,
          at: iso(Date.now()), detail: proof?.detail ?? `matching upstream operation reports ${op.state}` });
      } else {
        for (const item of op.history?.slice(route.mirroredEntries ?? 0) ?? []) {
          history.push({ ...item, seq: history.length + 1 });
        }
      }
      copy.history = history;
    }
    const blobs: ForwardedBlob[] = [];
    const peer = this.original.get(rec) ?? this.catalog.upstreamFor(route.namespace!);
    if (copy.state === "completed" && copy.result && peer && route.namespace && this.samePeer(rec, peer)) {
      copy.result = this.blobs.project(copy.result, route.namespace, peer, rec.principal, blobs);
    }
    this.update(rec, copy, { upstreamId: op.operationId, mirroredEntries: count, ...(blobs.length ? { blobs } : {}) });
    return true;
  }

  visibleByKey(principal: Principal, key: string): Operation | undefined {
    const rec = this.keys.get(slot(principal.id, key));
    return rec && !rec.gateway.pending ? this.view(rec, principal) : undefined;
  }

  visible(rec: GatewayRecord | undefined, principal: Principal): rec is GatewayRecord {
    return !!rec && !rec.gateway.pending && (rec.principal === principal.id || principal.operationsAll);
  }

  view(rec: GatewayRecord, principal: Principal, history = true): Operation {
    const result = new OperationRecord(rec).wire(history);
    const { namespace, upstreamId } = rec.gateway;
    // A stream may have evicted the route while the keyed result remained durable.
    // Restore the original binding only. The reader still checks expiry and peer identity.
    if (principal.id === rec.principal || principal.admin) {
      for (const ref of rec.gateway.blobs ?? []) this.blobs.register(ref);
    }
    if (principal.admin && namespace && upstreamId) result.upstream = { server: namespace, operationId: upstreamId };
    return result;
  }

  liftInhibition(deviceId: string, upstream: UpstreamTransport, proven?: ReadonlySet<string>): void {
    for (const rec of this.records.values()) {
      if (proven && !proven.has(rec.id)) continue;
      if (rec.op.deviceId !== deviceId || rec.op.state !== "unknown" || !this.samePeer(rec, upstream)) continue;
      this.store.writeOp({ ...rec, inhibitionLifted: true }, true);
      rec.inhibitionLifted = true;
    }
  }

  private samePeer(rec: GatewayRecord, upstream: UpstreamTransport): boolean {
    const id = rec.gateway.identity;
    return id ? id.epoch === upstream.identity?.epoch && id.name === upstream.identity.name && id.principal === upstream.identity.principal
      : upstream === this.original.get(rec);
  }

  /** Reconcile without sending an action. Only talk to the exact original peer or its matching server epoch. */
  async refresh(rec: GatewayRecord, method = "operations/get", p: Params = {}, actor?: Principal): Promise<void> {
    const mutating = method === "operations/cancel" || method === "operations/resolve";
    const slot = `${rec.id}/${method}`;
    const existing = this.refreshing.get(slot);
    if (existing && !mutating) return existing;
    if (method === "operations/get" && this.watchers.has(rec.id) && rec.op.state !== "unknown") return;
    if (!rec.gateway.namespace || settled(rec.op)) {
      if (method === "operations/resolve" && p.resolution && !settled(rec.op)) {
        throw new BhmsError("INVALID_ARGUMENT", "resolution requires an unresolved forwarded operation", { field: "operationId", hint: "select an unresolved action from operations/list" });
      }
      return;
    }
    const task = this.reconcile(rec, method, p, actor);
    this.refreshing.set(slot, task);
    try {
      await task;
      this.watch(rec);
    } catch (error) {
      if (error instanceof BhmsError && mutating && !error.mayHaveActed) throw error;
      if (!settled(rec.op) && rec.op.state !== "unknown") this.update(rec, uncertain(rec.op));
      if (mutating) throw new BhmsError("DEVICE_UNAVAILABLE", "the original upstream could not confirm the request",
        { operationId: rec.id, mayHaveActed: true, retry: "after-reconcile" });
    } finally {
      if (this.refreshing.get(slot) === task) this.refreshing.delete(slot);
    }
  }

  private async reconcile(rec: GatewayRecord, method: string, p: Params, actor?: Principal): Promise<void> {
    const route = rec.gateway;
    const upstream = this.catalog.upstreamFor(route.namespace!);
    if (!upstream || !this.samePeer(rec, upstream)) {
      throw new Error("the original peer is unavailable");
    }
    if (!route.upstreamId) {
      // An admin can see another principal's identical key and intent in operations/list.
      // Require a caller-scoped journal read. A miss or refusal leaves the outcome unknown.
      const peer = route.identity;
      if (!upstream.supportsLookup || !peer?.principal || !route.request) throw new Error("no scoped lookup available");
      const reply = await upstream.call(LOOKUP_METHOD, {
        serverName: peer.name, epoch: peer.epoch, principalId: peer.principal,
        operationKey: route.request.operationKey, requestDigest: intentDigest(route.request),
      });
      if (!this.samePeer(rec, upstream) || reply.resultType !== "complete" || reply.found !== true ||
          !this.mirror(rec, reply.operation as Operation)) throw new Error("no matching operation in upstream journal");
      if (settled(rec.op)) return;
    }
    const request: Params = { operationId: rec.gateway.upstreamId };
    if (method === "operations/wait") request.timeoutMs = p.timeoutMs;
    if (method === "operations/cancel" && p.reason !== undefined) request.reason = p.reason;
    if (method === "operations/resolve" && p.resolution !== undefined) request.resolution = p.resolution;
    const answer = await upstream.call(method, request);
    const op = answer.operation as Operation;
    if (op && p.resolution && actor && op.history) {
      op.history = op.history.map((h) => h.operator ? { ...h, operator: { ...h.operator, principal: actor.id } } : h);
    }
    const before = rec.op.state;
    if (!this.samePeer(rec, upstream) || !this.mirror(rec, op)) throw new Error("inconsistent upstream operation");
    if (before === "unknown" && settled(rec.op)) {
      this.events.append("operation.resolved", { operationId: rec.id, deviceId: rec.op.deviceId,
        data: { source: op.history?.some((h) => h.operator) ? "operator" : "device", state: rec.op.state } });
    }
  }

  async close(): Promise<void> {
    this.closed = true;
    await this.startup?.catch(() => undefined);
    await Promise.allSettled([...this.admissions.values(), ...this.refreshing.values(), ...this.watchers.values()]);
    await this.store.close();
  }
}
