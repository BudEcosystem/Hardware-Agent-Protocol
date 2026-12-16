import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { AgentBridge, BhmsError, Client, DeviceServer, range, validateDef, type AgentToolResult, type RpcCaller } from "../src/index.js";
import { pythonEnv, pythonSkip } from "./helpers.js";
import { rig } from "./harness.js";

function summary(result: AgentToolResult): string {
  const first = result.content[0];
  assert.equal(first.type, "text");
  assert.ok(first.text.length <= 200 && !first.text.includes("\n"));
  return first.text;
}

function errorCode(result: AgentToolResult): string {
  assert.equal(result.isError, true);
  validateDef("AgentFunctionResult", { summary: summary(result), ...result.structuredContent });
  return (result.structuredContent?.error as { bhmsCode: string }).bhmsCode;
}

test("both SDKs publish identical core functions and program grammar", { skip: pythonSkip() }, () => {
  const check = `
from bhms.bridges import tool_definitions
from bhms.bridges.grammar import PROGRAM_GRAMMAR
import json
print(json.dumps([[{"name":t.name, "description":t.description, "inputSchema":t.input_schema} for t in tool_definitions()], PROGRAM_GRAMMAR]))
`;
  const [tools, grammar] = JSON.parse(execFileSync("python3", ["-c", check], { env: pythonEnv(), encoding: "utf8" }));
  const bridge = new AgentBridge({ async request() { throw new Error("unexpected request"); } });
  assert.deepEqual(bridge.tools(), tools);
  assert.deepEqual(bridge.openAiTools().map(t => t.function.parameters), tools.map((t: any) => t.inputSchema));
  assert.deepEqual(bridge.anthropicTools().map(t => t.input_schema), tools.map((t: any) => t.inputSchema));
  bridge.tools()[0].name = "changed";
  assert.deepEqual(bridge.tools(), tools);
  return bridge.callTool("bhms_describe", { topic: "program-grammar" }).then(r => {
    assert.equal(r.structuredContent?.text, grammar);
  });
});

const invoke = { device_id: "lamp", action: "set_level", arguments: { percent: 45 }, operation_key: "lamp-light-1" };

test("reject ambiguous or unsupported arguments before a request, including on legacy tool names", async () => {
  let requests = 0;
  const bridge = new AgentBridge({ async request() { requests++; throw new Error("unexpected request"); } });
  for (const [name, args] of [
    ["bhms_invoke", { ...invoke, dry_run: "true" }],
    ["bhms_invoke_action", { ...invoke, dryRun: 0 }],
    ["bhms_invoke", { ...invoke, dry_run: true, dryRun: false }],
    ["bhms_invoke", { ...invoke, require_verified: 1 }],
    ["bhms_invoke", { ...invoke, leaseId: "foreign" }],
    ["bhms_run_program", { program_digest: "sha256:" + "0".repeat(64), dry_run: true }],
    ["bhms_read", { device_id: "lamp", properties: ["level"], fresh: "true" }],
    ["bhms_read_property", { deviceId: "lamp", properties: ["level"], lease_id: "foreign" }],
    ["bhms_read", { device_id: "lamp", properties: ["level"], property: "level" }],
    ["bhms_stop", { reason: "test", device_ids: ["lamp"], all: true }],
    ["bhms_stop", { reason: "test" }],
    ["bhms_describe", { device_id: "lamp", topic: "program-grammar" }],
  ] as const) {
    assert.equal(errorCode(await bridge.callTool(name, args)), "INVALID_ARGUMENT", name);
  }
  assert.equal(requests, 0);
});

