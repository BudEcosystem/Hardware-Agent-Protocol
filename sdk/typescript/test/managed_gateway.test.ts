import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { Client } from "../src/client.js";
import { Gateway, type ManagedMount } from "../src/gateway/index.js";
import type { Event, Observation } from "../src/generated/types.js";
import { gatewayPolicy } from "../src/server/authority.js";
import { memoryPair } from "../src/transport/memory.js";
import { rig, counters, inject } from "./harness.js";

const axis = "station/axis-1";
const bench = { retryMs: 15, maxRetryMs: 50, probeMs: 250, timeoutMs: 1000 };
const online = (mount: ManagedMount) => mount.whenOnline(AbortSignal.timeout(4000));
async function until(check: () => boolean | Promise<boolean>) {
  const deadline = Date.now() + 4000;
  while (!await check()) {
    if (Date.now() > deadline) assert.fail("condition did not become true");
    await sleep(10);
  }
}
async function worker(gw: Gateway) {
  const [c, s] = memoryPair();
  gw.serve(s);
  return Client.fromTransport(c, { strict: true });
}
const custom = "fixture.sample";
const publish = (value: number) => ({ deviceId: "axis-1", data: { value } });

test("long outage, live handover and durable gateway restart retain exactly one copy of each valid sample",
  { timeout: 15000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-managed-"));
    const r = await rig({ policy: gatewayPolicy, maxPageSize: 75 });
    r.server.devices.get("axis-1")!.event(custom, { description: "generated fixture reading", data: {
      type: "object", properties: { value: { type: "integer", "x-bhms-unit": "1" } },
      required: ["value"], additionalProperties: false,
    } });
    const push = (n: number) => r.server.events.append(custom, publish(n));
    let gw = new Gateway({ stateDir }), up: Client, available = true;
    const connect = async () => {
      if (!available) throw new Error("fixture disconnected");
      return up = await r.connect();
    };
    try {
      push(-1); // no alert for a historical sample before first commissioning
      const mount = await gw.manage("station", { ...bench, connect });
      await online(mount);
      const c = await worker(gw);
      const types = [custom];
      const filter = { deviceId: axis, types };
      const sub = await c.subscribe({ events: { types } });
      push(0);
      assert.deepEqual(((await sub.next())!.params.event as Event).data, { value: 0 });
      sub.cancel();
      const first = await c.eventsRead(filter);
      assert.equal(first.events.length, 1);
      available = false;
      await up!.close();
      await until(() => gw.catalog.get(axis)?.status === "offline");
      assert.equal((await c.devicesList()).devices.find(d => d.deviceId === axis)?.status, "offline");
      await assert.rejects(c.actionsInvoke(axis, "pulse", { count: 1 }), { bhmsCode: "DEVICE_UNAVAILABLE" });
      for (let i = 1; i <= 1100; i++) push(i);
      r.server.events.append(custom, { deviceId: "axis-1", data: { value: false } });
      available = true;
      await online(mount);
      assert.equal(mount.connections, 2);
      const live = await c.subscribe({ events: { types } });
      push(1101);
      assert.deepEqual(((await live.next())!.params.event as Event).data, { value: 1101 });
      live.cancel();
      await gw.close();
      push(1102);
      gw = new Gateway({ stateDir });
      await online(await gw.manage("station", { ...bench, connect }));
      const viewer = await worker(gw);
      let after = first.cursor;
      const values: unknown[] = [];
      for (;;) {
        const page = await viewer.eventsRead({ ...filter, limit: 100, after });
        assert.equal(page.gap, false);
        if (!page.events.length) break;
        values.push(...page.events.map(ev => ev.data?.value));
        after = page.cursor;
      }
      assert.deepEqual(values, Array.from({ length: 1102 }, (_, i) => i + 1));
      assert.equal((await counters(r.client)).pulses, 0);
    } finally { await gw.close(); await r.close(); rmSync(stateDir, { recursive: true, force: true }); }
  });

