/** Two principals using the same simulated motion controller via a shared gateway connection. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Client } from "../src/client.js";
import { BhmsError } from "../src/errors.js";
import { DeviceServer } from "../src/server/server.js";
import { ResourceTopology } from "../src/server/topology.js";
import { Gateway, GatewayLeases, clientUpstream, upstreamKey } from "../src/gateway/index.js";
import { gatewayPolicy, Principal, tokenDigest } from "../src/server/authority.js";
import { intentDigest } from "../src/server/executor.js";
import { memoryPair } from "../src/transport/memory.js";
import { counters, rig } from "./harness.js";

const device = "rack/axis-1";
const scope = ["read", "lease", "invoke:rack/axis-1/pulse"];
const code = (value: string) => (e: unknown) => e instanceof BhmsError && e.bhmsCode === value;
const temp = () => mkdtempSync(join(tmpdir(), "bhms-gateway-"));
const request = (c: Client, operationKey = "x", count = 1) =>
  c.actionsInvoke(device, "pulse", { count }, { operationKey, waitMs: 2000 });

async function connect(gateway: Gateway, principal: string, scopes = scope) {
  const [client, server] = memoryPair({ serverPeer: { principal, scopes } });
  gateway.serve(server);
  return Client.fromTransport(client, { strict: true });
}

test("concurrent duplicates coalesce, different owners and gateway identities get isolated upstream keys", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway({ gatewayId: "lab" });
  const other = new Gateway({ gatewayId: "other" });
  try {
    const sent: string[] = [];
    const peer = clientUpstream(await r.connect());
    await gw.mount("rack", { identity: peer.identity, call: async (method, p) => {
      if (method === "actions/invoke") sent.push(p!.operationKey as string);
      return peer.call(method, p);
    } });
    const a = await connect(gw, "alice"), b = await connect(gw, "bob");
    const batch = await Promise.all(Array.from({ length: 16 }, () => request(a)));
    const op = batch[0].operation;
    assert.equal(op.state, "completed");
    assert.equal(new Set(batch.map((v) => v.operation.operationId)).size, 1);
    assert.equal(batch.filter((v) => !v.replayed).length, 1);
    assert.equal(op.operationKey, "x");
    assert.equal(op.deviceId, device);
    assert.equal(op.requestDigest, intentDigest({ deviceId: device, action: "pulse", arguments: { count: 1 } }));
    assert.equal(op.upstream, undefined);
    assert.deepEqual(sent, ["g-7crv2kdal6idm44klaxwipoms6"]); // also verified with Python upstream_key
    const second = await request(b);
    assert.notEqual(second.operation.operationId, op.operationId);
    assert.deepEqual(sent, ["alice", "bob"].map((id) => upstreamKey("lab", id, "x")));
    await other.mountClient("rack", await r.connect());
    await request(await connect(other, "alice"));
    assert.equal((await counters(r.client)).pulses, 3);
    assert.equal((await a.operationsList()).operations.length, 1);
    await assert.rejects(b.operationsGet(op.operationId), code("INVALID_ARGUMENT"));
    await assert.rejects(b.operationsWait(op.operationId, 1), code("INVALID_ARGUMENT"));
    await assert.rejects(b.operationsCancel(op.operationId), code("UNAUTHORIZED"));
    await assert.rejects(b.operationsResolve(op.operationId), code("UNAUTHORIZED"));
    const audit = await connect(gw, "audit", ["operations:read"]);
    assert.equal((await audit.operationsList()).operations.length, 2);
    assert.equal((await audit.operationsGet(op.operationId)).operation.upstream, undefined);
    await assert.rejects(audit.operationsCancel(op.operationId), code("UNAUTHORIZED"));
    const admin = await connect(gw, "operator", ["admin"]);
    assert.equal((await admin.operationsGet(op.operationId)).operation.upstream?.server, "rack");
    const revoked = await connect(gw, "alice", []);
    assert.equal((await request(revoked)).operation.operationId, op.operationId);
    await assert.rejects(request(revoked, "x", 2), code("KEY_CONFLICT"));
    await assert.rejects(request(revoked, "other"), code("UNKNOWN_DEVICE"));
    for (const key of ["g-test", "d-test"]) await assert.rejects(request(a, key), code("INVALID_ARGUMENT"));
    const unkeyed = await a.actionsInvoke(device, "pulse", { count: 1 }, { waitMs: 2000 });
    assert.equal(unkeyed.operation.keyOrigin, "server");
    assert.equal((await request(a, unkeyed.operation.operationKey)).replayed, true);
    assert.equal((await counters(r.client)).pulses, 4);
  } finally { await other.close(); await gw.close(); await r.close(); }
});

test("lost reply, restart and reconciliation by lookup preserve identity, budget, fence and one effect", async () => {
  const stateDir = temp();
  const r = await rig({ policy: gatewayPolicy });
  const opts = { stateDir, gatewayId: "bench", policy: () => new Principal("worker", scope, {}, false,
    [{ id: "quota", action: "rack/axis-1/pulse", quantity: "/count", unit: "1", total: 2 }]) };
  let gw = new Gateway(opts);
  try {
    const up = clientUpstream(await r.connect());
    await gw.mount("rack", { identity: up.identity, call: async (method, p) => {
      const result = await up.call(method, method === "actions/invoke" ? { ...p, waitMs: 2000 } : p);
      if (method === "actions/invoke" && !p?.dryRun) throw new Error("lost after effect");
      return result;
    } });
    const a = await connect(gw, "worker");
    const before = (await a.leasesAcquire(["rack/axis-1/clamp"], 5000)).lease;
    await a.leasesRelease(before.leaseId);
    const first = (await request(a)).operation;
    assert.equal(first.state, "unknown");
    assert.equal(first.error?.mayHaveActed, true);
    await assert.rejects(request(a, "another"), code("STALE"));
    const epoch = gw.epoch;
    await gw.close();
    gw = new Gateway(opts);
    await gw.mountClient("rack", await r.connect());
    const again = await connect(gw, "worker");
    assert.equal(gw.epoch, epoch);
    assert.equal(again.discovered?.capabilities.operations.durable, true);
    const replay = await request(again);
    assert.equal(replay.replayed, true);
    assert.equal(replay.operation.operationId, first.operationId);
    assert.equal(replay.operation.state, "completed");
    assert.equal((await counters(r.client)).pulses, 1);
    assert.equal((await again.discover()).principal?.budgets?.[0].remaining, 1);
    assert.equal((await again.actionsDryRun(device, "pulse", { count: 1 })).admitted, true);
    await assert.rejects(request(again, "two", 2), code("OUT_OF_RANGE"));
    await request(again, "two");
    const next = (await again.leasesAcquire(["rack/axis-1/clamp"], 5000)).lease;
    assert.ok(next.fence > before.fence);
    await again.leasesRelease(next.leaseId);
    await gw.close();
    gw = new Gateway(opts);
    await gw.mountClient("rack", await r.connect());
    const third = await connect(gw, "worker");
    assert.equal((await request(third)).operation.operationId, first.operationId);
    assert.equal((await third.discover()).principal?.budgets?.[0].remaining, 0);
    assert.equal((await counters(r.client)).pulses, 2);
  } finally { await gw.close(); await r.close(); rmSync(stateDir, { recursive: true, force: true }); }
});

test("a replacement epoch never receives the original operation, query or cancellation", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const other = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    const up = clientUpstream(await r.connect());
    await gw.mount("rack", { identity: up.identity, call: async (method, p) => {
      const reply = await up.call(method, method === "actions/invoke" ? { ...p, waitMs: 2000 } : p);
      if (method === "actions/invoke") throw new Error("lost reply");
      return reply;
    } });
    const c = await connect(gw, "alice");
    const op = (await request(c)).operation;
    assert.equal(op.state, "unknown");
    await gw.unmount("rack");
    const replacement = clientUpstream(await other.connect());
    const calls: string[] = [];
    await gw.mount("rack", { identity: replacement.identity, call: (m, p) => { calls.push(m); return replacement.call(m, p); } });
    calls.length = 0;
    assert.equal((await request(c)).operation.state, "unknown");
    await assert.rejects(c.operationsCancel(op.operationId), code("DEVICE_UNAVAILABLE"));
    await assert.rejects(request(c, "next"), code("STALE"));
    assert.deepEqual(calls, []);
    assert.equal((await counters(other.client)).counter, 0);
    assert.equal((await counters(r.client)).counter, 1);
  } finally { await gw.close(); await other.close(); await r.close(); }
});

test("a refused forward leaves no operation, releases its reservation and allows corrected input with that key", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway({ policy: () => new Principal("worker", scope, {}, false,
    [{ id: "quota", action: "rack/axis-1/pulse", quantity: "/count", unit: "1", total: 1 }]) });
  try {
    const up = clientUpstream(await r.connect());
    let refused = false;
    await gw.mount("rack", { identity: up.identity, call: async (method, p) => {
      if (!refused && method === "actions/invoke") { refused = true; throw new BhmsError("BUSY", "no dispatch"); }
      return up.call(method, p);
    } });
    const c = await connect(gw, "worker");
    await assert.rejects(request(c), code("BUSY"));
    assert.equal((await c.operationsList()).operations.length, 0);
    assert.equal((await c.discover()).principal?.budgets?.[0].remaining, 1);
    assert.equal((await request(c)).replayed, false);
    assert.equal((await counters(r.client)).counter, 1);
  } finally { await gw.close(); await r.close(); }
});


for (const protocol of ["ws", "http"]) {
  test(`${protocol} loopback gateway maps bearer principals, enforces bounds and separates private results`, async () => {
    const r = await rig({ policy: gatewayPolicy });
    const gw = new Gateway({ principals: { principals: {
      writer: { tokens: [tokenDigest("fixture-a")], scopes: scope, bounds: { "rack/axis-1/pulse": { count: { maximum: 2 } } } },
      observer: { tokens: [tokenDigest("fixture-b")], scopes: ["read"] },
    } } });
    const clients: Client[] = [];
    try {
      await gw.mountClient("rack", await r.connect());
      const address = await gw.run(`${protocol}://127.0.0.1:0`);
      const target = `${protocol}://${address}`;
      const a = await Client.connect(target, { token: "fixture-a", strict: true });
      clients.push(a);
      const b = await Client.connect(target, { token: "fixture-b", strict: true });
      clients.push(b);
      assert.equal(a.discovered!.principal!.id, "writer");
      assert.equal(b.discovered!.principal!.id, "observer");
      const desc = (await a.devicesDescribe(device)).description;
      assert.equal((desc.actions.pulse.input.properties?.count as { maximum: number }).maximum, 2);
      assert.equal((await a.devicesList()).devices.find((d) => d.deviceId === device)?.digest, desc.digest);
      const publicDigest = (await b.devicesDescribe(device)).description.digest;
      assert.notEqual(desc.digest, publicDigest);
      await assert.rejects(a.actionsDryRun(device, "pulse", { count: 1 }, { descriptionDigest: publicDigest }), code("STALE"));
      await assert.rejects(request(a, "over", 3), code("OUT_OF_RANGE"));
      await assert.rejects(request(b), code("UNAUTHORIZED"));
      await assert.rejects(b.propertiesRead(device, "fifo", { fresh: true }), code("UNAUTHORIZED"));
      await assert.rejects(b.leasesAcquire(["rack/axis-1/motion"], 1000), code("UNAUTHORIZED"));
      await assert.rejects(b.stop("test", { scope: "all" }), code("UNAUTHORIZED"));
      const op = (await a.actionsInvoke(device, "pulse", { count: 2 }, { descriptionDigest: desc.digest, waitMs: 1000 })).operation;
      assert.equal(op.state, "completed");
      await assert.rejects(b.operationsGet(op.operationId), code("INVALID_ARGUMENT"));
      assert.equal((await b.operationsList()).operations.length, 0);
      assert.equal((await counters(r.client)).pulses, 2);
    } finally {
      for (const client of clients) await client.close();
      await gw.close();
      await r.close();
    }
  });
}

test("a repeated program executes one pair of child steps and cannot claim measured completion", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    await gw.mountClient("rack", await r.connect());
    const c = await connect(gw, "worker", [...scope, "programs:run"]);
    const input = { type: "object" as const, properties: {}, additionalProperties: false as const };
    const program = {
      bhmsProgram: "2027-01-15" as const, name: "two_steps", description: "two readings", input, maxDurationMs: 5000,
      steps: [1, 2].map((count) => ({ kind: "invoke" as const, deviceId: device, action: "pulse", arguments: { count } })),
    };
    const resumable = { ...program, resumable: true };
    assert.equal((await c.programsValidate(resumable)).valid, false);
    await assert.rejects(c.programsRun({ program: resumable, arguments: {} }), code("UNSUPPORTED"));
    const run = () => c.programsRun({ program, arguments: {}, operationKey: "both", waitMs: 5000 });
    const [a, b] = await Promise.all([run(), run()]);
    assert.equal(a.operation.state, "completed");
    assert.equal(a.operation.effect, "unverified");
    assert.equal(a.operation.operationId, b.operation.operationId);
    assert.notEqual(a.replayed, b.replayed);
    assert.equal((await counters(r.client)).pulses, 3);
    const children = await c.operationsList({ parentOperationId: a.operation.operationId });
    assert.equal(children.operations.length, 2);
    for (const op of children.operations) {
      assert.equal(op.keyOrigin, "derived");
      assert.match(op.operationKey, /^d-[0-9a-f]{40}$/);
    }
    await assert.rejects(request(c, "both"), code("KEY_CONFLICT"));
    const reader = await connect(gw, "reader", ["read", "programs:run"]);
    await assert.rejects(reader.programsRun({ program, arguments: {} }), code("UNAUTHORIZED"));
    const cannotFinish = { ...program, maxDurationMs: 10000, steps: [program.steps[0],
      { kind: "invoke" as const, deviceId: device, action: "move_to", arguments: { position: 1 } }] };
    assert.equal((await c.programsValidate(cannotFinish)).valid, false);
    await assert.rejects(c.programsRun({ program: cannotFinish, arguments: {} }), code("UNAUTHORIZED"));
    const conflict = { ...program, steps: [{ kind: "parallel" as const, branches: [[program.steps[0]], [program.steps[1]]] }] };
    assert.equal((await c.programsValidate(conflict)).valid, false);
    await assert.rejects(c.programsRun({ program: conflict, arguments: {} }), code("INVALID_ARGUMENT"));
    assert.equal((await counters(r.client)).pulses, 3);
  } finally { await gw.close(); await r.close(); }
});

test("abrupt exit after a physical effect leaves a durable intent, resolved without a second send", { timeout: 20_000 }, async () => {
  const { spawn } = await import("node:child_process");
  const stateDir = temp();
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway({ stateDir, gatewayId: "crash-test" });
  try {
    const target = "ws://" + await r.server.run("ws://127.0.0.1:0");
    const source = `
      import { Client } from "${new URL("../src/client.js", import.meta.url)}";
      import { Gateway, clientUpstream } from "${new URL("../src/gateway/index.js", import.meta.url)}";
      import { memoryPair } from "${new URL("../src/transport/memory.js", import.meta.url)}";
      const gateway = new Gateway({ stateDir: process.env.TEST_DIR, gatewayId: "crash-test" });
      const up = clientUpstream(await Client.connect(process.env.TEST_TARGET, { token: process.env.TEST_TOKEN }));
      await gateway.mount("rack", { identity: up.identity, call: async (method, p) => {
        const result = await up.call(method, method === "actions/invoke" ? { ...p, waitMs: 2000 } : p);
        if (method === "actions/invoke" && result.operation.state === "completed") process.exit(43);
        return result;
      } });
      const [c, s] = memoryPair({ serverPeer: { principal: "operator" } });
      gateway.serve(s);
      const worker = await Client.fromTransport(c);
      await worker.actionsInvoke("rack/axis-1", "pulse", { count: 1 }, { operationKey: "x", waitMs: 2000 });
      process.exit(2);
    `;
    const child = spawn(process.execPath, ["--input-type=module", "-e", source], {
      env: { ...process.env, TEST_DIR: stateDir, TEST_TARGET: target, TEST_TOKEN: r.server.opts.token },
      stdio: ["ignore", "ignore", "inherit"], timeout: 12_000,
    });
    assert.equal(await new Promise((resolve, reject) => {
      child.once("error", reject);
      child.once("exit", resolve);
    }), 43);
    assert.equal((await counters(r.client)).pulses, 1);
    await gw.mountClient("rack", await Client.connect(target, { token: r.server.opts.token }));
    const c = await connect(gw, "operator");
    const recovered = (await c.operationsList()).operations;
    assert.equal(recovered.length, 1);
    assert.equal(recovered[0].state, "unknown");
    const replay = await request(c);
    assert.equal(replay.operation.operationId, recovered[0].operationId);
    assert.equal(replay.operation.state, "completed");
    assert.equal(replay.replayed, true);
    assert.equal((await counters(r.client)).pulses, 1);
  } finally { await gw.close(); await r.close(); rmSync(stateDir, { recursive: true, force: true }); }
});

test("gateway publishes the full paged catalog atomically and refuses invalid change sets", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    const up = clientUpstream(await r.connect());
    const pages: unknown[] = [];
    let fault = "";
    await gw.mount("rack", { identity: up.identity, call: async (method, p) => {
      if (method === "devices/list") {
        pages.push(p?.cursor);
        const page = await up.call(method, { ...p, limit: 1 });
        if (fault === "cursor") page.nextCursor = "loop";
        return page;
      }
      const answer = await up.call(method, p);
      if (method === "devices/describe" && p?.deviceId === "pump-1" && fault === "digest") {
        (answer.description as Record<string, unknown>).description = "invalid revision";
      }
      return answer;
    } });
    assert.ok(pages.length >= 2 && typeof pages[1] === "string");
    const original = gw.catalog.resolveDevice("rack/pump-1");
    fault = "digest";
    await assert.rejects(gw.catalog.refreshNamespace("rack"), /digest mismatch/);
    assert.equal(gw.catalog.resolveDevice("rack/pump-1"), original);
    fault = "cursor";
    await assert.rejects(gw.catalog.refreshNamespace("rack"));
    assert.equal(gw.catalog.resolveDevice("rack/pump-1"), original);
    await assert.rejects(gw.mount("rack", up), /already mounted/);
  } finally { await gw.close(); await r.close(); }
});

test("gateway stop interrupts a sleeping program before its next command and reports each target", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    await gw.mountClient("rack", await r.connect());
    const c = await connect(gw, "operator", ["admin"]);
    const program = {
      bhmsProgram: "2027-01-15" as const, name: "delayed", description: "delayed command",
      input: { type: "object" as const, properties: {}, additionalProperties: false as const },
      maxDurationMs: 5000, steps: [
        { kind: "sleep" as const, durationMs: 2000 },
        { kind: "invoke" as const, deviceId: device, action: "pulse", arguments: { count: 1 } },
      ],
    };
    const { operation } = await c.programsRun({ program, arguments: {} });
    assert.equal(operation.state, "running");
    const result = await c.stop("test stop", { deviceIds: [device, "missing"] });
    assert.equal(result.stops.find((s) => s.deviceId === "missing")?.error?.bhmsCode, "UNKNOWN_DEVICE");
    assert.ok(result.stops.find((s) => s.deviceId === device)?.cancelRequestedOperations?.includes(operation.operationId));
    const final = (await c.operationsWait(operation.operationId, 500)).operation;
    assert.equal(final.state, "canceled");
    assert.ok(final.history?.some((h) => h.kind === "stop"));
    assert.equal((await counters(r.client)).pulses, 0);
  } finally { await gw.close(); await r.close(); }
});

test("stop during a spanning lease acquisition rolls back every grant before exposing a lease", async () => {
  const released: string[] = [];
  let resume!: () => void;
  let blocked!: () => void;
  const arrived = new Promise<void>((done) => { blocked = done; });
  const pause = new Promise<void>((done) => { resume = done; });
  const leases = new GatewayLeases({ minTtlMs: 50, maxTtlMs: 60000, maxWaitMs: 1000 }, () => new ResourceTopology(), {
    async acquire(ns) {
      if (ns === "b") { blocked(); await pause; }
      return ns + "-ticket";
    },
    async renew() {},
    async release(_ns, ticket) { released.push(ticket); },
  });
  const pending = leases.acquire("owner", ["b/r", "a/r"], 10000);
  await arrived;
  leases.revokeCovering(["a/r"]);
  resume();
  await assert.rejects(pending, code("FENCED"));
  assert.deepEqual(released.sort(), ["a-ticket", "b-ticket"]);
  assert.deepEqual(leases.listLeases("owner"), []);
  leases.close();
});

test("an HTTP subscription leaves requests unblocked and cancellation is scoped to the exchange", { timeout: 12000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway({ token: "fixture-http" });
  let c: Client | undefined;
  try {
    await gw.mountClient("rack", await r.connect());
    const url = "http://" + await gw.run("http://127.0.0.1:0") + "/bhms";
    c = await Client.connect(url, { token: "fixture-http", strict: true, timeoutMs: 2000 });
    const sub = await c.subscribe({ events: { types: ["stop"] } });
    assert.equal((sub.acknowledged._meta as Record<string, unknown>)["bhms/subscriptionId"], sub.id);
    await c.stop("check stream", { deviceIds: [device] });
    assert.equal((await sub.next())?.method, "notifications/event");
    sub.cancel();
    assert.ok((await c.devicesList()).devices.length >= 2);

    const post = (method: string, data: Record<string, unknown>, exchange?: string) => fetch(url, {
      method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer fixture-http",
        "BHMS-Method": method, "BHMS-Protocol-Version": "2027-01-15", ...(exchange ? { "BHMS-Exchange": exchange } : {}) },
      body: JSON.stringify({ jsonrpc: "2.0", method, ...data }),
    });
    const body = { id: 9, params: { _meta: { "bhms/protocolVersion": "2027-01-15" }, notifications: { events: {} } } };
    const first = await post("subscriptions/listen", body, "client-chosen");
    const second = await post("subscriptions/listen", body);
    assert.equal(first.status, 200);
    const exchange = first.headers.get("BHMS-Exchange")!;
    assert.ok(exchange && exchange !== "client-chosen" && exchange !== second.headers.get("BHMS-Exchange"));
    const reader = first.body!.getReader();
    assert.equal((await reader.read()).done, false);
    const cancel = (requestId: number) => post("notifications/cancelled", { params: { requestId } }, exchange);
    assert.equal((await cancel(10)).status, 202);
    await c.stop("check scope", { deviceIds: [device] });
    assert.equal((await reader.read()).done, false);
    assert.equal((await cancel(9)).status, 202);
    while (!(await reader.read()).done) { /* drain any earlier stop events */ }
    const remaining = second.body!.getReader();
    const marker = (await request(c, "after-cancel")).operation.operationId;
    let received = "";
    const decoder = new TextDecoder();
    while (!received.includes(marker)) {
      const next = await remaining.read();
      assert.equal(next.done, false, "canceling another exchange closed this stream");
      received += decoder.decode(next.value, { stream: true });
    }
    await remaining.cancel();
    const missing = await fetch(url, { method: "POST", headers: {
      "Content-Type": "application/json", Authorization: "Bearer fixture-http" },
      body: JSON.stringify({ jsonrpc: "2.0", method: "devices/list", id: 7, params: body.params }) });
    assert.equal(missing.status, 400);
    const problem = await missing.json() as { error: { data: { field: string } } };
    assert.equal(problem.error.data.field, "BHMS-Method");
  } finally { await c?.close(); await gw.close(); await r.close(); }
});