test("manual and lease tools reject misplaced previews and ambiguous controls before dispatch", async () => {
  const calls: [string, unknown][] = [];
  const bridge = new AgentBridge({ async request<T>(method: string, params?: Record<string, unknown>) {
    calls.push([method, params]);
    return { lease: { leaseId: "held", state: "active", fence: 1, ttlMs: 30000, resources: ["light"] } } as T;
  } }, { sessionLeaseTool: true, manualTool: true });
  try {
    for (const args of [
      { op: "acquire", resources: ["light"], dry_run: true },
      { op: "acquire", operation: "status", resources: ["light"] },
      { op: "acquire", resources: [] }, { op: "acquire", resources: ["light", "light"] },
      { op: "release", lease_id: "held", leaseId: "other" }, { op: "release", dryRun: true },
      { op: "renew", ttl_ms: -1 }, { op: "delegate", allowed_actions: ["set_level"] },
      { op: "delegate", toPrincipal: "guest", allowedActions: "set_level" },
    ]) assert.equal(errorCode(await bridge.callTool("bhms_lease", args)), "INVALID_ARGUMENT");
    assert.equal(errorCode(await bridge.callTool("bhms_manual", { sections: "startup" })), "INVALID_ARGUMENT");
    assert.equal(calls.length, 0);
    await bridge.callTool("bhms_lease", { operation: "acquire", resources: ["light"], priority: 2, ttlMs: 30000 });
    assert.deepEqual(calls, [["leases/acquire", { resources: ["light"], priority: 2, waitMs: 0, ttlMs: 30000 }]]);
  } finally {
    await bridge.close();
  }
  assert.equal(calls.at(-1)?.[0], "leases/release");
});

test("live server enforces verification on previews and actions, replay never writes twice", async () => {
  const server = new DeviceServer("optics", { store: "memory", programs: false, token: "optics-fixture-only" });
  const lamp = server.device("lamp", { resources: ["light"] });
  const writes: number[] = [];
  lamp.property("level", { unit: "%", evidence: "simulated" }, () => writes.at(-1) ?? 0);
  lamp.action("set_level", {
    input: { percent: range(0, 60, "%") }, effect: "reversible", idempotency: "absolute", maxDurationMs: 500,
  }, (_, a) => { writes.push(Number(a.percent)); return {}; });
  const url = await server.run("ws://127.0.0.1:0");
  const client = await Client.connect("ws://" + url, { token: server.opts.token, strict: true });
  try {
    const bridge = new AgentBridge(client);
    assert.equal(bridge.tools().length, 7);
    assert.equal(errorCode(await bridge.callTool("bhms_describe", { topic: "program-grammar" })), "UNSUPPORTED");
    const empty = await bridge.callTool("bhms_find", { text: "unavailable" });
    assert.equal(empty.structuredContent?.totalDevices, 1);
    assert.match(summary(empty), /bhms_find with no arguments/);
    const described = await bridge.callTool("bhms_describe", { device_id: "lamp" });
    assert.match(JSON.stringify(described.content), /action set_level.*max=60/);
    for (const dry_run of [true, false]) {
      assert.equal(errorCode(await bridge.callTool("bhms_invoke", { ...invoke, require_verified: true, dry_run })), "UNSUPPORTED");
    }
    const preview = await bridge.callTool("bhms_invoke", { ...invoke, dry_run: true });
    assert.equal(preview.structuredContent?.admitted, true);
    assert.equal(errorCode(await bridge.callTool("bhms_invoke", { ...invoke, arguments: { percent: 61 } })), "OUT_OF_RANGE");
    assert.deepEqual(writes, []);
    assert.match(summary(await bridge.callTool("bhms_invoke", invoke)), /completed.*effect unverified/);
    assert.match(summary(await bridge.callTool("bhms_invoke", invoke)), /replayed/);
    const conflict = await bridge.callTool("bhms_invoke", { ...invoke, arguments: { percent: 0 } });
    assert.equal(errorCode(conflict), "KEY_CONFLICT");
    assert.match(summary(conflict), /outcome unknown/);
    const read = await bridge.callTool("bhms_read", { device_id: "lamp", properties: ["level", "level"], fresh: true });
    assert.match(summary(read), /level=45 % \(simulated, valid, \d+ ms old\)/);
    assert.deepEqual(writes, [45]);
  } finally {
    await client.close();
    await server.close();
  }
});

