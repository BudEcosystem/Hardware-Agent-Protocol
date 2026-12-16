import assert from "node:assert/strict";
import { existsSync, readFileSync, renameSync, statSync, unlinkSync } from "node:fs";
import { isBuiltin } from "node:module";
import { join } from "node:path";
import { test } from "node:test";
import {
  AgentBridge, BhmsError, OperationJournal, type AgentToolResult, type Client,
  type ErrorData, type Operation, type Program,
} from "../src/index.js";
import { LOOKUP_EXTENSION, LOOKUP_METHOD } from "../src/operation-lookup.js";
import { rig, type Rig } from "./harness.js";

const sqlite = (name: string, body: () => Promise<void>) =>
  test(name, { skip: !isBuiltin("node:sqlite"), timeout: 15_000 }, body);
const pulse = { device_id: "axis-1", action: "pulse", arguments: { count: 2 }, operation_key: "exposure" };
const pathOf = (r: Rig) => join(r.stateDir!, "agent ? #.sqlite");

function operation(result: AgentToolResult): Operation {
  assert.ok(!result.isError, JSON.stringify(result.structuredContent?.error));
  return result.structuredContent!.operation as Operation;
}

function failure(result: AgentToolResult, code: string, uncertain = false) {
  assert.ok(result.isError);
  const error = result.structuredContent!.error as ErrorData;
  assert.equal(error.bhmsCode, code);
  if (uncertain) {
    assert.equal(error.mayHaveActed, true);
    assert.equal(error.retry, code === "INTERNAL" ? "never" : "after-reconcile");
  }
}

function trace(client: Client) {
  const calls: string[] = [];
  const send = client.session.request.bind(client.session);
  client.session.request = (method, ...args) => {
    calls.push(method);
    return send(method, ...args);
  };
  return calls;
}

async function fixture(run: (r: Rig, journal: OperationJournal, bridge: AgentBridge) => Promise<void>) {
  const r = await rig({ durable: true });
  let bridge: AgentBridge | undefined;
  try {
    const journal = await OperationJournal.create(pathOf(r), r.client);
    bridge = new AgentBridge(r.client, { operationJournal: journal });
    await run(r, journal, bridge);
  } finally {
    await bridge?.close();
    await r.close();
  }
}

test("an ineligible peer or unsupported Node runtime cannot create an empty journal", async () => {
  const r = await rig({ durable: true });
  try {
    if (isBuiltin("node:sqlite")) r.client.discovered!.capabilities.operations.durable = false;
    await assert.rejects(OperationJournal.create(pathOf(r), r.client), { bhmsCode: "UNSUPPORTED" });
    assert.equal(existsSync(pathOf(r)), false);
  } finally { await r.close(); }
});

sqlite("a new bridge reopens a private journal and only looks up the same intent", () => fixture(async (r, journal, bridge) => {
  const path = pathOf(r);
  await assert.rejects(OperationJournal.create(path, r.client));
  if (process.platform !== "win32") assert.equal(statSync(path).mode & 0o077, 0);
  const input = structuredClone(pulse);
  const pending = bridge.callTool("bhms_invoke", input);
  input.arguments.count = 9;
  const original = operation(await pending);
  assert.equal(r.sim.pulses, 2);
  assert.deepEqual(await journal.keys(), ["exposure"]);
  assert.ok(!readFileSync(path).includes("axis-1"));
  const client = await r.connect();
  const fresh = new AgentBridge(client, { operationJournal: await OperationJournal.open(path) });
  const calls = trace(client);
  try {
    const result = await fresh.callTool("bhms_invoke_action", { ...pulse, wait_ms: 0 });
    assert.equal(operation(result).operationId, original.operationId);
    assert.equal(result.structuredContent!.replayed, true);
    assert.equal(operation(await fresh.callTool("bhms_operation", { operation_key: "exposure" })).operationId, original.operationId);
    for (const diff of [{ arguments: { count: 3 } }, { deadline_ms: 3000 }]) {
      failure(await fresh.callTool("bhms_invoke", { ...pulse, ...diff }), "KEY_CONFLICT");
    }
    failure(await fresh.callTool("bhms_operation", { operation_key: "missing" }), "STALE", true);
    assert.deepEqual(calls.filter(m => m !== "devices/describe"), [LOOKUP_METHOD, LOOKUP_METHOD]);
    assert.deepEqual(await journal.keys(), ["exposure"]);
    assert.equal(r.sim.pulses, 2);
  } finally { await fresh.close(); }
}));

