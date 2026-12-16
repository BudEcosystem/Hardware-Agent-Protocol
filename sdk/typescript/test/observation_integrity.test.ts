import assert from "node:assert/strict";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { Client, DeviceServer, memoryPair } from "../src/index.js";
import { Gateway, clientUpstream } from "../src/gateway/index.js";
import { gatewayPolicy } from "../src/server/authority.js";
import { BhmsError } from "../src/errors.js";
import { Reading } from "../src/server/context.js";
import { rig } from "./harness.js";

for (const fault of ["negative", "error"]) {
  test(`a second async verification must also confirm (${fault})`, async () => {
    const r = await rig();
    try {
      const dev = r.server.device("stage", { resources: ["stage/axis"] });
      dev.property("encoder", { unit: "mm", evidence: "measured" }, () => 2);
      dev.action("align", { effect: "reversible", idempotency: "absolute", maxDurationMs: 2000,
        completionEvidence: "measured", verifiedBy: ["encoder"] }, async ctx => {
          await ctx.verify("encoder", v => Number(v) > 0);
          await ctx.verify("encoder", async v => {
            if (fault === "error") throw new Error("missing calibration");
            return v === 4;
          }).catch(() => undefined);
          return {};
        });
      const { operation } = await r.client.actionsInvoke("stage", "align", {}, { waitMs: 2000, require: { effect: "verified" } });
      assert.equal(operation.state, "failed");
      assert.equal(operation.effect, "unverified");
      assert.equal(operation.error?.bhmsCode, "UNVERIFIED");
    } finally { await r.close(); }
  });
}

test("a late or failed challenged transaction cannot be safely repeated", async () => {
  const r = await rig();
  try {
    let count = 0;
    r.server.device("meter").property("fifo", { unit: "1", evidence: "simulated", readEffect: "transaction" }, () => {
      if (++count === 1) throw new Error("lost response");
      return new Reading(2, { latencyMs: 3000 });
    });
    for (const challenge of ["first", "next"]) {
      await assert.rejects(r.client.propertiesRead("meter", "fifo", { challenge, maxAgeMs: 500 }),
        { bhmsCode: "STALE", mayHaveActed: true, retry: "never" });
    }
    assert.equal(count, 2);
  } finally { await r.close(); }
});

test("a mismatching echo in either a single read or a batch invalidates the response", async () => {
  const r = await rig();
  try {
    const dev = r.server.device("meter");
    let acquired = 0;
    for (const name of ["left", "right"]) {
      dev.property(name, { unit: "1", evidence: "simulated", readEffect: "transaction" }, () => ++acquired);
    }
    const original = r.server.observations.read.bind(r.server.observations);
    r.server.observations.read = async (device, name, opts) => {
      const obs = await original(device, name, opts);
      if (name === "right") obs.challenge = "previous";
      return obs;
    };
    const expected = { bhmsCode: "STALE", field: "challenge", mayHaveActed: true, retry: "never" };
    await assert.rejects(r.client.propertiesRead("meter", "right", { challenge: "new" }), expected);
    await assert.rejects(r.client.propertiesReadBatch("meter", ["left", "right"], { challenge: "next" }), expected);
    assert.equal(acquired, 3);
  } finally { await r.close(); }
});

for (const populated of [true, false]) {
  test(`a push-only source cannot answer a challenge (populated=${populated})`, async () => {
    const r = await rig();
    try {
      const meter = r.server.device("meter");
      meter.property("pulse", { unit: "1", evidence: "simulated" });
      if (populated) await meter.publish("pulse", 3);
      for (const opts of [{ challenge: "n-1" }, { fresh: true }, { maxAgeMs: 1000, challenge: "n-2" }]) {
        await assert.rejects(r.client.propertiesRead("meter", "pulse", opts),
          (e: unknown) => e instanceof BhmsError && e.bhmsCode === "STALE" && e.field === "fresh");
      }
      const plain = (await r.client.propertiesRead("meter", "pulse")).observation;
      assert.equal(plain.challenge, undefined);
      assert.equal(plain.value, populated ? 3 : null);
    } finally { await r.close(); }
  });
}

