/**
 * Observations: acquisition, retention, freshness and rate-limited subscriptions (spec/bhms/05-observations.md).
 *
 * {@link ObservationHub} owns one retained sample per `(deviceId, property)` and turns samples into `Observation`
 * objects at response time:
 *
 * - a getter that throws, times out or returns `undefined`/`null` (or a value that fails the property schema) yields
 *   `quality: "invalid"` and `value: null`: never zero, a default or the previous sample (BHMS-OBS-001);
 * - `ageMs` is computed on the monotonic clock from the *start* of the acquisition plus the declared bounded latency, so
 *   it never under-states the age and wall-clock steps cannot shrink it; re-reading never refreshes it (BHMS-OBS-003);
 * - `sequence` increases by one per acquisition; `epoch` is minted per process because sequences restart with it
 *   (BHMS-OBS-004); numeric values carry `unit` (BHMS-OBS-005);
 * - `properties/read` honours `maxAgeMs` and `fresh` or answers `STALE` naming the parameter (BHMS-OBS-010); a fresh
 *   acquisition of a `transaction` property needs an `invoke` scope on `<deviceId>/<property>` and, when the property
 *   requires one, a lease (BHMS-OBS-011, BHMS-AUTH-012); an unknown property is `INVALID_ARGUMENT` listing the property
 *   names (BHMS-OBS-012);
 * - {@link ObservationHub.requireFresh} enforces an action's `requiresFresh` (BHMS-OBS-030);
 * - when an effectful operation settles on a device, retained samples of its on-demand properties are dropped so the next
 *   read acquires a new one (BHMS-OBS-006);
 * - subscriptions deliver at most once per `max(minIntervalMs, capabilities.observations.minIntervalMs)` per subscriber,
 *   with the latest sample sent when the floor ends, except that a change of `quality` is delivered at once
 *   (BHMS-OBS-021, BHMS-LIF-043). While a property with a getter and `readEffect: "none"` has subscribers it is polled
 *   at that rate; `transaction` properties are never polled (BHMS-OBS-022). Values over 64 KiB are never sent
 *   (BHMS-EVT-030).
 *
 * Thread-safety: single event loop.
 */
import { randomBytes } from "node:crypto";
import { BhmsError } from "../errors.js";
import type { FreshnessRequirement, Observation } from "../generated/types.js";
import { SchemaValidator } from "../schema.js";
import { canonical } from "../canonical.js";
import { Reading } from "./context.js";
import type { Device, PropertySpec } from "./device.js";
import type { Principal } from "./authority.js";
import type { DeviceServer } from "./server.js";
import { iso, mono } from "./time.js";

interface Sample {
  value: unknown;
  quality: "valid" | "stale" | "invalid" | "unknown";
  startedMono: number;
  latencyMs: number | null;
  receivedMs: number;
  sequence: number;
  uncertainty?: number;
  source?: string;
}

interface Subscriber {
  deliver: (n: { deviceId: string; property: string; observation: Observation }) => void;
  floorMs: number;
  lastSentMono: number;
  lastQuality?: string;
  timer?: NodeJS.Timeout;
}

interface Slot {
  sample?: Sample;
  generation: number;
  lastEffectMono?: number;
  sequence: number;
  subs: Set<Subscriber>;
  poller?: NodeJS.Timeout;
  pollMs?: number;
}

export const MAX_NOTIFICATION_BYTES = 64 * 1024;

export class ObservationHub {
  readonly epoch = `boot-${randomBytes(4).toString("hex")}`;
  private readonly slots = new Map<string, Slot>();
  private readonly stopped = new WeakMap<Device, number>();

  interrupt(device: Device): void {
    this.stopped.set(device, (this.stopped.get(device) ?? 0) + 1);
  }

  /** Pin the stop generation before waiting on a bus or another device's sensor. */
  stopGuard(device: Device): () => void {
    const generation = this.stopped.get(device);
    return () => {
      if (generation !== this.stopped.get(device)) {
        throw new BhmsError("DEVICE_UNAVAILABLE", "stopped before acquisition or dispatch", { mayHaveActed: false });
      }
    };
  }
  private readonly validators = new WeakMap<PropertySpec, SchemaValidator>();

