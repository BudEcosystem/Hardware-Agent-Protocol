import assert from "node:assert/strict";
import { test } from "node:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { Client, DeviceServer, memoryPair } from "../src/index.js";
import { digest } from "../src/canonical.js";
import { Gateway } from "../src/gateway/index.js";
import { GatewayJournal } from "../src/gateway/journal.js";
import { gatewayPolicy } from "../src/server/authority.js";

async function connect(server: Gateway | DeviceServer) {
  const [client, peer] = memoryPair();
  server.serve(peer);
  return Client.fromTransport(client, { strict: true });
}

test("a gateway checks another instrument at preview, admission and physical dispatch", async t => {
  const server = new DeviceServer("bench", { store: "memory", policy: gatewayPolicy });
  const meter = server.device("meter");
  meter.property("level", { unit: "1", evidence: "simulated" });
  meter.reportAlive();
  const stage = server.device("stage", { resources: ["axis"] });
  stage.reportAlive();
  let marks = 0;
  stage.action("mark", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000 }, () => { marks++; });
  const gateway = new Gateway();
  await server.start();
  try {
    // Emulate a peer publishing a freshness requirement for a second device.
    const { digest: _, ...desc } = structuredClone(stage.description());
    desc.actions.mark.requiresFresh = [{ deviceId: "meter", property: "level", maxAgeMs: 200 }];
    const advertised = { ...desc, digest: digest(desc) };
    stage.description = () => advertised;
    await gateway.mountClient("rack", await connect(server));
    const client = await connect(gateway);
    try {
      const id = "rack/stage";
      const { description } = await client.devicesDescribe(id);
      assert.equal(description.actions.mark.requiresFresh![0].deviceId, "rack/meter");
      const peer = gateway.catalog.resolveDevice(id).upstream;
      const calls = t.mock.method(peer, "call");
      const stale = { bhmsCode: "STALE", field: "requiresFresh[0]", mayHaveActed: false };
      await assert.rejects(client.actionsDryRun(id, "mark", {}), stale);
      await assert.rejects(client.actionsInvoke(id, "mark", {}), stale);
      await meter.publish("level", 1);
      assert.equal((await client.actionsDryRun(id, "mark", {})).admitted, true);
      // Even a peer that ignores dryRun must not receive an action during preview.
      assert.equal(calls.mock.calls.filter(c => c.arguments[0] === "actions/invoke").length, 0);
      calls.mock.restore();
      const original = GatewayJournal.prototype.begin;
      const delay = t.mock.method(GatewayJournal.prototype, "begin", function(this: GatewayJournal, ...args: Parameters<typeof original>) {
        original.apply(this, args);
        // Emulate a synchronous durability barrier on this isolated test worker.
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 260);
      });
      const opts = { operationKey: "one", waitMs: 1000 };
      await meter.publish("level", 2);
      await assert.rejects(client.actionsInvoke(id, "mark", {}, opts), stale);
      assert.equal(marks, 0);
      delay.mock.restore();
      await meter.publish("level", 3);
      const done = await client.actionsInvoke(id, "mark", {}, opts);
      assert.equal(done.operation.state, "completed");
      assert.equal(marks, 1);
      const again = await client.actionsInvoke(id, "mark", {}, opts);
      assert.equal(again.operation.operationId, done.operation.operationId);
      assert.equal(marks, 1);
    } finally { await client.close(); }
  } finally { await gateway.close(); await server.close(); }
});

