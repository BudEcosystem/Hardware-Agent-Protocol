// programs/*: the shared conformance vectors (spec/bhms/conformance/vectors/programs.json) plus execution semantics.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { BhmsError } from "../src/errors.js";
import { Client } from "../src/client.js";
import { digest } from "../src/canonical.js";
import { Principal } from "../src/server/authority.js";
import { DeviceServer } from "../src/server/server.js";
import { memoryPair } from "../src/transport/memory.js";
import type { Operation, Program } from "../src/generated/types.js";
import { counters, inject, key, rig } from "./harness.js";
import { REPO_ROOT } from "./paths.js";
import { sleep, tsDevicePath } from "./helpers.js";

interface Vectors {
  invalid: Array<{ name: string; program: unknown; arguments: Record<string, unknown>; expect: { codes: string[]; field?: string; bound?: unknown } }>;
  valid: Record<string, unknown>;
}
const vectors = JSON.parse(readFileSync(join(REPO_ROOT, "spec/bhms/conformance/vectors/programs.json"), "utf8")) as Vectors;
const prog = (template: unknown): Program => JSON.parse(JSON.stringify(template).replaceAll("{{axis}}", "axis-1")) as Program;
const code = (c: string, extra?: (e: BhmsError) => boolean) => (e: unknown): boolean => e instanceof BhmsError && e.bhmsCode === c && (extra ? extra(e) : true);

async function settle(c: Client, id: string, ms = 10_000): Promise<Operation> {
  return (await c.operationsWait(id, ms)).operation;
}

test("every invalid program vector is refused before any step, with the program path, creating no operation", async () => {
  const r = await rig();
  try {
    const before = (await counters(r.client)).counter;
    for (const v of vectors.invalid) {
      let err: unknown;
      try {
        await r.client.programsRun({ program: prog(v.program), arguments: v.arguments });
      } catch (e) { err = e; }
      assert.ok(err instanceof BhmsError, `${v.name}: expected a refusal`);
      assert.ok(v.expect.codes.includes(err.bhmsCode), `${v.name}: ${err.bhmsCode} not in ${v.expect.codes}`);
      assert.equal(err.mayHaveActed, false, v.name);
      const field = err.field ?? "";
      if (v.expect.field) assert.ok(field === v.expect.field || field.startsWith(v.expect.field) || (v.expect.field.startsWith(field) && field.startsWith("program")), `${v.name}: field ${field}, wanted ${v.expect.field}`);
      if (v.expect.bound !== undefined) assert.deepEqual(err.bound, v.expect.bound, v.name);
    }
    assert.equal((await r.client.operationsList()).operations.length, 0);
    assert.equal((await counters(r.client)).counter, before);
  } finally { await r.close(); }
});

test("ordered program: derived-key children in order, step history, progress, digest and effect", async () => {
  const r = await rig();
  try {
    const program = prog(vectors.valid.ordered);
    const started = (await r.client.programsRun({ program, arguments: {}, waitMs: 5000 })).operation;
    const op = started.state === "completed" ? started : await settle(r.client, started.operationId);
    assert.equal(op.state, "completed");
    assert.equal(op.kind, "program");
    assert.equal(op.programDigest, digest(program));
    assert.equal(op.effect, "unverified");
    const full = (await r.client.operationsGet(op.operationId)).operation;
    assert.deepEqual((full.history ?? []).filter((h) => h.kind === "step").map((h) => h.stepIndex), [0, 1, 2, 3]);
    assert.deepEqual(full.progress, { stepsCompleted: 4, stepsTotal: 4 });
    const kids = (await r.client.operationsList({ parentOperationId: op.operationId })).operations.sort((a, b) => (a.createdAt < b.createdAt ? -1 : 1));
    assert.equal(kids.length, 2);
    kids.forEach((k, i) => {
      assert.equal(k.keyOrigin, "derived");
      assert.equal(k.parentOperationId, op.operationId);
      assert.equal(k.operationKey, "d-" + createHash("sha256").update(`${op.operationId}/${i * 2}`).digest("hex").slice(0, 40));
      assert.equal(k.state, "completed");
    });
    const none = (await r.client.programsRun({ program: prog(vectors.valid.no_effect), arguments: {}, waitMs: 3000 })).operation;
    assert.equal(none.effect, "none");
    assert.deepEqual(none.result, {});
  } finally { await r.close(); }
});