  constructor(private readonly server: DeviceServer, readonly minIntervalMs: number) {}

  private slot(deviceId: string, prop: string): Slot {
    const key = `${deviceId}\0${prop}`;
    let s = this.slots.get(key);
    if (!s) {
      s = { generation: 0, sequence: 0, subs: new Set() };
      this.slots.set(key, s);
    }
    return s;
  }

  spec(device: Device, prop: string, field = "property"): PropertySpec {
    const spec = device.properties.get(prop);
    if (!spec) {
      throw new BhmsError("INVALID_ARGUMENT", `${device.deviceId} has no property ${JSON.stringify(prop)}`, {
        field, bound: [...device.properties.keys()].sort(), hint: `the properties are: ${[...device.properties.keys()].sort().join(", ") || "(none)"}`,
      });
    }
    return spec;
  }

  // ------------------------------------------------------------------------------------------------ acquisition

  private validator(spec: PropertySpec): SchemaValidator {
    let v = this.validators.get(spec);
    if (!v) {
      v = new SchemaValidator(spec.schema);
      this.validators.set(spec, v);
    }
    return v;
  }

  private newSample(spec: PropertySpec, slot: Slot, started: number, value: unknown, o: { quality?: Sample["quality"]; latencyMs?: number | null; uncertainty?: number; source?: string }): Sample {
    let quality = o.quality ?? "valid";
    let v = value;
    if (v === undefined || v === null) {
      quality = quality === "unknown" ? "unknown" : "invalid";
      v = null;
    } else if (quality !== "invalid" && quality !== "unknown" && !this.validator(spec).isValid(v)) {
      quality = "invalid"; // a value outside the declared schema is a failed measurement, not a value (BHMS-OBS-001)
      v = null;
    }
    if (quality === "invalid" || quality === "unknown") v = null;
    const latency = o.latencyMs === undefined ? 0 : o.latencyMs;
    const latencyMs = latency !== null && Number.isFinite(latency) && latency >= 0 ? latency : null;
    const s: Sample = { value: v, quality, startedMono: started, latencyMs, receivedMs: Date.now(), sequence: ++slot.sequence };
    if (o.uncertainty !== undefined) s.uncertainty = o.uncertainty;
    if (o.source !== undefined) s.source = o.source;
    return s;
  }

  /** Discard acquisitions overtaken by an effect before they reach the cache or subscribers. */
  async acquire(device: Device, spec: PropertySpec, challenged = false, beforeRead?: () => void): Promise<Sample | undefined> {
    return this.server.withBusLock(spec.bus, async () => {
      beforeRead?.();
      const slot = this.slot(device.deviceId, spec.name);
      const generation = slot.generation;
      const started = mono();
      let sample: Sample;
      try {
        const got = await Promise.race([
          Promise.resolve(spec.getter!()),
          new Promise<never>((_, reject) => { setTimeout(() => reject(new Error("acquisition timed out")), spec.timeoutMs).unref(); }),
        ]);
        if (generation !== slot.generation) return undefined;
        sample = got instanceof Reading
          ? this.newSample(spec, slot, started, got.value, got.options)
          : this.newSample(spec, slot, started, got, {});
        if (sample.quality !== "invalid") device.reportAlive();
      } catch {
        if (generation !== slot.generation) return undefined;
        if (challenged) {
          throw new BhmsError("STALE", "challenged acquisition failed", {
            field: "challenge", mayHaveActed: spec.readEffect === "transaction", retry: "never",
          });
        }
        sample = this.newSample(spec, slot, started, null, { quality: "invalid" });
      }
      slot.sample = sample;
      this.emit(device, spec, slot);
      return sample;
    });
  }

  /** Retain a value the device pushed and return its observation. */
  async publish(device: Device, prop: string, value: unknown, o: { quality?: Sample["quality"]; uncertainty?: number; source?: string; latencyMs?: number | null } = {}): Promise<Observation> {
    const spec = this.spec(device, prop);
    const slot = this.slot(device.deviceId, prop);
    const sample = this.newSample(spec, slot, mono(), value, o);
    // The push may have been in flight at settlement, even if a new read
    // has already completed. Do not retain or broadcast the earlier state.
    if (slot.lastEffectMono !== undefined &&
        (sample.latencyMs === null || sample.startedMono - sample.latencyMs < slot.lastEffectMono)) {
      return this.present(spec, sample);
    }
    slot.sample = sample;
    device.reportAlive();
    this.emit(device, spec, slot);
    return this.present(spec, sample);
  }

