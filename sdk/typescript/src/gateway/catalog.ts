/**
 * Gateway multi-upstream device catalog & ResourceTopology merger.
 */
import { supportsExactTargets } from "../stop-scope.js";
import { LOOKUP_EXTENSION } from "../operation-lookup.js";
import { AsyncLocalStorage } from "node:async_hooks";
import type { Client } from "../client.js";
import { descriptionDigest, digest } from "../canonical.js";
import type { Principal } from "../server/authority.js";
import { CORE_EVENT_TYPES } from "../server/device.js";
import { checkUnits, effectiveBounds } from "../server/validation.js";
import type { DeviceDescription, DeviceStatus, DeviceSummary } from "../generated/types.js";
import { unknownDevice } from "../server/server.js";
import { ResourceTopology, effectiveDigest, schemaDigest, type TopologySpec } from "../server/topology.js";

export const gatewayTrace = new AsyncLocalStorage<{ traceparent?: string; tracestate?: string }>();

export interface UpstreamTransport {
  /** Authenticated server identity plus discovery epoch for recovery across connections. */
  readonly identity?: { name: string; epoch: string; principal?: string };
  /** Maximum number of retained events per read on this connection. */
  readonly eventPageSize?: number;
  /** Confirmation wait accepted by this peer. A zero limit still permits stop dispatch. */
  readonly maxWaitMs?: number;
  /** True only when the transport and its peer both enforce the exactStop option. */
  readonly supportsExactStop?: boolean;
  readonly supportsLookup?: boolean;
  readonly supportsStreamCleanup?: boolean;
  /** Authenticated journal and authority fingerprint for peers with replayable replacement events. */
  readonly recoveryId?: string;
  subscribe?: Client["subscribe"];
  call(method: string, params?: Record<string, unknown>, opts?: { timeoutMs?: number; exactStop?: boolean }): Promise<Record<string, unknown>>;
  close?(): Promise<void>;
}

export function clientUpstream(client: Client): UpstreamTransport {
  return {
    get recoveryId() {
      const info = client.discovered;
      if (!info?.epoch || !info.principal?.id || !info.capabilities.events) return undefined;
      return digest({ name: info.serverInfo.name, epoch: info.epoch, principal: info.principal.id,
        scopes: [...new Set(info.principal.scopes ?? [])].sort() });
    },
    get eventPageSize() { return client.discovered?.capabilities.events?.maxPageSize; },
    get maxWaitMs() { return client.discovered?.limits.maxWaitMs; },
    get supportsExactStop() { return supportsExactTargets(client.discovered); },
    get supportsStreamCleanup() { return client.supportsStreamCleanup; },
    get supportsLookup() {
      return client.discovered?.capabilities.extensions?.[LOOKUP_EXTENSION]?.lookup === true;
    },
    get identity() {
      const info = client.discovered;
      return info ? { name: info.serverInfo.name, epoch: info.epoch, principal: info.principal?.id } : undefined;
    },
    call: (method, params = {}, opts) => client.request(method, params, { ...opts, trace: gatewayTrace.getStore() }),
    subscribe: (filter) => client.subscribe(filter),
    close: () => client.close(),
  };
}

export interface CatalogEntry {
  externalId: string;
  namespace: string;
  localId: string;
  upstreamDigest: string;
  upstream: UpstreamTransport;
  summary: DeviceSummary;
  description: DeviceDescription;
  status: DeviceStatus;
}

export function prefixId(namespace: string, id: string): string {
  return `${namespace}/${id}`;
}

export function checkNamespace(namespace: string): void {
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(namespace)) {
    throw new RangeError(`invalid gateway namespace ${JSON.stringify(namespace)}`);
  }
}

export function splitExternalId(externalId: string): [string, string] | undefined {
  const idx = externalId.indexOf("/");
  if (idx <= 0 || idx === externalId.length - 1) return undefined;
  return [externalId.slice(0, idx), externalId.slice(idx + 1)];
}

export function rewriteTopology(namespace: string, topo?: TopologySpec): TopologySpec | undefined {
  if (!topo) return undefined;
  const p = (r: string): string => prefixId(namespace, r);
  const out: TopologySpec = {};
  if (topo.aliases) {
    out.aliases = Object.fromEntries(Object.entries(topo.aliases).map(([k, v]) => [p(k), p(v)]));
  }
  if (topo.partOf) {
    out.partOf = Object.fromEntries(Object.entries(topo.partOf).map(([k, v]) => [p(k), p(v)]));
  }
  if (topo.exclusiveWith) {
    out.exclusiveWith = Object.fromEntries(Object.entries(topo.exclusiveWith).map(([k, vs]) => [p(k), vs.map(p)]));
  }
  if (topo.operates) {
    out.operates = Object.fromEntries(Object.entries(topo.operates).map(([k, vs]) => [p(k), vs.map(p)]));
  }
  if (topo.operatedBy) {
    out.operatedBy = Object.fromEntries(Object.entries(topo.operatedBy).map(([k, vs]) => [p(k), vs.map(p)]));
  }
  if (topo.observes) {
    out.observes = Object.fromEntries(Object.entries(topo.observes).map(([k, vs]) => [p(k), vs.map(p)]));
  }
  if (topo.observedBy) {
    out.observedBy = Object.fromEntries(Object.entries(topo.observedBy).map(([k, vs]) => [p(k), vs.map(p)]));
  }
  if (topo.stopCoupledWith) {
    out.stopCoupledWith = Object.fromEntries(Object.entries(topo.stopCoupledWith).map(([k, vs]) => [p(k), vs.map(p)]));
  }
  return out;
}