test("repeat, references, saveAs and output: scopes, selectors, literal escape and evaluated result", async () => {
  const r = await rig();
  try {
    const program: Program = {
      bhmsProgram: "2026-11-13", name: "scan", description: "move in steps and read back",
      input: { type: "object", additionalProperties: false, required: ["start", "n"], properties: { start: { type: "number", "x-bhms-unit": "mm", minimum: 0, maximum: 100 }, n: { type: "integer", "x-bhms-unit": "1", minimum: 1, maximum: 3 } } },
      maxDurationMs: 60000,
      steps: [
        { kind: "repeat", times: "${n}", as: "i", steps: [
          { kind: "invoke", deviceId: "axis-1", action: "pulse", arguments: { count: 1 }, saveAs: "p" },
          { kind: "assert", predicate: { op: "ge", left: "${p.pulses}", right: 1 }, message: "pulses must count up" },
        ] },
        { kind: "invoke", deviceId: "axis-1", action: "move_to", arguments: { position: "${start}" }, saveAs: "m" },
        { kind: "read", deviceId: "axis-1", property: "position", fresh: true, saveAs: "obs" },
      ],
      output: { last: "${p.pulses}", at: "${obs.value}", moved: "${m.position}", literal: "$${keep}" },
    } as unknown as Program;
    const info = (await r.client.programsRegister(program)).info;
    assert.equal(info.maxExecutedSteps, 8);
    assert.equal(info.worstCaseDurationMs, 3 * (1000 + 0) + 5000 + 1000);
    assert.deepEqual(info.devices, ["axis-1"]);
    const op = (await r.client.programsRun({ digest: info.digest, arguments: { start: 12.5, n: 3 }, waitMs: 5000 })).operation;
    assert.equal(op.state, "completed", JSON.stringify(op.error));
    assert.deepEqual(op.result, { last: 3, at: 12.5, moved: 12.5, literal: "${keep}" });
    assert.deepEqual(op.progress, { stepsCompleted: 8, stepsTotal: 8 });
    await assert.rejects(r.client.programsRun({ digest: info.digest, arguments: { start: 12.5, n: 4 } }), code("OUT_OF_RANGE", (e) => e.field === "arguments.n"));
  } finally { await r.close(); }
});

test("a failing step stops the program: DEVICE_FAULT with mayHaveActed, earlier effects stay, no later step", async () => {
  const r = await rig();
  try {
    const before = (await counters(r.client)).counter;
    const op = (await r.client.programsRun({ program: prog(vectors.valid.failing), arguments: {}, waitMs: 5000 })).operation;
    assert.equal(op.state, "failed");
    assert.equal(op.error?.bhmsCode, "DEVICE_FAULT");
    assert.equal(op.error?.mayHaveActed, true);
    const full = (await r.client.operationsGet(op.operationId)).operation;
    assert.deepEqual((full.history ?? []).filter((h) => h.kind === "step").map((h) => h.stepIndex), [0, 1]);
    assert.equal(full.progress?.stepsCompleted, 1);
    assert.equal((await counters(r.client)).counter, before + 2);
  } finally { await r.close(); }
});

test("assert false is STALE with the message as hint; waitUntil ignores invalid samples and times out", async () => {
  const r = await rig();
  try {
    const a = (await r.client.programsRun({ program: prog(vectors.valid.assert_false), arguments: {}, waitMs: 3000 })).operation;
    assert.equal(a.state, "failed");
    assert.equal(a.error?.bhmsCode, "STALE");
    assert.match(a.error!.hint, /conformance assert message/);
    await inject(r.client, "sensor_invalid");
    const w = (await r.client.programsRun({ program: prog(vectors.valid.wait_until_invalid), arguments: {}, waitMs: 5000 })).operation;
    assert.equal(w.state, "failed");
    assert.equal(w.error?.bhmsCode, "DEADLINE_EXCEEDED");
    await inject(r.client, "none");
    const ok = (await r.client.programsRun({ program: prog(vectors.valid.wait_until_invalid), arguments: {}, waitMs: 5000 })).operation;
    assert.equal(ok.state, "completed", "with a valid sensor the predicate holds");
  } finally { await r.close(); }
});