  /** The `Observation` of a sample as of now. */
  present(spec: PropertySpec, s: Sample): Observation {
    const ageMs = s.latencyMs === null ? null : Math.ceil(mono() - s.startedMono + s.latencyMs);
    let quality = s.quality;
    if (quality === "valid" && spec.validityMs !== undefined && (ageMs === null || ageMs > spec.validityMs)) quality = "stale";
    const unit = typeof spec.schema["x-bhms-unit"] === "string" ? (spec.schema["x-bhms-unit"] as string) : undefined;
    const obs: Observation = {
      value: quality === "invalid" || quality === "unknown" ? null : s.value,
      ...(unit !== undefined ? { unit } : {}),
      evidence: spec.evidence, quality,
      acquiredAt: s.latencyMs === null ? null : iso(s.receivedMs - s.latencyMs),
      receivedAt: iso(s.receivedMs), ageMs, sequence: s.sequence, epoch: this.epoch,
    };
    if (s.uncertainty !== undefined) obs.uncertainty = s.uncertainty;
    if (s.source !== undefined) obs.source = s.source;
    return obs;
  }

  private unknown(spec: PropertySpec): Observation {
    const unit = typeof spec.schema["x-bhms-unit"] === "string" ? (spec.schema["x-bhms-unit"] as string) : undefined;
    return { value: null, ...(unit !== undefined ? { unit } : {}), evidence: spec.evidence, quality: "unknown", acquiredAt: null, receivedAt: iso(Date.now()), ageMs: null, sequence: 0, epoch: this.epoch };
  }

  /** `properties/read` semantics (§5.2); `internal` reads run under an operation's own authority. */
  async read(device: Device, prop: string, o: { maxAgeMs?: number; fresh?: boolean; principal?: Principal; internal?: boolean; leaseId?: string; challenge?: string; beforeAcquire?: () => void } = {}): Promise<Observation> {
    const spec = this.spec(device, prop);
    const slot = this.slot(device.deviceId, prop);
    const requested = mono();
    const wantFresh = Boolean(o.fresh) || o.challenge !== undefined;
    let sample = slot.sample;
    if (!wantFresh && sample) {
      const current = this.present(spec, sample);
      if (o.maxAgeMs === undefined || (current.ageMs !== null && current.ageMs <= o.maxAgeMs)) return current;
    }
    if (!spec.getter) {
      if (!sample && !wantFresh && o.maxAgeMs === undefined) return this.unknown(spec);
      const [what, bound] = wantFresh ? ["fresh", true] : ["maxAgeMs", o.maxAgeMs];
      throw new BhmsError("STALE", `${device.deviceId}.${prop} cannot be acquired on demand and its latest value does not satisfy ${what}`, {
        field: what as string, bound, hint: "this property is published by the device; read it without fresh/maxAgeMs, or subscribe to it",
      });
    }
    const check = o.internal ? undefined : this.authorizeAcquisition(device, spec, o.principal, o.leaseId);
    sample = await this.acquire(device, spec, o.challenge !== undefined, () => {
      o.beforeAcquire?.();
      check?.();
    });
    if (!sample) {
      throw new BhmsError("STALE", `${device.deviceId}.${prop}: an effect settled during acquisition`,
        { field: "fresh", bound: true, hint: "request a new observation of the current state" });
    }
    const observation = this.present(spec, sample);
    if (wantFresh && sample.startedMono < requested) {
      throw new BhmsError("STALE", `${device.deviceId}.${prop}: no acquisition started after the request`, { field: "fresh", bound: true, hint: "retry; the device did not acquire a new value" });
    }
    if (o.maxAgeMs !== undefined && (observation.ageMs === null || observation.ageMs > o.maxAgeMs)) {
      const reason = observation.ageMs === null ? "the acquisition age is unknown"
        : `the newest observation is ${observation.ageMs} ms old, above maxAgeMs ${o.maxAgeMs}`;
      throw new BhmsError("STALE", `${device.deviceId}.${prop}: ${reason}`, {
        ...(spec.readEffect === "transaction" ? { mayHaveActed: true, retry: "never" as const } : {}),
        field: "maxAgeMs", bound: o.maxAgeMs, hint: "ask for a larger maxAgeMs or check the device's acquisition latency",
      });
    }
    // A challenge belongs to this response alone. Never retain or broadcast it.
    if (o.challenge !== undefined) observation.challenge = o.challenge;
    return observation;
  }