test("power loss revokes cross-station leases, ends streams and restores passive observations",
  { timeout: 10000 }, async () => {
    const r = await rig({ policy: gatewayPolicy }), other = await rig({ policy: gatewayPolicy });
    let up: Client, connected = true;
    const gw = new Gateway();
    try {
      await gw.mountClient("other", await other.connect());
      const mount = await gw.manage("station", { ...bench, connect: async () => {
        if (!connected) throw new Error("offline");
        return up = await r.connect();
      } });
      await online(mount);
      const c = await worker(gw);
      const obs = await c.subscribe({ observations: [{ deviceId: "station/pump-1", property: "pressure" }] });
      assert.equal((await obs.next())?.method, "notifications/observation");
      const lease = (await c.leasesAcquire([axis + "/clamp", "other/axis-1/clamp"], 5000)).lease;
      const stream = (await c.streamsOpen(axis, "video")).stream;
      connected = false;
      await up!.close();
      await until(() => gw.catalog.get(axis)?.status === "offline");
      await assert.rejects(c.leasesRenew(lease.leaseId, 5000), { bhmsCode: "FENCED" });
      await assert.rejects(c.streamsStats(stream.streamId), { bhmsCode: "INVALID_ARGUMENT" });
      assert.equal((await c.eventsRead({ types: ["lease.revoked"] })).events[0]?.data?.leaseId, lease.leaseId);
      const free = await c.leasesAcquire(["other/axis-1/clamp"], 2000);
      await c.leasesRelease(free.lease.leaseId);
      assert.equal((await c.actionsInvoke("other/axis-1", "pulse", { count: 1 }, { waitMs: 500 })).operation.state, "completed");
      await inject(r.client, "sensor_invalid");
      connected = true;
      await online(mount);
      let resumed = false;
      for await (const note of obs) {
        if ((note.params.observation as Observation).quality === "invalid") { resumed = true; break; }
      }
      assert.ok(resumed, "same subscription must receive a new sample from the reconnected device");
      obs.cancel();
      assert.equal((await counters(r.client)).fifo_reads, 0);
      await assert.rejects(c.leasesRenew(lease.leaseId, 5000), { bhmsCode: "FENCED" });
      assert.equal(await gw.unmount("station"), true);
      assert.equal(mount.state, "closed");
      assert.equal(gw.catalog.get(axis), undefined);
    } finally { await gw.close(); await r.close(); await other.close(); }
  });

test("a new server epoch is refused, event revisions refresh the digest, and control changes stay offline",
  { timeout: 10000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-identity-"));
    const original = await rig({ policy: gatewayPolicy }), other = await rig({ policy: gatewayPolicy });
    let gw = new Gateway({ stateDir }), fixture = original, up: Client;
    const options = { ...bench, connect: async () => up = await fixture.connect() };
    try {
      const mount = await gw.manage("station", options);
      await online(mount);
      const c = await worker(gw);
      const originalDigest = gw.catalog.get(axis)!.upstreamDigest;
      fixture = other;
      await up!.close();
      await until(() => mount.state === "mismatch");
      assert.equal(gw.catalog.get(axis)?.status, "offline");
      await assert.rejects(c.actionsInvoke(axis, "pulse", { count: 1 }), { bhmsCode: "DEVICE_UNAVAILABLE" });
      assert.equal((await counters(other.client)).pulses, 0);
      await gw.close();
      gw = new Gateway({ stateDir });
      const reboot = await gw.manage("station", options);
      await until(() => reboot.state === "mismatch");
      assert.equal(gw.catalog.get(axis), undefined);
      fixture = original;
      await online(reboot);
      const viewer = await worker(gw);
      const served = (await viewer.devicesDescribe(axis)).description.digest;
      await inject(original.client, "change_description");
      await until(() => gw.catalog.get(axis)!.upstreamDigest !== originalDigest);
      assert.ok((await viewer.devicesDescribe(axis)).description.events?.["conformance.revised"]);
      await assert.rejects(viewer.devicesDescribe(axis, { digest: served }), { bhmsCode: "STALE" });
      assert.equal(reboot.connections, 1);
      const revised = gw.catalog.get(axis)!.upstreamDigest;
      original.server.devices.get("axis-1")!.property("extra", { unit: "mm", evidence: "measured" }, () => 7);
      await until(() => reboot.state === "mismatch");
      assert.equal(gw.catalog.get(axis)!.upstreamDigest, revised);
      assert.equal(gw.catalog.get(axis)!.status, "offline");
    } finally { await gw.close(); await original.close(); await other.close(); rmSync(stateDir, { recursive: true, force: true }); }
  });

