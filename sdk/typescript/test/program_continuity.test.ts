import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { Gateway } from "../src/gateway/index.js";
import { Client, DeviceServer, memoryPair, Principal, range, StoreError } from "../src/index.js";
import type { AssertStep, InvokeStep, Program, SleepStep } from "../src/generated/types.js";

const level = (value: number): InvokeStep => ({ kind: "invoke", deviceId: "lamp", action: "set_level", arguments: { value } });
const program: Program = {
  bhmsProgram: "2026-12-15", name: "cycle", description: "Optical calibration sequence",
  input: { type: "object", additionalProperties: false, properties: {} },
  resumable: true, maxDurationMs: 10000, steps: [level(3), { kind: "sleep", durationMs: 350 }, level(4)],
};

async function connect(server: DeviceServer) {
  await server.start();
  const [c, s] = memoryPair();
  server.serve(s);
  return Client.fromTransport(c, { strict: true });
}

for (const incident of ["same", "budget", "contract", "missing", "corrupt", "lease", "expired", "uncheckpointed", "authority"]) {
  test("resumable server program after restart: " + incident, { timeout: 7000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-resume-"));
    const calls: number[] = [];
    const keepAlive = setInterval(() => undefined, 1000);
    function station(changed = false) {
      const server = new DeviceServer("cycle", { stateDir, policy: () =>
        new Principal("agent", ["read", "lease", "programs:run", "invoke:lamp/set_level"], {}, false,
          [{ id: "light", action: "lamp/set_level", quantity: "/value", unit: "1", total: incident === "budget" ? 5 : 20 }]) });
      const lamp = server.device("lamp", { resources: ["led"] });
      lamp.action("set_level", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000,
        input: { value: range(0, 10, "1") }, resources: ["led"] }, async (_, { value }) => {
        calls.push(Number(value));
        return {};
      });
      if (changed) lamp.property("revision", { unit: "1", evidence: "simulated" }, () => 2);
      lamp.reportAlive();
      return server;
    }
    let server = station();
    try {
      const client = await connect(server);
      const leaseId = incident === "lease" ? (await client.leasesAcquire(["led"], 5000)).lease.leaseId : undefined;
      const request = { program, arguments: {}, operationKey: "cycle", ...(leaseId ? { leaseId } : {}) };
      let oldCheckpoint: string | undefined;
      if (incident === "uncheckpointed") {
        const save = server.store.metaSet!.bind(server.store);
        server.store.metaSet = (key, value) => {
          if (key.startsWith("prog:")) oldCheckpoint ??= value;
          save(key, value);
        };
      }
      const id = (await client.programsRun(request)).operation.operationId;
      const key = "prog:" + id;
      const deadline = AbortSignal.timeout(2000);
      while (JSON.parse(server.store.metaGet!(key) || "{}").nextIndex !== 1) await sleep(5, undefined, { signal: deadline });
      if (incident === "missing") server.store.metaDelete!(key);
      if (incident === "corrupt") server.store.metaSet!(key, "{");
      if (incident === "uncheckpointed") server.store.metaSet!(key, oldCheckpoint!);
      if (incident === "authority") {
        const parent = server.journal.records.get(id)!.data;
        parent.programContext!.authority = { ...parent.programContext!.authority, budgets: [] };
        server.store.writeOp(parent, true);
      }
      await client.close();
      await server.close();
      assert.deepEqual(calls, [3]);
      server = station(incident === "contract");
      const now = Date.now;
      let resumed: Client;
      try {
        if (incident === "expired") Date.now = () => now() + 11000;
        resumed = await connect(server);
      } finally { Date.now = now; }
      const result = (await resumed.operationsWait(id, 1500)).operation;
      assert.equal(result.state, incident === "same" ? "completed" : "failed");
      assert.deepEqual(calls, incident === "same" ? [3, 4] : [3]);
      if (incident === "budget") assert.equal(result.error?.bhmsCode, "OUT_OF_RANGE");
      assert.equal(server.store.metaGet!(key), undefined);
      assert.ok((await resumed.programsRun(request)).replayed);
      await resumed.close();
    } finally {
      clearInterval(keepAlive);
      await server.close();
      rmSync(stateDir, { recursive: true, force: true });
    }
  });
}