test("only declared and schema-valid device events reach the gateway subscriber and retained log", { timeout: 5000 }, async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    const axis = r.server.devices.get("axis-1")!;
    axis.event("condition.raised", { description: "synthetic status", data: {
      type: "object", properties: { rule: { type: "string" } }, required: ["rule"], additionalProperties: false,
    } });
    await gw.mountClient("rack", await r.connect());
    const c = await connect(gw, "reader", ["read"]);
    const types = ["condition.raised", "condition.missing"];
    const sub = await c.subscribe({ events: { deviceIds: [device], types } });
    r.server.events.append("condition.missing", { deviceId: "axis-1", data: { rule: "absent" } });
    r.server.events.append("condition.raised", { deviceId: "axis-1", data: { rule: false } });
    axis.emit("condition.raised", { rule: "ready" });
    const first = await sub.next();
    assert.equal(first?.method, "notifications/event");
    const page = await c.eventsRead({ deviceId: device, types });
    assert.equal(page.events.length, 1);
    assert.equal(page.events[0].deviceId, device);
    assert.deepEqual(page.events[0].data, { rule: "ready" });
    assert.deepEqual(first?.params.event, page.events[0]);
    sub.cancel();
  } finally { await gw.close(); await r.close(); }
});

test("lookup by key is owner-only at both hops even for an admin with the same intent", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gateway = new Gateway({ gatewayId: "lab" });
  try {
    await gateway.mountClient("rack", await r.connect());
    for (const hop of ["gateway", "instrument"]) {
      const open = (principal: string) => hop === "gateway" ? connect(gateway, principal, ["admin"])
        : r.connect({ principal, scopes: ["admin"] });
      const user = await open("user"), admin = await open("operator");
      const call = (c: Client) => c.actionsInvoke(hop === "gateway" ? device : "axis-1", "pulse", { count: 1 },
        { waitMs: 1000, operationKey: "recover" });
      const one = (await call(user)).operation;
      assert.equal(await admin.operationsLookup("recover"), undefined);
      assert.equal((await admin.operationsGet(one.operationId)).operation.operationId, one.operationId);
      const two = (await call(admin)).operation;
      assert.equal(one.requestDigest, two.requestDigest);
      assert.notEqual(one.operationId, two.operationId);
      assert.equal((await user.operationsLookup("recover", { original: user.discovered, requestDigest: one.requestDigest }))?.operationId, one.operationId);
      assert.equal((await admin.operationsLookup("recover"))?.operationId, two.operationId);
      await assert.rejects(admin.operationsLookup("recover", { original: user.discovered }), code("STALE"));
      await assert.rejects(admin.operationsLookup("recover", { requestDigest: "sha256:" + "0".repeat(64) }), code("KEY_CONFLICT"));
      await assert.rejects(admin.operationsLookup("bad key"), code("INVALID_ARGUMENT"));
      const { AgentBridge } = await import("../src/agent/index.js");
      const bridge = new AgentBridge(user);
      const found = await bridge.callTool("bhms_operation", { operation_key: "recover" });
      assert.equal((found.structuredContent!.operation as typeof one).operationId, one.operationId);
      for (const input of [{}, { operation_id: one.operationId, operation_key: "recover" }]) {
        assert.equal((await bridge.callTool("bhms_operation", input)).isError, true);
      }
      const miss = await bridge.callTool("bhms_operation", { operation_key: "none" });
      assert.equal(miss.isError, true);
      assert.equal((miss.structuredContent!.error as { mayHaveActed: boolean }).mayHaveActed, true);
      await bridge.close();
    }
    assert.equal((await counters(r.client)).pulses, 4);
  } finally { await gateway.close(); await r.close(); }
});