test("a replacement reported during an outage blocks the old namespace across a restart, even with identical descriptions",
  { timeout: 10000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-replaced-"));
    const r = await rig({ policy: gatewayPolicy });
    let gw = new Gateway({ stateDir }), up: Client, allow = true;
    const connect = async () => {
      if (!allow) throw new Error("link down");
      return up = await r.connect();
    };
    try {
      const mount = await gw.manage("station", { ...bench, connect });
      await online(mount);
      const c = await worker(gw);
      allow = false;
      await up!.close();
      await until(() => gw.catalog.get(axis)?.status === "offline");
      r.server.events.append("device.replaced", { deviceId: "axis-1" });
      allow = true;
      await until(() => mount.state === "mismatch");
      assert.equal(mount.connections, 1);
      await assert.rejects(c.actionsInvoke(axis, "pulse", { count: 1 }), { bhmsCode: "DEVICE_UNAVAILABLE" });
      await gw.close();
      gw = new Gateway({ stateDir });
      const again = await gw.manage("station", { ...bench, connect });
      await until(() => again.state === "mismatch");
      assert.equal(gw.catalog.get(axis), undefined);
      assert.equal((await counters(r.client)).pulses, 0);
      await online(await gw.manage("approved", { ...bench, connect }));
      assert.equal(gw.catalog.get("approved/axis-1")?.status, "online");
    } finally { await gw.close(); await r.close(); rmSync(stateDir, { recursive: true, force: true }); }
  });

test("late connector resolution after unmount closes the new client without publishing it", { timeout: 5000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    let release!: (c: Client) => void;
    const pending = new Promise<Client>(resolve => { release = resolve; });
    const mount = await gw.manage("station", { ...bench, connect: () => pending });
    await assert.rejects(gw.manage("station", { connect: () => pending }), /already mounted/);
    assert.equal(await gw.unmount("station"), true);
    const c = await r.connect();
    release(c);
    await c.session.waitClosed();
    assert.equal(mount.state, "closed");
    assert.equal(gw.catalog.mountCount, 0);
  } finally { await gw.close(); await r.close(); }
});

test("a lost reply is reconciled from the original device journal without issuing another command",
  { timeout: 10000 }, async () => {
    const r = await rig({ policy: gatewayPolicy });
    const gw = new Gateway();
    let attempts = 0, sends = 0, allow = true;
    try {
      const mount = await gw.manage("station", { ...bench, connect: async () => {
        if (!allow) throw new Error("disconnected");
        const [client, server] = memoryPair();
        const send = client.send.bind(client);
        client.send = async text => {
          if (JSON.parse(text).method === "actions/invoke") sends++;
          await send(text);
        };
        if (++attempts === 1) {
          const respond = server.send.bind(server);
          server.send = async text => {
            if (JSON.parse(text).result?.operation?.action === "pulse") {
              await until(() => r.sim.pulses === 1);
              allow = false;
              await server.close(); // no operation ID reaches the gateway
              return;
            }
            await respond(text);
          };
        }
        r.server.serve(server);
        return Client.fromTransport(client, { strict: true });
      } });
      await online(mount);
      const c = await worker(gw);
      const invoke = () => c.actionsInvoke(axis, "pulse", { count: 1 }, { operationKey: "sample-1", waitMs: 1000 });
      const result = (await invoke()).operation;
      assert.equal(result.state, "unknown");
      assert.equal(result.error?.mayHaveActed, true);
      await until(() => gw.catalog.get(axis)?.status === "offline");
      const sub = await c.subscribe({ operations: { operationIds: [result.operationId] } });
      allow = true;
      await online(mount);
      const note = await sub.next();
      assert.equal((note?.params.operation as { state: string }).state, "completed");
      sub.cancel();
      const retry = await invoke();
      assert.ok(retry.replayed);
      assert.equal(retry.operation.operationId, result.operationId);
      assert.equal(retry.operation.state, "completed");
      assert.equal((await counters(r.client)).pulses, 1);
      assert.equal(sends, 1);
    } finally { await gw.close(); await r.close(); }
  });

