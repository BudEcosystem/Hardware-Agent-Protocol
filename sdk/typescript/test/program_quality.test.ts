import assert from "node:assert/strict";
import { test } from "node:test";
import { AgentBridge, BhmsError, type Program } from "../src/index.js";
import { measurementQuality } from "../src/quality.js";
import { Reading } from "../src/server/context.js";
import { rig } from "./harness.js";

test("measurement quality requires explicit top-level flags", () => {
  for (const [result, expected] of [
    [null, undefined], [42, undefined], [{ data: { valid: true } }, undefined],
    [Object.create({ valid: true }), undefined], [{ quality: null }, "malformed"],
    [{ valid: 1 }, "malformed"], [{ valid: "true" }, "malformed"], [{ quality: [] }, "malformed"],
    [{ valid: false }, "invalid"], [{ quality: "stale", valid: false }, "stale"],
    [{ quality: "unknown" }, "unknown"], [{ quality: "invalid", valid: true }, "conflicting"],
    [{ quality: "valid", valid: false }, "conflicting"], [{ quality: "valid", valid: true }, "valid"],
    [{ valid: true }, "valid"], [{ quality: "valid" }, "valid"],
  ] as const) assert.equal(measurementQuality(result), expected);
});

async function station() {
  const r = await rig();
  const meter = r.server.device("meter");
  const calls: string[] = [];
  meter.property("sample", { unit: "mW", evidence: "simulated", readEffect: "transaction" }, () => {
    calls.push("read");
    return new Reading(10, { quality: "stale" });
  });
  meter.property("position", { unit: "1", evidence: "measured" }, () => 1);
  meter.action("expose", {
    effect: "reversible", idempotency: "relative", maxDurationMs: 1000,
    completionEvidence: "measured", verifiedBy: ["position"],
  }, async ctx => {
    calls.push("expose");
    await ctx.verify("position", v => v === 1);
    return { note: "background ".repeat(40), value: 123456, valid: false };
  });
  meter.action("off", { effect: "none", idempotency: "absolute", maxDurationMs: 1000 },
    () => { calls.push("cleanup"); return {}; });
  return { r, calls };
}