sqlite("simultaneous bridge handles sharing a file cannot both dispatch", () => fixture(async (r, _, bridge) => {
  const other = new AgentBridge(r.client, { operationJournal: await OperationJournal.open(pathOf(r)) });
  const calls = trace(r.client);
  try {
    const results = await Promise.all([bridge, other, bridge, other].map(b => b.callTool("bhms_invoke", pulse)));
    assert.equal(results.filter(res => !res.isError && !res.structuredContent!.replayed).length, 1);
    for (const result of results) if (result.isError) failure(result, "STALE", true);
    assert.equal(calls.filter(m => m === "actions/invoke").length, 1);
    assert.equal(r.sim.pulses, 2);
  } finally { await other.close(); }
}));

sqlite("a missing journal fails closed without disabling stop", () => fixture(async (r, _, bridge) => {
  const path = pathOf(r);
  unlinkSync(path);
  await assert.rejects(OperationJournal.open(path), { bhmsCode: "STALE" });
  failure(await bridge.callTool("bhms_invoke", pulse), "STALE", true);
  assert.equal(r.sim.pulses, 0);
  assert.equal(existsSync(path), false);
  const stopped = await bridge.callTool("bhms_stop", { device_ids: ["axis-1"], reason: "journal absent" });
  assert.ok(!stopped.isError);
}));

sqlite("a new epoch or account cannot submit the original command, even with the same server name", () => fixture(async (r, journal, bridge) => {
  operation(await bridge.callTool("bhms_invoke", pulse));
  const replacement = await rig({ durable: true });
  try {
    for (const peer of [replacement.client, await r.connect({ principal: "other" })]) {
      const fresh = new AgentBridge(peer, { operationJournal: journal });
      const calls = trace(peer);
      failure(await fresh.callTool("bhms_invoke", pulse), "STALE", true);
      failure(await fresh.callTool("bhms_operation", { operation_key: "exposure" }), "STALE", true);
      assert.deepEqual(calls, []);
      await fresh.close();
    }
    assert.equal(replacement.sim.pulses, 0);
    assert.equal(r.sim.pulses, 2);
    renameSync(pathOf(r), pathOf(r) + ".old");
    await OperationJournal.create(pathOf(r), replacement.client);
    failure(await bridge.callTool("bhms_invoke", pulse), "STALE", true);
    assert.equal(r.sim.pulses, 2);
  } finally { await replacement.close(); }
}));

const dispense = { device_id: "pump-1", action: "dispense", arguments: { volume: 10 }, operation_key: "test-volume" };

for (const [field, value] of Object.entries({
  matching: "", operationId: "different-op", operationKey: "another-key", requestDigest: "sha256:" + "0".repeat(64), keyOrigin: "server",
})) {
  sqlite("background lease wait checks " + field + " before releasing a running operation", () => fixture(async (r, _, bridge) => {
    await r.client.request("x-conformance/inject", { fault: "hang_next" });
    const send = r.client.session.request.bind(r.client.session);
    const calls: string[] = [];
    let answer!: () => void;
    const answered = new Promise<void>(resolve => { answer = resolve; });
    r.client.session.request = async (method, params, ...rest) => {
      calls.push(method);
      if (method === "operations/wait") {
        const { operationId } = params as { operationId: string };
        const result = await r.client.operationsGet(operationId);
        delete result.operation.history;
        answer();
        return { resultType: "complete", operation: { ...result.operation, state: "completed", effect: "unverified",
          result: {}, ...(field === "matching" ? {} : { [field]: value }) } };
      }
      return send(method, params, ...rest);
    };
    const op = operation(await bridge.callTool("bhms_invoke", { ...dispense, wait_ms: 10 }));
    try {
      assert.ok(["accepted", "dispatching", "running"].includes(op.state));
      await answered;
      await new Promise<void>(resolve => setImmediate(resolve));
      assert.equal(calls.includes("leases/release"), field === "matching");
      const { leases } = await r.client.leasesList();
      assert.equal((leases as {leaseId: string}[]).some(l => l.leaseId === op.leaseId), field !== "matching");
    } finally { await r.client.operationsCancel(op.operationId); }
  }));
}

sqlite("a mismatched initial reply cannot release an automatically acquired lease", () => fixture(async (r, _, bridge) => {
  const send = r.client.session.request.bind(r.client.session);
  const calls: string[] = [];
  r.client.session.request = async (method, ...args) => {
    calls.push(method);
    const response = await send(method, ...args);
    if (method === "actions/invoke") (response.operation as Operation).operationKey = "wrong";
    return response;
  };
  failure(await bridge.callTool("bhms_invoke", dispense), "STALE", true);
  assert.ok(!calls.includes("leases/release"));
}));