test("operations/cancel and stop end a running program and cancel its running child; no later step starts", async () => {
  const r = await rig();
  try {
    const before = (await counters(r.client)).counter;
    const op = (await r.client.programsRun({ program: prog(vectors.valid.long), arguments: {} })).operation;
    let kids: Operation[] = [];
    for (let i = 0; i < 100 && kids.length === 0; i++) { kids = (await r.client.operationsList({ parentOperationId: op.operationId })).operations; await sleep(20); }
    assert.ok(kids.length > 0);
    await r.client.operationsCancel(op.operationId, { reason: "test" });
    assert.equal((await settle(r.client, op.operationId, 8000)).state, "canceled");
    assert.equal((await settle(r.client, kids[0].operationId, 8000)).state, "canceled");
    assert.equal((await counters(r.client)).counter, before + 1);

    const second = (await r.client.programsRun({ program: prog(vectors.valid.long), arguments: {} })).operation;
    for (let i = 0; i < 100; i++) { if ((await r.client.operationsList({ parentOperationId: second.operationId })).operations.length > 0) break; await sleep(20); }
    const stop = await r.client.stop("stop the program", { deviceIds: ["axis-1"] });
    assert.equal(stop.stops[0].outcome, "confirmed");
    const done = await settle(r.client, second.operationId, 8000);
    assert.equal(done.state, "canceled");
    assert.ok((await r.client.operationsGet(second.operationId)).operation.history?.some((h) => h.kind === "stop"));
  } finally { await r.close(); }
});

test("maxDurationMs is enforced at run time: no further step starts and the program fails DEADLINE_EXCEEDED", async () => {
  const r = await rig();
  try {
    const program = { ...prog(vectors.valid.no_effect), name: "slowprog", maxDurationMs: 150, steps: [{ kind: "sleep", durationMs: 100 }, { kind: "sleep", durationMs: 40 }, { kind: "invoke", deviceId: "axis-1", action: "pulse", arguments: { count: 1 } }] } as unknown as Program;
    await assert.rejects(r.client.programsRun({ program, arguments: {} }), code("OUT_OF_RANGE", (e) => e.field === "program.maxDurationMs" && e.bound === 1140));
    const ok = { ...program, maxDurationMs: 1140 } as unknown as Program;
    const op = (await r.client.programsRun({ program: ok, arguments: {}, deadlineMs: 120, waitMs: 3000 })).operation;
    assert.equal(op.state, "failed");
    assert.equal(op.error?.bhmsCode, "DEADLINE_EXCEEDED");
    assert.equal((await counters(r.client)).counter, 0, "the effectful step never started");
  } finally { await r.close(); }
});

test("registry: content-addressed, idempotent, immutable; digest and inline runs share one intent; authority is re-checked", async () => {
  const r = await rig();
  try {
    const program = { ...prog(vectors.valid.no_effect), name: "reg_one" } as Program;
    const info = (await r.client.programsRegister(program)).info;
    assert.equal(info.digest, digest(program));
    assert.deepEqual((await r.client.programsRegister(program)).info, info);
    const got = await r.client.programsGet(info.digest);
    assert.deepEqual(got.program, program);
    assert.ok((await r.client.programsList({ limit: 10 })).programs.some((p) => p.digest === info.digest));
    await assert.rejects(r.client.programsGet("sha256:" + "ab".repeat(32)), code("INVALID_ARGUMENT", (e) => e.field === "digest"));
    await assert.rejects(r.client.programsRun({ digest: "sha256:" + "ab".repeat(32), arguments: {} }), code("INVALID_ARGUMENT", (e) => e.field === "digest"));
    const k = key("prog");
    const inline = await r.client.programsRun({ program, arguments: {}, operationKey: k, waitMs: 2000 });
    const byDigest = await r.client.programsRun({ digest: info.digest, arguments: {}, operationKey: k, waitMs: 2000 });
    assert.equal(byDigest.replayed, true);
    assert.equal(byDigest.operation.operationId, inline.operation.operationId);
    const reader = await r.connect({ principal: "reader", scopes: ["read"] });
    await assert.rejects(reader.programsRun({ digest: info.digest, arguments: {} }), code("UNAUTHORIZED", (e) => e.hint.includes("programs:run")));
    await assert.rejects(reader.programsRegister(program), code("UNAUTHORIZED"));
    const runner = await r.connect({ principal: "runner", scopes: ["read", "programs:run"] });
    const effectful = { ...prog(vectors.valid.ordered), name: "needs_scope" } as Program;
    await assert.rejects(runner.programsRun({ program: effectful, arguments: {} }), code("UNAUTHORIZED", (e) => e.hint.includes("invoke:axis-1/pulse") && (e.field ?? "").startsWith("program.steps[0]")));
  } finally { await r.close(); }
});

