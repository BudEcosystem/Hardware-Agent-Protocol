/** A host-owned connector supervises one namespace. Never replay an action, a lease or a stream write. */
import { setTimeout as sleep } from "node:timers/promises";
import { digest } from "../canonical.js";
import type { Client, Subscription } from "../client.js";
import { BhmsError } from "../errors.js";
import type { DiscoverResult, Event, SubscriptionFilter } from "../generated/types.js";
import { clientUpstream, type CatalogEntry, type GatewayCatalog, type UpstreamTransport } from "./catalog.js";
import type { GatewayJournal } from "./journal.js";
import type { GatewayObservations } from "./observations.js";

export interface ManagedOptions {
  /** Called for each attempt. Return a fresh authenticated Client and honor cancellation. */
  connect(signal: AbortSignal): Promise<Client>;
  /** Optional first-contact restrictions in addition to the persisted inventory and identity pin. */
  expected?: { name: string; epoch?: string; principal?: string };
  retryMs?: number;
  maxRetryMs?: number;
  probeMs?: number;
  timeoutMs?: number;
  maxInflight?: number;
}

export interface ManagedMount {
  readonly state: "connecting" | "online" | "backoff" | "mismatch" | "closed";
  readonly connections: number;
  readonly gaps: number;
  whenOnline(signal?: AbortSignal): Promise<void>;
}

interface Hooks {
  catalog: GatewayCatalog;
  journal: GatewayJournal;
  observations: GatewayObservations;
  changed(): void;
  lost(entries: CatalogEntry[]): Promise<void>;
}

class Mismatch extends Error {}

function positive(name: string, value: number): number {
  if (!Number.isSafeInteger(value) || value < 1 || value > 2_147_483_647) throw new RangeError(name);
  return value;
}

/** Bound connector and subscription handshakes too. Client request timeouts alone do not cover them. */
function bounded<T>(promise: Promise<T>, signal: AbortSignal, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => finish(reject, new Error("upstream timeout")), ms);
    const abort = () => finish(reject, signal.reason);
    function finish<U>(fn: (v: U) => void, value: U) {
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
      fn(value);
    }
    promise.then(value => finish(resolve, value), error => finish(reject, error));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}

export class ManagedUpstream implements ManagedMount {
  state: ManagedMount["state"] = "connecting";
  connections = 0;
  gaps = 0;
  private readonly stop = new AbortController();
  private cycle?: AbortController;
  private readonly waiters = new Set<() => void>();
  private readonly retry: number;
  private readonly ceiling: number;
  private readonly probe: number;
  private readonly timeout: number;
  private readonly limit: number;
  private readonly pinKey: string;
  private readonly cursorKey: string;
  private running?: Promise<void>;
  private previous?: UpstreamTransport;

  constructor(private ns: string, private options: ManagedOptions, private hooks: Hooks) {
    this.retry = positive("retryMs", options.retryMs ?? 250);
    this.ceiling = positive("maxRetryMs", options.maxRetryMs ?? 15_000);
    if (this.ceiling < this.retry) throw new RangeError("maxRetryMs must cover retryMs");
    this.probe = positive("probeMs", options.probeMs ?? 5000);
    this.timeout = positive("timeoutMs", options.timeoutMs ?? 10_000);
    this.limit = positive("maxInflight", options.maxInflight ?? 32);
    this.pinKey = "managed.pin." + ns;
    this.cursorKey = "managed.cursor." + ns;
  }

  start(): void { this.running = this.loop(); }

  async whenOnline(signal?: AbortSignal): Promise<void> {
    signal?.throwIfAborted();
    if (this.stop.signal.aborted) throw new Error("mount closed");
    if (this.state === "online") return;
    return new Promise((resolve, reject) => {
      const done = () => {
        this.waiters.delete(done);
        signal?.removeEventListener("abort", done);
        if (signal?.aborted || this.stop.signal.aborted) reject(new Error("mount closed or wait canceled"));
        else resolve();
      };
      this.waiters.add(done);
      signal?.addEventListener("abort", done, { once: true });
    });
  }

  async close(): Promise<void> {
    this.stop.abort();
    this.cycle?.abort();
    for (const done of this.waiters) done();
    await this.running;
  }

  private async loop(): Promise<void> {
    let delay = this.retry;
    while (!this.stop.signal.aborted) {
      this.state = "connecting";
      const cycle = this.cycle = new AbortController();
      const before = this.connections;
      try {
        await this.session(cycle);
      } catch (error) {
        this.state = error instanceof Mismatch ? "mismatch" : "backoff";
        if (this.state === "mismatch") this.hooks.changed();
      } finally {
        cycle.abort();
      }
      if (this.stop.signal.aborted) break;
      if (this.connections > before) delay = this.retry;
      await sleep(delay, undefined, { signal: this.stop.signal }).catch(() => undefined);
      delay = Math.min(delay * 2, this.ceiling);
    }
    this.state = "closed";
  }