test("partial or lost replies never look like a complete read", async () => {
  const observed = { level: { value: "a\nb", evidence: "reported", quality: "valid", ageMs: null } };
  const requests: string[] = [];
  const rpc: RpcCaller = { async request<T>(method: string) {
    requests.push(method);
    if (requests.length === 1) return { observations: observed } as T;
    throw new BhmsError("DEADLINE_EXCEEDED", "timeout", { mayHaveActed: true, retry: "never" });
  } };
  const bridge = new AgentBridge(rpc);
  const args = { device_id: "lamp", properties: ["level", "fifo"], fresh: true };
  const partial = await bridge.callTool("bhms_read", args);
  assert.equal(partial.isError, true);
  assert.match(summary(partial), /Incomplete.*"a b".*age unknown/);
  assert.deepEqual(partial.structuredContent?.observations, observed);
  const lost = await bridge.callTool("bhms_read", args);
  assert.equal(errorCode(lost), "DEADLINE_EXCEEDED");
  assert.match(summary(lost), /outcome unknown/);
  assert.deepEqual(requests, ["properties/read", "properties/read"]);
});

test("stop coverage must match every requested device exactly once", async () => {
  const args = { device_ids: ["lamp", "meter"], reason: "end test" };
  for (const ids of [[], ["lamp"], ["lamp", "lamp"], ["lamp", "other"], ["lamp", "meter", "meter"]]) {
    const stops = ids.map(deviceId => ({ deviceId, outcome: "confirmed" }));
    const bridge = new AgentBridge({ async request<T>() { return { stops } as T; } });
    const result = await bridge.callTool("bhms_stop", args);
    assert.equal(result.isError, true);
    assert.match(summary(result), /Incomplete stop.*bhms_read/);
    assert.deepEqual(result.structuredContent?.stops, stops);
  }
});

test("image projections share a byte limit and never fetch command inputs", async () => {
  const sample = { quality: "valid", evidence: "reported", ageMs: 1,
    value: { mediaType: "image/png", dataBase64: "YWI=" } };
  const ref = { mediaType: "image/png", blobId: "input" };
  const lookups: unknown[] = [];
  const rpc: RpcCaller = { async request<T>(method: string, params?: Record<string, unknown>) {
    if (method === "operations/get" || method === "operations/wait") return {
      operation: { operationId: "op-7", state: "completed", effect: "verified", arguments: { ref },
        result: { ...ref, blobId: "output" } },
    } as T;
    if (method === "blobs/read") {
      lookups.push(params);
      return { blob: { mediaType: "text/plain", byteLength: 2 }, dataBase64: "YWI=" } as T;
    }
    return { observations: { left: sample, right: sample } } as T;
  } };
  const bridge = new AgentBridge(rpc, { imageProjectionMaxBytes: 3 });
  const read = await bridge.callTool("bhms_read", { device_id: "cam", properties: ["left", "right"], fresh: true });
  assert.equal(read.content.filter(c => c.type === "image").length, 1);
  assert.deepEqual(read.structuredContent?.observations, { left: sample, right: sample });
  const op = await bridge.callTool("bhms_operation", { operation_id: "op-7" });
  assert.equal(op.content.some(c => c.type === "image"), false);
  await new AgentBridge(rpc, { imageProjectionMaxBytes: 0 }).callTool("bhms_operation", { operation_id: "op-7" });
  assert.deepEqual(lookups, [{ blobId: "output", length: 3 }]);
});

test("failed operation keeps its cause before the hint and preserves replay and effect", async () => {
  const operation = {
    operationId: "op-7", state: "failed", effect: "unknown", keyOrigin: "client",
    error: { bhmsCode: "DEVICE_FAULT", mayHaveActed: true,
      message: 'Encoder unavailable.\n"Move" ' + "again ".repeat(30), hint: "inspect calibration ".repeat(90) },
  };
  const bridge = new AgentBridge({ async request<T>() { return { operation, replayed: true } as T; } });
  const result = await bridge.callTool("bhms_operation", { operation_id: "op-7" });
  assert.equal(result.isError, true);
  assert.match(summary(result), /replayed failed effect unknown DEVICE_FAULT.*outcome unknown.*"Encoder unavailable\. 'Move'.*…"/);
  assert.equal(summary(result).split('"').length % 2, 1);
  assert.deepEqual(result.structuredContent?.operation, operation);
});

