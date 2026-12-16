/** A single admitted gateway program. The lifetime belongs to its operation, independent of RPC requests. */
import { createHash } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { BhmsError } from "../errors.js";
import type { Operation } from "../generated/types.js";
import type { Principal } from "../server/authority.js";
import { OperationRecord, unknownError } from "../server/operations.js";
import { evalLet, evaluate, parallelVariables, programOutcome, qualityFailure, resolve, SampleClock, type Plan } from "../server/programs.js";
import { iso } from "../server/time.js";
import { servedDescription, type GatewayCatalog, type CatalogEntry } from "./catalog.js";
import type { GatewayJournal, GatewayRecord } from "./journal.js";
import type { GatewayLeases } from "./leases.js";
import { checkpoint, remainingTime, type ProgramCheckpoint } from "./checkpoints.js";
import type { GatewayObservations } from "./observations.js";

type Step = Plan["steps"][number];
type Params = Record<string, unknown>;
class BreakLoop extends Error {}
class ChildFailure extends Error {
  constructor(readonly error: NonNullable<Operation["error"]>) { super(error.message); }
}

export class GatewayRun {
  private readonly children: GatewayRecord[] = [];
  private readonly mounted = new Map<string, CatalogEntry>();
  private readonly vars: Params;
  private readonly samples = new SampleClock();
  private deadline: number;
  private abort = new AbortController();
  private canceled = false;
  private stopped = false;
  private started = false;
  private suspended = false;
  private readonly saved?: ProgramCheckpoint;
  done?: Promise<void>;

  constructor(readonly rec: GatewayRecord, readonly plan: Plan, private principal: Principal,
              private catalog: GatewayCatalog, private journal: GatewayJournal, private leases: GatewayLeases,
              private observations: GatewayObservations,
              private invoke: (params: Params, key: string, deadline: number) => Promise<GatewayRecord>) {
    this.saved = rec.gateway.checkpoint;
    this.vars = structuredClone(this.saved?.variables ?? rec.admitted);
    this.deadline = performance.now() + remainingTime(rec);
    if (this.saved) {
      this.children.push(...journal.children(rec));
      this.started = this.saved.done > 0 || this.saved.wakeAt !== undefined;
    }
    for (const id of plan.info.devices) this.mounted.set(id, catalog.resolveDevice(id));
  }

  /** A clean shutdown can leave a resumable boundary intact. Never start cleanup while closing. */
  shutdown(): void {
    if (!this.rec.gateway.checkpoint) { this.cancel("gateway shutdown", true); return; }
    this.suspended = true;
    this.stopped = true;
    this.abort.abort();
  }

  private save(next: number, wakeAt?: number): void {
    if (!this.saved || this.canceled || this.suspended) return;
    const saved = checkpoint(this.rec, this.plan.program, this.saved.cursors, this.vars, next, this.children, wakeAt);
    this.journal.update(this.rec, this.rec.op, { checkpoint: saved });
  }

  private invalidate(transactionRead = false): void {
    if (this.rec.gateway.checkpoint || (transactionRead && !this.rec.gateway.transactionRead)) {
      this.journal.update(this.rec, this.rec.op, { checkpoint: undefined, ...(transactionRead ? { transactionRead } : {}) });
    }
  }

  cancel(reason: string, stop = false): void {
    if (this.suspended || this.stopped || this.canceled && !stop) return;
    this.canceled = true;
    this.stopped ||= stop;
    this.abort.abort();
    const now = iso(Date.now());
    const history = [...this.rec.history, { seq: this.rec.history.length + 1, at: now, kind: stop ? "stop" as const : "cancel" as const, detail: reason }];
    this.journal.update(this.rec, { ...this.rec.op, history, updatedAt: now, cancel: { state: "requested", requestedAt: now, reason } });
  }

  private remaining(): number { return Math.ceil(this.deadline - performance.now()); }
  private check(): void {
    this.abort.signal.throwIfAborted();
    if (this.remaining() <= 0) throw new BhmsError("DEADLINE_EXCEEDED", "program duration exceeded");
    const lease = this.rec.op.leaseId;
    if (lease) this.leases.check(this.principal.id, lease, this.plan.leaseResources);
  }