  private pin(info: DiscoverResult, entries: CatalogEntry[]): string {
    const expected = this.options.expected;
    if (!info.epoch || !info.serverInfo.name || (expected && (expected.name !== info.serverInfo.name ||
        (expected.epoch !== undefined && expected.epoch !== info.epoch) ||
        (expected.principal !== undefined && expected.principal !== info.principal?.id)))) throw new Mismatch();
    return digest({
      server: info.serverInfo.name, epoch: info.epoch, principal: info.principal?.id ?? null,
      scopes: [...new Set(info.principal?.scopes ?? [])].sort(),
      events: !!info.capabilities.events,
      // The catalog verifies the complete upstream digest on every load. Adding an event or changing
      // its declaration must publish a new digest (DEV-023) without granting new control authority.
      devices: entries.map(e => {
        const { events, digest: full, schemaDigest, effectiveDigest, ...contract } = e.description;
        return [e.localId, digest(contract)];
      }).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0),
    });
  }

  private async session(cycle: AbortController): Promise<void> {
    const { catalog, journal, observations } = this.hooks;
    const signal = cycle.signal;
    const opening = this.options.connect(signal);
    void opening.then(c => { if (signal.aborted) c.session.abort(); }, () => undefined);
    const client = await bounded(opening, signal, this.timeout);
    const raw = clientUpstream(client);
    const info = client.discovered!;
    let inflight = 0;
    let online = false;
    let draining = false;
    signal.addEventListener("abort", () => {
      if (!online || !this.stop.signal.aborted) client.session.abort();
    }, { once: true });
    const up: UpstreamTransport = {
      get eventPageSize() { return raw.eventPageSize; },
      get maxWaitMs() { return raw.maxWaitMs; },
      get supportsExactStop() { return raw.supportsExactStop; },
      identity: raw.identity, supportsLookup: raw.supportsLookup, supportsStreamCleanup: raw.supportsStreamCleanup,
      // A managed mount also requires the inventory pin and uninterrupted event history on reconnect.
      recoveryId: raw.recoveryId && "managed:" + raw.recoveryId,
      call: async (method, params, opts) => {
        const inventory = method === "devices/list" || method === "devices/describe";
        const cleanup = draining && (method === "leases/release" || method === "streams/close");
        if (client.session.closed || (!cleanup && (signal.aborted || (!online && !inventory)))) {
          throw new BhmsError("DEVICE_UNAVAILABLE", "upstream is offline");
        }
        // Stop and inventory checks must still work under saturation.
        const normal = !inventory && method !== "stop" && method !== "leases/release" && method !== "streams/close";
        if (normal && inflight >= this.limit) throw new BhmsError("BUSY", "upstream concurrency limit reached");
        if (normal) inflight++;
        try {
          const timeoutMs = Math.min(opts?.timeoutMs || this.timeout, this.timeout, cleanup ? 2000 : Infinity);
          return await raw.call(method, params, { ...opts, timeoutMs });
        } finally {
          if (normal) inflight--;
        }
      },
      subscribe: async filter => {
        if (!online || signal.aborted) throw new BhmsError("DEVICE_UNAVAILABLE", "upstream is offline");
        return bounded(client.subscribe(filter), signal, this.timeout);
      },
      close: async () => client.session.abort(),
    };
    let sub: Subscription | undefined;
    try {
      void client.session.waitClosed().then(() => cycle.abort());
      const pin = journal.store.metaGet!(this.pinKey);
      let expected = "";
      const entries = await catalog.mount(this.ns, up, this.previous, added => {
        signal.throwIfAborted();
        expected = this.pin(info, added);
        if (pin && expected !== pin) throw new Mismatch();
        if (!pin) {
          journal.store.metaSet!(this.pinKey, expected);
          journal.store.sync();
        }
        // Keep every device offline until its event replay and second inventory check both succeed.
        for (const entry of added) entry.summary.status = entry.status = "offline";
      });
      this.previous = up;
      const filter: SubscriptionFilter = {};
      if (info.capabilities.devices?.listChanged) filter.devicesListChanged = true;
      if (info.capabilities.events) filter.events = { after: await this.catchUp(client, up, signal) };
      if (Object.keys(filter).length) {
        sub = await bounded(client.subscribe(filter), signal, this.timeout);
        const ack = sub.acknowledged;
        const accepted = ack.notifications as SubscriptionFilter;
        if ((ack.refused as unknown[])?.length || (filter.events && (accepted?.events?.after !== filter.events.after ||
            accepted.events?.types?.length || accepted.events?.deviceIds?.length)) ||
            (filter.devicesListChanged && !accepted?.devicesListChanged)) throw new Error("upstream monitor refused");
        if (ack.eventsGap) {
          this.gap();
          throw new Mismatch();
        }
      }
      const refresh = async (discovered = info) => {
        await catalog.refreshNamespace(this.ns, async current => {
          signal.throwIfAborted();
          if (this.pin(discovered, current) !== expected) throw new Mismatch();
          if (!online && filter.events) {
            // A replacement during the handshake may already be queued behind the acknowledgement.
            // Check that interval before publishing the refreshed device statuses.
            const page = await client.eventsRead({ after: filter.events.after, types: ["device.replaced"], limit: 1 },
              { signal, timeoutMs: this.timeout });
            signal.throwIfAborted();
            if (page.gap) {
              this.gap();
              throw new Mismatch();
            }
            for (const event of page.events) {
              if (event.type !== "device.replaced") throw new Error("invalid replacement history");
              this.accept(up, event, true);
            }
          }
        });
      };
      await refresh();
      signal.throwIfAborted();
      journal.store.sync(); // persist the initial cursor before any actions can reach this mount
      online = true;
      this.state = "online";
      this.connections++;
      for (const entry of entries) {
        if (entry.status === "online") journal.events.append("device.online", { deviceId: entry.externalId });
      }
      this.hooks.changed();
      for (const done of this.waiters) done();
      observations.resume(this.ns);
      // The journal only asks for outcomes on the original server. No action is sent on reconnect.
      void this.reconcile(signal).catch(() => cycle.abort());
      const monitor = async () => {
        for await (const note of sub!) {
          signal.throwIfAborted();
          if (note.method === "notifications/devices/listChanged") {
            await refresh();
            this.hooks.changed();
          } else if (note.method === "notifications/event") {
            this.accept(up, note.params.event as Event, false);
          }
        }
        throw new Error("monitor ended");
      };
      const probe = async () => {
        while (!signal.aborted) {
          await sleep(this.probe, undefined, { signal, ref: false });
          const discovered = await client.request<DiscoverResult>("server/discover", {}, { timeoutMs: this.timeout });
          signal.throwIfAborted();
          if (this.pin(discovered, entries) !== expected) throw new Mismatch();
          if (!filter.devicesListChanged) {
            const previous = entries.map(e => e.status);
            await refresh(discovered);
            if (entries.some((e, i) => e.status !== previous[i])) this.hooks.changed();
          }
        }
      };
      await (sub ? Promise.race([monitor(), probe()]) : probe());
    } finally {
      draining = online && this.stop.signal.aborted;
      cycle.abort();
      sub?.cancel();
      try {
        if (online) {
          this.state = "backoff";
          online = false;
          const entries = catalog.all().filter(e => e.upstream === up);
          for (const entry of entries) entry.summary.status = entry.status = "offline";
          await this.hooks.lost(entries);
        }
      } finally {
        draining = false;
        client.session.abort();
      }
    }
  }

  private async reconcile(signal: AbortSignal): Promise<void> {
    const { journal } = this.hooks;
    for (const rec of journal.records.values()) {
      if (signal.aborted) return;
      if (rec.gateway.namespace === this.ns && rec.op.state === "unknown") await journal.refresh(rec);
    }
  }

  private gap(): void {
    // A lost interval may contain a hardware replacement with an identical device description.
    const store = this.hooks.journal.store;
    store.metaSet!(this.pinKey, "gap");
    store.sync();
    this.gaps++;
    this.hooks.observations.historyGap(this.ns);
  }

  private accept(up: UpstreamTransport, ev: Event, historical: boolean): void {
    const { journal, observations } = this.hooks;
    if (!ev?.cursor) throw new Error("missing event cursor");
    if (ev.type === "device.replaced") {
      // An explicit hardware replacement can have the same description. Require a new approval.
      journal.store.metaSet!(this.pinKey, "replaced");
      journal.store.sync();
    }
    observations.ingest(this.ns, up, ev, { key: this.cursorKey, value: ev.cursor }, historical);
    if (!historical && journal.store.metaGet!(this.cursorKey) !== ev.cursor) {
      // The event was consumed but had no downstream representation.
      journal.store.metaSet!(this.cursorKey, ev.cursor);
    }
    if (ev.type === "device.replaced") throw new Mismatch();
  }

  private async catchUp(client: Client, up: UpstreamTransport, signal: AbortSignal): Promise<string> {
    const store = this.hooks.journal.store;
    let cursor = store.metaGet!(this.cursorKey);
    const replay = cursor !== undefined;
    const limit = Math.min(250, client.discovered!.capabilities.events!.maxPageSize);
    // Drain retained pages before subscribing so a long outage cannot overflow the acknowledgement queue.
    for (;;) {
      const page = await client.eventsRead({ after: cursor, limit }, { signal, timeoutMs: this.timeout });
      signal.throwIfAborted();
      if (page.gap) {
        this.gap();
        // Keep diagnostic faults from the retained page. Samples can no longer be attributed to the old device.
        for (const event of page.events) if (event.type === "device.fault") this.accept(up, event, true);
        throw new Mismatch();
      }
      if (replay) for (const event of page.events) this.accept(up, event, true);
      if (!page.cursor || (page.events.length && cursor === page.cursor)) throw new Error("invalid event page");
      cursor = page.cursor;
      if ((replay || page.events.length < limit) && store.metaGet!(this.cursorKey) !== cursor) {
        store.metaSet!(this.cursorKey, cursor);
      }
      if (page.events.length < limit) return cursor;
    }
  }
}
