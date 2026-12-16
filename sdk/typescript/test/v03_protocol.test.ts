/**
 * Tests for BHMS v0.3 protocol features in TypeScript:
 * UCUM compound units, ResourceTopology + transitive leasing/fencing, schemaDigest/effectiveDigest,
 * properties/read leaseId + challenge + bus lock, Programs v0.3 (if/breakIf/let/appendTo/parallel/finally/resumable),
 * segmented JournalStore rotation, and native TLS (tcps:// & wss://).
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash, X509Certificate } from "node:crypto";
import { connectWebSocket, listenWebSocket } from "../src/transport/websocket.js";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import {
  Client,
  DeviceServer,
  JournalStore,
  ResourceTopology,
  compatible,
  convert,
  lookupUnit,
  memoryPair,
  range,
  type ObjectSchema,
} from "../src/index.js";

test("UCUM 95+ unit registry and compound product/quotient conversions", () => {
  assert.ok(Math.abs(convert(6, "mL/min", "uL/s") - 100) < 1e-9);
  assert.ok(Math.abs(convert(180, "deg", "rad") - Math.PI) < 1e-12);
  assert.ok(Math.abs(convert(2.5, "kOhm", "Ohm") - 2500) < 1e-9);
  assert.equal(compatible("m/s2", "mm/s2"), true);
  assert.equal(compatible("m", "s"), false);
  assert.throws(() => convert(1, "m", "s"), (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "UNIT_MISMATCH");
  assert.throws(() => lookupUnit("__proto__"), (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "INVALID_ARGUMENT");
});

test("ResourceTopology transitive leasing, fencing, and schemaDigest vs digest", async () => {
  const srvA = new DeviceServer("topo-srv-a", { store: "memory", leaseMinTtlMs: 50 });
  const devA = srvA.device("cell", {
    description: "Original description",
    resources: ["cell", "arm", "gripper", "laser", "camera"],
    topology: {
      aliases: { z: "gripper" },
      partOf: { gripper: "arm", arm: "cell" },
      exclusiveWith: { laser: ["camera"] },
    },
  });
  devA.property("grip", { unit: "N", evidence: "measured", readEffect: "transaction", requiresLease: true, resources: ["gripper"] }, () => 5);
  devA.action("close_gripper", { effect: "reversible", idempotency: "absolute", maxDurationMs: 500, requiresLease: true, resources: ["gripper"] }, async () => ({ closed: true }));
  devA.action("fire_laser", { effect: "reversible", idempotency: "idempotent", maxDurationMs: 500, requiresLease: true, resources: ["laser"] }, async () => ({ ok: true }));
  devA.action("snap_cam", { effect: "none", idempotency: "idempotent", maxDurationMs: 500, requiresLease: true, resources: ["camera"] }, async () => ({ ok: true }));

  const srvB = new DeviceServer("topo-srv-b", { store: "memory", leaseMinTtlMs: 50 });
  const devB = srvB.device("cell", {
    description: "Edited documentation only",
    includeDigests: true,
    resources: ["cell", "arm", "gripper", "laser", "camera"],
    topology: {
      aliases: { z: "gripper" },
      partOf: { gripper: "arm", arm: "cell" },
      exclusiveWith: { laser: ["camera"] },
    },
  });
  devB.property("grip", { unit: "N", evidence: "measured", readEffect: "transaction", requiresLease: true, resources: ["gripper"] }, () => 5);
  devB.action("close_gripper", { effect: "reversible", idempotency: "absolute", maxDurationMs: 500, requiresLease: true, resources: ["gripper"] }, async () => ({ closed: true }));
  devB.action("fire_laser", { effect: "reversible", idempotency: "idempotent", maxDurationMs: 500, requiresLease: true, resources: ["laser"] }, async () => ({ ok: true }));
  devB.action("snap_cam", { effect: "none", idempotency: "idempotent", maxDurationMs: 500, requiresLease: true, resources: ["camera"] }, async () => ({ ok: true }));

  const dA = devA.description();
  const dB = devB.description();
  assert.ok(dA.schemaDigest);
  assert.ok(dA.effectiveDigest);
  assert.equal(dA.schemaDigest, dB.schemaDigest);
  assert.notEqual(dA.digest, dB.digest);

  await srvA.start();
  const [c1, s1] = memoryPair();
  const [c2, s2] = memoryPair();
  srvA.serve(s1);
  srvA.serve(s2);
  const cli1 = await Client.fromTransport(c1);
  const cli2 = await Client.fromTransport(c2);
  try {
    // Parent lease on "cell" covers "gripper" (alias "z") and blocks conflicting acquires
    const cellLease = await cli1.leasesAcquire(["cell"], 5000);
    await assert.rejects(cli2.leasesAcquire(["z"], 5000, { waitMs: 0 }), (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "LEASE_CONFLICT");

    // Parent lease works on child transaction read with challenge + child action
    const obs = await cli1.propertiesRead("cell", "grip", { leaseId: cellLease.lease.leaseId, challenge: "nonce-1" });
    assert.equal(obs.observation.challenge, "nonce-1");
    assert.equal(obs.observation.value, 5);
    const inv = await cli1.actionsInvoke("cell", "close_gripper", {}, { leaseId: cellLease.lease.leaseId, waitMs: 2000 });
    assert.equal(inv.operation.state, "completed");

    // ExclusiveWith: lease on laser blocks camera; releasing laser raises fence and unblocks camera
    const lLaser = await cli1.leasesAcquire(["laser"], 5000);
    await assert.rejects(cli2.leasesAcquire(["camera"], 5000, { waitMs: 0 }), (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "LEASE_CONFLICT");
    await cli1.leasesRelease(lLaser.lease.leaseId);
    const lCam = await cli2.leasesAcquire(["camera"], 5000);
    assert.equal(lCam.lease.state, "active");
    await assert.rejects(cli1.actionsInvoke("cell", "fire_laser", {}, { leaseId: lLaser.lease.leaseId, waitMs: 1000 }), (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "LEASE_EXPIRED");
  } finally {
    await cli1.close();
    await cli2.close();
    await srvA.close();
  }
});

test("Shared physical bus lock serializes property reads and actions", async () => {
  const srv = new DeviceServer("bus-srv", { store: "memory" });
  const dev = srv.device("i2c-bridge", { resources: ["sensor_a", "act_b"] });
  const events: string[] = [];
  dev.property("temp", { unit: "Cel", evidence: "measured", bus: "i2c-1" }, async () => {
    events.push("read-start");
    await new Promise((r) => setTimeout(r, 30));
    events.push("read-end");
    return 24;
  });
  dev.action("pulse", { effect: "none", idempotency: "idempotent", maxDurationMs: 500, resources: ["act_b"], bus: "i2c-1" }, async () => {
    events.push("act-start");
    await new Promise((r) => setTimeout(r, 30));
    events.push("act-end");
    return { done: true };
  });

  await srv.start();
  const [c, s] = memoryPair();
  srv.serve(s);
  const client = await Client.fromTransport(c);
  try {
    await Promise.all([
      client.actionsInvoke("i2c-bridge", "pulse", {}, { waitMs: 2000 }),
      client.propertiesRead("i2c-bridge", "temp", { fresh: true }),
    ]);
    // Must not interleave (no read-start between act-start and act-end or vice versa)
    assert.ok(
      (events[0] === "act-start" && events[1] === "act-end" && events[2] === "read-start" && events[3] === "read-end") ||
      (events[0] === "read-start" && events[1] === "read-end" && events[2] === "act-start" && events[3] === "act-end"),
      `unexpected interleaving: ${events.join(", ")}`,
    );
  } finally {
    await client.close();
    await srv.close();
  }
});

test("Programs v0.3: if/else, let, breakIf, appendTo, parallel (with overlap rejection), finally, and resumable", async () => {
  const dir = mkdtempSync(join(tmpdir(), "bhms-v03-prg-"));
  const makeServer = (logCalls: string[]) => {
    const srv = new DeviceServer("prg3", { stateDir: dir, store: new JournalStore(join(dir, "journal.jsonl"), "auto", 300) });
    const dev = srv.device("rig", { resources: ["axis_x", "axis_y"] });
    dev.property("pos", { unit: "mm", evidence: "measured" }, () => 10);
    dev.action("step_x", { effect: "reversible", idempotency: "relative", maxDurationMs: 1000, resources: ["axis_x"], input: { dx: range(0, 100, "mm") } }, async (_, { dx }) => {
      logCalls.push(`x:${dx}`);
      await new Promise((r) => setTimeout(r, 20));
      return { x: dx };
    });
    dev.action("step_y", { effect: "reversible", idempotency: "relative", maxDurationMs: 1000, resources: ["axis_y"], input: { dy: range(0, 100, "mm") } }, async (_, { dy }) => {
      logCalls.push(`y:${dy}`);
      await new Promise((r) => setTimeout(r, 20));
      return { y: dy };
    });
    dev.action("cleanup", { effect: "none", idempotency: "idempotent", maxDurationMs: 500 }, async () => {
      logCalls.push("finally");
      return { clean: true };
    });
    return srv;
  };

  const calls: string[] = [];
  const srv = makeServer(calls);
  await srv.start();
  const [c, s] = memoryPair();
  srv.serve(s);
  const client = await Client.fromTransport(c);

  try {
    // 1. Overlapping parallel branches refused
    await assert.rejects(
      client.programsRun({
        arguments: {},
        program: {
          bhmsProgram: "2026-12-15", name: "bad_par", description: "overlap",
          input: { type: "object", additionalProperties: false, properties: {} },
          maxDurationMs: 5000,
          steps: [{ kind: "parallel", branches: [[{ kind: "invoke", deviceId: "rig", action: "step_x", arguments: { dx: 1 } }], [{ kind: "invoke", deviceId: "rig", action: "step_x", arguments: { dx: 2 } }]] }],
        },
      }),
      (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "INVALID_ARGUMENT",
    );

    // 2. Control flow: let, if/else, repeat + breakIf + appendTo, disjoint parallel, finally
    const res = await client.programsRun({
      arguments: { scale: 2 },
      waitMs: 5000,
      program: {
        bhmsProgram: "2026-12-15", name: "v3_flow", description: "all v3 features",
        input: { type: "object", additionalProperties: false, required: ["scale"], properties: { scale: { type: "number", minimum: 1, maximum: 5, "x-bhms-unit": "1" } } } as unknown as ObjectSchema,
        maxDurationMs: 5000,
        steps: [
          { kind: "let", expr: "clamp(${scale} * 5, 0, 20)", saveAs: "dist" },
          { kind: "if", predicate: { left: "${dist}", op: "gt", right: 5 }, then: [{ kind: "let", expr: "'high'", saveAs: "tag" }], else: [{ kind: "let", expr: "'low'", saveAs: "tag" }] },
          {
            kind: "repeat", times: 5, as: "idx",
            steps: [
              { kind: "let", expr: "${idx}", saveAs: "item", appendTo: "items" },
              { kind: "breakIf", predicate: { left: "${idx}", op: "eq", right: 2 } },
            ],
          },
          {
            kind: "parallel",
            branches: [
              [{ kind: "invoke", deviceId: "rig", action: "step_x", arguments: { dx: "${dist}" }, saveAs: "rx" }],
              [{ kind: "invoke", deviceId: "rig", action: "step_y", arguments: { dy: 3 }, saveAs: "ry" }],
            ],
          },
        ],
        finally: [{ kind: "invoke", deviceId: "rig", action: "cleanup", arguments: {} }],
        cleanupDurationMs: 600,
        output: { dist: "${dist}", tag: "${tag}", items: "${items}", rx: "${rx.x}", ry: "${ry.y}" },
      },
    });
    assert.equal(res.operation.state, "completed");
    assert.deepEqual(res.operation.result, { dist: 10, tag: "high", items: [0, 1, 2], rx: 10, ry: 3 });
    assert.ok(calls.includes("finally"));

    // 3. Opt-in resumable program resumes across server restart using segmented JournalStore
    calls.length = 0;
    const resumableOp = await client.programsRun({
      arguments: {},
      program: {
        bhmsProgram: "2026-12-15", name: "resumable_job", description: "resume test",
        input: { type: "object", additionalProperties: false, properties: {} },
        maxDurationMs: 10000,
        resumable: true,
        steps: [
          { kind: "invoke", deviceId: "rig", action: "step_x", arguments: { dx: 7 }, saveAs: "s1" },
          { kind: "sleep", durationMs: 80 },
          { kind: "invoke", deviceId: "rig", action: "step_y", arguments: { dy: 9 }, saveAs: "s2" },
        ],
        output: { first: "${s1.x}", second: "${s2.y}" },
      },
    });
    // Let step 0 finish and checkpoint, pause during sleep
    await new Promise((r) => setTimeout(r, 40));
    assert.deepEqual(calls, ["x:7"]);
    assert.ok((srv.store as JournalStore).rotations > 0, "expected segmented WAL compaction/rotation");
    await client.close();
    await srv.close();

    // Restart server against same dir — step 0 must NOT re-run; step 2 completes
    const srv2 = makeServer(calls);
    await srv2.start();
    const [c2, s2] = memoryPair();
    srv2.serve(s2);
    const cli2 = await Client.fromTransport(c2);
    try {
      const done = await cli2.operationsWait(resumableOp.operation.operationId, 5000);
      assert.equal(done.operation.state, "completed");
      assert.deepEqual(done.operation.result, { first: 7, second: 9 });
      assert.deepEqual(calls, ["x:7", "y:9"]);
    } finally {
      await cli2.close();
      await srv2.close();
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Native TLS listeners tcps:// and wss:// authenticate and serve BHMS v0.3", async () => {
  const dir = mkdtempSync(join(tmpdir(), "bhms-tls-"));
  try {
    const keyPath = join(dir, "srv.key");
    const certPath = join(dir, "srv.crt");
    execFileSync("openssl", [
      "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
      "-keyout", keyPath, "-out", certPath,
      "-subj", "/CN=localhost",
      "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
    ], { stdio: "ignore" });
    const cert = readFileSync(certPath);
    const key = readFileSync(keyPath);
    const der = new X509Certificate(cert).publicKey.export({ type: "spki", format: "der" });
    const pin = "sha256:" + createHash("sha256").update(der).digest("hex");
    const wrong = { ca: cert, spkiFingerprint: "sha256:" + "0".repeat(64) };
    const pinned = { ca: cert, spkiFingerprint: pin };

    // tcps://
    const srvTcp = new DeviceServer("tls-tcp", { store: "memory", token: "tok-tcp" });
    srvTcp.device("s1").property("v", { unit: "1", evidence: "measured" }, () => 77);
    const tcpAddr = await srvTcp.run("tcps://127.0.0.1:0", { tls: { cert, key } });
    await assert.rejects(Client.connect(tcpAddr!, { token: "tok-tcp", tls: wrong }), /SPKI fingerprint/);
    const pinnedTcp = await Client.connect(tcpAddr!, { token: "tok-tcp", tls: pinned });
    await pinnedTcp.close();
    const cliTcp = await Client.connect(tcpAddr!, { token: "tok-tcp", tls: { ca: cert } });
    assert.equal((await cliTcp.propertiesRead("s1", "v")).observation.value, 77);
    await cliTcp.close();
    await srvTcp.close();

    // wss://
    const srvWs = new DeviceServer("tls-ws", { store: "memory", token: "tok-ws" });
    srvWs.device("s2").property("v", { unit: "1", evidence: "measured" }, () => 88);
    const wsAddr = await srvWs.run("wss://127.0.0.1:0", { tls: { cert, key } });
    const cliWs = await Client.connect(`wss://${wsAddr}`, { token: "tok-ws", tls: { ca: cert } });
    assert.equal((await cliWs.propertiesRead("s2", "v")).observation.value, 88);
    await cliWs.close();
    const pinnedWs = await Client.connect(`wss://${wsAddr}`, { token: "tok-ws", tls: pinned });
    await pinnedWs.close();
    await srvWs.close();

    let presented = 0;
    const listener = await listenWebSocket("127.0.0.1", 0, t => { void t.close(); }, {
      tls: { cert, key }, verifyToken: () => { presented++; return true; },
    });
    try {
      const url = "wss://" + listener.address;
      await assert.rejects(Client.connect(url, { token: "fixture", tls: wrong }), /SPKI fingerprint/);
      await assert.rejects(Client.connect(url, { token: "fixture", tls: { ...pinned, servername: "wrong.invalid" } }),
        { code: "ERR_TLS_CERT_ALTNAME_INVALID" });
      await assert.rejects(Client.connect(url, { token: "fixture", tls: { spkiFingerprint: pin } }),
        /self.signed certificate/i);
      await assert.rejects(Client.connect(url, { tls: { ...wrong, rejectUnauthorized: false } }), /certificate verification/);
      await assert.rejects(Client.connect(url, { tls: { spkiFingerprint: "malformed" } }), /invalid SPKI/);
      await assert.rejects(Client.connect("tcp://" + listener.address, { tls: pinned }), /pinning requires/);
      await assert.rejects(connectWebSocket("ws://" + listener.address, { tls: pinned }), /pinning requires/);
      assert.equal(presented, 0);
      await (await connectWebSocket(url, { token: "fixture", tls: pinned })).close();
      assert.equal(presented, 1);
    } finally { await listener.close(); }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