test("replacement during subscription setup never publishes an online mount", { timeout: 9000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  let inserted = false;
  try {
    const mount = await gw.manage("station", { ...bench, connect: async () => {
      const peer = await r.connect();
      const subscribe = peer.subscribe.bind(peer);
      peer.subscribe = async filter => {
        if (!inserted) {
          inserted = true;
          r.server.events.append("device.replaced", { deviceId: "axis-1" });
        }
        return subscribe(filter);
      };
      return peer;
    } });
    await until(() => mount.state === "mismatch");
    assert.ok(inserted);
    assert.equal(mount.connections, 0);
    assert.equal(gw.catalog.get(axis)?.status, "offline");
  } finally { await gw.close(); await r.close(); }
});

test("the same principal cannot silently change its granted scopes", { timeout: 9000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  let up: Client, reduced = false;
  try {
    const mount = await gw.manage("station", { ...bench, connect: async () =>
      up = await r.connect({ scopes: reduced ? ["read"] : ["admin"] }) });
    await online(mount);
    reduced = true;
    await up!.close();
    await until(() => mount.state === "mismatch");
    assert.equal(mount.connections, 1);
    assert.equal(gw.catalog.get(axis)?.status, "offline");
    reduced = false;
    await online(mount);
    assert.equal(mount.connections, 2);
  } finally { await gw.close(); await r.close(); }
});

test("a gap can hide a replacement, retained faults survive but control stays suspended", { timeout: 9000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-gap-"));
  let gw = new Gateway({ stateDir });
  let connected = true, up: Client;
  try {
    const mount = await gw.manage("station", { ...bench, connect: async () => {
      if (!connected) throw new Error("offline");
      return up = await r.connect();
    } });
    await online(mount);
    const c = await worker(gw);
    connected = false;
    await up!.close();
    await until(() => mount.state === "backoff");
    r.server.events.append("device.fault", { deviceId: "axis-1", data: { code: "EXPIRED" } });
    r.server.events.append("device.replaced", { deviceId: "axis-1" });
    r.server.events.prune(Date.now() + 30 * 86400_000);
    r.server.events.append("device.fault", { deviceId: "axis-1", data: { code: "RETAINED" } });
    connected = true;
    await until(() => mount.state === "mismatch" || mount.connections > 1);
    assert.equal(mount.gaps, 1);
    const faults = await c.eventsRead({ types: ["device.fault"] });
    assert.deepEqual(faults.events.map(ev => ev.data?.code), ["UPSTREAM_EVENTS_GAP", "UPSTREAM_EVENTS_GAP", "RETAINED"]);
    assert.deepEqual(faults.events.slice(0, 2).map(ev => ev.deviceId).sort(), [axis, "station/pump-1"]);
    assert.equal(faults.events[2].deviceId, axis);
    await assert.rejects(c.actionsInvoke(axis, "pulse", { count: 1 }), { bhmsCode: "DEVICE_UNAVAILABLE" });
    assert.equal(mount.connections, 1);
    await gw.close();
    gw = new Gateway({ stateDir });
    const reboot = await gw.manage("station", { ...bench, connect: () => r.connect() });
    await until(() => reboot.state === "mismatch");
    assert.equal(gw.catalog.get(axis), undefined);
    assert.equal((await counters(r.client)).pulses, 0);
  } finally { await gw.close(); await r.close(); rmSync(stateDir, { recursive: true, force: true }); }
});