test("a gateway cannot use another principal's matching operation as evidence after a lost reply", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gateway = new Gateway({ gatewayId: "lab" });
  try {
    const other = await r.connect({ principal: "other", scopes: ["admin"] });
    const up = clientUpstream(await r.connect({ principal: "gateway", scopes: ["admin"] }));
    const calls: string[] = [];
    await gateway.mount("rack", { ...up, call: async (method, params) => {
      calls.push(method);
      if (method === "actions/invoke") {
        // Different owner with the exact same gateway key and request. Visible to the admin through list.
        await other.request(method, { ...params, waitMs: 1000 });
        throw new Error("dispatch to the intended journal unconfirmed");
      }
      return up.call(method, params);
    } });
    const worker = await connect(gateway, "alice");
    const op = (await request(worker)).operation;
    assert.equal((await worker.operationsGet(op.operationId)).operation.state, "unknown");
    assert.equal((await request(worker)).operation.state, "unknown");
    assert.ok(calls.includes("io.bhms/operations.v1/lookup"));
    assert.ok(!calls.includes("operations/list"));
    assert.equal(calls.filter(m => m === "actions/invoke").length, 1);
    assert.equal((await counters(r.client)).pulses, 1);
  } finally { await gateway.close(); await r.close(); }
});

test("a live account change cannot make an identical keyed request execute twice at either hop", async () => {
  for (const hop of ["gateway", "instrument"]) {
    let principal = "original";
    const identity = () => new Principal(principal, ["admin"], {}, true);
    const r = await rig({ policy: hop === "instrument" ? identity : gatewayPolicy });
    const gw = new Gateway({ gatewayId: "lab", policy: identity });
    try {
      await gw.mountClient("rack", await r.connect());
      const client = hop === "instrument" ? r.client : await connect(gw, "worker");
      const pulse = () => client.actionsInvoke(hop === "instrument" ? "axis-1" : device, "pulse", { count: 2 },
        { operationKey: "same", waitMs: 1000 });
      const first = (await pulse()).operation;
      assert.equal(first.state, "completed");
      principal = "replacement";
      await assert.rejects(pulse(), code("UNAUTHORIZED"));
      await assert.rejects(client.operationsLookup("same"), code("UNAUTHORIZED"));
      await assert.rejects(client.operationsCancel(first.operationId), code("UNAUTHORIZED"));
      assert.equal((await counters(r.client)).pulses, 2);
    } finally { await gw.close(); await r.close(); }
  }
});

