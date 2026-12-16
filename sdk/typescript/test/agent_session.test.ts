import { test } from "node:test";
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
import { AgentBridge, Client, DeviceServer, type AgentToolResult } from "../src/index.js";
import type { Lease } from "../src/generated/types.js";

const acquire = (bridge: AgentBridge, ttl = 1500) => bridge.callTool("bhms_lease",
  { operation: "acquire", resources: ["stage"], ttl_ms: ttl });
const move = (bridge: AgentBridge) => bridge.callTool("bhms_invoke",
  { device_id: "rig", action: "advance", arguments: {}, operation_key: "a-step" });

function grant(result: AgentToolResult): Lease {
  assert.ok(!result.isError, JSON.stringify(result.structuredContent));
  return result.structuredContent!.lease as Lease;
}

async function withRig(run: (bridge: AgentBridge, client: Client, count: () => number) => Promise<void>) {
  const server = new DeviceServer("session-lab", { store: "memory", leaseMinTtlMs: 50 });
  const rig = server.device("rig", { resources: ["stage"] });
  let moved = 0;
  rig.action("advance", { resources: ["stage"], requiresLease: true, onLeaseLoss: "cancel",
    effect: "reversible", idempotency: "relative", maxDurationMs: 500 }, () => { moved++; return {}; });
  const url = await server.run("ws://127.0.0.1:0");
  const client = await Client.connect("ws://" + url, { token: server.opts.token, strict: true });
  const bridge = new AgentBridge(client, { sessionLeaseTool: true });
  try { await run(bridge, client, () => moved); }
  finally { await bridge.close(); await client.close(); await server.close(); }
}

test("status observes a released server lease even before the next renewal", () => withRig(async (bridge, client) => {
  const original = grant(await acquire(bridge));
  await client.leasesRelease(original.leaseId);
  const status = await bridge.callTool("bhms_lease", { operation: "status" });
  assert.equal(status.structuredContent?.active, false);
  assert.equal(status.structuredContent?.leaseId, original.leaseId);
  assert.equal(status.structuredContent?.lease, null);
}));

test("a failed renewal cannot convert the next step to an automatic lease", () => withRig(async (bridge, client, count) => {
  const request = client.request.bind(client);
  let renewals = 0, grants = 0;
  client.request = (method, args, options) => {
    if (method === "leases/acquire") grants++;
    if (method === "leases/renew") renewals++;
    return request(method, args, options);
  };
  const original = grant(await acquire(bridge, 300));
  await client.leasesRelease(original.leaseId);
  for (let i = 0; i < 100 && !renewals; i++) await delay(20);
  assert.ok(renewals);
  await delay(50);
  const next = await move(bridge);
  assert.deepEqual({ grants, moves: count() }, { grants: 1, moves: 0 });
  assert.equal(next.isError, true);
  assert.equal((await acquire(bridge)).isError, true);
  await bridge.callTool("bhms_lease", { operation: "release" });
  assert.notEqual(grant(await acquire(bridge)).leaseId, original.leaseId);
  assert.ok(!(await move(bridge)).isError);
  assert.equal(count(), 1);
}));

test("an explicit renewal without a duration retains the last grant", () => withRig(async (bridge) => {
  const lease = grant(await acquire(bridge, 1200));
  const renewed = grant(await bridge.callTool("bhms_lease", { op: "renew" }));
  assert.equal(renewed.ttlMs, lease.ttlMs);
  assert.equal(renewed.fence, lease.fence);
}));

test("returned objects cannot change the bridge's lease between tool calls", () => withRig(async (bridge, client) => {
  const lease = grant(await acquire(bridge));
  const original = structuredClone(lease);
  lease.resources.pop();
  const status = grant(await bridge.callTool("bhms_lease", { op: "status" }));
  assert.deepEqual(status.resources, original.resources);
  status.resources.pop();
  assert.deepEqual(grant(await bridge.callTool("bhms_lease", { op: "renew" })).resources, original.resources);
  await bridge.close();
  assert.deepEqual((await client.leasesList()).leases, []);
}));