test("a retained sample does not replay another reader's challenge", async () => {
  const r = await rig();
  try {
    let reads = 0;
    r.server.device("meter").property("pulse", { unit: "1", evidence: "simulated", readEffect: "transaction" }, () => ++reads);
    const first = (await r.client.propertiesRead("meter", "pulse", { challenge: "n-1" })).observation;
    const retained = (await r.client.propertiesRead("meter", "pulse")).observation;
    assert.equal(first.challenge, "n-1");
    assert.equal(retained.challenge, undefined);
    assert.equal(first.sequence, retained.sequence);
    assert.equal(reads, 1);
  } finally { await r.close(); }
});

for (const newer of [true, false]) {
  test(`a late pre-move acquisition cannot restore the old position (newer=${newer})`, async () => {
    const r = await rig();
    let resume!: () => void;
    const gate = new Promise<void>((resolve) => { resume = resolve; });
    try {
      const stage = r.server.device("stage", { resources: ["stage/axis"] });
      let position = 1;
      let begin!: () => void;
      const started = new Promise<void>((resolve) => { begin = resolve; });
      stage.property("encoder", { unit: "mm", evidence: "simulated", timeoutMs: 5000 }, async () => {
        const captured = position;
        if (captured === 1) { begin(); await gate; }
        return captured;
      });
      stage.action("move", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000 }, async () => {
        position = 2;
        return {};
      });
      const old = r.client.propertiesRead("stage", "encoder", { fresh: true });
      await started;
      const moved = await r.client.actionsInvoke("stage", "move", {}, { waitMs: 1000 });
      assert.equal(moved.operation.state, "completed");
      if (newer) assert.equal((await r.client.propertiesRead("stage", "encoder", { fresh: true })).observation.value, 2);
      resume();
      await assert.rejects(old, (e: unknown) => e instanceof BhmsError && e.bhmsCode === "STALE");
      assert.equal((await r.client.propertiesRead("stage", "encoder")).observation.value, 2);
    } finally { resume(); await r.close(); }
  });
}

test("unbounded latency never gives an old source a new acquisition time", async () => {
  const r = await rig();
  try {
    const dev = r.server.device("sensor");
    dev.property("cloud", { unit: "1", evidence: "reported" }, () => new Reading(2, { latencyMs: null }));
    dev.property("feed", { unit: "1", evidence: "reported", validityMs: 3000 });
    for (const latencyMs of [null, -20, NaN, Infinity]) {
      const sample = await dev.publish("feed", 3, { latencyMs });
      assert.equal(sample.quality, "stale");
      for (const prop of ["cloud", "feed"]) {
        const obs = (await r.client.propertiesRead("sensor", prop)).observation;
        assert.equal(obs.ageMs, null);
        assert.equal(obs.acquiredAt, null);
        await assert.rejects(r.client.propertiesRead("sensor", prop, { maxAgeMs: 60000 }),
          { bhmsCode: "STALE", field: "maxAgeMs" });
      }
    }
  } finally { await r.close(); }
});


test("batch age and validity include waiting for subsequent members", async () => {
  const r = await rig();
  try {
    let samples = 0;
    const meter = r.server.device("meter");
    meter.property("pulse", { unit: "1", evidence: "simulated", readEffect: "transaction", validityMs: 300 },
      () => new Reading(++samples, { latencyMs: 250 }));
    meter.property("second", { unit: "1", evidence: "simulated" }, async () => { await sleep(110); return 2; });
    const batch = await r.client.propertiesReadBatch("meter", ["pulse", "second"], { challenge: "pair" });
    const first = batch.observations!.pulse;
    assert.ok(first.ageMs! >= 350);
    assert.equal(first.quality, "stale");
    assert.equal(first.challenge, "pair");
    const late = await r.client.propertiesReadBatch("meter", ["pulse", "pulse", "second"],
      { challenge: "again", maxAgeMs: 300 });
    assert.equal(late.observations?.pulse, undefined);
    assert.equal(late.observations?.second.value, 2);
    assert.equal(late.errors?.pulse.bhmsCode, "STALE");
    assert.equal(late.errors?.pulse.field, "maxAgeMs");
    assert.equal(late.errors?.pulse.bound, 300);
    assert.equal(late.errors?.pulse.mayHaveActed, true);
    assert.equal(late.errors?.pulse.retry, "never");
    assert.equal(samples, 2);
  } finally { await r.close(); }
});

