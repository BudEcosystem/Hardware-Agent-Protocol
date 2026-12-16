/** Private recovery data lives in the same fsynced record as the parent operation. */
import { digest } from "../canonical.js";
import { BhmsError } from "../errors.js";
import type { Principal } from "../server/authority.js";
import type { Plan } from "../server/programs.js";
import type { GatewayCatalog, UpstreamTransport } from "./catalog.js";
import type { GatewayRecord } from "./journal.js";
import { interruption } from "./stop.js";

type Params = Record<string, unknown>;

export interface ProgramCheckpoint {
  program: Params;
  cursors: Record<string, string>;
  variables: Params;
  nextIndex: number;
  done: number;
  children: string[];
  /** A paused top-level sleep keeps its original end time, including downtime. */
  wakeAt?: number;
  checksum: string;
}

export function remainingTime(rec: GatewayRecord): number {
  const now = Date.now();
  const created = Date.parse(rec.op.createdAt);
  const remaining = created + rec.maxDurationMs - now;
  return Number.isFinite(remaining) && now >= created ? Math.max(0, remaining) : 0;
}

function checksum(rec: GatewayRecord, body: Omit<ProgramCheckpoint, "checksum">): string {
  return digest({ id: rec.id, owner: rec.principal, context: rec.programContext, created: rec.op.createdAt,
    duration: rec.maxDurationMs, request: rec.op.requestDigest, body });
}

export function checkpoint(rec: GatewayRecord, program: Params, cursors: Record<string, string>, variables: Params,
                           nextIndex: number, children: GatewayRecord[], wakeAt?: number): ProgramCheckpoint {
  const body = { program, cursors, variables: structuredClone(variables), nextIndex, done: rec.op.progress!.stepsCompleted!,
    children: children.map(c => c.id).sort(), ...(wakeAt !== undefined ? { wakeAt } : {}) };
  return { ...body, checksum: checksum(rec, body) };
}

/** Only well-formed records with a complete and final child set may wait for their original equipment. */
export function canResume(rec: GatewayRecord, children: GatewayRecord[]): boolean {
  try {
    if (rec.op.kind !== "program" || rec.op.state !== "running" || rec.op.leaseId ||
        rec.op.cancel.state !== "none" || !rec.programContext || !remainingTime(rec)) return false;
    const { checksum: saved, ...body } = rec.gateway.checkpoint!;
    return saved === checksum(rec, body) && body.program.resumable === true &&
      digest(body.program) === rec.op.programDigest && body.done === rec.op.progress?.stepsCompleted &&
      Array.isArray(body.program.steps) && Number.isSafeInteger(body.nextIndex) &&
      body.nextIndex >= 0 && body.nextIndex <= body.program.steps.length &&
      children.every(c => c.op.state === "completed" && c.principal === rec.principal) &&
      digest(children.map(c => c.id).sort()) === digest(body.children);
  } catch { return false; }
}

function equipment(catalog: GatewayCatalog, ids: string[]): Record<string, string> {
  return Object.fromEntries(ids.map((id) => {
    const entry = catalog.resolveDevice(id);
    if (!entry.upstream.recoveryId || entry.status !== "online") {
      throw new BhmsError("DEVICE_UNAVAILABLE", `cannot establish continuity for ${id}`);
    }
    return [id, digest({ upstream: entry.upstream.recoveryId, descriptor: entry.upstreamDigest })];
  }));
}

/** A hardware swap may preserve both the server epoch and the complete device description. */
async function eventHead(upstream: UpstreamTransport, targets: Set<string>, after?: string): Promise<string> {
  const end = performance.now() + 5000;
  const types = after === undefined ? ["device.replaced"] : ["device.replaced", "stop", "device.offline", "device.epoch", "device.fault"];
  let cursor = after;
  for (;;) {
    const timeoutMs = Math.ceil(end - performance.now());
    if (timeoutMs <= 0) throw new BhmsError("DEVICE_UNAVAILABLE", "upstream event history check timed out");
    const page = await upstream.call("events/read", {
      types,
      limit: Math.min(100, upstream.eventPageSize ?? 100), ...(cursor !== undefined ? { after: cursor } : {}),
    }, { timeoutMs });
    if (page.gap !== false || typeof page.cursor !== "string" || !page.cursor || !Array.isArray(page.events) ||
        (page.events.length && page.cursor === cursor)) {
      throw new BhmsError("STALE", "equipment was replaced or its event history is incomplete");
    }
    if (!page.events.length) return page.cursor;
    if (after !== undefined) {
      for (const event of page.events) {
        if (!types.includes(event?.type) || event.type === "device.replaced") {
          throw new BhmsError("STALE", "equipment replaced or invalid history");
        }
        const reason = event.type === "device.epoch" ? "device epoch changed" : interruption(event);
        if (reason && (typeof event.deviceId !== "string" || !event.deviceId || targets.has(event.deviceId))) {
          throw new BhmsError("STALE", reason);
        }
      }
    }
    cursor = page.cursor;
  }
}

export async function verifyEquipment(catalog: GatewayCatalog, plan: Plan, previous?: GatewayRecord) {
  const ids: string[] = plan.info.devices;
  const contracts = equipment(catalog, ids);
  const saved = previous?.gateway.checkpoint;
  if (previous && (!saved || digest(contracts) !== digest(previous.programContext!.equipment))) {
    throw new BhmsError("STALE", "upstream identity or device description changed");
  }
  const entries = ids.map(id => catalog.resolveDevice(id));
  const upstreams = new Map<string, { peer: UpstreamTransport; targets: Set<string> }>();
  for (const entry of entries) {
    const group = upstreams.get(entry.namespace) ?? { peer: entry.upstream, targets: new Set<string>() };
    group.targets.add(entry.localId);
    upstreams.set(entry.namespace, group);
  }
  const cursors = Object.fromEntries(await Promise.all([...upstreams].map(async ([ns, up]) => {
    if (saved && !Object.hasOwn(saved.cursors, ns)) throw new BhmsError("STALE", "missing event cursor");
    const cursor = saved?.cursors[ns];
    if (saved && (typeof cursor !== "string" || !cursor)) throw new BhmsError("STALE", "invalid event cursor");
    return [ns, await eventHead(up.peer, up.targets, cursor)] as const;
  })));
  // The caller checks this again immediately before dispatch, after asynchronous event replay.
  function check(): void {
    if (entries.some(entry => catalog.get(entry.externalId) !== entry) ||
        digest(equipment(catalog, ids)) !== digest(contracts)) {
      throw new BhmsError("STALE", "the mounted equipment changed during admission");
    }
  }
  return { contracts, cursors, check };
}

export function authority(principal: Principal) {
  const { scopes, bounds, gateway, budgets } = principal;
  return structuredClone({ scopes, bounds, gateway, budgets });
}
