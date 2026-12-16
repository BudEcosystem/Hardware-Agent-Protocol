/** A gateway loads its journal before the host has mounted its instruments. */
import { digest } from "../canonical.js";
import { Principal } from "../server/authority.js";
import { OperationRecord } from "../server/operations.js";
import { programOutcome, type Plan } from "../server/programs.js";
import { iso } from "../server/time.js";
import { canResume, remainingTime, verifyEquipment } from "./checkpoints.js";
import type { GatewayCatalog } from "./catalog.js";
import type { GatewayJournal, GatewayRecord } from "./journal.js";
import { planProgram } from "./programs.js";

export class ProgramRecovery {
  private readonly timers = new Map<GatewayRecord, NodeJS.Timeout>();
  private readonly checking = new Set<GatewayRecord>();
  private started = false;
  private closed = false;

  constructor(private journal: GatewayJournal, private catalog: GatewayCatalog, private waitMs: number,
              private mismatch: (ns: string) => boolean,
              private launch: (rec: GatewayRecord, plan: Plan, principal: Principal) => void) {
    if (!Number.isSafeInteger(waitMs) || waitMs < 1 || waitMs > 2_147_483_647) throw new RangeError("programRecoveryMs");
  }

  start(): void {
    if (this.started || this.closed) return;
    this.started = true;
    for (const rec of this.journal.waiting) {
      const remaining = Math.min(this.waitMs, remainingTime(rec));
      this.timers.set(rec, setTimeout(() => this.fail(rec), remaining).unref());
    }
    this.changed();
  }

  close(): void {
    this.closed = true;
    for (const timer of this.timers.values()) clearTimeout(timer);
    this.timers.clear();
  }

  private clear(rec: GatewayRecord): void {
    clearTimeout(this.timers.get(rec));
    this.timers.delete(rec);
  }

  private fail(rec: GatewayRecord): void {
    this.clear(rec);
    if (this.closed) return;
    // A journal write failure disables future admissions and leaves an uncertain outcome.
    try { this.journal.abandon(rec); } catch { /* already inhibited */ }
  }

  cancel(rec: GatewayRecord, reason: string, stop = false): void {
    if (!this.journal.waiting.delete(rec)) return;
    this.clear(rec);
    const now = iso(Date.now());
    const outcome = programOutcome(this.journal.children(rec).map(child => new OperationRecord(child)));
    this.journal.update(rec, { ...rec.op, ...outcome, state: "canceled", updatedAt: now,
      cancel: { state: "confirmed", requestedAt: now, reason },
      history: [...rec.history, { seq: rec.history.length + 1, at: now, kind: stop ? "stop" : "cancel", detail: reason }],
    });
  }

  changed(): void {
    if (this.closed) return;
    for (const rec of this.journal.waiting) {
      const ids = Object.keys(rec.programContext!.equipment);
      if (ids.some(id => this.mismatch(id.split("/")[0]))) { this.fail(rec); continue; }
      if (this.checking.has(rec) || ids.some(id => this.catalog.get(id)?.status !== "online")) continue;
      this.checking.add(rec);
      void this.restore(rec).catch(() => this.fail(rec)).finally(() => this.checking.delete(rec));
    }
  }

  private async restore(rec: GatewayRecord): Promise<void> {
    const saved = rec.gateway.checkpoint!;
    const { authority, equipment } = rec.programContext!;
    const runner = new Principal(rec.principal, authority.scopes, authority.bounds, authority.gateway, authority.budgets);
    const plan = planProgram(this.catalog, runner, saved.program, true);
    if (!runner.canRunProgram(plan.digest) || plan.leaseResources.length ||
        digest(plan.info.resources) !== digest(rec.resources)) return this.fail(rec);
    const checked = await verifyEquipment(this.catalog, plan, rec);
    if (this.closed || !this.journal.waiting.has(rec)) return;
    checked.check();
    if (!canResume(rec, this.journal.children(rec)) || digest(checked.contracts) !== digest(equipment)) {
      return this.fail(rec);
    }
    this.clear(rec);
    this.journal.waiting.delete(rec);
    try {
      this.journal.guard(rec.resources, this.catalog.topology());
      this.launch(rec, plan, runner);
    } catch (error) {
      this.journal.waiting.add(rec);
      throw error;
    }
  }
}
