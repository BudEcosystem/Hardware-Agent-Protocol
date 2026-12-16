/** Crash, reconnect, replace and cancel a reviewed program between optical measurements. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { Client, DeviceServer, JournalStore, memoryPair, Principal, range } from "../src/index.js";
import { digest } from "../src/canonical.js";
import { Gateway, clientUpstream } from "../src/gateway/index.js";
import type { InvokeStep, Program } from "../src/generated/types.js";

const expose = (name: string, value: number): InvokeStep => ({
  kind: "invoke", action: "expose", arguments: { value }, deviceId: name + "/meter",
});
const plan: Program = {
  name: "photometry", description: "Measure a sample against a reference", bhmsProgram: "2027-01-15",
  input: { type: "object", properties: {}, additionalProperties: false },
  resumable: true, maxDurationMs: 6000, steps: [
    expose("a", 2), { kind: "let", expr: 41, saveAs: "base" }, { kind: "sleep", durationMs: 250 },
    expose("b", 3), { kind: "let", expr: "${base} + 1", saveAs: "answer" },
  ], output: { ratio: "${answer}" },
};

function meter(name: string, calls: number[]) {
  const server = new DeviceServer(name, { store: "memory", policy: () => new Principal("bridge", ["admin"], {}, true) });
  const dev = server.device("meter", { resources: ["sensor"] });
  dev.action("expose", { effect: "reversible", idempotency: "relative", maxDurationMs: 1000,
    resources: ["sensor"], input: { value: range(0, 10, "1") } }, async (_, { value }) => {
    calls.push(Number(value));
    return {};
  });
  dev.reportAlive();
  return server;
}

async function connect(server: Gateway | DeviceServer) {
  const [c, s] = memoryPair();
  server.serve(s);
  return Client.fromTransport(c, { strict: true });
}

for (const incident of ["resume", "budget", "epoch", "replacement", "expired", "cancel", "stop", "missing", "lease",
  "gap", "corrupt", "pausedStop", "liveSwap", "scope", "recoveryStop",
  "spare", "boundary", "late", "legacy", "untargeted", "localStop", "liveStop", "lostMonitor",
  "relay", "relayGap", "returned", "historyGap", "otherChannel", "diagnostic", "liveEpoch", "savedEpoch"]) {
  test("gateway recovery with late mounts: " + incident, { timeout: 10000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-program-"));
    const calls: number[] = [];
    const a = meter("ref", calls), b = meter("sample", calls), other = meter("sample", calls);
    if (["spare", "boundary", "otherChannel"].includes(incident)) b.device("spare", { resources: ["other"] }).reportAlive();
    const keepAlive = setInterval(() => undefined, 1000);
    const request = { program: plan, arguments: {}, operationKey: "measure", waitMs: 0 };
    const boot = (total: number) => new Gateway({
      gatewayId: "optics", stateDir, programRecoveryMs: 1200,
      policy: () => new Principal("agent", ["read", "lease", "stop", "programs:run:" + digest(plan)], {}, false,
        [{ id: "light", action: "*/expose", quantity: "/value", unit: "1", total }]),
    });
    let gateway = boot(incident === "budget" ? 4 : 8);
    try {
      await Promise.all([a.start(), b.start(), other.start()]);
      const reference = await connect(a);
      await gateway.mountClient("a", reference);
      await gateway.mountClient("b", await connect(b));
      const c = await connect(gateway);
      assert.equal(c.discovered!.capabilities.programs?.resumable, true);
      assert.ok((await c.programsValidate(plan)).valid);
      assert.equal((await c.programsValidate({ ...plan, name: "other" })).valid, false);
      const leaseId = incident === "lease" ? (await c.leasesAcquire(["a/sensor"], 5000)).lease.leaseId : undefined;
      const op = (await c.programsRun({ ...request, leaseId })).operation;
      const id = op.operationId;
      const timeout = AbortSignal.timeout(2000);
      while ((await c.operationsGet(id)).operation.progress?.stepsCompleted !== 2) await sleep(5, undefined, { signal: timeout });
      if (["liveSwap", "liveStop", "lostMonitor", "relay", "relayGap", "liveEpoch"].includes(incident)) {
        if (incident === "liveEpoch") {
          a.events.append("device.epoch", { deviceId: "meter", data: { epoch: 2 } });
        } else if (incident === "relay") {
          a.events.append("device.offline", { deviceId: "meter" });
        } else if (incident === "relayGap") {
          a.events.append("device.fault", { deviceId: "meter", data: { code: "UPSTREAM_EVENTS_GAP" } });
        } else if (incident === "lostMonitor") {
          await reference.close();
        } else if (incident === "liveStop") {
          const local = await connect(a);
          await local.stop("operator", { deviceIds: ["meter"] });
          await local.close();
        } else b.events.append("device.replaced", { deviceId: "meter" });
        const ended = (await c.operationsWait(id, 2000)).operation;
        assert.equal(ended.state, "canceled");
        assert.deepEqual(calls, [2]);
        return;
      }
      await c.close();
      await gateway.close();
      assert.deepEqual(calls, [2]);
      if (incident === "spare" || incident === "boundary") {
        for (let i = 0; i < 101; i++) b.events.append("stop", { deviceId: "spare", data: { outcome: "initiated" } });
      }
      if (incident === "boundary" || incident === "localStop") {
        const local = await connect(b);
        await local.stop("operator", { deviceIds: ["meter"] });
        await local.close();
      }
      if (incident === "returned" || incident === "otherChannel") {
        const deviceId = incident === "returned" ? "meter" : "spare";
        b.events.append("device.offline", { deviceId });
        b.events.append("device.online", { deviceId });
      }
      if (incident === "historyGap" || incident === "otherChannel") b.events.append("device.fault", {
        deviceId: incident === "historyGap" ? "meter" : "spare", data: { code: "UPSTREAM_EVENTS_GAP" },
      });
      if (incident === "savedEpoch" || incident === "otherChannel") b.events.append("device.epoch", {
        deviceId: incident === "savedEpoch" ? "meter" : "spare", data: { epoch: 2 },
      });
      if (incident === "diagnostic") b.events.append("device.fault", { deviceId: "meter", data: { code: "TEST_MARKER" } });
      if (incident === "late") b.events.append("stop", { deviceId: "meter", data: { outcome: "confirmed", phase: "outcome" } });
      if (incident === "legacy") b.events.append("stop", { deviceId: "meter", data: { outcome: "confirmed" } });
      if (incident === "untargeted") b.events.append("stop", { data: { outcome: "initiated" } });
      if (incident === "replacement") b.events.append("device.replaced", { deviceId: "meter" });
      if (incident === "gap") {
        b.events.append("device.replaced", { deviceId: "meter" });
        b.events.prune(Date.now() + 30 * 86400_000);
      }
      if (incident === "corrupt") {
        const journal = new JournalStore(join(stateDir, "gateway.jsonl"));
        await journal.acquire();
        try {
          const parent = journal.load().ops.find(r => r.id === id)!;
          parent.programContext!.authority = { ...parent.programContext!.authority, scopes: ["admin"] };
          journal.writeOp(parent, true);
        } finally { await journal.close(); }
      }
      gateway = boot(100);
      const now = Date.now;
      try {
        if (incident === "expired") Date.now = () => now() + 6500;
        await gateway.start();
      } finally { Date.now = now; }
      const resumed = await connect(gateway);
      if (incident === "pausedStop") await resumed.stop("end offline", { scope: "all" });
      await gateway.mountClient("a", await connect(a));
      if (incident === "cancel") await resumed.operationsCancel(id);
      if (incident === "stop") await resumed.stop("end trial", { deviceIds: ["a/meter"] });
      if (incident === "scope" || incident === "recoveryStop") {
        const up = clientUpstream(await connect(b));
        const call = up.call;
        let entered!: () => void;
        const replayStarted = new Promise<void>(resolve => { entered = resolve; });
        await gateway.mount("b", { ...up, recoveryId: incident === "scope" ? "different grant" : up.recoveryId,
          call: async (method, params, options) => {
            if (method === "events/read") { entered(); await sleep(120); }
            return call(method, params, options);
          } });
        if (incident === "recoveryStop") {
          await replayStarted;
          await resumed.stop("during replay", { deviceIds: ["a/meter"] });
          await sleep(330);
        }
      } else if (incident !== "missing") await gateway.mountClient("b", await connect(incident === "epoch" ? other : b));
      const result = (await resumed.operationsWait(id, incident === "missing" ? 7000 : 2000)).operation;
      const canceled = ["stop", "cancel", "pausedStop", "recoveryStop"].includes(incident);
      const continued = ["resume", "spare", "late", "otherChannel", "diagnostic"].includes(incident);
      assert.equal(result.state, continued ? "completed" : canceled ? "canceled" : "failed", JSON.stringify(result));
      if (continued) {
        assert.deepEqual(result.result, { ratio: 42 });
        assert.equal(result.progress?.stepsCompleted, 5);
      }
      if (incident === "budget") assert.equal(result.error?.bhmsCode, "OUT_OF_RANGE");
      assert.equal(result.effect, "unverified");
      assert.ok((await resumed.programsRun(request)).replayed);
      assert.deepEqual(calls, continued ? [2, 3] : [2]);
      assert.equal((await resumed.operationsList({ parentOperationId: id })).operations.length, calls.length);
      await resumed.close();
    } finally {
      clearInterval(keepAlive);
      await gateway.close();
      await Promise.all([a.close(), b.close(), other.close()]);
      rmSync(stateDir, { recursive: true, force: true });
    }
  });
}

