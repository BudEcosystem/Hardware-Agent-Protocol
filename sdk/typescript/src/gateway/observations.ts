/** Forward acquisitions with caller authority. A retained transaction sample must never trigger another acquisition. */
import type { Subscription } from "../client.js";
import { digest } from "../canonical.js";
import { SchemaValidator } from "../schema.js";
import { BhmsError } from "../errors.js";
import { advanceAge } from "../server/observationAge.js";
import { checkChallenge } from "../observationChallenge.js";
import type { Event, FreshnessRequirement, Observation, SubscriptionFilter } from "../generated/types.js";
import type { Principal } from "../server/authority.js";
import type { EventCheckpoint } from "../server/store.js";
import type { NewEvent } from "../server/events.js";
import type { Device } from "../server/device.js";
import type { CatalogEntry, GatewayCatalog, UpstreamTransport } from "./catalog.js";
import { interruption } from "./stop.js";
import type { GatewayJournal } from "./journal.js";
import type { GatewayLeases } from "./leases.js";
import type { GatewayBlobs } from "./blobs.js";

export class GatewayObservations {
  private readonly samples = new WeakMap<CatalogEntry, Map<string, { sample: Observation; started: number }>>();
  // A reboot can leave the same catalog entry and authenticated upstream in place.
  private readonly generations = new WeakMap<CatalogEntry, number>();
  private readonly validators = new WeakMap<object, SchemaValidator>();
  private readonly events = new Map<string, Subscription>();

  constructor(private catalog: GatewayCatalog, private leases: GatewayLeases, private journal: GatewayJournal,
              private media: GatewayBlobs, private changed: () => void,
              private equipmentChanged: (deviceId: string, reason: string) => void,
              private interrupt: (entries: CatalogEntry[], reason: string) => void) {}

  /** Notice a request already delivered by the event stream during a local stop RPC. */
  private readonly requests = new WeakMap<CatalogEntry, object>();
  stopRequest(entry: CatalogEntry): object | undefined { return this.requests.get(entry); }

  // Cache the original transaction sample. Each recipient gets a private gateway
  // reference even when a second read does not touch the upstream instrument.
  private project(owner: Principal, entry: CatalogEntry, sample: Observation): Observation {
    return { ...sample, value: this.media.project(sample.value, entry.namespace, entry.upstream, owner.id) };
  }

  /** A durable, host-mounted client may itself be a relay for another gateway. */
  private async replay(namespace: string, upstream: UpstreamTransport, key: string, prefix: string): Promise<string> {
    const store = this.journal.store;
    const saved = store.metaGet!(key);
    let after = saved?.startsWith(prefix) ? saved.slice(prefix.length) : undefined;
    if (saved !== undefined && !after) this.historyGap(namespace);
    const replay = !!after;
    const limit = Math.min(250, upstream.eventPageSize ?? 250);
    const deadline = performance.now() + 5000;
    while (this.catalog.upstreamFor(namespace) === upstream) {
      const timeoutMs = Math.ceil(deadline - performance.now());
      if (timeoutMs <= 0) throw new BhmsError("DEVICE_UNAVAILABLE", "event replay timed out on mount");
      const page = await upstream.call("events/read", { limit, ...(after ? { after } : {}),
        ...(!replay ? { types: ["device.replaced"] } : {}) }, { timeoutMs });
      if (this.catalog.upstreamFor(namespace) !== upstream) break;
      if (typeof page.cursor !== "string" || !page.cursor || typeof page.gap !== "boolean" ||
          !Array.isArray(page.events) || (page.events.length && after === page.cursor)) {
        throw new BhmsError("STALE", "invalid event history on mount");
      }
      if (page.gap) this.historyGap(namespace);
      if (replay) for (const ev of page.events) {
        if (!ev?.cursor) throw new BhmsError("STALE", "missing event cursor on mount");
        this.ingest(namespace, upstream, ev, { key, value: prefix + ev.cursor }, true);
      }
      after = page.cursor;
      // A live source need never produce an empty page. Subscribe from the last short page.
      if (page.events.length < limit) {
        if (store.metaGet!(key) !== prefix + after) store.metaSet!(key, prefix + after);
        store.sync();
        return after;
      }
    }
    throw new BhmsError("DEVICE_UNAVAILABLE", "mount changed while checking events");
  }