test("leased device renews through execution and a keyed retry never competes with itself", async () => {
  const server = new DeviceServer("lease-lab", {
    token: "lease-fixture-only", store: "memory", leaseMinTtlMs: 100, leaseMaxTtlMs: 550,
  });
  const lamp = server.device("lamp", { resources: ["light"] });
  let samples = 0;
  const writes: number[] = [];
  lamp.property("sample", { unit: "lx", evidence: "simulated", readEffect: "transaction",
    requiresLease: true, resources: ["light"] }, () => ++samples);
  lamp.action("set_level", { input: { percent: range(0, 60, "%") }, resources: ["light"],
    requiresLease: true, onLeaseLoss: "cancel", effect: "reversible", idempotency: "absolute", maxDurationMs: 3000,
  }, async (_, a) => {
    writes.push(Number(a.percent));
    if (a.percent === 45) await new Promise(resolve => setTimeout(resolve, 950));
    return {};
  });
  const url = await server.run("ws://127.0.0.1:0");
  const client = await Client.connect("ws://" + url, { token: server.opts.token, strict: true });
  const bridge = new AgentBridge(client, { sessionLeaseTool: true });
  try {
    const start = await bridge.callTool("bhms_invoke", { ...invoke, wait_ms: 0 });
    assert.match(summary(start), /wait with bhms_operation/);
    const id = (start.structuredContent?.operation as { operationId: string }).operationId;
    const retry = await bridge.callTool("bhms_invoke", { ...invoke, wait_ms: 0 });
    assert.match(summary(retry), /replayed/);
    const result = await client.operationsWait(id, 2500);
    assert.equal(result.operation.state, "completed");
    assert.deepEqual(writes, [45]);
    const leases = async () => (await client.leasesList()).leases as unknown[];
    for (let i = 0; i < 30 && (await leases()).length; i++) await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal((await leases()).length, 0);
    const read = { device_id: "lamp", property: "sample", fresh: true };
    const sample = await bridge.callTool("bhms_read", read);
    assert.match(summary(sample), /sample=1 lx/);
    assert.equal((await leases()).length, 0);
    const acquired = await bridge.callTool("bhms_lease", { op: "acquire", resources: ["light"], ttl_ms: 450 });
    assert.ok(acquired.structuredContent?.lease);
    assert.match(summary(await bridge.callTool("bhms_read", read)), /sample=2 lx/);
    const last = await bridge.callTool("bhms_invoke", { ...invoke, operation_key: "lamp-off", arguments: { percent: 0 } });
    assert.match(summary(last), /completed/);
    assert.equal((await leases()).length, 1);
    assert.deepEqual(writes, [45, 0]);
    await bridge.close();
    assert.equal((await leases()).length, 0);
  } finally {
    await bridge.close();
    await client.close();
    await server.close();
  }
});

test("a refusal that may have consumed a sample cannot trigger automatic lease retries", async () => {
  let calls = 0;
  const bridge = new AgentBridge({ async request() {
    ++calls;
    throw new BhmsError("LEASE_REQUIRED", "earlier acquisition", { bound: ["light"], mayHaveActed: true, retry: "never" });
  } });
  const result = await bridge.callTool("bhms_read", { device_id: "lamp", property: "sample", fresh: true });
  assert.equal(errorCode(result), "LEASE_REQUIRED");
  assert.match(summary(result), /outcome unknown/);
  assert.equal(calls, 1);
});