test("a program that needs a lease requires one covering its steps (BHMS-PRG-006)", async () => {
  const r = await rig();
  try {
    const program = { ...prog(vectors.valid.no_effect), name: "clamper", steps: [{ kind: "invoke", deviceId: "axis-1", action: "clamp", arguments: { force: 10 } }] } as unknown as Program;
    await assert.rejects(r.client.programsRun({ program, arguments: {} }), code("LEASE_REQUIRED", (e) => JSON.stringify(e.bound) === '["axis-1/clamp"]'));
    const { lease } = await r.client.leasesAcquire(["axis-1/clamp"], 5000);
    const op = (await r.client.programsRun({ program, arguments: {}, leaseId: lease.leaseId, waitMs: 3000 })).operation;
    assert.equal(op.state, "completed");
    assert.equal(op.leaseId, lease.leaseId);
    const child = (await r.client.operationsList({ parentOperationId: op.operationId })).operations[0];
    assert.equal(child.leaseId, lease.leaseId);
  } finally { await r.close(); }
});

test("verified children carry their measured evidence up to the program (BHMS-PRG-016, BHMS-OPS-006)", async () => {
  const r = await rig();
  try {
    const program = { ...prog(vectors.valid.no_effect), name: "movers", steps: [{ kind: "invoke", deviceId: "axis-1", action: "move_to", arguments: { position: 10 } }, { kind: "invoke", deviceId: "axis-1", action: "move_to", arguments: { position: 20 } }] } as unknown as Program;
    const op = (await r.client.programsRun({ program, arguments: {}, waitMs: 5000 })).operation;
    assert.equal(op.state, "completed");
    assert.equal(op.effect, "verified");
    assert.deepEqual(Object.keys(op.evidence!.observations!).sort(), ["s1_position", "s2_position"]);
  } finally { await r.close(); }
});

test("programs are never resumed: kill -9 between steps => failed INTERNAL 'server restarted', no step runs after restart", async () => {
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-ts-prog-"));
  try {
    const child = spawn(process.execPath, [tsDevicePath(), "--state-dir", stateDir], { stdio: ["pipe", "pipe", "inherit"] });
    const lines: string[] = [];
    child.stdout.on("data", (d: Buffer) => lines.push(...d.toString().split("\n").filter(Boolean)));
    const meta = { "bhms/protocolVersion": "2026-11-13" };
    const send = (id: number, method: string, params: object): void => { child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params: { _meta: meta, ...params } }) + "\n"); };
    send(1, "programs/run", { program: prog(vectors.valid.interrupted), arguments: {} });
    for (let i = 0; i < 100 && lines.length < 1; i++) await sleep(20);
    const opId = (JSON.parse(lines[0]) as { result: { operation: { operationId: string } } }).result.operation.operationId;
    let progressed = false;
    for (let i = 0; i < 100 && !progressed; i++) {
      send(100 + i, "operations/get", { operationId: opId });
      await sleep(30);
      progressed = lines.some((l) => (JSON.parse(l) as { result?: { operation?: { progress?: { stepsCompleted: number } } } }).result?.operation?.progress?.stepsCompleted === 1);
    }
    assert.ok(progressed, "the first step completed");
    child.kill("SIGKILL");
    await new Promise((r) => child.once("exit", r));

    const srv = new DeviceServer("conformance-device", { stateDir, log: () => undefined });
    const dev = srv.device("axis-1", { resources: ["axis-1/motion"] });
    dev.action("pulse", { effect: "reversible", idempotency: "relative", maxDurationMs: 1000, input: { count: { type: "integer", "x-bhms-unit": "1" } } }, async () => ({}));
    await srv.start();
    const [c, s] = memoryPair({ serverPeer: { principal: "stdio" } });
    srv.serve(s);
    const client = await Client.fromTransport(c, { strict: true });
    try {
      const op = (await client.operationsGet(opId)).operation;
      assert.equal(op.state, "failed");
      assert.equal(op.error?.bhmsCode, "INTERNAL");
      assert.match(op.error!.message, /server restarted/);
      assert.equal(op.error?.mayHaveActed, true);
      assert.match(op.error!.hint, /stepIndex 0/);
      await sleep(300);
      assert.equal((await client.operationsList({ parentOperationId: opId })).operations.length, 1, "no step ran after the restart");
      assert.equal((await client.operationsGet(opId)).operation.state, "failed");
    } finally { await client.close(); await srv.close(200); }
  } finally { rmSync(stateDir, { recursive: true, force: true }); }
});

