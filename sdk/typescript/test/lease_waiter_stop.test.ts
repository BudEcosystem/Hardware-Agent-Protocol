import assert from "node:assert/strict";
import { test } from "node:test";
import { setImmediate as nextTurn } from "node:timers/promises";
import { rig } from "./harness.js";
import { BhmsError, Client, Gateway, GatewayLeases, MemoryStore, ResourceTopology, gatewayPolicy, memoryPair } from "../src/index.js";
import { LeaseManager } from "../src/server/leases.js";

const cfg = { minTtlMs: 100, maxTtlMs: 60_000, maxWaitMs: 10_000 };
const topology = () => new ResourceTopology({ aliases: { "lab/alias": "lab/axis" } });
const manager = () => new LeaseManager(new MemoryStore(), cfg, () => new Set(["lab/axis", "lab/bus", "lab/light"]),
  0, () => {}, topology);
const fenced = (e: unknown) => e instanceof BhmsError && e.bhmsCode === "FENCED" && !e.mayHaveActed && e.field === "resources";

for (const layer of ["server", "gateway"]) {
  for (const handoff of ["queued", "released"]) {
    test(layer + " stop invalidates a " + handoff + " request including its other resources", { timeout: 2500 }, async () => {
      const leases = layer === "server" ? manager() : new GatewayLeases(cfg, topology);
      try {
        const first = await leases.acquire("controller", ["lab/axis"], 5000, 0);
        const queued = leases.acquire("watcher", ["lab/bus", "lab/axis"], 5000, 5000);
        // Release can wake a waiter whose continuation has not run yet.
        const release = handoff === "released" ? leases.release("controller", first.leaseId) : undefined;
        leases.revokeCovering(["lab/alias"]);
        await assert.rejects(queued, fenced);
        await release;
        assert.deepEqual(leases.listLeases("watcher"), []);
        const fresh = await leases.acquire("watcher", ["lab/bus", "lab/axis"], 5000, 0);
        assert.ok(fresh.fence > first.fence);
      } finally { leases.close(); }
    });
  }

  test(layer + " unrelated stop preserves handoff, overlapping waiters all end", { timeout: 2500 }, async () => {
    const leases = layer === "server" ? manager() : new GatewayLeases(cfg, topology);
    try {
      const first = await leases.acquire("controller", ["lab/axis"], 5000, 0);
      const next = leases.acquire("observer", ["lab/axis"], 5000, 5000);
      const waiting = ["reader1", "reader2"].map(id => leases.acquire(id, ["lab/axis", "lab/light"], 5000, 5000));
      leases.revokeCovering(["lab/light"]);
      // Only the stopped portion of the requested set is free. A blocked waiter must still terminate.
      await Promise.all(waiting.map(p => assert.rejects(p, fenced)));
      await leases.release("controller", first.leaseId);
      assert.ok((await next).fence > first.fence);
    } finally { leases.close(); }
  });
}

test("withdrawing lease permission interrupts an owner that has only pending requests", async () => {
  const leases = manager();
  try {
    const held = await leases.acquire("owner", ["lab/axis"], 5000, 0);
    const pending = leases.acquire("observer", ["lab/axis"], 5000, 5000);
    leases.revokePrincipal("observer");
    leases.release("owner", held.leaseId);
    await assert.rejects(pending, fenced);
  } finally { leases.close(); }
});


for (const gateway of [false, true]) {
  test("a stop via RPC fences both holder and queued principal, gateway=" + gateway, { timeout: 4000 }, async () => {
    const r = await rig({ policy: gatewayPolicy });
    const gw = gateway ? new Gateway() : undefined;
    const host = gw ?? r.server;
    const deviceId = gateway ? "rack/axis-1" : "axis-1";
    const resource = deviceId + "/motion";
    const clients: Client[] = [];
    async function connect(principal: string) {
      const [client, peer] = memoryPair({ serverPeer: { principal, scopes: ["read", "lease", "stop"] } });
      host.serve(peer);
      const c = await Client.fromTransport(client, { strict: true });
      clients.push(c);
      return c;
    }
    try {
      if (gw) await gw.mountClient("rack", await r.connect());
      const owner = await connect("owner"), observer = await connect("observer");
      const { lease } = await owner.leasesAcquire([resource], 8000);
      const pending = observer.leasesAcquire([resource], 8000, { waitMs: 3000 });
      const refused = assert.rejects(pending, fenced);
      for (let i = 0; i < 50 && !host.leases.queueDepth; i++) await nextTurn();
      assert.equal(host.leases.queueDepth, 1);
      const report = await observer.stop("simulated controller handoff", { deviceIds: [deviceId], waitMs: 1000 });
      assert.equal(report.stops[0].outcome, "confirmed");
      await refused;
      assert.equal(host.leases.queueDepth, 0);
      assert.deepEqual((await observer.leasesList({ resource })).leases, []);
      await assert.rejects(owner.leasesRenew(lease.leaseId, 8000), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "FENCED");
      const fresh = (await observer.leasesAcquire([resource], 8000)).lease;
      assert.ok(fresh.fence > lease.fence);
      await observer.leasesRelease(fresh.leaseId);
    } finally {
      for (const c of clients) await c.close();
      await gw?.close();
      await r.close();
    }
  });
}

test("aborting a queued gateway request prevents a later upstream acquisition", async () => {
  let grants = 0;
  const leases = new GatewayLeases(cfg, topology, {
    async acquire() { return "ticket" + ++grants; },
    async renew() {},
    async release() {},
  });
  try {
    const first = await leases.acquire("owner", ["lab/axis"], 5000);
    const controller = new AbortController();
    const pending = leases.acquire("observer", ["lab/axis"], 5000, 5000, 0, controller.signal);
    assert.equal(leases.queueDepth, 1);
    controller.abort();
    await assert.rejects(pending, fenced);
    await leases.release("owner", first.leaseId);
    assert.equal(grants, 1);
    assert.equal(leases.queueDepth, 0);
  } finally { leases.close(); }
});


test("losing the selected waiter after release wakes the next eligible principal immediately", { timeout: 1500 }, async () => {
  const leases = manager();
  try {
    const held = await leases.acquire("owner", ["lab/axis"], 5000, 0);
    const selected = leases.acquire("observer", ["lab/axis"], 5000, 5000);
    const next = leases.acquire("operator", ["lab/axis"], 5000, 5000);
    leases.release("owner", held.leaseId);
    leases.revokePrincipal("observer");
    await assert.rejects(selected, fenced);
    assert.equal((await next).principal, "operator");
  } finally { leases.close(); }
});

test("gateway discards a late upstream grant on cancellation before contacting the next server", async () => {
  const calls: string[] = [];
  const controller = new AbortController();
  const leases = new GatewayLeases(cfg, topology, {
    async acquire(ns) { calls.push("acquire " + ns); controller.abort(); return ns + "-ticket"; },
    async renew() {},
    async release(ns, id) { calls.push("release " + ns + " " + id); },
  });
  try {
    await assert.rejects(leases.acquire("owner", ["a/axis", "b/axis"], 5000, 0, 0, controller.signal), fenced);
    assert.deepEqual(calls, ["acquire a", "release a a-ticket"]);
    assert.deepEqual(leases.listLeases("owner"), []);
  } finally { leases.close(); }
});