test("a scoped stop respects the mounted wait limit, including zero", async () => {
  const r = await rig({ policy: gatewayPolicy, maxWaitMs: 0 });
  const gw = new Gateway();
  try {
    const peer = clientUpstream(await r.connect());
    const sent: unknown[] = [];
    await gw.mount("rack", { ...peer, call: (method, params, opts) => {
      if (method === "stop") sent.push(params);
      return peer.call(method, params, opts);
    } });
    const c = await connect(gw, "operator", ["stop:" + device]);
    const result = await c.stop("trial", { scope: "all", waitMs: 5000 });
    assert.deepEqual(sent, [{ deviceIds: ["axis-1"], waitMs: 0, reason: "trial" }]);
    assert.deepEqual(result.stops.map(s => [s.deviceId, s.outcome]), [[device, "confirmed"]]);
    assert.equal((await counters(r.client)).stops, 1);
  } finally { await gw.close(); await r.close(); }
});

test("one missing, contradictory or unsupported confirmation leaves other stop reports intact", async () => {
  const r = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    const peer = clientUpstream(await r.connect());
    let fault = "";
    await gw.mount("rack", { ...peer, call: async (method, params, opts) => {
      const result = await peer.call(method, params, opts);
      if (method === "stop") {
        const rows = result.stops as Record<string, unknown>[];
        const axis = rows.find(s => s.deviceId === "axis-1")!;
        if (fault === "missing") rows.splice(rows.indexOf(axis), 1);
        if (fault === "duplicate") rows.push({ ...axis, outcome: "initiated", evidence: "none" });
        if (fault === "no_evidence") axis.evidence = "none";
      }
      return result;
    } });
    const c = await connect(gw, "operator", ["stop"]);
    for (fault of ["missing", "duplicate", "no_evidence"]) {
      const result = await c.stop("trial", { scope: "all", waitMs: 100 });
      const axis = result.stops.find(s => s.deviceId === device)!;
      assert.equal(axis.outcome, "failed");
      assert.equal(axis.evidence, "none");
      assert.equal(axis.error?.mayHaveActed, true);
      assert.equal(axis.error?.bhmsCode, "DEVICE_UNAVAILABLE");
      assert.equal(result.stops.find(s => s.deviceId === "rack/pump-1")?.outcome, "unsupported");
    }
  } finally { await gw.close(); await r.close(); }
});