test("PRG-023: exact program grants authorize reviewed steps only, never direct calls or a changed program", async () => {
  const r = await rig();
  try {
    const program = prog(vectors.valid.ordered);
    const grant = `programs:run:${digest(program)}`;
    const client = await r.connect({ principal: "reviewed", scopes: ["read", grant] });
    const checked = await client.programsValidate(program, { arguments: {} });
    assert.equal(checked.valid, true);
    assert.equal(checked.digest, digest(program));
    assert.equal((await client.programsValidate({ ...program, name: "different" })).valid, false);
    assert.equal((await client.programsValidate(program, { arguments: { unexpected: 1 } })).valid, false);
    assert.deepEqual(client.discovered!.principal?.scopes, ["read", grant], "v0.2 discovery includes program grants");
    await assert.rejects(client.actionsInvoke("axis-1", "pulse", { count: 1 }), code("UNAUTHORIZED"));
    const ran = (await client.programsRun({ program, arguments: {}, waitMs: 5000 })).operation;
    assert.equal(ran.state, "completed", JSON.stringify(ran.error));
    await assert.rejects(client.actionsInvoke("axis-1", "pulse", { count: 1 }), code("UNAUTHORIZED"));
    await assert.rejects(client.programsRun({ program: { ...program, name: "different" }, arguments: {} }), code("UNAUTHORIZED"));
    await assert.rejects(client.programsRegister(program), code("UNAUTHORIZED"));
    const info = (await r.client.programsRegister(program)).info;
    assert.equal((await client.programsRun({ digest: info.digest, arguments: {}, waitMs: 5000 })).operation.state, "completed");
    const broad = await r.connect({ principal: "broad", scopes: ["read", "programs:run"] });
    await assert.rejects(broad.programsRun({ program, arguments: {} }), code("UNAUTHORIZED"));
  } finally { await r.close(); }
});