  async monitor(namespace: string, upstream: UpstreamTransport, ready: () => void): Promise<void> {
    this.unmonitor(namespace);
    if (!upstream.subscribe) return;
    const key = "client.cursor." + namespace;
    const prefix = this.journal.store.durable && upstream.recoveryId ? upstream.recoveryId + "\n" : undefined;
    const after = prefix ? await this.replay(namespace, upstream, key, prefix) : undefined;
    const sub = await upstream.subscribe({ devicesListChanged: true, events: after ? { after } : {} }).catch(e => {
      if (after) throw e;
      return undefined;
    });
    if (!sub) return;
    if (this.catalog.upstreamFor(namespace) !== upstream) { sub.cancel(); return; }
    if (after) {
      const events = (sub.acknowledged.notifications as SubscriptionFilter)?.events;
      if (events?.after !== after || events.types?.length || events.deviceIds?.length) {
        sub.cancel();
        throw new BhmsError("UNSUPPORTED", "upstream did not accept retained event monitoring");
      }
      if (sub.acknowledged.eventsGap) this.historyGap(namespace);
    }
    this.events.set(namespace, sub);
    ready();
    void (async () => {
      for await (const note of sub) {
        if (this.events.get(namespace) !== sub) break;
        if (note.method === "notifications/devices/listChanged") {
          try {
            await this.catalog.refreshNamespace(namespace);
            this.changed();
          } catch { /* Retain the last verified inventory. Forwarded commands still pin its digest. */ }
          continue;
        }
        if (note.method === "notifications/event") {
          const ev = note.params.event as Event;
          const checkpoint = prefix && ev?.cursor ? { key, value: prefix + ev.cursor } : undefined;
          this.ingest(namespace, upstream, ev, checkpoint);
          if (checkpoint && this.journal.store.metaGet!(key) !== checkpoint.value) {
            this.journal.store.metaSet!(key, checkpoint.value);
          }
        }
      }
    })().finally(() => {
      // Static mounts have no managed reconnect loop. Once their live
      // subscription ends we can no longer observe a local stop on this peer.
      if (this.events.get(namespace) !== sub || this.catalog.upstreamFor(namespace) !== upstream) return;
      this.events.delete(namespace);
      const lost = this.catalog.all().filter(e => e.namespace === namespace && e.upstream === upstream);
      if (!lost.length) return;
      for (const entry of lost) {
        entry.status = entry.summary.status = "offline";
        this.samples.delete(entry);
        this.generations.set(entry, (this.generations.get(entry) ?? 0) + 1);
      }
      this.interrupt(lost, "lost upstream event monitor");
      this.changed();
      for (const entry of lost) {
        this.journal.events.append("device.offline", { deviceId: entry.externalId, severity: "warning" });
      }
    }).catch(() => sub.cancel());
  }

  /** A downstream journal can be complete even while a participating instrument lost history. */
  historyGap(namespace: string): void {
    for (const entry of this.catalog.all()) {
      if (entry.namespace !== namespace) continue;
      this.journal.events.append("device.fault", { deviceId: entry.externalId, severity: "warning",
        data: { code: "UPSTREAM_EVENTS_GAP", namespace }, message: "Upstream events were lost before replay" });
    }
  }