for (const incident of ["failure", "stop", "cancel", "cleanup", "timeout"]) {
  test("parallel branches and cleanup: " + incident, { timeout: 5000 }, async () => {
    const calls: number[] = [];
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-timing-"));
    const server = new DeviceServer("timing", { stateDir });
    const lamp = server.device("lamp", { resources: ["led"] });
    lamp.action("set_level", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000,
      input: { value: range(0, 10, "1") }, resources: ["led"] }, async (_, { value }) => {
      calls.push(Number(value));
      return {};
    });
    lamp.reportAlive();
    const c = await connect(server);
    const fail: AssertStep = { kind: "assert", predicate: { left: 1, op: "eq", right: 2 }, message: "bad blank" };
    const pause: SleepStep = { kind: "sleep", durationMs: 150 };
    const trial: Program = { ...program, steps: [{ kind: "parallel", branches: [
      [pause, level(9)], [incident === "failure" ? fail : pause],
    ] }], finally: [level(0)] };
    if (incident === "cleanup" || incident === "timeout") {
      trial.steps = [level(1)];
      trial.finally = incident === "cleanup" ? [fail] : [pause, level(0)];
      if (incident === "timeout") trial.cleanupDurationMs = 30;
    }
    try {
      const id = (await c.programsRun({ program: trial, arguments: {} })).operation.operationId;
      if (incident === "cancel") await c.operationsCancel(id);
      if (incident === "stop") await c.stop("stop trial", { deviceIds: ["lamp"] });
      const op = (await c.operationsWait(id, 2000)).operation;
      await sleep(200);
      assert.deepEqual(calls, incident === "stop" ? [] : ["cleanup", "timeout"].includes(incident) ? [1] : [0]);
      assert.equal(op.state, incident === "cancel" || incident === "stop" ? "canceled" : "failed");
    } finally { await c.close(); await server.close(); rmSync(stateDir, { recursive: true, force: true }); }
  });
}

for (const fault of ["initial", "afterRead", "restart", "cold", "stale"]) {
  const restart = ["restart", "cold", "stale"].includes(fault);
  test("a journal interruption cannot replay a completed sensor reading: " + fault, { timeout: 8000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-fifo-"));
    const keepAlive = setInterval(() => undefined, 1000);
    let reads = 0;
    function station() {
      const server = new DeviceServer("cycle", { stateDir });
      const dev = server.device("lamp");
      dev.property("fifo", { unit: "1", evidence: "simulated", readEffect: fault === "stale" ? "none" : "transaction" }, () => ++reads);
      dev.reportAlive();
      return server;
    }
    let server = station();
    try {
      let c = await connect(server);
      const save = server.store.metaSet!.bind(server.store);
      server.store.metaSet = (key, value) => {
        if (key.startsWith("prog:") && value && (reads || fault === "initial")) {
          if (restart) return;
          throw new StoreError("checkpoint write failed");
        }
        save(key, value);
      };
      const trial: Program = { ...program, steps: [
        { kind: "read", deviceId: "lamp", property: "fifo", fresh: fault !== "cold", saveAs: "sample" },
        { kind: "sleep", durationMs: 350 },
      ] };
      const request = { program: trial, arguments: {}, operationKey: "acquire" };
      const id = (await c.programsRun(request)).operation.operationId;
      if (restart) {
        assert.equal(reads, 1);
        await c.close();
        await server.close();
        server = station();
        c = await connect(server);
      }
      const result = (await c.operationsWait(id, 1500)).operation;
      assert.equal(result.state, fault === "initial" ? "rejected" : "failed");
      assert.equal(result.error?.mayHaveActed, fault !== "initial" && fault !== "stale");
      assert.ok((await c.programsRun(request)).replayed);
      assert.equal(reads, fault === "initial" ? 0 : 1);
      await c.close();
    } finally {
      clearInterval(keepAlive);
      await server.close();
      rmSync(stateDir, { recursive: true, force: true });
    }
  });
}

