/** Plan one upstream's stop requests and check its per-device confirmations. */
import type { DeviceStop, Event } from "../generated/types.js";
import { validateDef } from "../schema.js";
import { ResourceTopology, type TopologySpec } from "../server/topology.js";
import type { CatalogEntry } from "./catalog.js";

const MAX_TARGETS = 256; // StopParams.deviceIds.maxItems

/** Keep symmetric cascades together. Never widen a gateway call to upstream scope=all. */
function independentBatches(entries: CatalogEntry[]): CatalogEntry[][] {
  if (entries.length <= MAX_TARGETS) return [entries];
  // A gateway-only edge does not guarantee expansion at the peer.
  const graph = ResourceTopology.merge(entries.map(e => new ResourceTopology(e.description.topology as TopologySpec)));
  const remaining = new Map(entries.map(e => [e.externalId, e]));
  const batches: CatalogEntry[][] = [];
  let batch: CatalogEntry[] = [];
  for (const entry of entries) {
    if (!remaining.delete(entry.externalId)) continue;
    const group = [entry];
    for (const member of group) {
      for (const peer of graph.stopCoupledWith.get(member.externalId) ?? []) {
        const other = remaining.get(peer);
        if (other) {
          remaining.delete(peer);
          group.push(other);
        }
      }
    }
    if (batch.length && batch.length + group.length > MAX_TARGETS) {
      batches.push(batch);
      batch = [];
    }
    for (const item of group) batch.push(item);
  }
  return [...batches, batch];
}

/** Isolate every component that would expand past the caller's authorized targets.
 * An older peer can still handle the remaining components independently. */
export function stopBatches(entries: CatalogEntry[], inventory?: CatalogEntry[]): { list: CatalogEntry[]; exactStop: boolean }[] {
  let ordinary = entries;
  let bounded: CatalogEntry[] = [];
  if (inventory && entries.length < inventory.length) {
    const graph = ResourceTopology.merge(inventory.map(e => new ResourceTopology(e.description.topology as TopologySpec)));
    const selected = new Set(entries.map(e => e.externalId));
    const outside = new Set(inventory.map(e => e.externalId).filter(id => !selected.has(id)));
    for (const device of outside) {
      for (const peer of graph.stopCoupledWith.get(device) ?? []) outside.add(peer);
      for (const peer of graph.operates.get(device) ?? []) outside.add(peer);
    }
    ordinary = entries.filter(e => !outside.has(e.externalId));
    bounded = entries.filter(e => outside.has(e.externalId));
  }
  const batches = ordinary.length ? independentBatches(ordinary).map(list => ({ list, exactStop: false })) : [];
  for (let i = 0; i < bounded.length; i += MAX_TARGETS) {
    batches.push({ list: bounded.slice(i, i + MAX_TARGETS), exactStop: true });
  }
  return batches;
}

export function stopIds(batch: CatalogEntry[]): string[] {
  // Only a single connected component can exceed the wire limit. Its seeds
  // reach every member (§17.5). Require an actual result for each one below.
  return batch.slice(0, MAX_TARGETS).map(e => e.localId);
}

/** An unsolicited stop can itself be terminal (for example a Compact endpoint stop).
 * Only an explicitly marked follow-up belongs to an earlier request. */
export function interruption(event: Event): string | undefined {
  if (event.type === "device.offline") return "device offline at upstream";
  if (event.type === "device.fault" && event.data?.code === "UPSTREAM_EVENTS_GAP") return "upstream event history gap";
  if (event.type === "stop" && !(event.data?.phase === "outcome" &&
    (event.data.outcome === "confirmed" || event.data.outcome === "failed"))) return "stop reported by upstream";
  return undefined;
}

/** Missing, duplicate or malformed reports cannot establish a stop (AUTH-022). */
export function stopReports(rows: unknown): Map<string, DeviceStop | undefined> {
  const reports = new Map<string, DeviceStop | undefined>();
  if (Array.isArray(rows)) {
    for (const row of rows) {
      const key = row?.deviceId;
      if (typeof key !== "string") continue;
      if (reports.has(key)) {
        reports.set(key, undefined);
        continue;
      }
      try {
        validateDef("DeviceStop", row);
        reports.set(key, row);
      } catch {
        reports.set(key, undefined);
      }
    }
  }
  return reports;
}