test("a mount without recovery identity can execute an ordinary program only", async () => {
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-history-"));
  const calls: number[] = [];
  const server = meter("reference", calls);
  const gateway = new Gateway({ stateDir, policy: () => new Principal("agent", ["read", "programs:run", "invoke:*/*"]) });
  try {
    await server.start();
    await gateway.mount("a", { ...clientUpstream(await connect(server)), recoveryId: undefined });
    const c = await connect(gateway);
    const trial = { ...plan, steps: [expose("a", 2)], output: {} };
    assert.equal((await c.programsValidate(trial)).valid, false);
    const request = { program: trial, arguments: {}, operationKey: "review", waitMs: 1000 };
    await assert.rejects(c.programsRun(request), { bhmsCode: "UNSUPPORTED" });
    assert.deepEqual(calls, []);
    const ordinary = { ...trial, resumable: false };
    assert.equal((await c.programsValidate(ordinary)).valid, true);
    assert.equal((await c.programsRun({ ...request, program: ordinary })).operation.state, "completed");
    assert.deepEqual(calls, [2]);
    await c.close();
  } finally { await gateway.close(); await server.close(); rmSync(stateDir, { recursive: true, force: true }); }
});

for (const history of ["quiet", "pages", "pruned", "busy"]) {
  test("mounted relay retains the first interruption during downtime: " + history, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-relay-"));
    const server = meter("ref", []);
    const boot = () => new Gateway({ stateDir, gatewayId: "rack", policy: () => new Principal("reader", ["read"]) });
    let gw = boot();
    try {
      await server.start();
      await gw.mountClient("a", await connect(server));
      const reader = await connect(gw);
      const { cursor } = await reader.eventsRead();
      await reader.close();
      await gw.close();
      if (history === "pages") for (let i = 0; i < 251; i++) {
        server.events.append("device.fault", { deviceId: "meter", data: { code: "DIAGNOSTIC" } });
      }
      server.events.append("stop", { deviceId: "meter", data: { outcome: "initiated" } });
      if (history === "pruned") server.events.prune(Date.now() + 30 * 86400_000);
      let reads = 0;
      for (let i = 0; i < 2; i++) {
        gw = boot();
        const peer = clientUpstream(await connect(server));
        if (history === "busy") {
          const call = peer.call;
          peer.call = async (method, params, options) => {
            if (method === "events/read" && ++reads <= 8) {
              server.events.append("device.fault", { deviceId: "meter", data: { code: "DIAGNOSTIC" } });
            }
            return call(method, params, options);
          };
        }
        await gw.mount("a", peer);
        const client = await connect(gw);
        const page = await client.eventsRead({ after: cursor, types: ["stop", "device.fault"], limit: 500 });
        assert.equal(page.gap, false);
        assert.deepEqual(page.events.filter(e => e.type === "stop").map(e => e.deviceId),
          history === "pruned" ? [] : ["a/meter"]);
        assert.deepEqual(page.events.filter(e => e.data?.code === "UPSTREAM_EVENTS_GAP").map(e => e.deviceId),
          history === "pruned" ? ["a/meter"] : []);
        await client.close();
        await gw.close();
      }
      if (history === "busy") assert.equal(reads, 2);
    } finally {
      await gw.close();
      await server.close();
      rmSync(stateDir, { recursive: true, force: true });
    }
  });
}