export function rewriteDescription(namespace: string, desc: DeviceDescription): DeviceDescription {
  const p = (r: string): string => prefixId(namespace, r);
  const props: Record<string, unknown> = {};
  for (const [k, prop] of Object.entries(desc.properties ?? {})) {
    props[k] = {
      ...prop,
      ...(Array.isArray(prop.resources) ? { resources: prop.resources.map(p) } : {}),
    };
  }
  const actions: Record<string, unknown> = {};
  for (const [k, act] of Object.entries(desc.actions ?? {})) {
    actions[k] = {
      ...act,
      ...(act.requiresFresh ? { requiresFresh: act.requiresFresh.map(req =>
        req.deviceId && !req.deviceId.includes("/") ? { ...req, deviceId: p(req.deviceId) } : req) } : {}),
      resources: Array.isArray(act.resources) ? act.resources.map(p) : [],
    };
  }
  const body: Record<string, unknown> = {
    ...desc,
    deviceId: p(desc.deviceId),
    resources: (desc.resources ?? []).map(p),
    properties: props,
    actions,
  };
  const topo = rewriteTopology(namespace, desc.topology as TopologySpec | undefined);
  if (topo) body.topology = topo;
  delete body.digest;
  if (desc.schemaDigest !== undefined || topo) body.schemaDigest = schemaDigest(body);
  if (desc.effectiveDigest !== undefined || topo) body.effectiveDigest = effectiveDigest(body);
  body.digest = descriptionDigest(body);
  return body as unknown as DeviceDescription;
}

export function servedDescription(entry: CatalogEntry, principal: Principal): DeviceDescription {
  if (Object.keys(principal.bounds).length === 0) return entry.description;
  const desc = structuredClone(entry.description);
  for (const [action, spec] of Object.entries(desc.actions)) {
    const bounds = principal.boundsFor(entry.externalId, action);
    if (!bounds) continue;
    for (const [member, bound] of Object.entries(bounds)) {
      const field = spec.input.properties?.[member] as Record<string, unknown> | undefined;
      if (!field) { delete desc.actions[action]; break; }
      const intersection = effectiveBounds(field, bound);
      if (intersection.empty) { delete desc.actions[action]; break; }
      Object.assign(field, intersection);
    }
  }
  if (desc.schemaDigest) desc.schemaDigest = schemaDigest(desc);
  if (desc.effectiveDigest) desc.effectiveDigest = effectiveDigest(desc);
  desc.digest = descriptionDigest(desc);
  return desc;
}

export class GatewayCatalog {
  private readonly upstreams = new Map<string, UpstreamTransport>();
  private readonly entries = new Map<string, CatalogEntry>();
  private readonly extraTopologies: TopologySpec[] = [];

  get mountCount(): number { return this.upstreams.size; }
  namespaces(): string[] { return [...this.upstreams.keys()].sort(); }
  upstreamFor(namespace: string): UpstreamTransport | undefined { return this.upstreams.get(namespace); }

  addTopology(spec: TopologySpec): void {
    new ResourceTopology(spec);
    this.extraTopologies.push(spec);
  }

  async mount(namespace: string, upstream: UpstreamTransport, previous?: UpstreamTransport,
              verify?: (entries: CatalogEntry[]) => void): Promise<CatalogEntry[]> {
    checkNamespace(namespace);
    if (this.upstreams.get(namespace) !== previous) throw new RangeError(`already mounted: ${namespace}`);
    // Publish the transport and its complete verified inventory together, after all pages succeed.
    const added = await this.inventory(namespace, upstream);
    if (this.upstreams.get(namespace) !== previous) throw new RangeError(`mount changed: ${namespace}`);
    verify?.(added);
    if (previous) {
      for (const [id, entry] of this.entries) if (entry.namespace === namespace) this.entries.delete(id);
    }
    this.upstreams.set(namespace, upstream);
    for (const entry of added) this.entries.set(entry.externalId, entry);
    return added;
  }