  private entry(id: string): CatalogEntry {
    const current = this.catalog.get(id);
    if (!current || current !== this.mounted.get(id)) throw new BhmsError("STALE", "device changed during program");
    const pin = this.plan.program.descriptionDigests?.[id];
    if (pin !== undefined && pin !== servedDescription(current, this.principal).digest) {
      throw new BhmsError("STALE", `${id} changed during program execution`, { field: `program.descriptionDigests.${id}` });
    }
    return current;
  }

  private step(step: Step, path: string, child?: GatewayRecord): void {
    this.started = true;
    const at = iso(Date.now());
    this.journal.update(this.rec, { ...this.rec.op, updatedAt: at, history: [...this.rec.history,
      { kind: "step", at, seq: this.rec.history.length + 1, stepIndex: step.index, detail: `${step.raw.kind} ${path}`,
        ...(child ? { childOperationId: child.id } : {}) }] });
  }

  private async action(step: Step, path: string, vars: Params): Promise<unknown> {
    const st = step.raw;
    const entry = this.entry(st.deviceId);
    const deadline = this.samples.childDeadline(step, vars, this.deadline);
    const resources = entry.description.actions[st.action].resources;
    const leaseId = this.rec.op.leaseId;
    const held = leaseId && this.leases.check(this.principal.id, leaseId, []);
    const pin = this.plan.program.descriptionDigests?.[st.deviceId];
    const child = { deviceId: entry.externalId, action: st.action, arguments: resolve(st.arguments ?? {}, vars),
      ...(pin !== undefined ? { descriptionDigest: pin } : {}),
      ...(held && this.catalog.topology().overlaps(held.resources, resources) ? { leaseId } : {}),
      ...(st.require ? { require: st.require } : {}), deadlineMs: Math.max(1, Math.floor(deadline - performance.now())) };
    const key = "d-" + createHash("sha256").update(`${this.rec.id}/${path}`).digest("hex").slice(0, 40);
    // Commit the invalidation before any command can reach a device, including inside nested blocks.
    this.invalidate();
    const rec = await this.invoke(child, key, deadline);
    this.children.push(rec);
    this.step(step, path, rec);
    const view = new OperationRecord(rec);
    await this.journal.wait(rec, Math.max(0, this.remaining()), this.abort.signal);
    if (!view.settled) {
      await this.journal.refresh(rec, "operations/cancel", { reason: "parent program halted" }).catch(() => undefined);
      await this.journal.wait(rec, 1000);
    }
    this.check();
    if (rec.op.state !== "completed") {
      if (rec.op.error) throw new ChildFailure(rec.op.error);
      throw new BhmsError("DEVICE_FAULT", "program child failed");
    }
    return rec.op.result;
  }

  private async read(step: Step, vars: Params): Promise<unknown> {
    const st = step.raw;
    if (step.property?.readEffect === "transaction") this.invalidate(true);
    const until = Math.min(this.deadline, performance.now() + (st.timeoutMs ?? 1000));
    const poll = Math.max(10, st.pollMs ?? 100);
    do {
      this.check();
      const observation = await this.observations.read(this.principal, this.entry(st.deviceId), st.property,
        { ...st, leaseId: this.rec.op.leaseId, fresh: st.kind === "waitUntil" || st.fresh },
        Math.max(1, Math.ceil(until - performance.now())));
      this.samples.record(step, observation);
      this.check();
      if (this.plan.program.descriptionDigests) this.entry(st.deviceId);
      if (performance.now() >= until) throw new BhmsError("DEADLINE_EXCEEDED", "reading arrived after the step deadline");
      if (st.kind === "read" || (observation.quality === "valid" && evaluate(st.predicate, { ...vars, observed: observation }))) {
        return observation;
      }
      if (performance.now() + poll > until) break;
      await sleep(poll, undefined, { signal: this.abort.signal });
    } while (performance.now() < until);
    throw new BhmsError("DEADLINE_EXCEEDED", "no valid reading matched the condition");
  }