for (const relay of [false, true]) for (const reacquire of [false, true]) {
  test(`sample age after restart (gateway=${relay}, reacquire=${reacquire})`, { timeout: 7000 }, async () => {
    const stateDir = mkdtempSync(join(tmpdir(), "bhms-sample-"));
    const keepAlive = setInterval(() => undefined, 1000);
    const calls: string[] = [];
    const deviceId = relay ? "a/meter" : "meter";
    const take = { kind: "read", deviceId, property: "level", fresh: true, saveAs: "r" } as const;
    const name = reacquire ? "again" : "r";
    const program: Program = { ...plan, output: {}, steps: [
      take, { kind: "sleep", durationMs: 400 }, ...(reacquire ? [{ ...take, saveAs: name }] : []),
      { kind: "invoke", deviceId, action: "apply", arguments: { value: "${" + name + ".value}" },
        maxSampleAgeMs: { [name]: 5000 } },
    ] };
    const request = { program, arguments: {}, operationKey: "sample", waitMs: 0 };
    const policy = () => new Principal("agent", ["read", "programs:run:" + digest(program)]);
    const instrument = () => {
      const server = new DeviceServer("sample", relay
        ? { store: "memory", policy: () => new Principal("bridge", ["admin"], {}, true) } : { stateDir, policy });
      const dev = server.device("meter");
      dev.property("level", { unit: "1", evidence: "simulated" }, () => { calls.push("read"); return 2; });
      dev.action("apply", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000,
        input: { value: range(0, 10, "1") } }, (_, { value }) => { calls.push("set " + value); return {}; });
      dev.reportAlive();
      return server;
    };
    const peer = relay ? instrument() : undefined;
    async function station() {
      if (peer) {
        const gateway = new Gateway({ gatewayId: "optics", stateDir, programRecoveryMs: 1200, policy });
        await gateway.mountClient("a", await connect(peer));
        return gateway;
      }
      const server = instrument();
      await server.start();
      return server;
    }
    let host: Gateway | DeviceServer | undefined;
    try {
      await peer?.start();
      host = await station();
      const client = await connect(host);
      const id = (await client.programsRun(request)).operation.operationId;
      const signal = AbortSignal.timeout(2000);
      while ((await client.operationsGet(id)).operation.progress?.stepsCompleted !== 1) await sleep(5, undefined, { signal });
      await client.close();
      await host.close();
      assert.deepEqual(calls, ["read"]);
      host = await station();
      const resumed = await connect(host);
      const op = (await resumed.operationsWait(id, 3000)).operation;
      assert.equal(op.state, reacquire ? "completed" : "failed", JSON.stringify(op.error));
      if (!reacquire) {
        assert.equal(op.error?.bhmsCode, "STALE");
        assert.ok(op.error?.field?.endsWith(".maxSampleAgeMs.r"));
        assert.equal(op.error?.mayHaveActed, false);
      }
      assert.ok((await resumed.programsRun(request)).replayed);
      assert.deepEqual(calls, reacquire ? ["read", "read", "set 2"] : ["read"]);
      await resumed.close();
    } finally {
      clearInterval(keepAlive);
      await host?.close();
      await peer?.close();
      rmSync(stateDir, { recursive: true, force: true });
    }
  });
}
