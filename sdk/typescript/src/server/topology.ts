/**
 * Resource topology graphs and structural/effective digests (spec/bhms/17-drivers-and-topology.md, v0.3).
 */
import { digest } from "../canonical.js";
import { BhmsError } from "../errors.js";

export interface TopologySpec {
  aliases?: Record<string, string>;
  partOf?: Record<string, string>;
  exclusiveWith?: Record<string, string[]>;
  operates?: Record<string, string[]>;
  operatedBy?: Record<string, string[]>;
  observes?: Record<string, string[]>;
  observedBy?: Record<string, string[]>;
  stopCoupledWith?: Record<string, string[]>;
}

export class ResourceTopology {
  readonly aliases = new Map<string, string>();
  readonly partOf = new Map<string, string>();
  readonly children = new Map<string, Set<string>>();
  readonly exclusive = new Map<string, Set<string>>();
  readonly operates = new Map<string, Set<string>>();
  readonly operatedBy = new Map<string, Set<string>>();
  readonly observes = new Map<string, Set<string>>();
  readonly observedBy = new Map<string, Set<string>>();
  readonly stopCoupledWith = new Map<string, Set<string>>();

  constructor(spec: TopologySpec = {}) {
    for (const [k, v] of Object.entries(spec.aliases ?? {})) this.aliases.set(k, v);
    for (const src of this.aliases.keys()) this.resolveAlias(src, true);

    for (const [childRaw, parentRaw] of Object.entries(spec.partOf ?? {})) {
      const child = this.resolveAlias(childRaw);
      const parent = this.resolveAlias(parentRaw);
      if (child === parent) throw new BhmsError("INVALID_ARGUMENT", `topology.partOf cannot map ${childRaw} to itself`);
      this.partOf.set(child, parent);
      let set = this.children.get(parent);
      if (!set) { set = new Set(); this.children.set(parent, set); }
      set.add(child);
    }
    for (const node of this.partOf.keys()) {
      const seen = new Set<string>();
      let cur: string | undefined = node;
      while (cur !== undefined) {
        if (seen.has(cur)) throw new BhmsError("INVALID_ARGUMENT", `cycle in topology.partOf involving ${cur}`);
        seen.add(cur);
        cur = this.partOf.get(cur);
      }
    }

    for (const [srcRaw, targets] of Object.entries(spec.exclusiveWith ?? {})) {
      const a = this.resolveAlias(srcRaw);
      for (const tgtRaw of targets) {
        const b = this.resolveAlias(tgtRaw);
        if (a === b) continue;
        let sa = this.exclusive.get(a);
        if (!sa) { sa = new Set(); this.exclusive.set(a, sa); }
        sa.add(b);
        let sb = this.exclusive.get(b);
        if (!sb) { sb = new Set(); this.exclusive.set(b, sb); }
        sb.add(a);
      }
    }

    const addDirected = (
      fwd: Map<string, Set<string>>,
      rev: Map<string, Set<string>>,
      entries: Record<string, string[]> | undefined,
    ): void => {
      for (const [src, targets] of Object.entries(entries ?? {})) {
        for (const tgt of targets) {
          if (src === tgt) continue;
          let sf = fwd.get(src);
          if (!sf) { sf = new Set(); fwd.set(src, sf); }
          sf.add(tgt);
          let sr = rev.get(tgt);
          if (!sr) { sr = new Set(); rev.set(tgt, sr); }
          sr.add(src);
        }
      }
    };
    addDirected(this.operates, this.operatedBy, spec.operates);
    addDirected(this.operatedBy, this.operates, spec.operatedBy);
    addDirected(this.observes, this.observedBy, spec.observes);
    addDirected(this.observedBy, this.observes, spec.observedBy);
    for (const [src, targets] of Object.entries(spec.stopCoupledWith ?? {})) {
      for (const tgt of targets) {
        if (src === tgt) continue;
        let sa = this.stopCoupledWith.get(src);
        if (!sa) { sa = new Set(); this.stopCoupledWith.set(src, sa); }
        sa.add(tgt);
        let sb = this.stopCoupledWith.get(tgt);
        if (!sb) { sb = new Set(); this.stopCoupledWith.set(tgt, sb); }
        sb.add(src);
      }
    }
  }