test("PRG-023: nested hazardous steps and transaction reads retain leases and policy bounds", async () => {
  const r = await rig({ policy: (peer) => new Principal(peer.principal, peer.scopes ?? [],
    peer.principal === "bounded" ? { "pump-1/dispense": { volume: { maximum: 100 } } } : {}) });
  const make = (steps: unknown[]): Program => ({
    bhmsProgram: "2026-11-13", name: "reviewed_steps", description: "reviewed finite steps",
    input: { type: "object", properties: {}, additionalProperties: false }, maxDurationMs: 120_000, steps,
  }) as Program;
  try {
    let calls = 0;
    r.server.devices.get("axis-1")!.action("hazard", { effect: "hazardous", idempotency: "relative",
      requiresLease: true, resources: ["axis-1/motion"], maxDurationMs: 1000 }, () => { calls++; return {}; });
    const reviewed = make([{ kind: "repeat", times: 2, steps: [
      { kind: "invoke", deviceId: "axis-1", action: "hazard", arguments: {} },
      { kind: "read", deviceId: "axis-1", property: "fifo", fresh: true, maxAgeMs: 1000, timeoutMs: 1000, saveAs: "reading" },
    ] }]);
    const client = await r.connect({ principal: "reviewed", scopes: ["read", "lease", `programs:run:${digest(reviewed)}`] });
    await assert.rejects(client.programsRun({ program: reviewed, arguments: {} }), code("LEASE_REQUIRED"));
    const lease = (await client.leasesAcquire(["axis-1/motion"], 30_000)).lease;
    await assert.rejects(client.propertiesRead("axis-1", "fifo", { fresh: true }), code("UNAUTHORIZED"));
    const ran = (await client.programsRun({ program: reviewed, arguments: {}, leaseId: lease.leaseId, waitMs: 5000 })).operation;
    assert.equal(ran.state, "completed", JSON.stringify(ran.error));
    assert.equal(calls, 2);
    assert.equal((await counters(r.client)).fifo_reads, 2);
    await assert.rejects(client.actionsInvoke("axis-1", "hazard", {}, { leaseId: lease.leaseId }), code("UNAUTHORIZED"));
    const dose = make([{ kind: "invoke", deviceId: "pump-1", action: "dispense", arguments: { volume: 200 } }]);
    const bounded = await r.connect({ principal: "bounded", scopes: ["read", `programs:run:${digest(dose)}`] });
    await assert.rejects(bounded.programsRun({ program: dose, arguments: {} }), code("OUT_OF_RANGE"));
    const referenced = { ...dose, input: { type: "object", additionalProperties: false,
      properties: { dose: { type: "number", minimum: 1, maximum: 200, "x-bhms-unit": "uL" } }, required: ["dose"] },
      steps: [{ kind: "invoke", deviceId: "pump-1", action: "dispense", arguments: { volume: "${dose}" } }],
    } as Program;
    const boundedInput = await r.connect({ principal: "bounded", scopes: ["read", `programs:run:${digest(referenced)}`] });
    await assert.rejects(boundedInput.programsRun({ program: referenced, arguments: { dose: 1 } }), code("OUT_OF_RANGE"));
    assert.equal((await bounded.operationsList()).operations.length, 0, "invalid programs create no operation");
  } finally { await r.close(); }
});

test("a verified step is preserved by registration, replay and the child intent", async () => {
  const r = await rig();
  try {
    const c = r.client;
    const program = prog(vectors.valid.verified_position);
    const info = (await c.programsRegister(program)).info;
    assert.equal(info.digest, digest(program));
    assert.equal((await c.programsValidate(program)).valid, true);
    const before = (await counters(c)).counter;
    const success = (await c.programsRun({ digest: info.digest, arguments: {}, waitMs: 5000 })).operation;
    assert.equal(success.state, "completed");
    assert.equal((await counters(c)).counter, before + 2);
    await inject(c, "encoder_disagrees");
    const k = key();
    const run = (await c.programsRun({ digest: info.digest, arguments: {}, operationKey: k, waitMs: 5000 })).operation;
    assert.equal(run.state, "failed");
    assert.equal(run.effect, "unverified");
    assert.equal(run.error?.bhmsCode, "UNVERIFIED");
    assert.equal(run.error?.mayHaveActed, true);
    assert.equal(run.result, undefined);
    const children = (await c.operationsList({ parentOperationId: run.operationId })).operations;
    assert.equal(children.length, 1);
    const child = children[0]!;
    assert.deepEqual(child.require, { effect: "verified" });
    assert.equal(child.state, "failed");
    assert.equal(child.error?.bhmsCode, "UNVERIFIED");
    assert.equal(child.requestDigest, digest({ method: "actions/invoke", deviceId: "axis-1", action: "move_to",
      arguments: { position: 24 }, require: { effect: "verified" } }));
    assert.equal(child.evidence?.observations?.position?.value, 25);
    const replay = await c.programsRun({ program, arguments: {}, operationKey: k });
    assert.equal(replay.replayed, true);
    assert.equal(replay.operation.operationId, run.operationId);
    const without = structuredClone(program);
    const step = without.steps[0]!;
    assert.equal(step.kind, "invoke");
    delete step.require;
    await assert.rejects(c.programsRun({ program: without, arguments: {}, operationKey: k }), code("KEY_CONFLICT"));
    assert.equal((await counters(c)).counter, before + 3);
  } finally { await r.close(); }
});