async function resetSource(server: DeviceServer, client: Client) {
  server.events.append("device.epoch", { deviceId: "meter", data: { epoch: 77 } });
  for (let attempt = 0; attempt < 200; attempt++) {
    const page = await client.eventsRead({ deviceId: "rack/meter", types: ["device.epoch"] });
    if (page.events.some(e => e.data?.epoch === 77)) return;
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  assert.fail("gateway did not forward the device epoch event");
}

test("an epoch change discards a pending transaction and its retained result", async () => {
  const server = new DeviceServer("bench", { store: "memory", policy: gatewayPolicy });
  const meter = server.device("meter", { resources: ["queue"] });
  meter.reportAlive();
  let entered!: () => void;
  let release!: () => void;
  const started = new Promise<void>(resolve => { entered = resolve; });
  const blocked = new Promise<void>(resolve => { release = resolve; });
  let reads = 0;
  meter.property("fifo", { unit: "1", evidence: "simulated", readEffect: "transaction" }, async () => {
    const value = ++reads;
    if (value === 1) { entered(); await blocked; }
    return value;
  });
  const gateway = new Gateway();
  await server.start();
  try {
    await gateway.mountClient("rack", await connect(server));
    const client = await connect(gateway);
    try {
      const pending = client.propertiesRead("rack/meter", "fifo", { fresh: true });
      await started;
      await resetSource(server, client);
      release();
      await assert.rejects(pending, { bhmsCode: "DEVICE_UNAVAILABLE", mayHaveActed: true, retry: "never" });
      assert.equal(reads, 1);
      const second = await client.propertiesRead("rack/meter", "fifo", { fresh: true });
      assert.equal(second.observation.value, 2);
      assert.equal((await client.propertiesRead("rack/meter", "fifo")).observation.value, 2);
      assert.equal(reads, 2);
    } finally { release(); await client.close(); }
  } finally { await gateway.close(); await server.close(); }
});

test("a completed prerequisite cannot authorize dispatch after the sensor resets", async () => {
  const server = new DeviceServer("bench", { store: "memory", policy: gatewayPolicy });
  const meter = server.device("meter");
  const probe = server.device("probe");
  const stage = server.device("stage", { resources: ["axis"] });
  let release!: () => void;
  let entered!: () => void;
  const delay = new Promise<void>(resolve => { release = resolve; });
  const pending = new Promise<void>(resolve => { entered = resolve; });
  meter.property("level", { unit: "1", evidence: "simulated" }, () => 43);
  probe.property("temp", { unit: "Cel", evidence: "simulated" }, async () => {
    entered();
    await delay;
    return 21;
  });
  let marks = 0;
  stage.action("mark", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000 }, () => { marks++; });
  for (const device of [meter, probe, stage]) device.reportAlive();
  const gateway = new Gateway();
  await server.start();
  try {
    const { digest: _, ...desc } = structuredClone(stage.description());
    desc.actions.mark.requiresFresh = [
      { deviceId: "meter", property: "level", maxAgeMs: 30000 },
      { deviceId: "probe", property: "temp", maxAgeMs: 30000 },
    ];
    const advertised = { ...desc, digest: digest(desc) };
    stage.description = () => advertised;
    await gateway.mountClient("rack", await connect(server));
    const client = await connect(gateway);
    try {
      const action = client.actionsInvoke("rack/stage", "mark", {}, { waitMs: 1000 });
      await pending;
      await resetSource(server, client);
      release();
      await assert.rejects(action, { bhmsCode: "DEVICE_UNAVAILABLE", mayHaveActed: false });
      assert.equal(marks, 0);
    } finally { release(); await client.close(); }
  } finally { await gateway.close(); await server.close(); }
});

test("a durable gateway retains stop tracking across sync and charges the child for prerequisites", async () => {
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-fresh-"));
  const server = new DeviceServer("bench", { store: "memory", policy: gatewayPolicy });
  const gateway = new Gateway({ stateDir });
  const meter = server.device("meter");
  const stage = server.device("stage");
  const calls: string[] = [];
  meter.property("level", { unit: "1", evidence: "simulated" }, async () => {
    calls.push("check");
    await sleep(250);
    return 1;
  });
  stage.property("ready", { unit: "1", evidence: "simulated" }, () => 1);
  stage.action("mark", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000,
    requiresFresh: [{ deviceId: "meter", property: "level", maxAgeMs: 5000 }] }, () => { calls.push("mark"); });
  meter.reportAlive();
  stage.reportAlive();
  await server.start();
  try {
    await gateway.mountClient("rack", await connect(server));
    const client = await connect(gateway);
    try {
      const deviceId = "rack/stage";
      const request = { arguments: {}, operationKey: "trial", waitMs: 3000, program: {
        bhmsProgram: "2027-01-15", name: "trial", description: "Measure once.", maxDurationMs: 5000,
        input: { type: "object" as const, properties: {}, additionalProperties: false as const },
        steps: [
          { kind: "read" as const, deviceId, property: "ready", saveAs: "r", fresh: true },
          { kind: "invoke" as const, deviceId, action: "mark", arguments: {}, maxSampleAgeMs: { r: 150 } },
        ],
      } };
      const expired = (await client.programsRun(request)).operation;
      assert.equal(expired.error?.bhmsCode, "DEADLINE_EXCEEDED");
      assert.equal(expired.error?.mayHaveActed, false);
      assert.deepEqual(calls, ["check"]);
      assert.ok((await client.programsRun(request)).replayed);
      const action = await client.actionsInvoke(deviceId, "mark", {}, { operationKey: "next", waitMs: 2000 });
      assert.equal(action.operation.state, "completed");
      assert.deepEqual(calls, ["check", "mark"]);
    } finally { await client.close(); }
  } finally {
    await gateway.close();
    await server.close();
    rmSync(stateDir, { recursive: true, force: true });
  }
});