for (const kind of ["read", "invoke"] as const) {
  test("requireQuality stops the loop and keeps cleanup and acquisition history for " + kind, async () => {
    const { r, calls } = await station();
    try {
      const c = r.client;
      const step = kind === "read"
        ? { kind, deviceId: "meter", property: "sample", fresh: true, saveAs: "r", requireQuality: "valid" } as const
        : { kind, deviceId: "meter", action: "expose", arguments: {}, requireQuality: "valid" } as const;
      const recipe = (trial: Program["steps"][number]): Program => ({
        bhmsProgram: "2027-01-15", name: "trial", description: "Measure once.", maxDurationMs: 10000,
        input: { type: "object", properties: {}, additionalProperties: false },
        steps: [{ kind: "repeat", times: 2, steps: [trial] }],
        finally: [{ kind: "invoke", deviceId: "meter", action: "off", arguments: {} }],
      });
      const old = { ...recipe(step), bhmsProgram: "2026-12-15" };
      await assert.rejects(c.programsRun({ program: old, arguments: {} }), (e: unknown) =>
        e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT" && e.field === "program.steps[0].steps[0].requireQuality");
      assert.equal((await c.programsValidate(recipe({ ...step, requireQuality: true as any }))).valid, false);
      assert.deepEqual(calls, []);
      assert.equal((await c.operationsList()).operations.length, 0);
      const program = recipe(step.kind === "invoke" ? { ...step, require: { effect: "verified" } } : step);
      const { info } = await c.programsRegister(program);
      for (const replay of [false, true]) {
        const result = await c.programsRun({ digest: info.digest, arguments: {}, operationKey: "expose", waitMs: 3000 });
        assert.equal(Boolean(result.replayed), replay);
        const op = result.operation;
        assert.equal(op.state, "failed");
        assert.equal(op.error?.bhmsCode, "STALE");
        assert.equal(op.error?.mayHaveActed, true);
        assert.deepEqual(calls, [kind === "read" ? "read" : "expose", "cleanup"]);
        assert.equal(op.effect, kind === "read" ? "none" : "verified");
      }
    } finally { await r.close(); }
  });
}

test("direct and replayed action summaries keep the result and warn about invalid quality", async () => {
  const { r, calls } = await station();
  const bridge = new AgentBridge(r.client);
  try {
    for (const replay of [false, true]) {
      const view = await bridge.callTool("bhms_invoke", {
        device_id: "meter", action: "expose", arguments: {}, operation_key: "expose", wait_ms: 3000,
      });
      assert.ok(!view.isError, JSON.stringify(view.structuredContent));
      const line = view.content[0];
      assert.equal(line.type, "text");
      assert.equal(line.text.includes("replayed"), replay);
      assert.match(line.text, /invalid quality, do not use/);
      assert.ok(line.text.length <= 200 && !line.text.includes("123456"));
      assert.equal((view.structuredContent!.operation as {result:{value:number}}).result.value, 123456);
      assert.deepEqual(calls, ["expose"]);
    }
  } finally { await bridge.close(); await r.close(); }
});

const off = { kind: "invoke", deviceId: "meter", action: "off", arguments: {} } as const;
const samplePlan = (...steps: Program["steps"]): Program => ({
  bhmsProgram: "2027-01-15", name: "trial", description: "Measure twice.", maxDurationMs: 15000,
  input: { type: "object", properties: {}, additionalProperties: false }, steps, finally: [off],
});

for (const [latencyMs, quality, usable] of [
  [700, "valid", false], [null, "valid", false], [0, "stale", false], [0, "valid", true],
] as const) {
  test(`age limits after joining repeated measurements (${latencyMs}, ${quality})`, async () => {
    const { r, calls } = await station();
    try {
      const ref = r.server.device("ref");
      ref.property("reference", { unit: "mW", evidence: "simulated", readEffect: "transaction" }, () => {
        calls.push("sample");
        return new Reading(10, { latencyMs, quality });
      });
      ref.action("use", { effect: "none", idempotency: "absolute", maxDurationMs: 500 },
        () => { calls.push("use"); return {}; });
      const program = samplePlan({ kind: "repeat", times: 2, steps: [
        { kind: "parallel", branches: [
          [{ kind: "read", deviceId: "ref", property: "reference", fresh: true, saveAs: "r" }],
          [{ kind: "waitUntil", deviceId: "meter", property: "position", saveAs: "other", timeoutMs: 500,
            predicate: { op: "eq", left: "${observed.value}", right: 1 } }],
        ] },
        { kind: "invoke", deviceId: "ref", action: "use", arguments: {}, maxSampleAgeMs: { other: 1500, r: 500 } },
      ] });
      for (const replay of [false, true]) {
        const result = await r.client.programsRun({ program, arguments: {}, operationKey: "age", waitMs: 3000 });
        assert.equal(Boolean(result.replayed), replay);
        const op = result.operation;
        if (usable) {
          assert.equal(op.state, "completed");
          assert.deepEqual(calls, ["sample", "use", "sample", "use", "cleanup"]);
        } else {
          assert.equal(op.state, "failed");
          assert.equal(op.error?.bhmsCode, "STALE");
          assert.equal(op.error?.mayHaveActed, true);
          assert.ok(op.error?.field?.endsWith(".maxSampleAgeMs.r"));
          assert.deepEqual(calls, ["sample", "cleanup"]);
        }
      }
    } finally { await r.close(); }
  });
}

test("sample age requires a scoped observation before starting work", async () => {
  const { r, calls } = await station();
  try {
    const take = { kind: "read", deviceId: "meter", property: "position", saveAs: "r" } as const;
    const apply = { ...off, maxSampleAgeMs: { r: 500 } };
    for (const program of [
      { ...samplePlan(take, apply), bhmsProgram: "2026-12-15" },
      samplePlan(off, apply, take),
      samplePlan(off, { ...off, saveAs: "r" }, apply),
      samplePlan(off, { kind: "let", expr: { quality: "valid", ageMs: 0 }, saveAs: "r" }, apply),
      samplePlan(off, { kind: "parallel", branches: [[take], [apply]] }),
      ...[{}, { r: true }, { r: 0 }, { r: 86400001 }, { "r.value": 1 }, { r: "${r}" }].map(bad =>
        samplePlan(off, take, { ...off, maxSampleAgeMs: bad as Record<string, number> })),
    ]) {
      assert.equal((await r.client.programsValidate(program)).valid, false);
      await assert.rejects(r.client.programsRun({ program, arguments: {} }), { bhmsCode: "INVALID_ARGUMENT" });
    }
    assert.deepEqual(calls, []);
    assert.equal((await r.client.operationsList()).operations.length, 0);
  } finally { await r.close(); }
});