test("an unsupported requirement in a later step prevents admission of the entire program", async () => {
  const r = await rig();
  try {
    const c = r.client;
    const program = prog(vectors.valid.verified_position);
    const step = program.steps[1]!;
    assert.equal(step.kind, "invoke");
    step.require = { effect: "verified" };
    const unsupported = code("UNSUPPORTED", e => e.field === "program.steps[1].require" && !e.mayHaveActed);
    assert.equal((await c.programsValidate(program)).valid, false);
    await assert.rejects(c.programsRegister(program), unsupported);
    await assert.rejects(c.programsRun({ program, arguments: {} }), unsupported);
    const older = prog(vectors.valid.verified_position);
    older.bhmsProgram = "2026-12-15";
    await assert.rejects(c.programsRun({ program: older, arguments: {} }), code("INVALID_ARGUMENT"));
    assert.equal((await c.operationsList()).operations.length, 0);
    assert.equal((await counters(c)).counter, 0);
  } finally { await r.close(); }
});

test("a reviewed description must cover nested reads and cleanup before the first sample", async () => {
  const r = await rig();
  try {
    const c = r.client;
    const meter = r.server.device("meter");
    const lamp = r.server.device("lamp");
    const trace: string[] = [];
    meter.property("counts", { unit: "1", evidence: "simulated" }, () => { trace.push("sample"); return 1; });
    lamp.action("off", { effect: "reversible", idempotency: "absolute", maxDurationMs: 1000 },
      () => { trace.push("off"); return {}; });
    const pins = { meter: meter.description().digest, lamp: lamp.description().digest };
    const scan: Program = {
      bhmsProgram: "2027-01-15", name: "capture", description: "Capture one reading.",
      input: { type: "object", properties: {}, additionalProperties: false }, maxDurationMs: 5000,
      descriptionDigests: pins,
      steps: [{ kind: "repeat", times: 1, steps: [
        { kind: "read", deviceId: "meter", property: "counts", fresh: true, saveAs: "sample" },
      ] }],
      finally: [{ kind: "invoke", deviceId: "lamp", action: "off", arguments: {} }],
    };
    assert.equal((await c.programsValidate(scan)).valid, true);
    for (const map of [{ meter: pins.meter }, { lamp: pins.lamp }, { ...pins, extra: pins.lamp }]) {
      assert.equal((await c.programsValidate({ ...scan, descriptionDigests: map })).valid, false);
    }
    assert.equal((await c.programsValidate({ ...scan, bhmsProgram: "2026-12-15" })).valid, false);
    for (const id of ["meter", "lamp"] as const) {
      const stale = { ...scan, descriptionDigests: { ...pins, [id]: "sha256:" + "0".repeat(64) } };
      await assert.rejects(c.programsRun({ program: stale, arguments: {} }),
        code("STALE", e => e.field === `program.descriptionDigests.${id}` && e.bound === pins[id] && !e.mayHaveActed));
    }
    assert.deepEqual(trace, []);
    assert.equal((await c.operationsList()).operations.length, 0);
    const op = (await c.programsRun({ program: scan, arguments: {}, waitMs: 3000 })).operation;
    assert.equal(op.state, "completed");
    assert.deepEqual(trace, ["sample", "off"]);
    const child = (await c.operationsList({ parentOperationId: op.operationId })).operations[0]!;
    assert.equal(child.requestDigest, digest({ method: "actions/invoke", deviceId: "lamp", action: "off",
      arguments: {}, descriptionDigest: pins.lamp }));
  } finally { await r.close(); }
});

for (const kind of ["waitUntil", "read"] as const) {
  test(`changed description during ${kind} disables the dependent command`, { timeout: 7000 }, async () => {
    const r = await rig();
    let finish!: () => void, started!: () => void;
    const gate = new Promise<void>(resolve => { finish = resolve; });
    const ready = new Promise<void>(resolve => { started = resolve; });
    try {
      const meter = r.server.device("meter");
      meter.property("counts", { unit: "1", evidence: "simulated" }, async () => { started(); await gate; return 1; });
      const program = prog(vectors.valid.verified_position);
      program.descriptionDigests = { meter: meter.description().digest,
        "axis-1": (await r.client.devicesDescribe("axis-1")).description.digest };
      program.steps[0] = kind === "read"
        ? { kind, deviceId: "meter", property: "counts", fresh: true, saveAs: "sample" }
        : { kind, deviceId: "meter", property: "counts", predicate: { op: "eq", left: "${observed.value}", right: 1 },
          timeoutMs: 3000 };
      const pending = r.client.programsRun({ program, arguments: {}, waitMs: 5000 });
      await ready;
      meter.name = "Updated calibration";
      meter.invalidate();
      finish();
      const op = (await pending).operation;
      assert.equal(op.state, "failed");
      assert.equal(op.error?.bhmsCode, "STALE");
      assert.equal((await counters(r.client)).counter, 0);
    } finally { finish(); await r.close(); }
  });
}


