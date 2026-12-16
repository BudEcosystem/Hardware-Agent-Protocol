/**
 * Production TypeScript BHMS Connection Manager & Real-Time Client (`io.bhms/realtime.v1`).
 *
 * Mirrors `bhms.client.manager` in Python: multi-endpoint fleet supervision with exponential
 * reconnect backoff, health checks, supervised lease keepalive, fleet-wide priority emergency
 * stop fan-out, and high-rate System-1 real-time streaming.
 */

import { Client, type ClientOptions } from "./client.js";
import { REALTIME_EXT_ID } from "./extensions/realtime.js";
import type { Transport } from "./jsonrpc/session.js";

export interface EndpointSpec {
  name: string;
  target: string;
  token?: string;
  clientOptions?: ClientOptions;
  reconnect?: boolean;
  backoffInitialMs?: number;
  backoffMaxMs?: number;
  connector?: () => Promise<Transport> | Transport;
}

export interface EndpointHealth {
  name: string;
  healthy: boolean;
  state: string;
  serverName?: string;
  epoch?: string;
  version?: string;
  rttMs?: number;
  connectCount: number;
  error?: string;
}

export class ManagedEndpoint {
  readonly spec: EndpointSpec;
  client: Client | null = null;
  state: "disconnected" | "connecting" | "connected" | "closed" = "disconnected";
  connectCount = 0;
  lastError: string | null = null;
  private leaseTimers = new Map<string, ReturnType<typeof setInterval>>();
  private closed = false;

  constructor(spec: EndpointSpec) {
    this.spec = spec;
  }

  async connect(): Promise<Client> {
    if (this.closed) {
      throw new Error(`endpoint ${this.spec.name} is closed`);
    }
    if (this.client && !this.client.session.closed) {
      return this.client;
    }
    this.state = "connecting";
    try {
      const client = this.spec.connector
        ? await Client.fromTransport(await this.spec.connector(), this.spec.clientOptions)
        : await Client.connect(this.spec.target, {
            ...(this.spec.clientOptions ?? {}),
            ...(this.spec.token ? { token: this.spec.token } : {}),
          });
      this.client = client;
      this.state = "connected";
      this.connectCount += 1;
      this.lastError = null;
      return client;
    } catch (err) {
      this.state = "disconnected";
      this.lastError = err instanceof Error ? err.message : String(err);
      throw err;
    }
  }

  async ensureConnected(maxAttempts = 3): Promise<Client> {
    if (this.client && !this.client.session.closed) {
      return this.client;
    }
    let delay = this.spec.backoffInitialMs ?? 250;
    const maxDelay = this.spec.backoffMaxMs ?? 10_000;
    const attempts = Math.max(1, this.spec.reconnect === false ? 1 : maxAttempts);
    let lastErr: unknown;
    for (let i = 0; i < attempts; i++) {
      try {
        return await this.connect();
      } catch (err) {
        lastErr = err;
        if (i + 1 < attempts) {
          await new Promise((r) => setTimeout(r, delay));
          delay = Math.min(maxDelay, delay * 2);
        }
      }
    }
    throw lastErr;
  }

  async health(): Promise<EndpointHealth> {
    try {
      const client = await this.ensureConnected(1);
      const t0 = performance.now();
      const disc = await client.discover({ timeoutMs: 5_000 });
      return {
        name: this.spec.name,
        healthy: true,
        state: this.state,
        serverName: disc.serverInfo.name,
        epoch: disc.epoch,
        version: disc.supportedVersions[0],
        rttMs: Math.round((performance.now() - t0) * 100) / 100,
        connectCount: this.connectCount,
      };
    } catch (err) {
      this.state = "disconnected";
      this.lastError = err instanceof Error ? err.message : String(err);
      return {
        name: this.spec.name,
        healthy: false,
        state: this.state,
        connectCount: this.connectCount,
        error: this.lastError,
      };
    }
  }

  async acquireSupervisedLease(resources: string[], ttlMs = 10_000, waitMs = 2_000) {
    const client = await this.ensureConnected();
    const { lease } = await client.leasesAcquire(resources, ttlMs, { waitMs });
    const intervalMs = Math.max(50, Math.floor(lease.ttlMs / 3));
    const timer = setInterval(() => {
      if (this.closed || !this.client || this.client.session.closed) {
        clearInterval(timer);
        return;
      }
      void this.client.leasesRenew(lease.leaseId, lease.ttlMs).catch(() => {
        clearInterval(timer);
        this.leaseTimers.delete(lease.leaseId);
      });
    }, intervalMs);
    timer.unref?.();
    this.leaseTimers.set(lease.leaseId, timer);
    return lease;
  }

  async releaseSupervisedLease(leaseId: string): Promise<void> {
    const timer = this.leaseTimers.get(leaseId);
    if (timer) {
      clearInterval(timer);
      this.leaseTimers.delete(leaseId);
    }
    if (this.client && !this.client.session.closed) {
      await this.client.leasesRelease(leaseId).catch(() => undefined);
    }
  }

  async stopAll(reason: string, waitMs = 2_000): Promise<{ endpoint: string; ok: boolean; stops?: unknown[]; error?: string }> {
    try {
      const client = await this.ensureConnected(1);
      const res = await client.stop(reason, { scope: "all", waitMs });
      return { endpoint: this.spec.name, ok: true, stops: res.stops };
    } catch (err) {
      return { endpoint: this.spec.name, ok: false, error: err instanceof Error ? err.message : String(err) };
    }
  }