  /** Apply exactly the same mapping and schema checks to replayed and live events. */
  ingest(namespace: string, upstream: UpstreamTransport, ev: Event, checkpoint?: EventCheckpoint,
         historical = false): void {
    const append = (type: string, data: NewEvent) => this.journal.events.append(type, data, checkpoint);
    if (!ev) return;
    const reason = interruption(ev);
    if (ev.type === "stop" || reason) {
      if (this.catalog.upstreamFor(namespace) !== upstream) return;
      const id = ev.deviceId ? namespace + "/" + ev.deviceId : undefined;
      const entries = id ? [this.catalog.get(id)] : this.catalog.all().filter(e => e.namespace === namespace);
      const affected = entries.filter((e): e is CatalogEntry => !!e && e.upstream === upstream);
      if (!affected.length) return;
      if (!historical && reason) {
        for (const entry of affected) {
          if (ev.type === "stop") this.requests.set(entry, {});
          else {
            this.samples.delete(entry);
            this.generations.set(entry, (this.generations.get(entry) ?? 0) + 1);
          }
          if (ev.type === "device.offline") entry.status = entry.summary.status = "offline";
        }
        this.interrupt(affected, reason);
        if (ev.type === "device.offline") this.changed();
      }
      const data = ev.type === "stop" ? {
        ...(typeof ev.data?.outcome === "string" ? { outcome: ev.data.outcome } : {}),
        ...(typeof ev.data?.reason === "string" ? { reason: ev.data.reason } : {}),
        ...(!reason ? { phase: "outcome" } : {}),
      } : ev.type === "device.fault" ? ev.data : undefined;
      // Advance a source cursor only after every affected device has a local event.
      for (const [i, entry] of affected.entries()) {
        this.journal.events.append(ev.type, { deviceId: entry.externalId, severity: ev.severity, data,
          message: ev.message }, i === affected.length - 1 ? checkpoint : undefined);
      }
      return;
    }
    if (ev?.deviceId) {
      const deviceId = `${namespace}/${ev.deviceId}`;
      const entry = this.catalog.get(deviceId);
      if (!entry || entry.upstream !== upstream) return;
      if (["device.online", "device.degraded"].includes(ev.type)) {
        if (!historical) {
          entry.status = ev.type.slice(7) as CatalogEntry["status"];
          entry.summary.status = entry.status;
          this.changed();
        }
        append(ev.type, { deviceId, severity: ev.severity });
      } else if (ev.type === "device.epoch" || ev.type === "device.replaced" || ev.type === "device.fault") {
        if (ev.type !== "device.fault") {
          this.samples.delete(entry);
          this.generations.set(entry, (this.generations.get(entry) ?? 0) + 1);
        }
        if (!historical && ev.type !== "device.fault") {
          this.equipmentChanged(deviceId, ev.type === "device.epoch" ? "device epoch changed" : "device replaced");
        }
        const data = { ...ev.data };
        if (ev.type === "device.epoch" && data.purged === true) {
          const ids = Array.isArray(data.operationIds) ? data.operationIds.slice(0, 200) : [];
          data.operationIds = ids.flatMap((id) => typeof id === "string" ?
            this.journal.localId(upstream, namespace, id) ?? [] : []);
          this.journal.liftInhibition(deviceId, upstream, new Set(data.operationIds as string[]));
        }
        const operationId = ev.type === "device.fault" && ev.operationId && this.journal.localId(upstream, namespace, ev.operationId);
        append(ev.type, { deviceId, severity: ev.severity, data, message: ev.message,
          ...(operationId ? { operationId } : {}) });
      } else if (Object.hasOwn(entry.description.events ?? {}, ev.type)) {
        // The type and payload are supplied by the device. Check them against its verified description.
        const declaration = entry.description.events![ev.type];
        let validator = this.validators.get(declaration);
        if (!validator) {
          validator = new SchemaValidator(declaration.data ?? true);
          this.validators.set(declaration, validator);
        }
        try { if (validator.collect(ev.data ?? {}).length) return; }
        catch { return; }
        const operationId = ev.operationId && this.journal.localId(upstream, namespace, ev.operationId);
        append(ev.type, { deviceId, severity: ev.severity, data: ev.data,
          message: ev.message, ...(operationId ? { operationId } : {}) });
      }
    }
    if (ev?.type !== "operation.late_report" || !ev.operationId || !ev.data) return;
    const id = this.journal.localId(upstream, namespace, ev.operationId);
    if (!id) return;
    const { outcome, evidence, state } = ev.data;
    append(ev.type, { operationId: id, deviceId: this.journal.records.get(id)?.op.deviceId,
      severity: ev.severity, data: { outcome, evidence, state } });
  }