  private async steps(steps: Step[], prefix = "", vars = this.vars, offset = 0): Promise<void> {
    for (const [i, step] of steps.entries()) {
      this.check();
      const path = prefix + (i + offset);
      const st = step.raw;
      if (st.kind === "repeat") {
        const times = step.timesInput ? Number(vars[step.timesInput]) : st.times;
        for (let n = 0; n < times; n++) {
          if (st.as) vars[st.as] = n;
          try { await this.steps(step.body, `${path}/${n}/`, vars); }
          catch (error) { if (error instanceof BreakLoop) break; throw error; }
        }
        if (st.as) delete vars[st.as];
        continue;
      }
      if (st.kind === "if") {
        if (evaluate(st.predicate, vars)) await this.steps(step.body, `${path}.then/`, vars);
        else await this.steps(step.elseBody, `${path}.else/`, vars);
        continue;
      }
      if (st.kind === "parallel") {
        const { snapshots, merge } = parallelVariables(vars, this.plan, step.branches.length);
        let first: unknown;
        await Promise.all(step.branches.map(async (branch, b) => {
          try { await this.steps(branch, `${path}.b${b}/`, snapshots[b]); }
          catch (error) { first ??= error; this.abort.abort(); }
        }));
        if (first) throw first;
        merge();
        continue;
      }
      let value: unknown;
      if (st.kind === "invoke") value = await this.action(step, path, vars);
      else {
        const wakeAt = !prefix && this.saved?.nextIndex === offset ? this.saved.wakeAt : undefined;
        if (st.kind !== "sleep" || wakeAt === undefined) this.step(step, path);
        switch (st.kind) {
          case "let": value = evalLet(step, vars); break;
          case "read": case "waitUntil": value = await this.read(step, vars); break;
          case "sleep": {
            if (!prefix && wakeAt === undefined) this.save(offset, Date.now() + st.durationMs);
            const duration = wakeAt === undefined ? st.durationMs : Math.max(0, wakeAt - Date.now());
            const remaining = this.deadline - performance.now();
            await sleep(Math.ceil(Math.min(duration, remaining)), undefined, { signal: this.abort.signal });
            if (duration > remaining) throw new BhmsError("DEADLINE_EXCEEDED", "sleep exceeded program budget");
            break;
          }
          case "assert":
            if (!evaluate(st.predicate, vars)) throw new BhmsError("STALE", "assertion failed", { hint: st.message });
            break;
          case "breakIf": break;
          default: throw new BhmsError("UNSUPPORTED", "unknown step kind");
        }
      }
      this.check();
      const error = qualityFailure(step, value);
      if (error) throw error;
      if (st.saveAs) vars[st.saveAs] = value;
      if (st.appendTo) ((vars[st.appendTo] ??= []) as unknown[]).push(value);
      const progress = this.rec.op.progress!;
      this.journal.update(this.rec, { ...this.rec.op, updatedAt: iso(Date.now()), progress: {
        ...progress, stepsCompleted: progress.stepsCompleted! + 1,
      } }, { lastCompletedStep: step.index });
      if (st.kind === "breakIf" && evaluate(st.predicate, vars)) throw new BreakLoop();
    }
  }

  async drive(): Promise<void> {
    let failure: unknown;
    let result: unknown;
    try {
      for (let i = this.saved?.nextIndex ?? 0; i < this.plan.steps.length; i++) {
        await this.steps([this.plan.steps[i]], "", this.vars, i);
        this.save(i + 1);
      }
    } catch (error) { failure = error; }
    if (this.suspended) return;
    if (this.started && !this.stopped && this.plan.finallySteps.length) {
      this.invalidate();
      this.abort = new AbortController();
      if (this.plan.program.cleanupDurationMs !== undefined) {
        this.deadline = Math.min(this.deadline, performance.now() + this.plan.cleanupDurationMs);
      }
      try { await this.steps(this.plan.finallySteps, "finally/"); }
      catch (error) { failure ??= error; if (!this.stopped) this.canceled = false; }
    }
    try { if (!failure) result = resolve(this.plan.program.output ?? {}, this.vars); }
    catch (error) { failure = error; }
    const children = this.children.map((child) => new OperationRecord(child));
    const unresolved = children.some((c) => !c.terminal);
    const outcome = programOutcome(children);
    const error = failure instanceof ChildFailure ? failure.error : failure instanceof BhmsError ? failure.toOperationError()
      : new BhmsError("INTERNAL", "program step failed").toOperationError();
    const current = this.rec.op;
    this.journal.update(this.rec, {
      ...current, ...outcome, updatedAt: iso(Date.now()),
      ...(unresolved ? { state: "unknown", effect: "unknown", error: unknownError("a child operation is unresolved") }
        : this.canceled ? { state: "canceled", cancel: { ...current.cancel, state: "confirmed" } }
        : failure ? { state: "failed", error: { ...error, mayHaveActed: outcome.effect !== "none" || !!this.rec.gateway.transactionRead || error.mayHaveActed } }
        : { state: "completed", result }),
    });
  }
}