test("stop waits for asynchronous confirmation within the advertised bound and flags pending stops", async () => {
  const server = new DeviceServer("delayed", { token: "stop-fixture-only", store: "memory", maxWaitMs: 250 });
  const light = server.device("light", { resources: ["light"] });
  let release!: () => void;
  const signal = new Promise<void>(resolve => { release = resolve; });
  let stops = 0;
  light.onStop({ evidence: "reported", maxDurationMs: 3000 }, async () => {
    if (++stops === 1) await new Promise(resolve => setTimeout(resolve, 25));
    else await signal;
  });
  const url = await server.run("ws://127.0.0.1:0");
  const client = await Client.connect("ws://" + url, { token: server.opts.token, strict: true });
  const waits: unknown[] = [];
  const request = client.request.bind(client);
  client.request = (method, params, opts) => {
    if (method === "stop") waits.push(params?.waitMs);
    return request(method, params, opts);
  };
  const bridge = new AgentBridge(client);
  try {
    const args = { device_ids: ["light"], reason: "end of test" };
    assert.match(summary(await bridge.callTool("bhms_stop", args)), /light confirmed/);
    const pending = await bridge.callTool("bhms_stop", args);
    assert.match(summary(pending), /light initiated.*bhms_read/);
    assert.doesNotMatch(summary(pending), /confirmed|stopped/);
    assert.deepEqual(waits, [250, 250]);
    assert.equal(stops, 2);
  } finally {
    release();
    await bridge.close();
    await client.close();
    await server.close();
  }
});

for (const fault of ["id", "key", "origin", "digest", "absent", "disconnected", "wrong-query-id"]) {
  test("operation recovery cannot confirm an unrelated outcome: " + fault, async () => {
    const pending = { operationId: "op-1", operationKey: "once", requestDigest: "sha256:" + "1".repeat(64),
      keyOrigin: "client", state: "running", effect: "none" };
    const rpc = {
      async operationsLookup() { return { ...pending }; },
      async request<T>(method: string) {
        assert.equal(method, fault === "wrong-query-id" ? "operations/get" : "operations/wait");
        if (fault === "disconnected") throw new Error("disconnected");
        if (fault === "absent") return {} as T;
        const operation = { ...pending, state: "completed", effect: "verified" };
        if (fault === "id" || fault === "wrong-query-id") operation.operationId = "op-2";
        if (fault === "key") operation.operationKey = "other";
        if (fault === "digest") operation.requestDigest = "sha256:" + "2".repeat(64);
        if (fault === "origin") operation.keyOrigin = "server";
        return { operation } as T;
      },
    };
    const result = await new AgentBridge(rpc).callTool("bhms_operation",
      fault === "wrong-query-id" ? { operation_id: "op-1", wait_ms: 0 } : { operation_key: "once", wait_ms: 200 });
    assert.equal(result.isError, true);
    const error = result.structuredContent!.error as { mayHaveActed: boolean; retry: string };
    assert.equal(error.mayHaveActed, true);
    assert.equal(error.retry, "after-reconcile");
    assert.match(summary(result), /outcome unknown/);
  });
}

test("a challenge alone obtains one transaction and the read schema advertises batches", async () => {
  const r = await rig();
  const bridge = new AgentBridge(r.client);
  try {
    const result = await bridge.callTool("bhms_read", { device_id: "axis-1", property: "fifo", challenge: "one" });
    assert.ok(!result.isError, JSON.stringify(result.structuredContent));
    assert.equal(r.sim.fifoReads, 1);
    assert.equal((result.structuredContent!.observation as { challenge: string }).challenge, "one");
    assert.deepEqual((await r.client.leasesList()).leases, []);
    const read = bridge.tools().find(t => t.name === "bhms_read")!;
    assert.match(read.description, /exactly one of property or properties/);
    assert.deepEqual(read.inputSchema.required, ["device_id"]);
    const fields = read.inputSchema.properties as Record<string, unknown>;
    assert.ok(fields.properties && fields.challenge);
    const batch = { device_id: "axis-1", properties: ["position", "counter"], challenge: "both" };
    validateDef("AgentReadInput", batch);
    const samples = (await bridge.callTool("bhms_read", batch)).structuredContent!.observations;
    assert.deepEqual(Object.values(samples as Record<string, {challenge:string}>).map(x => x.challenge), ["both", "both"]);
    for (const invalid of [{ property: "fifo" }, { properties: [] }, { challenge: "" }, { challenge: "x".repeat(65) }]) {
      assert.equal(errorCode(await bridge.callTool("bhms_read", { ...batch, ...invalid })), "INVALID_ARGUMENT");
    }
    assert.equal(r.sim.fifoReads, 1);
  } finally { await bridge.close(); await r.close(); }
});