  async unmount(namespace: string): Promise<boolean> {
    const up = this.upstreams.get(namespace);
    if (!up) return false;
    this.upstreams.delete(namespace);
    for (const [extId, entry] of [...this.entries]) {
      if (entry.namespace === namespace) this.entries.delete(extId);
    }
    await up.close?.().catch(() => undefined);
    return true;
  }

  async refreshNamespace(namespace: string, verify?: (entries: CatalogEntry[]) => void | Promise<void>): Promise<CatalogEntry[]> {
    const upstream = this.upstreams.get(namespace);
    if (!upstream) throw new RangeError(`unknown upstream ${namespace}`);
    const added = await this.inventory(namespace, upstream);
    if (this.upstreams.get(namespace) !== upstream) return [];
    if (verify) {
      await verify(added);
      if (this.upstreams.get(namespace) !== upstream) return [];
    }
    const current = new Set(added.map((e) => e.externalId));
    for (const [id, entry] of this.entries) {
      if (entry.namespace === namespace && !current.has(id)) this.entries.delete(id);
    }
    for (const entry of added) {
      const old = this.entries.get(entry.externalId);
      if (old && old.upstreamDigest === entry.upstreamDigest) {
        old.summary = entry.summary;
        old.status = entry.status;
      } else this.entries.set(entry.externalId, entry);
    }
    return added;
  }

  private async inventory(namespace: string, upstream: UpstreamTransport): Promise<CatalogEntry[]> {
    const rawSummaries: DeviceSummary[] = [];
    const seen = new Set<string>();
    const cursors = new Set<string>();
    let cursor: string | undefined;
    do {
      const page = await upstream.call("devices/list", cursor ? { cursor } : {});
      for (const summary of page.devices as DeviceSummary[]) {
        if (seen.has(summary.deviceId)) throw new RangeError("duplicate upstream device");
        seen.add(summary.deviceId);
        rawSummaries.push(summary);
      }
      cursor = page.nextCursor as string | undefined;
      if (cursor && (cursors.has(cursor) || cursors.size >= 4096)) throw new RangeError("invalid upstream pagination");
      if (cursor) cursors.add(cursor);
    } while (cursor);
    const added: CatalogEntry[] = [];
    for (const sum of rawSummaries) {
      const descRes = await upstream.call("devices/describe", { deviceId: sum.deviceId });
      const rawDesc = descRes.description as DeviceDescription;
      if (rawDesc.deviceId !== sum.deviceId || rawDesc.digest !== sum.digest || descriptionDigest(rawDesc) !== rawDesc.digest) {
        throw new RangeError("upstream description identity or digest mismatch");
      }
      for (const spec of Object.values(rawDesc.properties)) checkUnits(spec.schema, "property");
      for (const spec of Object.values(rawDesc.actions)) {
        checkUnits(spec.input, "input");
        if (spec.output !== undefined) checkUnits(spec.output, "output");
      }
      for (const [type, event] of Object.entries(rawDesc.events ?? {})) {
        if (CORE_EVENT_TYPES.has(type)) throw new RangeError("upstream redefined a core event");
        if (event.data !== undefined) checkUnits(event.data, "event");
      }
      const rewritten = rewriteDescription(namespace, rawDesc);
      const externalId = rewritten.deviceId;
      const rewrittenSummary: DeviceSummary = {
        ...sum,
        deviceId: externalId,
        digest: rewritten.digest,
      };
      const entry: CatalogEntry = {
        externalId,
        namespace,
        localId: sum.deviceId,
        upstreamDigest: rawDesc.digest,
        upstream,
        summary: rewrittenSummary,
        description: rewritten,
        status: sum.status,
      };
      added.push(entry);
    }
    return added;
  }

  all(): CatalogEntry[] {
    return [...this.entries.values()].sort((a, b) => (a.externalId < b.externalId ? -1 : a.externalId > b.externalId ? 1 : 0));
  }

  get(externalId: string): CatalogEntry | undefined { return this.entries.get(externalId); }

  resolveDevice(externalId: string): CatalogEntry {
    const found = this.entries.get(externalId);
    if (!found) throw unknownDevice(externalId, this.entries.keys());
    return found;
  }

  resources(): Set<string> {
    const out = new Set<string>();
    for (const entry of this.entries.values()) {
      for (const r of entry.description.resources ?? []) out.add(r);
    }
    return out;
  }

  topology(): ResourceTopology {
    const graphs: ResourceTopology[] = [];
    for (const entry of this.entries.values()) {
      if (entry.description.topology) graphs.push(new ResourceTopology(entry.description.topology as TopologySpec));
    }
    for (const spec of this.extraTopologies) graphs.push(new ResourceTopology(spec));
    return ResourceTopology.merge(graphs);
  }

  async close(): Promise<void> {
    for (const u of this.upstreams.values()) await u.close?.().catch(() => undefined);
    this.upstreams.clear();
    this.entries.clear();
  }
}