  /** BHMS-OBS-011 / BHMS-AUTH-012: a transaction acquisition is an effect and needs an invoke scope and the lease. */
  private authorizeAcquisition(device: Device, spec: PropertySpec, principal: Principal | undefined, leaseId?: string, implicit = true): (() => void) | undefined {
    if (spec.readEffect !== "transaction" || !principal) return;
    if (!principal.canInvoke(device.deviceId, spec.name, device.capabilities)) {
      throw new BhmsError("UNAUTHORIZED", `a fresh read of ${device.deviceId}.${spec.name} is a device transaction and needs an invoke scope`, {
        field: "property", hint: `missing scope invoke:${device.deviceId}/${spec.name}`,
      });
    }
    const resources = spec.resources.length > 0 ? spec.resources : device.resources;
    const effective = leaseId ?? (implicit ? this.server.leases.heldBy(principal.id, resources)?.leaseId : undefined);
    const uninterrupted = this.stopGuard(device);
    const check = () => {
      uninterrupted();
      this.server.leases.admit(principal.id, effective, resources, spec.requiresLease);
    };
    check();
    return check;
  }

  private source(device: Device, req: FreshnessRequirement): Device {
    if (!req.deviceId || req.deviceId === device.deviceId) return device;
    const source = this.server.devices.get(req.deviceId);
    if (!source || source.status === "offline") {
      throw new BhmsError("DEVICE_UNAVAILABLE", `required sensor ${req.deviceId} is unavailable`,
        { hint: "check the source device and its observation history" });
    }
    return source;
  }

  /** Hold a valid observation no older than `maxAgeMs` for each requirement, or refuse with `STALE` (BHMS-OBS-030). */
  async requireFresh(device: Device, requirements: readonly FreshnessRequirement[], principal: Principal | undefined, leaseId?: string,
                     allowTransactions = true, beforeAcquire?: () => void): Promise<Record<string, Observation>> {
    for (const [index, req] of requirements.entries()) {
      const source = this.source(device, req);
      const spec = this.spec(source, req.property);
      const slot = this.slot(source.deviceId, req.property);
      let obs = slot.sample ? this.present(spec, slot.sample) : undefined;
      const ok = (o?: Observation): boolean => o !== undefined && o.quality === "valid" && o.ageMs !== null && o.ageMs <= req.maxAgeMs;
      const permitted = spec.readEffect !== "transaction"
        || (allowTransactions && principal?.canInvoke(source.deviceId, spec.name, source.capabilities));
      if (!ok(obs) && spec.getter && permitted) {
        const check = this.authorizeAcquisition(source, spec, principal, leaseId, false);
        const acquired = await this.acquire(source, spec, false, () => {
          beforeAcquire?.();
          this.source(device, req);
          check?.();
        });
        obs = acquired ? this.present(spec, acquired) : undefined;
      }
      this.checkRequirement(source, req, index, obs);
    }
    return this.checkFresh(device, requirements);
  }

  /** Re-evaluate all prerequisites together, without reacquiring a sample under a bus lock. */
  checkFresh(device: Device, requirements: readonly FreshnessRequirement[]): Record<string, Observation> {
    const held: Record<string, Observation> = {};
    for (const [index, req] of requirements.entries()) {
      const source = this.source(device, req);
      const sample = this.slot(source.deviceId, req.property).sample;
      const obs = sample && this.present(this.spec(source, req.property), sample);
      const key = req.deviceId ? `${req.deviceId}/${req.property}` : req.property;
      held[key] = this.checkRequirement(source, req, index, obs);
    }
    return held;
  }