  unmonitor(namespace: string): void {
    this.events.get(namespace)?.cancel();
    this.events.delete(namespace);
    this.watches.delete(namespace);
  }

  private readonly watches = new Map<string, Set<() => Promise<boolean>>>();

  /** Reattach passive subscriptions to a revalidated mount. Do not open a stream or acquire a sample. */
  resume(namespace: string): void {
    for (const attach of this.watches.get(namespace) ?? []) void attach();
  }

  async subscribe(owner: Principal, dev: Device, property: string, minIntervalMs: number | undefined,
                  deliver: (n: { deviceId: string; property: string; observation: Observation }) => void) {
    const first = this.catalog.get(dev.deviceId);
    if (!first?.upstream.subscribe) return;
    const watches = this.watches.get(first.namespace) ?? new Set<() => Promise<boolean>>();
    this.watches.set(first.namespace, watches);
    let active = true;
    let current: Subscription | undefined;
    const attach = async (): Promise<boolean> => {
      const entry = this.catalog.get(dev.deviceId);
      if (!active || !entry?.upstream.subscribe ||
          digest(entry.description.properties[property]) !== digest(first.description.properties[property])) return false;
      const sub = await entry.upstream.subscribe({ observations: [{ deviceId: entry.localId, property,
        ...(minIntervalMs !== undefined ? { minIntervalMs } : {}) }] }).catch(() => undefined);
      if (!sub || (sub.acknowledged.refused as unknown[])?.length || !active ||
          this.catalog.get(dev.deviceId)?.upstream !== entry.upstream) {
        sub?.cancel();
        return false;
      }
      current?.cancel();
      current = sub;
      void (async () => {
        for await (const note of sub) {
          if (!active || current !== sub || this.catalog.get(dev.deviceId)?.upstream !== entry.upstream) break;
          if (note.method !== "notifications/observation" || note.params.deviceId !== entry.localId ||
              note.params.property !== property) continue;
          deliver({ deviceId: entry.externalId, property,
            observation: this.project(owner, entry, note.params.observation as Observation) });
        }
      })().catch(() => sub.cancel());
      return true;
    };
    if (!await attach()) return;
    watches.add(attach);
    return () => { active = false; current?.cancel(); watches.delete(attach); };
  }

  /** Read prerequisites once. The returned check also runs after journal durability,
   * without repeating a transaction or resetting the age of an earlier reading. */
  async requirements(owner: Principal, entry: CatalogEntry, requirements: FreshnessRequirement[],
                     preview: boolean, stopped: () => boolean): Promise<() => void> {
    const sources = new Map([[entry, this.generations.get(entry)]]);
    const checks: Array<(now: number) => void> = [];
    const verify = () => {
      if (stopped()) throw new BhmsError("DEVICE_UNAVAILABLE", "stopped before dispatch");
      for (const [source, generation] of sources) {
        if (this.catalog.get(source.externalId) !== source || this.generations.get(source) !== generation ||
            source.status === "offline") {
          throw new BhmsError("DEVICE_UNAVAILABLE", `${source.externalId} changed or went offline before dispatch`);
        }
      }
      const now = performance.now();
      for (const check of checks) check(now);
    };
    for (const [index, { deviceId, property, maxAgeMs }] of requirements.entries()) {
      if (!deviceId && !preview) continue; // The peer rechecks its local properties at dispatch.
      const source = deviceId ? this.catalog.resolveDevice(deviceId) : entry;
      if (!sources.has(source)) sources.set(source, this.generations.get(source));
      verify();
      let sample: Observation | undefined;
      if (Object.hasOwn(source.description.properties, property)) {
        try {
          sample = await this.read(owner, source, property, { maxAgeMs }, undefined, preview);
        } catch (e) {
          if (!(e instanceof BhmsError) || e.bhmsCode !== "STALE" || e.mayHaveActed) throw e;
        }
      }
      const received = performance.now();
      checks.push(now => {
        const age = sample && advanceAge(sample, received, now).ageMs;
        if (sample?.quality !== "valid" || age == null || age > maxAgeMs) {
          throw new BhmsError("STALE", `${source.externalId}.${property} has no valid observation within ${maxAgeMs} ms`, {
            field: `requiresFresh[${index}]`, bound: { property, maxAgeMs },
            hint: `${property} is ${sample?.quality ?? "unknown"} (age ${age ?? null} ms). Check the sensor and acquire a valid sample.`,
          });
        }
      });
    }
    verify();
    return verify;
  }