const sequence: Program = { ...program, steps: [
  { kind: "repeat", times: 2, as: "i", steps: [
    { kind: "parallel", branches: [
      [{ kind: "sleep", durationMs: 30 }, { kind: "let", expr: "${i} * 10 + 1", saveAs: "first", appendTo: "data" }],
      [{ kind: "let", expr: "${i} * 10 + 2", saveAs: "second", appendTo: "data" }],
    ] },
  ] },
], output: { data: "${data}", first: "${first}", second: "${second}" } };

test("parallel measurements preserve iteration and declaration order", async () => {
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-timing-"));
  const server = new DeviceServer("timing", { stateDir });
  server.device("lamp").reportAlive();
  const c = await connect(server);
  try {
    const op = (await c.programsRun({ program: sequence, arguments: {}, waitMs: 1000 })).operation;
    assert.deepEqual(op.result, { data: [1, 2, 11, 12], first: 11, second: 12 });
  } finally { await c.close(); await server.close(); rmSync(stateDir, { recursive: true, force: true }); }
});

test("the gateway merges parallel results in the same order and caps cleanup duration", async () => {
  const gateway = new Gateway();
  const [agent, gw] = memoryPair({ serverPeer: { principal: "agent", scopes: ["read", "programs:run"] } });
  gateway.serve(gw);
  const c = await Client.fromTransport(agent, { strict: true });
  try {
    const trial = { ...sequence, resumable: false };
    const op = (await c.programsRun({ program: trial, arguments: {}, waitMs: 1000 })).operation;
    assert.deepEqual(op.result, { data: [1, 2, 11, 12], first: 11, second: 12 });
    const timeout: Program = { ...trial, finally: [{ kind: "sleep", durationMs: 180 }], cleanupDurationMs: 25 };
    const failed = (await c.programsRun({ program: timeout, arguments: {}, waitMs: 1000 })).operation;
    assert.equal(failed.state, "failed");
    assert.equal(failed.error?.bhmsCode, "DEADLINE_EXCEEDED");
  } finally { await c.close(); await gateway.close(); }
});

test("a waitUntil sample arriving past the step deadline cannot trigger the next action", async () => {
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-timing-"));
  const server = new DeviceServer("timing", { stateDir });
  const lamp = server.device("lamp");
  lamp.property("ready", { unit: "1", evidence: "simulated" }, async () => { await sleep(140); return 1; });
  const calls: number[] = [];
  lamp.action("set_level", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000,
    input: { value: range(0, 10, "1") } }, async (_, { value }) => {
    calls.push(Number(value));
    return {};
  });
  lamp.reportAlive();
  const c = await connect(server);
  try {
    const trial: Program = { ...program, steps: [
      { kind: "waitUntil", property: "ready", deviceId: "lamp", timeoutMs: 25,
        predicate: { left: "${observed.value}", op: "eq", right: 1 } }, level(9),
    ] };
    const op = (await c.programsRun({ program: trial, arguments: {}, waitMs: 1000 })).operation;
    assert.equal(op.state, "failed");
    assert.equal(op.error?.bhmsCode, "DEADLINE_EXCEEDED");
    assert.deepEqual(calls, []);
  } finally { await c.close(); await server.close(); rmSync(stateDir, { recursive: true, force: true }); }
});

test("an in-memory device server refuses recovery before admission and still runs ordinary programs", async () => {
  const server = new DeviceServer("volatile", { store: "memory" });
  server.device("lamp").reportAlive();
  const c = await connect(server);
  try {
    assert.equal(c.discovered!.capabilities.programs?.resumable, false);
    assert.equal((await c.programsValidate(sequence)).valid, false);
    await assert.rejects(c.programsRun({ program: sequence, arguments: {} }), { bhmsCode: "UNSUPPORTED" });
    assert.equal((await c.operationsList()).operations.length, 0);
    const trial = { ...sequence, resumable: false };
    assert.equal((await c.programsRun({ program: trial, arguments: {}, waitMs: 1000 })).operation.state, "completed");
  } finally { await c.close(); await server.close(); }
});