test("unit mismatch is caught at validation before acquisition, including derived values and cleanup", async () => {
  const r = await rig();
  try {
    const c = r.client;
    const read = { kind: "read", deviceId: "axis-1", property: "temperature", saveAs: "r", fresh: true };
    const send = (position: unknown) => ({ kind: "invoke", deviceId: "axis-1", action: "move_to", arguments: { position } });
    const conversion = { kind: "let", expr: "${r}", saveAs: "target", convertTo: "K" };
    const base = { bhmsProgram: "2027-01-15", name: "units", description: "Check unit flow.",
      maxDurationMs: 15000, input: { type: "object", properties: {}, additionalProperties: false } };
    for (const steps of [
      [read, send("${r.value}")],
      [read, send({ value: "${r.value}", unit: "mm" })],
      [read, { kind: "let", expr: "${r.value}", saveAs: "v" }, send("${v}")],
      [{ ...read, appendTo: "seq" }, send("${seq[0].value}")],
      [{ ...send(5), saveAs: "prior" }, { kind: "invoke", deviceId: "axis-1", action: "pulse", arguments: { count: "${prior.position}" } }],
      [read, { ...conversion, convertTo: "s" }],
      [read, conversion, send("${target}")],
      [read, { kind: "repeat", times: 1, steps: [send("${r.value}")] }],
    ]) {
      const program = prog({ ...base, steps });
      assert.equal((await c.programsValidate(program)).valid, false);
      await assert.rejects(c.programsRegister(program), code("UNIT_MISMATCH"));
      await assert.rejects(c.programsRun({ program, arguments: {} }), code("UNIT_MISMATCH", e => !e.mayHaveActed));
    }
    for (const letStep of [{ ...conversion, expr: "${r.value}" }, { ...conversion, expr: { value: 2, unit: "mm" } },
      { ...conversion, convertTo: "unknown" }]) {
      await assert.rejects(c.programsRun({ program: prog({ ...base, steps: [read, letStep] }), arguments: {} }), code("INVALID_ARGUMENT"));
    }
    const cleanup = prog({ ...base, steps: [read], finally: [send("${r.value}")] });
    await assert.rejects(c.programsRegister(cleanup), code("UNIT_MISMATCH", e => e.field === "program.finally[0].arguments.position"));
    const old = prog({ ...base, steps: [read, conversion], bhmsProgram: "2026-12-15" });
    await assert.rejects(c.programsRegister(old), code("INVALID_ARGUMENT"));
    assert.equal((await c.operationsList()).operations.length, 0);
  } finally { await r.close(); }
});

test("a waitUntil observation retains its unit through conversion, registration and replay", async () => {
  const r = await rig();
  try {
    const program = prog({ bhmsProgram: "2027-01-15", name: "read_encoder", description: "Measure in um.",
      input: { type: "object", properties: {}, additionalProperties: false }, maxDurationMs: 10000,
      steps: [{ kind: "invoke", deviceId: "axis-1", action: "move_to", arguments: { position: 5.3 } },
        { kind: "waitUntil", deviceId: "axis-1", property: "position", saveAs: "r", timeoutMs: 1000,
          predicate: { op: "eq", left: "${observed.value}", right: 5.3 } },
        { kind: "let", expr: "${r}", convertTo: "um", saveAs: "target" }],
      output: { target: "${target}" } });
    const c = r.client;
    const info = (await c.programsRegister(program)).info;
    const operationKey = key();
    for (const replayed of [false, true]) {
      const result = await c.programsRun({ digest: info.digest, arguments: {}, operationKey, waitMs: 5000 });
      assert.equal(Boolean(result.replayed), replayed);
      assert.equal(result.operation.state, "completed");
      assert.deepEqual(result.operation.result, { target: 5300 });
    }
  } finally { await r.close(); }
});
