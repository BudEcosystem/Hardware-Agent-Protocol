import assert from "node:assert/strict";
import { test } from "node:test";
import net from "node:net";
import { BhmsError } from "../src/errors.js";
import { SchemaValidator, isMultipleOf } from "../src/schema.js";
import { PolicyTable, tokenDigest } from "../src/server/authority.js";
import { DeviceServer } from "../src/server/server.js";
import { checkResult } from "../src/server/results.js";
import { Client } from "../src/client.js";
import { Session } from "../src/jsonrpc/session.js";
import { memoryPair } from "../src/transport/memory.js";
import { listenWebSocket, connectWebSocket } from "../src/transport/websocket.js";
import { rig } from "./harness.js";

test("TS1: checkResult accepts scientific floats >= 2^53 while still rejecting unsafe schema-typed integers", () => {
  const floatValidator = new SchemaValidator({
    type: "object",
    properties: { freq: { type: "number", "x-bhms-unit": "Hz" } },
  });
  assert.equal(checkResult({ freq: 1e20 }, undefined), undefined);
  assert.equal(checkResult({ freq: 1e20 }, floatValidator), undefined);

  const intValidator = new SchemaValidator({
    type: "object",
    properties: { count: { type: "integer", "x-bhms-unit": "1" } },
  });
  const bad = checkResult({ count: 2 ** 60 }, intValidator);
  assert.ok(bad);
  assert.equal(bad.kind, "not-ijson");
  assert.ok(bad.message.includes("2^53"));
});

test("TS2: isMultipleOf rejects 50000000.03 / 0.1 and non-finite inputs while keeping decimal multiples true", () => {
  assert.equal(isMultipleOf(0.3, 0.1), true);
  assert.equal(isMultipleOf(50.1, 0.1), true);
  assert.equal(isMultipleOf(50000000.03, 0.1), false);
  assert.equal(isMultipleOf(NaN, 0.1), false);
  assert.equal(isMultipleOf(10, 0), false);
});

test("TS3: SchemaValidator handles cyclic $ref, nonfinite floats, and Object.prototype keys safely", () => {
  const cyclic = new SchemaValidator({
    $defs: { node: { type: "object", properties: { next: { $ref: "#/$defs/node" }, val: { type: "number" } } } },
    $ref: "#/$defs/node",
  });
  assert.equal(cyclic.isValid({ val: 1, next: { val: 2 } }), true);
  assert.equal(cyclic.isValid({ val: NaN }), false);

  const refCycle = new SchemaValidator({
    $defs: { a: { $ref: "#/$defs/b" }, b: { $ref: "#/$defs/a" } },
    $ref: "#/$defs/a",
  });
  assert.throws(() => refCycle.isValid({}), /cyclic/i);

  const protoCheck = new SchemaValidator({
    type: "object",
    required: ["toString"],
    properties: { toString: { type: "string" } },
  });
  assert.equal(protoCheck.isValid({}), false);
  assert.equal(protoCheck.isValid({ toString: "ok" }), true);
});

test("TS4: PolicyTable never grants default admin to tcp peers and listenWebSocket blocks unauthorized Origin (CSWSH)", async () => {
  const table = new PolicyTable({
    principals: {
      operator: { tokens: [tokenDigest("op-secret")], scopes: ["read", "lease"] },
    },
  });
  assert.deepEqual(table.principalFor({ principal: "tcp:unknown", kind: "tcp" }).scopes, ["read"]);
  assert.deepEqual(table.principalFor({ principal: "tcp:token", kind: "tcp", token: "op-secret" }).id, "operator");

  const listener = await listenWebSocket("127.0.0.1", 0, () => undefined, {
    allowAnonymousLoopback: true,
    allowedOrigins: ["https://trusted.local"],
  });
  try {
    const [, portStr] = listener.address.split(":");
    const port = Number(portStr);
    const evilStatus = await new Promise<number>((resolve, reject) => {
      const sock = net.connect(port, "127.0.0.1", () => {
        sock.write(
          "GET / HTTP/1.1\r\n" +
          "Host: 127.0.0.1\r\n" +
          "Upgrade: websocket\r\n" +
          "Connection: Upgrade\r\n" +
          "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n" +
          "Sec-WebSocket-Version: 13\r\n" +
          "Sec-WebSocket-Protocol: bhms\r\n" +
          "Origin: https://evil.example\r\n\r\n",
        );
      });
      sock.once("data", (buf) => {
        const line = buf.toString("utf8").split("\r\n")[0] ?? "";
        const m = /HTTP\/1\.1 (\d+)/.exec(line);
        sock.destroy();
        resolve(m ? Number(m[1]) : 0);
      });
      sock.once("error", reject);
    });
    assert.equal(evilStatus, 403);

    const okTransport = await connectWebSocket(`ws://${listener.address}/`);
    await okTransport.close();
  } finally {
    await listener.close();
  }
});