  async close(): Promise<void> {
    this.closed = true;
    for (const lid of [...this.leaseTimers.keys()]) {
      await this.releaseSupervisedLease(lid);
    }
    if (this.client) {
      await this.client.close().catch(() => undefined);
      this.client = null;
    }
    this.state = "closed";
  }
}

export class BHMSConnectionManager {
  private endpoints = new Map<string, ManagedEndpoint>();

  add(spec: EndpointSpec): ManagedEndpoint {
    if (this.endpoints.has(spec.name)) {
      throw new Error(`endpoint ${spec.name} already registered`);
    }
    const ep = new ManagedEndpoint(spec);
    this.endpoints.set(spec.name, ep);
    return ep;
  }

  get(name: string): ManagedEndpoint {
    const ep = this.endpoints.get(name);
    if (!ep) throw new Error(`unknown BHMS endpoint ${name}`);
    return ep;
  }

  get names(): string[] {
    return [...this.endpoints.keys()].sort();
  }

  async connectAll(): Promise<Record<string, boolean>> {
    const out: Record<string, boolean> = {};
    await Promise.all(
      [...this.endpoints.entries()].map(async ([name, ep]) => {
        try {
          await ep.ensureConnected();
          out[name] = true;
        } catch {
          out[name] = false;
        }
      }),
    );
    return out;
  }

  async healthAll(): Promise<Record<string, EndpointHealth>> {
    const list = await Promise.all([...this.endpoints.values()].map((ep) => ep.health()));
    return Object.fromEntries(list.map((h) => [h.name, h]));
  }

  async emergencyStopAll(reason: string, waitMs = 2_000) {
    return Promise.all([...this.endpoints.values()].map((ep) => ep.stopAll(reason, waitMs)));
  }

  async closeAll(): Promise<void> {
    await Promise.all([...this.endpoints.values()].map((ep) => ep.close()));
  }
}

export class RealtimeClient {
  leaseId: string | null = null;
  fence: number | null = null;
  channelId: string | null = null;
  state = "closed";
  private seq = 0;
  private renewTimer: ReturnType<typeof setInterval> | null = null;

  constructor(
    readonly client: Client,
    readonly deviceId: string,
    readonly channel: string,
    readonly resources: string[],
    readonly leaseTtlMs = 10_000,
    readonly deadmanMs?: number,
  ) {}

  async open(opts?: { warmupSetpoint?: Record<string, number>; warmupHz?: number; warmupTimeoutMs?: number }) {
    const { lease } = await this.client.leasesAcquire(this.resources, this.leaseTtlMs, { waitMs: 2_000 });
    this.leaseId = lease.leaseId;
    this.fence = lease.fence;
    const intervalMs = Math.max(50, Math.floor(lease.ttlMs / 3));
    this.renewTimer = setInterval(() => {
      if (!this.leaseId || this.client.session.closed) return;
      void this.client.leasesRenew(this.leaseId, lease.ttlMs).catch(() => undefined);
    }, intervalMs);
    this.renewTimer.unref?.();

    const params: Record<string, unknown> = {
      deviceId: this.deviceId,
      channel: this.channel,
      leaseId: this.leaseId,
    };
    if (this.deadmanMs !== undefined) params.deadmanMs = this.deadmanMs;
    const res = (await this.client.request(`${REALTIME_EXT_ID}/channels/open`, params)) as { channel: { channelId: string; state: string } };
    this.channelId = res.channel.channelId;
    this.state = res.channel.state;
    this.seq = 0;

    if (opts?.warmupSetpoint && this.state === "pre_arm") {
      const deadline = Date.now() + (opts.warmupTimeoutMs ?? 2_000);
      const periodMs = Math.max(2, Math.floor(1000 / Math.max(10, opts.warmupHz ?? 100)));
      while (this.state === "pre_arm" && Date.now() < deadline) {
        const ack = await this.sendSetpoint(opts.warmupSetpoint);
        if (ack.state === "armed") break;
        await new Promise((r) => setTimeout(r, periodMs));
      }
    }
    return res.channel;
  }

  async sendSetpoint(setpoint: Record<string, number>): Promise<Record<string, unknown>> {
    if (!this.channelId) throw new Error("realtime channel is not open");
    this.seq += 1;
    const res = (await this.client.request(`${REALTIME_EXT_ID}/channels/setpoint`, {
      channelId: this.channelId,
      fence: this.fence,
      sequence: this.seq,
      setpoint,
    })) as Record<string, unknown>;
    if (typeof res.state === "string") this.state = res.state;
    return res;
  }

  async sendChunk(chunk: Record<string, number>[], chunkHz?: number): Promise<Record<string, unknown>> {
    if (!this.channelId) throw new Error("realtime channel is not open");
    this.seq += 1;
    const res = (await this.client.request(`${REALTIME_EXT_ID}/channels/setpoint`, {
      channelId: this.channelId,
      fence: this.fence,
      sequence: this.seq,
      chunk,
      ...(chunkHz !== undefined ? { chunkHz } : {}),
    })) as Record<string, unknown>;
    if (typeof res.state === "string") this.state = res.state;
    return res;
  }

  async close(): Promise<void> {
    if (this.channelId) {
      const cid = this.channelId;
      this.channelId = null;
      await this.client.request(`${REALTIME_EXT_ID}/channels/close`, { channelId: cid }).catch(() => undefined);
    }
    if (this.renewTimer) {
      clearInterval(this.renewTimer);
      this.renewTimer = null;
    }
    if (this.leaseId) {
      const lid = this.leaseId;
      this.leaseId = null;
      await this.client.leasesRelease(lid).catch(() => undefined);
    }
    this.state = "closed";
  }
}