sqlite("previews, invalid arguments and server-generated keys leave the journal empty", () => fixture(async (r, journal, bridge) => {
  const preview = await bridge.callTool("bhms_invoke", { ...pulse, dry_run: true });
  assert.ok(!preview.isError);
  assert.ok((await bridge.callTool("bhms_invoke", { ...pulse, arguments: { count: 1000 } })).isError);
  assert.equal(r.sim.pulses, 0);
  const { device_id, action, arguments: args } = pulse;
  const result = await bridge.callTool("bhms_invoke", { device_id, action, arguments: args });
  assert.equal(operation(result).keyOrigin, "server");
  assert.deepEqual(await journal.keys(), []);
}));

sqlite("an interruption before send leaves a reservation and a lookup miss cannot resubmit it", () => fixture(async (r, journal, bridge) => {
  const send = r.client.session.request.bind(r.client.session);
  let attempts = 0, lookups = 0;
  r.client.session.request = async (method, ...args) => {
    if (method === LOOKUP_METHOD) ++lookups;
    if (method !== "actions/invoke") return send(method, ...args);
    ++attempts;
    assert.deepEqual(await journal.keys(), ["exposure"]);
    throw new Error("interrupted before dispatch");
  };
  failure(await bridge.callTool("bhms_invoke", pulse), "INTERNAL", true);
  const after = new AgentBridge(r.client, { operationJournal: await OperationJournal.open(pathOf(r)) });
  failure(await after.callTool("bhms_invoke", pulse), "STALE", true);
  assert.equal(attempts, 1);
  assert.equal(lookups, 1);
  assert.equal(r.sim.pulses, 0);
  await after.close();
}));

sqlite("the shorter retention window applies even after a change in the server's policy", () => fixture(async (r, _, bridge) => {
  operation(await bridge.callTool("bhms_invoke", pulse));
  const now = Date.now;
  const ops = r.client.discovered!.capabilities.operations;
  const retention = ops.keyRetentionS;
  const calls = trace(r.client);
  const day = 86_400;
  try {
    for (const [shift, current] of [[-day, retention], [day + 5, day], [retention + 5, retention * 2]]) {
      ops.keyRetentionS = current;
      Date.now = () => now() + shift * 1000;
      failure(await bridge.callTool("bhms_operation", { operation_key: "exposure" }), "STALE", true);
    }
  } finally {
    Date.now = now;
    ops.keyRetentionS = retention;
  }
  assert.deepEqual(calls, []);
}));

sqlite("a repeated lease-requiring action performs no lease negotiation or dispatch", () => fixture(async (r, journal, bridge) => {
  const calls = trace(r.client);
  const op = operation(await bridge.callTool("bhms_invoke", dispense));
  assert.equal(op.state, "completed");
  assert.equal(calls.filter(m => m === "leases/acquire").length, 1);
  assert.equal(calls.filter(m => m === "leases/release").length, 1);
  calls.length = 0;
  const answer = await bridge.callTool("bhms_invoke", dispense);
  assert.equal(operation(answer).operationId, op.operationId);
  assert.deepEqual(calls, ["devices/describe", LOOKUP_METHOD]);
  assert.deepEqual(await journal.keys(), ["test-volume"]);
}));

sqlite("inline and registered forms of the same plan share the reserved digest", () => fixture(async (r, _, bridge) => {
  const program: Program = {
    bhmsProgram: "2026-11-13", name: "measure", description: "one exposure",
    input: { type: "object", properties: {}, additionalProperties: false }, maxDurationMs: 5000,
    steps: [{ kind: "invoke", deviceId: "axis-1", action: "pulse", arguments: { count: 1 } }],
  };
  const { info } = await r.client.programsRegister(program);
  const op = operation(await bridge.callTool("bhms_run_program", { program, operation_key: "measure" }));
  const calls = trace(r.client);
  const result = await bridge.callTool("bhms_run_program", { program_digest: info.digest, operation_key: "measure" });
  assert.equal(operation(result).operationId, op.operationId);
  assert.deepEqual(calls, [LOOKUP_METHOD]);
  assert.equal(r.sim.pulses, 1);
}));

sqlite("changing the peer while acquiring a lease stops the second invoke", () => fixture(async (r, _, bridge) => {
  const send = r.client.session.request.bind(r.client.session);
  let invokes = 0;
  r.client.session.request = async (method, ...args) => {
    if (method === "actions/invoke") ++invokes;
    const result = await send(method, ...args);
    if (method === "leases/acquire") r.client.discovered!.epoch = "other";
    return result;
  };
  failure(await bridge.callTool("bhms_invoke", dispense), "STALE", true);
  assert.equal(invokes, 1); // only the initial refusal
}));