test("bounded stops preserve a partial cascade through two gateways", async () => {
  const srv = new DeviceServer("rack", { store: "memory", policy: gatewayPolicy });
  const calls: string[] = [];
  for (const id of ["board", "stage"]) {
    const dev = srv.device(id, { resources: [id], topology: { stopCoupledWith: { board: ["stage"] } } });
    dev.onStop({ evidence: "reported" }, () => { calls.push(id); });
  }
  const inner = new Gateway({ policy: gatewayPolicy });
  const outer = new Gateway();
  await srv.start();
  try {
    const [a, b] = memoryPair({ serverPeer: { principal: "controller", scopes: ["admin"] } });
    srv.serve(b);
    await inner.mountClient("inner", await Client.fromTransport(a, { strict: true }));
    await outer.mountClient("rack", await connect(inner, "relay", ["admin"]));
    const client = await connect(outer, "observer", ["stop:rack/inner/board"]);
    const result = await client.stop("pause", { scope: "all", waitMs: 250 });
    assert.deepEqual(result.stops.map(s => [s.deviceId, s.outcome]), [["rack/inner/board", "confirmed"]]);
    assert.deepEqual(calls, ["board"]);
    const admin = await connect(outer, "operator", ["admin"]);
    const stop = { reason: "pause", deviceIds: ["rack/inner/board"] };
    await assert.rejects(admin.request("stop", stop, { exactStop: true }), code("UNAUTHORIZED"));
    assert.deepEqual(calls, ["board"]);
    const both = await admin.stop("pause", { deviceIds: stop.deviceIds, waitMs: 250 });
    assert.equal(both.stops.length, 2);
    assert.deepEqual(calls, ["board", "board", "stage"]);
  } finally { await outer.close(); await inner.close(); await srv.close(); }
});

