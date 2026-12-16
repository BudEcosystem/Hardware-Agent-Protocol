/** Exercise the actual disk stores, including the interval between append and fsync completion. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Client } from "../src/client.js";
import { BhmsError } from "../src/errors.js";
import { Gateway } from "../src/gateway/index.js";
import { gatewayPolicy } from "../src/server/authority.js";
import { DeviceServer } from "../src/server/server.js";
import { JournalStore } from "../src/server/store.js";
import { memoryPair } from "../src/transport/memory.js";

function latch() {
  let open!: () => void;
  const ready = new Promise<void>(resolve => { open = resolve; });
  return { open, ready };
}

async function connect(server: DeviceServer | Gateway) {
  const [c, s] = memoryPair();
  server.serve(s);
  return Client.fromTransport(c, { strict: true });
}

for (const target of ["server", "gateway"]) {
  for (const scenario of ["complete", "stop", "disk error", "release"]) {
    test(`${target} journal while sync is pending (${scenario})`, { timeout: 8000 }, async () => {
      const root = mkdtempSync(join(tmpdir(), "bhms-dispatch-"));
      const gw = target === "gateway" ? new Gateway({ stateDir: root }) : undefined;
      const server = new DeviceServer("bench", gw ? { store: "memory", policy: gatewayPolicy } : { stateDir: root });
      const logs: string[] = [];
      const dev = server.device("meter", { resources: ["meter"] });
      dev.action("expose", { effect: "reversible", idempotency: "relative", maxDurationMs: 3000 }, () => {
        logs.push("expose");
        return {};
      });
      dev.onStop({ evidence: "reported" }, () => { logs.push("stop"); });
      dev.reportAlive();
      const entered = latch(), resume = latch();
      const uid = gw ? "rack/meter" : "meter";
      const host = gw ?? server;
      let client: Client | undefined, other: Client | undefined;
      try {
        await server.start();
        if (gw) await gw.mountClient("rack", await connect(server));
        client = await connect(host);
        other = await connect(host);
        const leaseId = scenario === "release" ? (await client.leasesAcquire([uid], 10000)).lease.leaseId : undefined;
        const store = gw ? gw["journal"].store : server.store;
        assert.ok(store instanceof JournalStore);
        const sync = store["syncFileAsync"].bind(store);
        store["syncFileAsync"] = async () => {
          store["syncFileAsync"] = sync;
          entered.open();
          await resume.ready;
          if (scenario === "disk error") throw new Error("simulated disk failure");
          await sync();
        };
        const request = (c: Client) => c.actionsInvoke(uid, "expose", {}, { operationKey: "shot", leaseId, waitMs: 3000 });
        let replies = 0;
        const first = request(client).finally(() => { replies++; });
        await entered.ready;
        const duplicate = scenario === "release" || scenario === "disk error" ? undefined
          : request(other).finally(() => { replies++; });
        assert.deepEqual((await other.operationsList()).operations, []);
        assert.equal(await other.operationsLookup("shot"), undefined);
        if (scenario === "stop") {
          const { stops } = await other.stop("interrupt", { deviceIds: [uid], waitMs: 500 });
          assert.equal(stops[0].outcome, "confirmed");
          assert.deepEqual((await other.operationsList()).operations, []);
        }
        if (leaseId) await other.leasesRelease(leaseId);
        assert.equal(replies, 0);
        assert.deepEqual(logs, scenario === "stop" ? ["stop"] : []);
        resume.open();
        if (gw && scenario === "stop") {
          const observed = await Promise.allSettled([first, duplicate!]);
          assert.deepEqual({ logs, outcomes: observed.map(r => r.status === "fulfilled" ? r.value.operation.state : r.reason.bhmsCode) },
            { logs: ["stop"], outcomes: ["canceled", "canceled"] });
        }
        if (gw && !duplicate) {
          await assert.rejects(first, (error: unknown) => error instanceof BhmsError && !error.mayHaveActed &&
            error.bhmsCode === (scenario === "release" ? "LEASE_EXPIRED" : "BUSY"));
        } else {
          const { operation } = await first;
          assert.equal(operation.state, scenario === "complete" ? "completed" : scenario === "stop" ? "canceled" : "failed");
          if (scenario !== "complete") assert.equal(operation.effect, "none");
          if (scenario === "disk error" || scenario === "release") {
            assert.equal(operation.error?.bhmsCode, scenario === "release" ? "LEASE_EXPIRED" : "INTERNAL");
            assert.equal(operation.error?.mayHaveActed, false);
          }
          if (duplicate) {
            const retry = await duplicate;
            assert.ok(retry.replayed);
            assert.equal(retry.operation.operationId, operation.operationId);
            assert.equal(retry.operation.state, operation.state);
            assert.equal((await other.operationsLookup("shot"))?.state, operation.state);
          }
        }
        assert.deepEqual(logs, scenario === "stop" ? ["stop"] : scenario === "complete" ? ["expose"] : []);
      } finally {
        resume.open();
        await client?.close();
        await other?.close();
        await gw?.close();
        await server.close();
        rmSync(root, { recursive: true, force: true });
      }
    });
  }
}

test("a queued action stays visible as accepted during its dispatch sync", { timeout: 8000 }, async () => {
  const root = mkdtempSync(join(tmpdir(), "bhms-queued-dispatch-"));
  const server = new DeviceServer("bench", { stateDir: root });
  const first = latch(), release = latch(), entered = latch(), resume = latch();
  const events: string[] = [];
  const dev = server.device("meter", { resources: ["meter"] });
  dev.action("expose", { effect: "reversible", idempotency: "relative", maxDurationMs: 5000 }, async () => {
    events.push("expose");
    first.open();
    await release.ready;
  });
  dev.onStop({ evidence: "reported" }, () => { events.push("stop"); });
  dev.reportAlive();
  let client: Client | undefined;
  try {
    await server.start();
    client = await connect(server);
    const busy = client.actionsInvoke("meter", "expose", {}, { operationKey: "first", waitMs: 3000 });
    await first.ready;
    const { operation } = await client.actionsInvoke("meter", "expose", {}, { operationKey: "next", waitMs: 0 });
    assert.equal(operation.state, "accepted");
    const store = server.store;
    assert.ok(store instanceof JournalStore);
    const sync = store["syncFileAsync"].bind(store);
    store["syncFileAsync"] = async () => {
      store["syncFileAsync"] = sync;
      entered.open();
      await resume.ready;
      await sync();
    };
    const notified: string[] = [];
    server.journal.listeners.add((rec, fields, wire) => {
      if (fields.includes("state") && rec.id === operation.operationId) notified.push(wire?.state ?? rec.state);
    });
    release.open();
    await entered.ready;
    assert.equal((await busy).operation.state, "completed");
    assert.equal((await client.operationsLookup("next"))?.state, "accepted");
    const listed = await client.operationsList({ state: "accepted" });
    assert.deepEqual(listed.operations.map(x => x.operationId), [operation.operationId]);
    const stop = await client.stop("interrupted", { deviceIds: ["meter"], waitMs: 500 });
    assert.equal(stop.stops[0].outcome, "confirmed");
    const prior = (await client.operationsGet(operation.operationId)).operation;
    assert.deepEqual(prior.history?.map(h => h.state), ["accepted"]);
    assert.deepEqual(notified, []);
    resume.open();
    assert.equal((await client.operationsWait(operation.operationId, 2000)).operation.state, "canceled");
    assert.deepEqual(events, ["expose", "stop"]);
    assert.deepEqual(notified, ["dispatching", "canceled"]);
  } finally {
    release.open();
    resume.open();
    await client?.close();
    await server.close();
    rmSync(root, { recursive: true, force: true });
  }
});

test("rotation and close cannot replace a file descriptor held by an async fsync", { timeout: 8000 }, async () => {
  const root = mkdtempSync(join(tmpdir(), "bhms-sync-close-"));
  const path = join(root, "lab.jsonl");
  const store = new JournalStore(path, "auto", 1);
  const resume = latch();
  try {
    await store.acquire();
    store.load();
    store.metaSet("first", "a");
    const rotations = store.rotations;
    const sync = store["syncFileAsync"].bind(store);
    store["syncFileAsync"] = async () => { await resume.ready; await sync(); };
    const barrier = store.syncAsync();
    store.metaSet("second", "b");
    assert.equal(store.rotations, rotations);
    let closed = false;
    const close = store.close().then(() => { closed = true; });
    await new Promise<void>(resolve => setImmediate(resolve));
    assert.equal(closed, false);
    resume.open();
    await Promise.all([barrier, close]);
    const reopened = new JournalStore(path);
    try {
      await reopened.acquire();
      const data = reopened.load();
      assert.equal(data.meta?.first, "a");
      assert.equal(data.meta?.second, "b");
    } finally { await reopened.close(); }
  } finally {
    resume.open();
    await store.close();
    rmSync(root, { recursive: true, force: true });
  }
});