for (const changedAt of ["actions/invoke", LOOKUP_METHOD, "operations/wait", "operations/get"]) {
  sqlite("a change of epoch during " + changedAt + " leaves the result uncertain", () => fixture(async (r, _, bridge) => {
    const initial = changedAt !== "actions/invoke" ? operation(await bridge.callTool("bhms_invoke", pulse)) : undefined;
    const send = r.client.session.request.bind(r.client.session);
    const calls: string[] = [];
    r.client.session.request = async (method, ...rest) => {
      calls.push(method);
      const result = await send(method, ...rest);
      if (method === changedAt) r.client.discovered!.epoch = "replacement";
      return result;
    };
    const reply = initial
      ? await bridge.callTool("bhms_operation", changedAt === LOOKUP_METHOD ? { operation_key: pulse.operation_key }
          : { operation_id: initial.operationId, wait_ms: changedAt === "operations/get" ? 0 : 500 })
      : await bridge.callTool("bhms_invoke", dispense);
    assert.ok(calls.includes(changedAt));
    assert.ok(!calls.includes("leases/release"));
    failure(reply, "STALE", true);
  }));
}

for (const fault of ["epoch", "uncertain", "ordinary"]) {
  sqlite("protocol version retry preserves the original journal and outcome: " + fault, () => fixture(async (r, _, bridge) => {
    const send = r.client.session.request.bind(r.client.session);
    let attempts = 0;
    r.client.session.request = async (method, ...args) => {
      if (method === "actions/invoke" && ++attempts === 1) {
        if (fault === "epoch") r.client.discovered!.epoch = "other";
        throw new BhmsError("UNSUPPORTED_VERSION", "changed version", {
          bound: ["2026-12-15"], mayHaveActed: fault === "uncertain",
        });
      }
      return send(method, ...args);
    };
    const reply = await bridge.callTool("bhms_invoke", pulse);
    assert.equal(attempts, fault === "ordinary" ? 2 : 1);
    assert.equal(r.sim.pulses, fault === "ordinary" ? 2 : 0);
    if (fault === "ordinary") operation(reply);
    else {
      assert.ok(reply.isError);
      assert.equal((reply.structuredContent!.error as ErrorData).mayHaveActed, true);
    }
  }));
}

for (const field of ["lookup", "bindIdentity"]) {
  sqlite("cannot enroll without " + field, async () => {
    const r = await rig({ durable: true });
    try {
      const ext = r.client.discovered!.capabilities.extensions![LOOKUP_EXTENSION];
      delete ext[field];
      await assert.rejects(OperationJournal.create(pathOf(r), r.client), { bhmsCode: "UNSUPPORTED" });
      assert.ok(!existsSync(pathOf(r)));
    } finally { await r.close(); }
  });
}

sqlite("a keyed sample series survives a new bridge without consuming another value", () => fixture(async (r, _, bridge) => {
  const program = {
    bhmsProgram: "2027-01-15", name: "series", description: "Sample a queue.",
    input: { type: "object", additionalProperties: false, properties: {} }, maxDurationMs: 5000,
    steps: [0, 1, 2].map(i => ({ kind: "read", deviceId: "axis-1", property: "fifo",
      challenge: "nonce-" + i, saveAs: "r" + i })),
    output: { r0: "${r0}", r1: "${r1}", r2: "${r2}" },
  };
  const result = await bridge.callTool("bhms_run_program", { program, arguments: {}, operation_key: "batch" });
  const original = operation(result);
  assert.equal(original.state, "completed");
  assert.equal(original.effect, "none");
  const client = await r.connect();
  const next = new AgentBridge(client, { operationJournal: await OperationJournal.open(pathOf(r)) });
  const methods = trace(client);
  try {
    const saved = await next.callTool("bhms_operation", { operation_key: "batch" });
    const op = operation(saved);
    assert.deepEqual(methods, [LOOKUP_METHOD]);
    assert.equal(op.operationId, original.operationId);
    assert.deepEqual(op.result, original.result);
    assert.equal(r.sim.fifoReads, 3);
    const samples = op.result as Record<string, { value: number; challenge: string }>;
    for (let i = 0; i < 3; i++) {
      assert.equal(samples["r" + i].value, i + 1);
      assert.equal(samples["r" + i].challenge, "nonce-" + i);
    }
    for (const reply of [result, saved]) assert.match(JSON.stringify(reply.content), /action effect none/);
    const grammar = await next.callTool("bhms_describe", { topic: "program-grammar" });
    assert.match(String(grammar.structuredContent?.text), /"challenge":str\?/);
  } finally { await next.close(); }
}));