test("independent instrument stop ends the spanning gateway lease and leaves unrelated devices alone", async () => {
  const a = await rig({ policy: gatewayPolicy }), b = await rig({ policy: gatewayPolicy });
  const gw = new Gateway();
  try {
    await gw.mountClient("rack", await a.connect());
    await gw.mountClient("bench", await b.connect());
    const c = await connect(gw, "operator", ["admin"]);
    const combined = (await c.leasesAcquire(["rack/axis-1/clamp", "bench/pump-1/plunger"], 10000)).lease;
    const other = (await c.leasesAcquire(["rack/pump-1/plunger"], 10000)).lease;
    const sub = await c.subscribe({ events: { types: ["stop"] } });
    await a.client.stop("local stop", { deviceIds: ["axis-1"] });
    for await (const note of sub) if (note.method === "notifications/event") break;
    sub.cancel();
    const { leases } = await c.request<{ leases: { leaseId: string }[] }>("leases/list");
    assert.deepEqual(leases.map(l => l.leaseId), [other.leaseId]);
    const fresh = (await c.leasesAcquire(combined.resources, 10000, { waitMs: 500 })).lease;
    assert.ok(fresh.fence > combined.fence);
    assert.equal((await counters(a.client)).stops, 1);
  } finally { await gw.close(); await a.close(); await b.close(); }
});