  static merge(topologies: Iterable<ResourceTopology>): ResourceTopology {
    const aliases: Record<string, string> = {};
    const partOf: Record<string, string> = {};
    const exclusiveWith: Record<string, string[]> = {};
    const operates: Record<string, string[]> = {};
    const observes: Record<string, string[]> = {};
    const stopCoupledWith: Record<string, string[]> = {};
    for (const t of topologies) {
      for (const [k, v] of t.aliases) {
        if (k in aliases && aliases[k] !== v) throw new BhmsError("INVALID_ARGUMENT", `conflicting alias for ${k}`);
        aliases[k] = v;
      }
      for (const [c, p] of t.partOf) {
        if (c in partOf && partOf[c] !== p) throw new BhmsError("INVALID_ARGUMENT", `conflicting partOf for ${c}`);
        partOf[c] = p;
      }
      for (const [k, vs] of t.exclusive) (exclusiveWith[k] ??= []).push(...vs);
      for (const [k, vs] of t.operates) (operates[k] ??= []).push(...vs);
      for (const [k, vs] of t.observes) (observes[k] ??= []).push(...vs);
      for (const [k, vs] of t.stopCoupledWith) (stopCoupledWith[k] ??= []).push(...vs);
    }
    return new ResourceTopology({ aliases, partOf, exclusiveWith, operates, observes, stopCoupledWith });
  }

  operatedTargetsOf(deviceId: string): string[] {
    return [...(this.operates.get(deviceId) ?? [])].sort();
  }

  operatorsOf(deviceId: string): string[] {
    return [...(this.operatedBy.get(deviceId) ?? [])].sort();
  }

  stopCoupledDevices(seed: string | Iterable<string>): Set<string> {
    const seeds = typeof seed === "string" ? [seed] : [...seed];
    const seen = new Set<string>(seeds);
    const queue = [...seeds];
    while (queue.length > 0) {
      const cur = queue.shift()!;
      for (const nxt of this.stopCoupledWith.get(cur) ?? []) {
        if (!seen.has(nxt)) {
          seen.add(nxt);
          queue.push(nxt);
        }
      }
    }
    return seen;
  }

  toWire(): TopologySpec {
    const out: TopologySpec = {};
    if (this.aliases.size > 0) out.aliases = Object.fromEntries([...this.aliases].sort());
    if (this.partOf.size > 0) out.partOf = Object.fromEntries([...this.partOf].sort());
    if (this.exclusive.size > 0) out.exclusiveWith = Object.fromEntries([...this.exclusive].map(([k, v]) => [k, [...v].sort()]).sort());
    if (this.operates.size > 0) out.operates = Object.fromEntries([...this.operates].map(([k, v]) => [k, [...v].sort()]).sort());
    if (this.observes.size > 0) out.observes = Object.fromEntries([...this.observes].map(([k, v]) => [k, [...v].sort()]).sort());
    if (this.stopCoupledWith.size > 0) out.stopCoupledWith = Object.fromEntries([...this.stopCoupledWith].map(([k, v]) => [k, [...v].sort()]).sort());
    return out;
  }

  private resolveAlias(resource: string, checkCycles = false): string {
    let cur = resource;
    const seen = new Set<string>();
    while (this.aliases.has(cur)) {
      if (seen.has(cur)) {
        if (checkCycles) throw new BhmsError("INVALID_ARGUMENT", `cycle in topology.aliases involving ${resource}`);
        break;
      }
      seen.add(cur);
      cur = this.aliases.get(cur)!;
    }
    return cur;
  }

