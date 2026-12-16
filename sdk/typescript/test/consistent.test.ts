import assert from "node:assert/strict";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { BhmsError, Client, DeviceServer, memoryPair, str, type SampleRef } from "../src/index.js";

async function bench() {
  const server = new DeviceServer("bench", { store: "memory", programs: false });
  const trace: string[] = [];
  const selector = server.device("selector");
  const meter = server.device("meter");
  selector.property("revision", { schema: str(), evidence: "simulated" }, () => {
    trace.push("revision");
    return "v1";
  });
  meter.property("power", { unit: "mW", evidence: "simulated" }, () => {
    trace.push("power");
    return 72;
  });
  meter.property("fifo", { unit: "1", evidence: "simulated", readEffect: "transaction" }, () => {
    trace.push("fifo");
    return 1;
  });
  await server.start();
  const [transport, peer] = memoryPair();
  server.serve(peer);
  const client = await Client.fromTransport(transport);
  const { devices } = await client.devicesList();
  const ref = (deviceId: string, property: string): SampleRef =>
    ({ deviceId, property, digest: devices.find(d => d.deviceId === deviceId)!.digest });
  return { client, trace, revision: ref("selector", "revision"), power: ref("meter", "power"),
    async close() { await client.close(); await server.close(); } };
}

test("sample plan is copied and readings age together through delivery and later use", async () => {
  const r = await bench();
  try {
    const samples = [{ ...r.power }];
    const read = r.client.propertiesRead.bind(r.client);
    r.client.propertiesRead = async (...args) => {
      const response = await read(...args);
      if (args[1] === "power") await sleep(15);
      return response;
    };
    const pending = r.client.readConsistent(r.revision, samples, { maxAgeMs: 500 });
    samples[0].property = "fifo";
    const group = await pending;
    assert.deepEqual(r.trace, ["revision", "power", "revision"]);
    assert.deepEqual(group.samples, [r.power]);
    assert.deepEqual(group.revision, r.revision);
    const obs = [group.before, ...group.observations, group.after];
    assert.deepEqual(obs.map(o => o.value), ["v1", 72, "v1"]);
    assert.ok(obs.every(o => o.challenge));
    assert.equal(new Set(obs.map(o => o.challenge)).size, 3);
    assert.equal(group.before.epoch, group.after.epoch);
    assert.ok(group.before.sequence < group.after.sequence);
    assert.ok(group.before.ageMs! >= 10 && group.observations[0].ageMs! >= 10);
    const age = group.observations[0].ageMs!;
    await sleep(5);
    assert.ok(group.atUse()[0].ageMs! > age);
    assert.equal(group.observations[0].ageMs, age);
    await sleep(501);
    assert.throws(() => group.atUse(), (e: unknown) => e instanceof BhmsError && e.field === "maxAgeMs");
  } finally { await r.close(); }
});

for (const fault of ["revision", "epoch", "sequence", "blank", "unit", "evidence", "value", "age",
                      "quality", "challenge", "delayed", "postflight", "digest", "body"]) {
  test("discard the whole group without repeating reads: " + fault, async () => {
    const r = await bench();
    try {
      const read = r.client.propertiesRead.bind(r.client);
      const describe = r.client.devicesDescribe.bind(r.client);
      r.client.propertiesRead = async (...args) => {
        const result = await read(...args);
        const obs = result.observation;
        if (r.trace.length === 3) {
          if (fault === "revision") obs.value = "v2";
          if (fault === "epoch") obs.epoch += "-restart";
          if (fault === "sequence") obs.sequence = 0;
        }
        if (r.trace.length === 1 && fault === "blank") obs.value = " ";
        if (r.trace.length === 2) {
          if (fault === "delayed") await sleep(205);
          if (fault === "unit") obs.unit = "W";
          if (fault === "evidence") obs.evidence = "commanded";
          if (fault === "value") obs.value = "72";
          if (fault === "age") obs.ageMs = null;
          if (fault === "quality") obs.quality = "stale";
          if (fault === "challenge") delete obs.challenge;
        }
        return result;
      };
      r.client.devicesDescribe = async (...args) => {
        const result = await describe(...args);
        if (fault === "body") result.description.name = "changed since digest";
        if (r.trace.length && args[0] === "meter") {
          if (fault === "postflight") await sleep(205);
          if (fault === "digest") result.description.digest = "sha256:" + "0".repeat(64);
        }
        return result;
      };
      await assert.rejects(r.client.readConsistent(r.revision, [r.power], { maxAgeMs: 200 }),
        (e: unknown) => e instanceof BhmsError && e.bhmsCode === "STALE" && e.retry === "never");
      assert.deepEqual(r.trace, ["revision", "power", "revision"].slice(0, r.trace.length));
      if (fault === "body") assert.deepEqual(r.trace, []);
      if (fault === "delayed") assert.deepEqual(r.trace, ["revision", "power"]);
    } finally { await r.close(); }
  });
}

test("admit every member before acquiring the first sample", async () => {
  const r = await bench();
  try {
    const fifo = { ...r.power, property: "fifo" };
    const plans: [SampleRef[], number, string][] = [
      [[], 100, "INVALID_ARGUMENT"], [[r.power], NaN, "INVALID_ARGUMENT"], [[r.power], -1, "INVALID_ARGUMENT"],
      [[r.power, r.revision], 100, "INVALID_ARGUMENT"],
      [[r.power, { ...fifo, digest: "sha256:" + "0".repeat(64) }], 100, "INVALID_ARGUMENT"],
      [[r.power, fifo], 100, "UNSUPPORTED"], [[{ ...r.power, property: "absent" }], 100, "UNSUPPORTED"],
    ];
    for (const [samples, maxAgeMs, code] of plans) {
      await assert.rejects(r.client.readConsistent(r.revision, samples, { maxAgeMs }),
        (e: unknown) => e instanceof BhmsError && e.bhmsCode === code);
    }
    assert.deepEqual(r.trace, []);
  } finally { await r.close(); }
});
