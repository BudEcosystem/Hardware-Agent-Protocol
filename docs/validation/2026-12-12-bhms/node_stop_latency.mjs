// Real Node journals and two WebSocket clients on a separate event loop from the simulated instrument.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { Worker, isMainThread, parentPort, workerData } from "node:worker_threads";
import { Client, DeviceServer, tokenDigest } from "../../../sdk/typescript/dist/src/index.js";
import { gatewayPolicy } from "../../../sdk/typescript/dist/src/server/authority.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { memoryPair } from "../../../sdk/typescript/dist/src/transport/memory.js";

const stallMs = 350;
const received = async port => (await once(port, "message", { signal: AbortSignal.timeout(10000) }))[0];

async function station({ target, dir, uid, policy, reopening, inline }) {
  const gateway = target === "gateway" ? new Gateway({ stateDir: dir, principals: policy }) : null;
  const meter = new DeviceServer("optics", gateway ? { store: "memory", policy: gatewayPolicy }
    : { stateDir: dir, policyDocument: policy });
  const device = meter.device("meter", { resources: ["meter"] });
  const events = [];
  let handler, entered, released;
  device.action("expose", { effect: "reversible", idempotency: "relative", requiresLease: true, maxDurationMs: 2000 },
    () => { events.push("expose"); return {}; });
  device.onStop({ evidence: "reported", maxDurationMs: 1000 }, () => {
    handler = performance.now();
    events.push("stop");
  });
  device.reportAlive();
  try {
    if (gateway) {
      await meter.start();
      const [c, s] = memoryPair();
      meter.serve(s);
      await gateway.mountClient("bench", await Client.fromTransport(c, { strict: true }));
    }
    const address = await (gateway ?? meter).run("ws://127.0.0.1:0");
    parentPort.postMessage("ws://" + address);
    if (reopening) {
      assert.equal(await received(parentPort), "finish");
      parentPort.postMessage(events);
      return;
    }
    assert.equal(await received(parentPort), "arm");
    const store = gateway ? gateway.journal.store : meter.store;
    if (inline) store.syncAsync = undefined;
    if (store.syncAsync) {
      const sync = store.syncFileAsync.bind(store);
      store.syncFileAsync = async () => {
        store.syncFileAsync = sync;
        const rec = [...store.ops.values()].find(r => r.op.deviceId === uid);
        assert.equal(rec.op.state, "dispatching");
        entered = performance.now();
        parentPort.postMessage("sync");
        await sleep(stallMs);
        await sync();
        released = performance.now();
      };
    } else {
      const sync = store.syncFile.bind(store);
      store.syncFile = () => {
        store.syncFile = sync;
        entered = performance.now();
        parentPort.postMessage("sync");
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, stallMs);
        sync();
        released = performance.now();
      };
    }
    parentPort.postMessage("armed");
    assert.equal(await received(parentPort), "finish");
    parentPort.postMessage({ events, handler, entered, released });
  } finally {
    await gateway?.close();
    await meter.close();
    parentPort.close();
  }
}

async function trial(target) {
  const dir = mkdtempSync(join(tmpdir(), "bhms-node-stop-"));
  const uid = target === "gateway" ? "bench/meter" : "meter";
  const a = randomBytes(24).toString("hex"), b = randomBytes(24).toString("hex");
  const policy = { principals: {
    agent: { tokens: [tokenDigest(a)], scopes: ["read", "lease", "invoke:" + uid + "/expose"] },
    monitor: { tokens: [tokenDigest(b)], scopes: ["stop:" + uid] },
  } };
  const launch = reopening => new Worker(new URL(import.meta.url), {
    workerData: { target, dir, uid, policy, reopening, inline: process.argv.includes("--inline") },
  });
  let worker = launch(false);
  let agent, monitor;
  try {
    const url = await received(worker);
    agent = await Client.connect(url, { token: a, strict: true });
    monitor = await Client.connect(url, { token: b, strict: true });
    const { lease } = await agent.leasesAcquire([uid], 10000);
    worker.postMessage("arm");
    assert.equal(await received(worker), "armed");
    const intent = received(worker);
    const act = agent.actionsInvoke(uid, "expose", {}, { operationKey: "measure", leaseId: lease.leaseId, waitMs: 5000 })
      .then(r => r.operation.state, e => e.bhmsCode ?? "unexpected");
    assert.equal(await intent, "sync");
    const sent = performance.now();
    const { stops: [stop] } = await monitor.stop("interrupt", { deviceIds: [uid], waitMs: 3000 });
    const reply = performance.now();
    const result = await act;
    const op = await agent.operationsLookup("measure");
    const epoch = agent.discovered.epoch;
    const remaining = (await agent.leasesList()).leases.length;
    await Promise.all([agent.close(), monitor.close()]);
    const exit = once(worker, "exit", { signal: AbortSignal.timeout(10000) });
    worker.postMessage("finish");
    const { events, handler, entered, released } = await received(worker);
    assert.equal((await exit)[0], 0);
    assert.ok(entered <= sent && sent < released);
    // Reopen both the listener and the store. A replay cannot depend on the old client or an active lease.
    worker = launch(true);
    agent = await Client.connect(await received(worker), { token: a, strict: true });
    assert.equal(agent.discovered.epoch, epoch);
    const lookup = await agent.operationsLookup("measure");
    const replay = await agent.actionsInvoke(uid, "expose", {}, { operationKey: "measure", leaseId: lease.leaseId, waitMs: 5000 });
    assert.ok(op && lookup && replay.replayed);
    assert.equal(lookup.operationId, op.operationId);
    assert.equal(replay.operation.operationId, op.operationId);
    assert.equal(replay.operation.state, result);
    await agent.close();
    const end = once(worker, "exit", { signal: AbortSignal.timeout(10000) });
    worker.postMessage("finish");
    const restartEvents = await received(worker);
    assert.deepEqual(restartEvents, []);
    assert.equal((await end)[0], 0);
    const since = timestamp => Number((timestamp - sent).toFixed(3));
    return { target, events, result, replayed: replay.replayed, recovered: lookup.state, restartEvents, stop: stop.outcome, revoked: stop.revokedLeases.length, remaining,
      handlerMs: since(handler), replyMs: since(reply), releasedMs: since(released) };
  } finally {
    await agent?.close();
    await monitor?.close();
    await worker.terminate();
    rmSync(dir, { recursive: true, force: true });
  }
}

if (isMainThread) {
  const repeat = Number(process.argv[2] ?? 1);
  assert.ok(Number.isSafeInteger(repeat) && repeat > 0);
  const trials = [];
  for (let n = 0; n < repeat; n++) {
    for (const target of ["server", "gateway"]) trials.push(await trial(target));
  }
  console.log(JSON.stringify({ stallMs, node: process.version, inline: process.argv.includes("--inline"), trials }, null, 2));
  if (process.argv.includes("--check")) {
    for (const row of trials) {
      assert.deepEqual(row.events, process.argv.includes("--inline") ? ["expose", "stop"] : ["stop"]);
      assert.equal(row.stop, "confirmed");
      assert.equal(row.result, process.argv.includes("--inline") ? "completed" : "canceled");
      assert.equal(row.recovered, row.result);
      assert.equal(row.revoked, 1);
      assert.equal(row.remaining, 0);
      assert.ok(row.handlerMs >= 0 && row.handlerMs <= row.replyMs);
      if (process.argv.includes("--inline")) assert.ok(row.handlerMs >= row.releasedMs);
      else assert.ok(row.replyMs < row.releasedMs);
    }
  }
} else await station(workerData);