test("a changed fence cannot replace an explicit session grant", () => withRig(async (bridge, client, count) => {
  grant(await acquire(bridge));
  const request = client.request.bind(client);
  client.request = async (method, args, options) => {
    const result = await request(method, args, options);
    if (method === "leases/renew") (result.lease as Lease).fence++;
    return result as any;
  };
  assert.equal((await bridge.callTool("bhms_lease", { op: "renew" })).isError, true);
  assert.equal((await move(bridge)).isError, true);
  assert.equal(count(), 0);
}));

test("a late automatic reply cannot overwrite a newer explicit renewal", () => withRig(async (bridge, client) => {
  const request = client.request.bind(client);
  let yieldReply!: () => void;
  const resume = new Promise<void>(resolve => { yieldReply = resolve; });
  let observed = false;
  client.request = async (method, args, options) => {
    const result = await request(method, args, options);
    if (method === "leases/renew" && !observed) { observed = true; await resume; }
    return result as any;
  };
  try {
    grant(await acquire(bridge, 600));
    for (let i = 0; i < 100 && !observed; i++) await delay(10);
    assert.ok(observed);
    const explicit = bridge.callTool("bhms_lease", { op: "renew", ttl_ms: 1400 });
    await delay(50);
    yieldReply();
    assert.equal(grant(await explicit).ttlMs, 1400);
    await delay(20);
    const status = grant(await bridge.callTool("bhms_lease", { op: "status" }));
    assert.equal(status.ttlMs, 1400);
  } finally { yieldReply(); }
}));

for (const fault of ["status", "release", "wrong grant"]) {
  test("session interruption (" + fault + ") leaves the original claim visible and stops the next move", () =>
    withRig(async (bridge, client, count) => {
      const lease = grant(await acquire(bridge));
      const request = client.request.bind(client);
      client.request = async (method, args, options) => {
        if (fault === "status" && method === "leases/list") throw new Error("confirmation lost");
        if (method === "leases/release") {
          if (fault === "wrong grant") return { lease: { ...lease, state: "released", fence: lease.fence + 1 } } as any;
          throw new Error("release failed");
        }
        return request(method, args, options);
      };
      const result = await bridge.callTool("bhms_lease", { operation: fault === "status" ? "status" : "release" });
      client.request = request;
      assert.equal(result.isError, true);
      assert.equal((await move(bridge)).isError, true);
      assert.equal(count(), 0);
      assert.equal(((await client.leasesList()).leases as Lease[])[0].leaseId, lease.leaseId);
      const status = (await bridge.callTool("bhms_lease", { operation: "status" })).structuredContent!;
      assert.equal(status.active, false);
      assert.equal(status.leaseId, lease.leaseId);
      assert.equal(grant(await bridge.callTool("bhms_lease", { operation: "release" })).state, "released");
    }));
}

test("an inline program uses the session grant without acquiring a competing one", () =>
  withRig(async (bridge, client, count) => {
    const lease = grant(await acquire(bridge, 5000));
    const result = await bridge.callTool("bhms_run_program", { arguments: {}, operation_key: "stage-test",
      program: { bhmsProgram: "2026-11-13", name: "forward", description: "Advance the stage.",
        input: { type: "object", additionalProperties: false, properties: {} }, maxDurationMs: 3000,
        steps: [{ kind: "invoke", id: "a", deviceId: "rig", action: "advance", arguments: {} }] } });
    assert.ok(!result.isError, JSON.stringify(result.structuredContent));
    assert.equal((result.structuredContent?.operation as { leaseId?: string }).leaseId, lease.leaseId);
    assert.equal(((await client.leasesList()).leases as Lease[]).length, 1);
    assert.equal(count(), 1);
  }));
