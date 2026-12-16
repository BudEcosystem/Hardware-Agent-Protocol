// Simulated station only. Credentials arrive on a private pipe.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { BhmsError, Client } from "../../../sdk/typescript/dist/src/index.js";

const { url, token, name, late } = JSON.parse(readFileSync(0, "utf8"));
assert.match(url, /^ws:\/\/127\.0\.0\.1:\d+$/);
const client = await Client.connect(url, { token, strict: true });
try {
  const { devices } = await client.devicesSearch(name + " splitter", { tag: name });
  function ref(role, property) {
    const matches = devices.filter(d => d.tags.includes(name) && d.capabilities.includes("lab.splitter." + role));
    assert.equal(matches.length, 1);
    const { deviceId, digest } = matches[0];
    return { deviceId, digest, property };
  }
  const samples = [ref("switch", "selected_port"), ref("input", "input_power"), ref("output", "left"), ref("output", "right")];
  const group = await client.readConsistent(ref("switch", "revision"), samples, { maxAgeMs: late ? 250 : 1000, timeoutMs: 2000 });
  if (late) await sleep(300);
  const readings = group.atUse();
  const obs = [group.before, ...group.observations, group.after];
  assert.ok(obs.every(o => o.challenge));
  assert.equal(new Set(obs.map(o => o.challenge)).size, obs.length);
  console.log(JSON.stringify({
    revision: group.before.value, sequence: [group.before.sequence, group.after.sequence],
    sameEpoch: group.before.epoch === group.after.epoch, challenges: obs.length,
    ages: obs.map(o => o.ageMs), usedAges: readings.map(o => o.ageMs),
    values: Object.fromEntries(samples.map(({property}, i) => [property, readings[i].value])),
    units: Object.fromEntries(samples.map(({property}, i) => [property, readings[i].unit ?? null])),
  }));
} catch (e) {
  if (!(e instanceof BhmsError)) throw e;
  console.log(JSON.stringify({ error: e.bhmsCode, field: e.field, retry: e.retry }));
} finally {
  await client.close();
}
