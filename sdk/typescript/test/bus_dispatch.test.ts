/** Admission precedes physical bus ownership. Check the interval between the two. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import type { DeviceServer } from "../src/server/server.js";
import { rig } from "./harness.js";

function occupied(server: DeviceServer) {
  let release!: () => void;
  const blocked = new Promise<void>(resolve => { release = resolve; });
  const lock = server.withBusLock.bind(server);
  const held = lock("shared", () => blocked);
  let notify!: () => void;
  const waiting = new Promise<void>(resolve => { notify = resolve; });
  server.withBusLock = (bus, fn) => {
    if (bus === "shared") notify();
    return lock(bus, fn);
  };
  return { waiting, release, held };
}

for (const event of ["release", "old-reading", "offline", "cancel", "deadline", "unchanged"]) {
  test(`a bus wait does not authorize a late handler (${event})`, { timeout: 6000 }, async () => {
    const r = await rig();
    const lock = occupied(r.server);
    try {
      const dev = r.server.device("balance", { resources: ["pan"] });
      const calls: string[] = [];
      dev.property("state", { unit: "1", evidence: "simulated" }, () => { calls.push("state"); return 1; });
      dev.action("tare", { effect: "reversible", idempotency: "relative", bus: "shared", maxDurationMs: 3000,
        requiresLease: true, onLeaseLoss: "finish", cancel: "supported", requiresFresh: { state: event === "old-reading" ? 100 : 5000 } },
        () => { calls.push("tare"); });
      const { lease } = await r.client.leasesAcquire(["pan"], 5000);
      const args = { leaseId: lease.leaseId, operationKey: "one", waitMs: 0, ...(event === "deadline" ? { deadlineMs: 150 } : {}) };
      const { operation } = await r.client.actionsInvoke("balance", "tare", {}, args);
      await lock.waiting;
      if (event === "release") await r.client.leasesRelease(lease.leaseId);
      if (event === "old-reading") await sleep(160);
      if (event === "offline") dev.reportUnreachable();
      if (event === "cancel") await r.client.operationsCancel(operation.operationId);
      if (event === "deadline") await sleep(230);
      lock.release();
      const result = (await r.client.operationsWait(operation.operationId, 2000)).operation;
      assert.deepEqual(calls, event === "unchanged" ? ["state", "tare"] : ["state"]);
      if (event === "unchanged") {
        assert.equal(result.state, "completed");
      } else {
        assert.equal(result.effect, "none");
        if (event === "cancel") assert.equal(result.state, "canceled");
        else {
          assert.equal(result.state, "failed");
          assert.equal(result.error?.mayHaveActed, false);
          assert.equal(result.error?.bhmsCode, ({ release: "LEASE_EXPIRED", "old-reading": "STALE",
            offline: "DEVICE_UNAVAILABLE", deadline: "DEADLINE_EXCEEDED" } as Record<string, string>)[event]);
          if (event === "old-reading") assert.equal(result.error?.field, "requiresFresh[0]");
        }
      }
      const replay = await r.client.actionsInvoke("balance", "tare", {}, args);
      assert.ok(replay.replayed && replay.operation.operationId === operation.operationId);
    } finally { lock.release(); await lock.held; await r.close(); }
  });
}

for (const implicit of [false, true]) {
  test(`a queued transaction never migrates to a replacement grant (implicit=${implicit})`, { timeout: 6000 }, async () => {
    const r = await rig();
    const lock = occupied(r.server);
    try {
      let samples = 0;
      const dev = r.server.device("meter", { resources: ["channel"] });
      dev.property("sample", { unit: "1", bus: "shared", evidence: "simulated", readEffect: "transaction",
        requiresLease: true, resources: ["channel"] }, () => ++samples);
      const { lease } = await r.client.leasesAcquire(["channel"], 5000);
      const pending = r.client.propertiesRead("meter", "sample",
        { challenge: "first", ...(implicit ? {} : { leaseId: lease.leaseId }) });
      await lock.waiting;
      await r.client.leasesRelease(lease.leaseId);
      const replacement = (await r.client.leasesAcquire(["channel"], 5000)).lease;
      lock.release();
      await assert.rejects(pending, (e: { bhmsCode: string; mayHaveActed: boolean }) =>
        ["FENCED", "LEASE_EXPIRED"].includes(e.bhmsCode) && e.mayHaveActed === false);
      assert.equal(samples, 0);
      const current = await r.client.propertiesRead("meter", "sample", { challenge: "new", leaseId: replacement.leaseId });
      assert.equal(current.observation.value, 1);
      assert.equal(samples, 1);
    } finally { lock.release(); await lock.held; await r.close(); }
  });
}

test("native remote prerequisite is distinct and rechecked on the bus", { timeout: 6000 }, async () => {
  const r = await rig();
  const lock = occupied(r.server);
  try {
    const stage = r.server.device("stage", { resources: ["axis"] });
    const meter = r.server.device("meter");
    for (const source of [stage, meter]) {
      source.property("level", { unit: "1", evidence: "simulated" });
      source.reportAlive();
    }
    let marks = 0;
    stage.action("mark", { effect: "reversible", idempotency: "absolute", bus: "shared", maxDurationMs: 2000,
      requiresFresh: [{ property: "level", maxAgeMs: 5000 }, { deviceId: "meter", property: "level", maxAgeMs: 5000 }] },
      () => { marks++; });
    await stage.publish("level", 1);
    await assert.rejects(r.client.actionsDryRun("stage", "mark", {}), { bhmsCode: "STALE", field: "requiresFresh[1]" });
    await meter.publish("level", 1);
    const { operation } = await r.client.actionsInvoke("stage", "mark", {}, { waitMs: 0 });
    await lock.waiting;
    await meter.publish("level", null, { quality: "invalid" });
    lock.release();
    const result = (await r.client.operationsWait(operation.operationId, 1500)).operation;
    assert.equal(result.state, "failed");
    assert.equal(result.effect, "none");
    assert.equal(result.error?.bhmsCode, "STALE");
    assert.equal(result.error?.field, "requiresFresh[1]");
    assert.equal(marks, 0);
    await meter.publish("level", 1);
    assert.equal((await r.client.actionsInvoke("stage", "mark", {}, { waitMs: 1000 })).operation.state, "completed");
    assert.equal(marks, 1);
  } finally { lock.release(); await lock.held; await r.close(); }
});

test("stop before dispatch suppresses a pending sensor transaction", { timeout: 6000 }, async () => {
  const r = await rig();
  const lock = occupied(r.server);
  let release!: () => void;
  const hold = new Promise<void>(done => { release = done; });
  try {
    const stage = r.server.device("stage", { resources: ["wheel"] });
    const meter = r.server.device("meter", { resources: ["sample"] });
    const effects: string[] = [];
    meter.property("fifo", { unit: "1", evidence: "simulated", readEffect: "transaction", bus: "shared" },
      () => { effects.push("consume"); return 1; });
    stage.action("hold", { effect: "reversible", idempotency: "absolute", maxDurationMs: 5000 }, () => hold);
    stage.action("mark", { effect: "reversible", idempotency: "relative", maxDurationMs: 5000,
      requiresFresh: [{ deviceId: "meter", property: "fifo", maxAgeMs: 5000 }] }, () => { effects.push("mark"); });
    await meter.publish("fifo", 1);
    await r.client.actionsInvoke("stage", "hold", {}, { waitMs: 0 });
    const { operation } = await r.client.actionsInvoke("stage", "mark", {}, { waitMs: 0 });
    assert.equal(operation.state, "accepted");
    await meter.publish("fifo", null, { quality: "invalid" });
    release();
    await lock.waiting;
    const stop = (await r.client.stop("end inspection", { deviceIds: ["stage"] })).stops[0];
    lock.release();
    await r.server.withBusLock("shared", async () => {});
    const result = (await r.client.operationsWait(operation.operationId, 1500)).operation;
    assert.deepEqual(effects, []);
    assert.ok(stop.canceledOperations.includes(operation.operationId));
    assert.equal(result.state, "canceled");
    assert.equal(result.effect, "none");
  } finally { release(); lock.release(); await lock.held; await r.close(); }
});


for (const [mode, target] of [["read", "meter"], ["invoke", "stage"], ["invoke", "meter"],
  ["program", "stage"], ["timeout", "meter"]] as const) {
  test(`do not consume a queued transaction after interruption (${mode}/${target})`, { timeout: 6000 }, async () => {
    const r = await rig();
    const lock = occupied(r.server);
    const effects: string[] = [];
    try {
      const stage = r.server.device("stage", { resources: ["stage"] });
      const meter = r.server.device("meter", { resources: ["sample"] });
      meter.property("fifo", { unit: "1", evidence: "simulated", readEffect: "transaction", bus: "shared" },
        () => { effects.push("consume"); return 1; });
      stage.action("mark", { effect: "reversible", idempotency: "relative", maxDurationMs: 5000,
        requiresFresh: [{ deviceId: "meter", property: "fifo", maxAgeMs: 5000 }] }, () => { effects.push("mark"); });
      if (mode === "program" || mode === "timeout") {
        const pending = r.client.programsRun({ arguments: {}, waitMs: 4000, program: {
          bhmsProgram: "2027-01-15", name: "measure", description: "Test a sample",
          input: { type: "object", additionalProperties: false, properties: {} }, maxDurationMs: 8000,
          steps: [{ kind: "read", deviceId: "meter", property: "fifo", fresh: true, saveAs: "n",
            timeoutMs: mode === "timeout" ? 100 : 2000 },
          { kind: "invoke", deviceId: "stage", action: "mark", arguments: {} }],
        } });
        await lock.waiting;
        if (mode === "timeout") {
          assert.equal((await pending).operation.state, "failed");
          lock.release();
        } else {
          await r.client.stop("interrupt", { deviceIds: [target] });
          lock.release();
          assert.equal((await pending).operation.state, "canceled");
        }
      } else {
        const pending = mode === "read" ? r.client.propertiesRead("meter", "fifo", { fresh: true })
          : r.client.actionsInvoke("stage", "mark", {}, { waitMs: 3000 });
        await lock.waiting;
        await r.client.stop("interrupt", { deviceIds: [target] });
        lock.release();
        await assert.rejects(pending, (e: { bhmsCode: string; mayHaveActed: boolean }) =>
          e.bhmsCode === "DEVICE_UNAVAILABLE" && e.mayHaveActed === false);
      }
      await r.server.withBusLock("shared", async () => {});
      assert.deepEqual(effects, []);
    } finally { lock.release(); await lock.held; await r.close(); }
  });
}

test("dispatch every stop before awaiting stream sinks or hooks", { timeout: 5000 }, async () => {
  const r = await rig();
  const events: string[] = [];
  let release!: () => void;
  const blocked = new Promise<void>(done => { release = done; });
  try {
    for (const id of ["red", "blue"]) {
      const dev = r.server.device(id, { resources: [id] });
      dev.onStop({ evidence: "reported" }, () => { events.push(id); });
    }
    r.server.streams.registerSink("red", "slow", () => {}, () => { events.push("slow"); return blocked; });
    r.server.streams.registerSink("red", "second", () => {}, () => { events.push("second"); });
    r.server.registerStopHook(() => { throw new Error("extension failed"); });
    r.server.registerStopHook(() => { events.push("hook"); return blocked; });
    const stopped = await Promise.race([
      r.client.stop("all", { deviceIds: ["red", "blue"], waitMs: 50 }),
      sleep(1000, undefined, { ref: false }),
    ]);
    assert.deepEqual(events.slice(0, 2), ["red", "blue"]);
    assert.deepEqual(events.slice(2).sort(), ["hook", "second", "slow"]);
    assert.deepEqual(stopped?.stops.map(item => item.outcome), ["confirmed", "confirmed"]);
  } finally { release(); await r.close(); }
});

for (const program of [false, true]) {
  test(`change of description during a bus wait blocks the handler (program=${program})`, { timeout: 6000 }, async () => {
    const r = await rig();
    const lock = occupied(r.server);
    try {
      const dev = r.server.device("balance", { resources: ["pan"] });
      let calls = 0;
      dev.action("tare", { effect: "reversible", idempotency: "relative", bus: "shared", maxDurationMs: 3000 },
        () => { calls++; });
      const pin = (await r.client.devicesDescribe("balance")).description.digest;
      const submit = () => program ? r.client.programsRun({ arguments: {}, operationKey: "tare", waitMs: 0, program: {
        bhmsProgram: "2027-01-15", name: "zero", description: "Zero the balance.",
        descriptionDigests: { balance: pin }, maxDurationMs: 5000,
        input: { type: "object", properties: {}, additionalProperties: false },
        steps: [{ kind: "invoke", deviceId: "balance", action: "tare", arguments: {} }],
      } }) : r.client.actionsInvoke("balance", "tare", {}, { operationKey: "tare", waitMs: 0, descriptionDigest: pin });
      const started = (await submit()).operation;
      await lock.waiting;
      dev.name = "Replacement";
      dev.invalidate();
      assert.notEqual(dev.description().digest, pin);
      lock.release();
      const result = (await r.client.operationsWait(started.operationId, 3000)).operation;
      assert.equal(calls, 0);
      assert.equal(result.state, "failed");
      assert.equal(result.error?.bhmsCode, "STALE");
      const child = program ? (await r.client.operationsList({ parentOperationId: started.operationId })).operations[0]! : result;
      assert.equal(child.effect, "none");
      assert.equal(child.error?.mayHaveActed, false);
      assert.equal(child.error?.field, "descriptionDigest");
      assert.ok((await submit()).replayed);
    } finally { lock.release(); await lock.held; await r.close(); }
  });
}

test("a program sample lifetime bounds a queued child", { timeout: 6000 }, async () => {
  const r = await rig();
  const lock = occupied(r.server);
  try {
    const dev = r.server.device("meter");
    const calls: string[] = [];
    dev.property("sample", { unit: "1", evidence: "simulated" }, () => { calls.push("sample"); return 1; });
    dev.action("apply", { effect: "reversible", idempotency: "absolute", bus: "shared", maxDurationMs: 3000 },
      () => { calls.push("apply"); });
    const { operation } = await r.client.programsRun({ arguments: {}, operationKey: "test", waitMs: 0, program: {
      bhmsProgram: "2027-01-15", name: "trial", description: "Measure once.", maxDurationMs: 5000,
      input: { type: "object", properties: {}, additionalProperties: false },
      steps: [
        { kind: "read", deviceId: "meter", property: "sample", saveAs: "r", fresh: true },
        { kind: "invoke", deviceId: "meter", action: "apply", arguments: {}, maxSampleAgeMs: { r: 200 } },
      ],
    } });
    await lock.waiting;
    await sleep(300);
    lock.release();
    const result = (await r.client.operationsWait(operation.operationId, 2000)).operation;
    assert.equal(result.state, "failed");
    assert.equal(result.error?.bhmsCode, "DEADLINE_EXCEEDED");
    // PRG-011 counts entry into dispatch even with a child proof of no action.
    assert.equal(result.error?.mayHaveActed, true);
    const children = (await r.client.operationsList({ parentOperationId: operation.operationId })).operations;
    assert.equal(children.length, 1);
    assert.equal(children[0].error?.mayHaveActed, false);
    assert.deepEqual(calls, ["sample"]);
  } finally { lock.release(); await lock.held; await r.close(); }
});