  private checkRequirement(device: Device, req: { property: string; maxAgeMs: number }, index: number, obs?: Observation): Observation {
    if (!obs || obs.quality !== "valid" || obs.ageMs === null || obs.ageMs > req.maxAgeMs) {
      throw new BhmsError("STALE", `${device.deviceId}.${req.property} has no valid observation within ${req.maxAgeMs} ms`, {
        field: `requiresFresh[${index}]`, bound: { property: req.property, maxAgeMs: req.maxAgeMs },
        hint: `${req.property} is ${obs?.quality ?? "unknown"} (age ${obs?.ageMs ?? null} ms). Restore the sensor or wait for a valid reading.`,
      });
    }
    return obs;
  }

  /** BHMS-OBS-006: after an effectful operation settles, on-demand properties must be acquired anew. */
  afterSettled(device: Device): void {
    const settled = mono();
    for (const spec of device.properties.values()) {
      if (spec.getter && spec.readEffect !== "transaction") { // a transaction property is never re-read implicitly (OBS-006/011)
        const slot = this.slot(device.deviceId, spec.name);
        slot.generation++;
        slot.sample = undefined;
        slot.lastEffectMono = settled;
      }
    }
  }

  // ------------------------------------------------------------------------------------------------ subscriptions

  /** Deliver `{deviceId, property, observation}` on new acquisitions; returns the unsubscribe function. */
  subscribe(device: Device, prop: string, minIntervalMs: number | undefined, deliver: Subscriber["deliver"]): () => void {
    const spec = this.spec(device, prop);
    const slot = this.slot(device.deviceId, prop);
    const rate = spec.maxRateHz ? 1000 / spec.maxRateHz : 0;
    const sub: Subscriber = { deliver, floorMs: Math.max(minIntervalMs ?? 0, this.minIntervalMs, rate), lastSentMono: Number.NEGATIVE_INFINITY };
    slot.subs.add(sub);
    this.retune(device, spec, slot);
    if (slot.sample) this.sendTo(device, spec, slot, sub);
    return () => {
      slot.subs.delete(sub);
      if (sub.timer) clearTimeout(sub.timer);
      this.retune(device, spec, slot);
    };
  }

  private sendTo(device: Device, spec: PropertySpec, slot: Slot, sub: Subscriber): void {
    if (!slot.sample) return;
    const obs = this.present(spec, slot.sample);
    const qualityChanged = sub.lastQuality !== undefined && sub.lastQuality !== obs.quality;
    const wait = sub.lastSentMono + sub.floorMs - mono();
    if (!qualityChanged && wait > 0) {
      if (!sub.timer) {
        sub.timer = setTimeout(() => { sub.timer = undefined; this.sendTo(device, spec, slot, sub); }, Math.ceil(wait));
        sub.timer.unref();
      }
      return;
    }
    if (sub.timer) { clearTimeout(sub.timer); sub.timer = undefined; }
    if (canonical(obs).length > MAX_NOTIFICATION_BYTES) return; // BHMS-EVT-030: values this large go by reference
    sub.lastSentMono = mono();
    sub.lastQuality = obs.quality;
    sub.deliver({ deviceId: device.deviceId, property: spec.name, observation: obs });
  }

  private emit(device: Device, spec: PropertySpec, slot: Slot): void {
    for (const sub of [...slot.subs]) this.sendTo(device, spec, slot, sub);
  }

  /** Poll while there are subscribers (never a transaction property, BHMS-OBS-022). */
  private retune(device: Device, spec: PropertySpec, slot: Slot): void {
    const pollable = spec.getter !== undefined && spec.readEffect === "none" && slot.subs.size > 0;
    const interval = pollable ? Math.min(...[...slot.subs].map((s) => s.floorMs)) : undefined;
    if (slot.poller && slot.pollMs !== interval) { clearInterval(slot.poller); slot.poller = undefined; }
    if (interval !== undefined && !slot.poller) {
      slot.pollMs = interval;
      slot.poller = setInterval(() => { void this.acquire(device, spec); }, Math.max(1, interval));
      slot.poller.unref();
    }
  }

  close(): void {
    for (const slot of this.slots.values()) {
      if (slot.poller) clearInterval(slot.poller);
      for (const s of slot.subs) if (s.timer) clearTimeout(s.timer);
      slot.subs.clear();
    }
  }
}