test("leases/release advances resourceFence and cancels running onLeaseLoss=cancel operations", async () => {
  let holdDone!: () => void;
  let startedResolve!: () => void;
  const started = new Promise<void>((r) => { startedResolve = r; });
  const pending = new Promise<void>((r) => { holdDone = r; });

  const srv = new DeviceServer("lease-rel-srv", { store: "memory", log: () => undefined });
  const dev = srv.device("rig-1", { resources: ["rig-1/motor"] });
  dev.action("run", {
    effect: "reversible", idempotency: "absolute", cancel: "supported",
    requiresLease: true, onLeaseLoss: "cancel", maxDurationMs: 5000,
  }, async (ctx) => {
    startedResolve();
    await ctx.waitCancelled(5000);
    return {};
  });
  await srv.start();
  const [c, s] = memoryPair();
  srv.serve(s);
  const client = await Client.fromTransport(c, { strict: true });
  try {
    const l1 = (await client.leasesAcquire(["rig-1/motor"], 10_000)).lease;
    const op = (await client.actionsInvoke("rig-1", "run", {}, { leaseId: l1.leaseId })).operation;
    await started;
    const rel = (await client.leasesRelease(l1.leaseId)).lease;
    assert.equal(rel.state, "released");
    const l2 = (await client.leasesAcquire(["rig-1/motor"], 10_000)).lease;
    assert.ok(l2.fence > l1.fence, `fence must advance across release (${l2.fence} <= ${l1.fence})`);
    const finalOp = (await client.operationsWait(op.operationId, 2000)).operation;
    assert.equal(finalOp.cancel.state === "requested" || finalOp.state === "canceled" || finalOp.state === "failed", true);
    void pending;
  } finally {
    holdDone();
    await client.close();
    await srv.close();
  }
});

test("TS5: requireFresh TOCTOU re-checks lease acquisition during slow read", async () => {
  let resumeRead!: () => void;
  let enteredRead!: () => void;
  const inRead = new Promise<void>((r) => { enteredRead = r; });
  const allowReadFinish = new Promise<void>((r) => { resumeRead = r; });

  const srv = new DeviceServer("toctou-srv", { store: "memory", log: () => undefined });
  const dev = srv.device("rig-1", { resources: ["rig-1/motor"] });
  dev.property("pos", { unit: "mm", evidence: "measured" }, async () => {
    enteredRead();
    await allowReadFinish;
    return 10;
  });
  dev.action("move", {
    effect: "reversible", idempotency: "idempotent", maxDurationMs: 1000,
    requiresLease: false,
    requiresFresh: { pos: 100 },
  }, async () => ({}));
  await srv.start();

  const [c1, s1] = memoryPair({ serverPeer: { principal: "caller", scopes: ["admin"] } });
  const [c2, s2] = memoryPair({ serverPeer: { principal: "locker", scopes: ["admin"] } });
  srv.serve(s1);
  srv.serve(s2);
  const caller = await Client.fromTransport(c1, { strict: true });
  const locker = await Client.fromTransport(c2, { strict: true });
  try {
    const invokeP = caller.actionsInvoke("rig-1", "move", {});
    await inRead;
    await locker.leasesAcquire(["rig-1/motor"], 5000);
    resumeRead();
    await assert.rejects(invokeP, (e: unknown) => e instanceof BhmsError && e.bhmsCode === "LEASE_CONFLICT");
  } finally {
    resumeRead();
    await caller.close();
    await locker.close();
    await srv.close();
  }
});

test("deadlineMs > 2^31 ms does not overflow timer and expire immediately", async () => {
  const r = await rig();
  try {
    const op = (await r.client.actionsInvoke("axis-1", "pulse", { count: 1 }, {
      deadlineMs: 3_000_000_000, // > 2^31 ms (~34.7 days)
      waitMs: 1000,
    })).operation;
    assert.equal(op.state, "completed");
  } finally {
    await r.close();
  }
});

test("stop bypasses maxInflight BUSY threshold", async () => {
  let releaseHold!: () => void;
  const held = new Promise<void>((r) => { releaseHold = r; });
  const srv = new DeviceServer("stop-bypass", { store: "memory", log: () => undefined });
  const dev = srv.device("rig-1", { resources: ["rig-1/motor"] });
  dev.onStop({ evidence: "reported" }, async () => undefined);
  await srv.start();

  const [c, s] = memoryPair({ serverPeer: { principal: "admin", scopes: ["admin"] } });
  const srvSession = new Session(s, { role: "server", maxInflight: 1, handler: (ctx) => (srv as any).dispatch(ctx) });
  srv.sessions.add(srvSession);
  srvSession.onClose = () => { srv.sessions.delete(srvSession); };
  srvSession.start();
  const client = await Client.fromTransport(c, { strict: true });

  try {
    const dev2 = srv.device("rig-2", { resources: ["rig-2/motor"] });
    dev2.action("wait", { effect: "none", idempotency: "idempotent", maxDurationMs: 5000 }, async () => {
      await held;
      return {};
    });
    const slowReq = client.actionsInvoke("rig-2", "wait", {}, { waitMs: 5000 });
    await new Promise((r) => setTimeout(r, 30));
    await assert.rejects(client.devicesList(), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "BUSY");
    const stopRes = await client.stop("emergency", { scope: "all" });
    assert.ok(stopRes.stops.some((st) => st.deviceId === "rig-1" && st.outcome === "confirmed"));
    releaseHold();
    await slowReq;
  } finally {
    releaseHold();
    await client.close();
    await srv.close();
  }
});