test("saturating one namespace does not queue a stop or block another station", { timeout: 9000 }, async () => {
  const r = await rig({ policy: gatewayPolicy }), other = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  let stalled = false;
  try {
    await gw.mountClient("other", await other.connect());
    const mount = await gw.manage("station", { ...bench, maxInflight: 1, connect: async () => {
      const [client, server] = memoryPair();
      const send = client.send.bind(client);
      client.send = async text => {
        if (JSON.parse(text).method === "properties/read") { stalled = true; return; }
        await send(text);
      };
      r.server.serve(server);
      return Client.fromTransport(client);
    } });
    await online(mount);
    const c = await worker(gw);
    const first = assert.rejects(c.propertiesRead(axis, "position"), { bhmsCode: "DEADLINE_EXCEEDED" });
    await until(() => stalled);
    await assert.rejects(c.propertiesRead(axis, "position"), { bhmsCode: "BUSY" });
    assert.equal((await c.propertiesRead("other/axis-1", "position")).observation.quality, "valid");
    const stop = await c.stop("simulator test", { deviceIds: [axis], waitMs: 500 });
    assert.equal(stop.stops[0].outcome, "confirmed");
    await first;
  } finally { await gw.close(); await r.close(); await other.close(); }
});

test("a stalled send cannot mask equipment loss or flush a queued command to the dead link", { timeout: 8000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  let block = false, stalled = false, attempts = 0, invoked = false;
  let unblock!: () => void;
  const paused = new Promise<void>(resolve => { unblock = resolve; });
  try {
    const mount = await gw.manage("station", { ...bench, probeMs: 50, timeoutMs: 250, connect: async () => {
      if (++attempts > 1) return r.connect();
      const [client, server] = memoryPair();
      const send = client.send.bind(client);
      client.send = async text => {
        if (block && JSON.parse(text).method === "properties/read") { stalled = true; await paused; }
        if (JSON.parse(text).method === "actions/invoke") invoked = true;
        await send(text);
      };
      r.server.serve(server);
      return Client.fromTransport(client);
    } });
    await online(mount);
    const c = await worker(gw);
    block = true;
    const read = assert.rejects(c.propertiesRead(axis, "position"));
    await until(() => stalled);
    const command = c.actionsInvoke(axis, "pulse", { count: 1 }, { operationKey: "queued", waitMs: 500 });
    await until(() => mount.connections === 2);
    await read;
    const result = await command;
    assert.equal(result.operation.state, "unknown");
    unblock();
    await sleep(40);
    assert.equal(invoked, false);
    assert.equal((await counters(r.client)).pulses, 0);
    await assert.rejects(c.actionsInvoke(axis, "pulse", { count: 1 }, { operationKey: "new" }), { bhmsCode: "STALE" });
  } finally { unblock(); await gw.close(); await r.close(); }
});

test("graceful unmount returns a healthy station's lease before closing its connection", { timeout: 5000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    const mount = await gw.manage("station", { ...bench, connect: () => r.connect() });
    await online(mount);
    const c = await worker(gw);
    await c.leasesAcquire([axis + "/clamp"], 5000);
    await gw.unmount("station");
    const fresh = await r.client.leasesAcquire(["axis-1/clamp"], 5000);
    await r.client.leasesRelease(fresh.lease.leaseId);
    assert.equal(mount.state, "closed");
  } finally { await gw.close(); await r.close(); }
});