for (const batch of [false, true]) {
  test(`gateway age includes transit and batch waits without repeating transactions (batch=${batch})`, async () => {
    const srv = new DeviceServer("upstream", { store: "memory", policy: gatewayPolicy });
    const meter = srv.device("meter");
    const gw = new Gateway();
    let samples = 0;
    meter.property("fifo", { unit: "1", evidence: "simulated", readEffect: "transaction" },
      () => new Reading(++samples, { latencyMs: batch ? 250 : 0 }));
    meter.property("second", { unit: "1", evidence: "simulated" }, () => 2);
    await srv.start();
    const [local, peer] = memoryPair();
    srv.serve(peer);
    const up = clientUpstream(await Client.fromTransport(local));
    const call = up.call;
    up.call = async (method, params, opts) => {
      const out = await call(method, params, opts);
      if (method === "properties/read" && (!batch || params?.property === "second")) await sleep(110);
      return out;
    };
    try {
      await gw.mount("lab", up);
      const [front, back] = memoryPair();
      gw.serve(back);
      const client = await Client.fromTransport(front, { strict: true });
      try {
        if (batch) {
          const pair = await client.propertiesReadBatch("lab/meter", ["fifo", "second"], { maxAgeMs: 300, challenge: "pair" });
          assert.equal(pair.observations?.fifo, undefined);
          assert.equal(pair.observations?.second.value, 2);
          assert.equal(pair.errors?.fifo.bhmsCode, "STALE");
          assert.equal(pair.errors?.fifo.mayHaveActed, true);
          assert.equal(pair.errors?.fifo.retry, "never");
        } else {
          await assert.rejects(client.propertiesRead("lab/meter", "fifo", { challenge: "one", maxAgeMs: 60 }),
            { bhmsCode: "STALE", field: "maxAgeMs", bound: 60, mayHaveActed: true, retry: "never" });
        }
        const sample = (await client.propertiesRead("lab/meter", "fifo")).observation;
        assert.equal(sample.value, 1);
        assert.ok(sample.ageMs! >= (batch ? 350 : 100));
        assert.equal(sample.challenge, undefined);
        assert.equal(samples, 1);
        const current = await client.propertiesRead("lab/meter", "second", { challenge: "two" });
        assert.ok(current.observation.ageMs! >= 100);
        await assert.rejects(client.propertiesRead("lab/meter", "second", { challenge: "three", maxAgeMs: 60 }),
          { bhmsCode: "STALE", mayHaveActed: false });
      } finally { await client.close(); }
    } finally { await gw.close(); await srv.close(); }
  });
}

for (const latencyMs of [null, 30_000]) {
  for (const newer of [false, true]) {
    test(`delayed push cannot restore a pre-move position (latency=${latencyMs}, newer=${newer})`, async () => {
      const r = await rig();
      try {
        const stage = r.server.device("stage");
        const reads: string[] = [];
        stage.property("encoder", { unit: "mm", evidence: "simulated" }, () => { reads.push("read"); return 2; });
        stage.property("counter", { unit: "1", evidence: "simulated", readEffect: "transaction" },
          () => { reads.push("consumed"); return 7; });
        stage.action("move", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000 }, () => ({}));
        const moved = await r.client.actionsInvoke("stage", "move", {}, { waitMs: 1000 });
        assert.equal(moved.operation.state, "completed");
        if (newer) assert.equal((await r.client.propertiesRead("stage", "encoder", { fresh: true })).observation.value, 2);
        await stage.publish("encoder", 1, { latencyMs });
        assert.equal((await r.client.propertiesRead("stage", "encoder")).observation.value, 2);
        await stage.publish("encoder", 3);
        assert.equal((await r.client.propertiesRead("stage", "encoder")).observation.value, 3);
        await stage.publish("counter", 6, { latencyMs });
        assert.equal((await r.client.propertiesRead("stage", "counter")).observation.value, 6);
        assert.deepEqual(reads, ["read"]);
      } finally { await r.close(); }
    });
  }
}