  canonical(resource: string): string { return this.resolveAlias(resource); }

  canonicalize(resources: Iterable<string>): string[] {
    const seen = new Set<string>();
    for (const r of resources) seen.add(this.resolveAlias(r));
    return [...seen];
  }

  ancestors(resource: string): Set<string> {
    const out = new Set<string>();
    let cur = this.partOf.get(this.resolveAlias(resource));
    while (cur !== undefined && !out.has(cur)) {
      out.add(cur);
      cur = this.partOf.get(cur);
    }
    return out;
  }

  cover(resources: Iterable<string>): Set<string> {
    const out = new Set<string>();
    const queue = this.canonicalize(resources);
    while (queue.length > 0) {
      const node = queue.shift()!;
      if (out.has(node)) continue;
      out.add(node);
      for (const ch of this.children.get(node) ?? []) {
        if (!out.has(ch)) queue.push(ch);
      }
    }
    return out;
  }

  conflictSet(resources: Iterable<string>): Set<string> {
    const direct = new Set<string>();
    for (const r of resources) {
      const canon = this.resolveAlias(r);
      direct.add(canon);
      for (const anc of this.ancestors(canon)) direct.add(anc);
      for (const desc of this.cover([canon])) direct.add(desc);
    }
    const out = new Set(direct);
    for (const node of direct) {
      for (const ex of this.exclusive.get(node) ?? []) {
        out.add(ex);
        for (const anc of this.ancestors(ex)) out.add(anc);
        for (const desc of this.cover([ex])) out.add(desc);
      }
    }
    return out;
  }

  overlaps(a: Iterable<string>, b: Iterable<string>): boolean {
    const ca = this.conflictSet(a);
    for (const r of b) {
      const cb = this.conflictSet([r]);
      for (const x of cb) if (ca.has(x)) return true;
    }
    return false;
  }
}

export function schemaDigest(description: Record<string, unknown>): string {
  const props: Record<string, unknown> = {};
  for (const [k, v] of Object.entries((description.properties ?? {}) as Record<string, Record<string, unknown>>)) {
    const { description: _d, ...rest } = v;
    props[k] = rest;
  }
  const actions: Record<string, unknown> = {};
  for (const [k, v] of Object.entries((description.actions ?? {}) as Record<string, Record<string, unknown>>)) {
    const { description: _d, preconditions: _p, ...rest } = v;
    actions[k] = rest;
  }
  const events: Record<string, unknown> = {};
  for (const [k, v] of Object.entries((description.events ?? {}) as Record<string, Record<string, unknown>>)) {
    const { description: _d, ...rest } = v;
    events[k] = rest;
  }
  const rawSafety = { ...((description.safety ?? {}) as Record<string, unknown>) };
  delete rawSafety.summary;
  const body: Record<string, unknown> = {
    deviceId: description.deviceId,
    resources: description.resources ?? [],
    properties: props,
    actions,
    safety: rawSafety,
  };
  if (Object.keys(events).length > 0) body.events = events;
  if ("topology" in description && description.topology !== undefined) body.topology = description.topology;
  return digest(body);
}

export function effectiveDigest(
  description: Record<string, unknown>,
  opts: { allowedActions?: Iterable<string>; bounds?: Record<string, Record<string, unknown>> } = {},
): string {
  const allowed = opts.allowedActions ? new Set(opts.allowedActions) : undefined;
  const actions: Record<string, unknown> = {};
  for (const [name, spec] of Object.entries((description.actions ?? {}) as Record<string, Record<string, unknown>>)) {
    if (allowed && !allowed.has(name)) continue;
    actions[name] = opts.bounds?.[name] ? { ...spec, policyBounds: opts.bounds[name] } : spec;
  }
  return digest({
    schemaDigest: (description.schemaDigest as string | undefined) ?? schemaDigest(description),
    actions,
  });
}