  async read(owner: Principal, entry: CatalogEntry, name: string, p: Record<string, unknown>,
             timeoutMs?: number, preview = false): Promise<Observation> {
    const props = entry.description.properties;
    if (!Object.hasOwn(props, name)) throw new BhmsError("INVALID_ARGUMENT", `unknown property ${name}`,
      { field: "property", hint: `the properties are ${Object.keys(props).sort().join(", ")}` });
    const spec = props[name];
    const transaction = spec.readEffect === "transaction";
    let upstreamLease: string | undefined;
    if (transaction) {
      const known = this.samples.get(entry)?.get(name);
      if (known && !p.fresh && p.challenge === undefined) {
        const { sample, started } = known;
        const retained = advanceAge(sample, started, performance.now());
        if (p.maxAgeMs === undefined || (retained.ageMs !== null && retained.ageMs <= Number(p.maxAgeMs))) {
          delete retained.challenge;
          return this.project(owner, entry, retained);
        }
      }
      if (preview) throw new BhmsError("STALE", "preview cannot start a transaction");
      if (!owner.canInvoke(entry.externalId, name, entry.description.capabilities)) {
        throw new BhmsError("UNAUTHORIZED", "transaction read needs authority",
          { field: "property", hint: `missing scope invoke:${entry.externalId}/${name}` });
      }
      const resources = spec.resources?.length ? spec.resources : entry.description.resources;
      const ref = `${entry.externalId}/${name}`;
      const lease = p.leaseId ?? this.leases.listLeases(owner.id, false).find((l) => {
        try { return !!this.leases.check(owner.id, l.leaseId, resources, ref); } catch { return false; }
      })?.leaseId;
      upstreamLease = this.leases.upstreamLeaseFor(owner.id, lease as string | undefined, entry.namespace, resources,
        Boolean(spec.requiresLease), ref);
      this.journal.guard(resources, this.catalog.topology());
    }
    const generation = this.generations.get(entry);
    const started = performance.now();
    const out = await entry.upstream.call("properties/read", {
      deviceId: entry.localId, property: name,
      ...(p.maxAgeMs !== undefined ? { maxAgeMs: p.maxAgeMs } : {}),
      ...(p.fresh !== undefined ? { fresh: p.fresh } : {}),
      ...(p.challenge !== undefined ? { challenge: p.challenge } : {}),
      ...(upstreamLease !== undefined ? { leaseId: upstreamLease } : {}),
    }, { timeoutMs });
    if (this.catalog.get(entry.externalId) !== entry || this.generations.get(entry) !== generation) {
      throw new BhmsError("DEVICE_UNAVAILABLE", "source changed during observation",
        { mayHaveActed: transaction, retry: transaction ? "never" : "backoff", hint: "check the device and sample history" });
    }
    checkChallenge(p.challenge, out, false, transaction);
    const sample = out.observation as Observation;
    if (transaction) {
      let samples = this.samples.get(entry);
      if (!samples) this.samples.set(entry, samples = new Map());
      const previous = samples.get(name)?.sample;
      if (!previous || previous.epoch !== sample.epoch || sample.sequence > previous.sequence) samples.set(name, { sample, started });
    }
    // Keep the original transaction even when the reply aged out on the link.
    const aged = advanceAge(sample, started, performance.now(), p.maxAgeMs as number | undefined, transaction);
    return this.project(owner, entry, aged);
  }
}
