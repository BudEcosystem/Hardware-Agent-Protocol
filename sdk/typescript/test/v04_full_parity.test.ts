/**
 * BHMS v0.4 TypeScript SDK parity & live C99 Compact v3 wire interop tests.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { spawn } from "node:child_process";
import { test } from "node:test";
import {
  AgentBridge,
  BhmsError,
  BrowserClient,
  Client,
  DeviceServer,
  ELICITATION_META_KEY,
  Gateway,
  HM_CHANNEL,
  HM_HELLO_SESSION_TAG,
  HM_V3_SESSION_TAG,
  HM_V3_RUN_GUARD,
  HM_GUARD_EXPIRED,
  decodeHmResult,
  hmHelloSession,
  HM_KIND_CONTROL,
  HM_MSG,
  HmFrameDecoder,
  Principal,
  decodeCompactBytes,
  decodeHmHello,
  decodeHmStopAck,
  decodeHmHoldAck,
  encodeHmHold,
  encodeHmInvoke,
  decodeHmRunChallenge,
  encodeHmRunPermit,
  decodeHmGuardTrip,
  decodeHmValue,
  decodeWsBinaryFrame,
  encodeCompactBytes,
  encodeHmFrame,
  encodeHmHelloReq,
  encodeHmRead,
  encodeHmStop,
  encodeWsBinaryFrame,
  evalExpr,
  memoryPair,
  range,
  runCli,
  serveHttpOctet,
} from "../src/index.js";

test("v0.4 Streamable HTTP, Agent Manuals, Elicitation, dryRun, batch read, frame mismatch, and stop coupling", async () => {
  const srv = new DeviceServer("v04-workcell", {
    store: "memory",
    leaseMinTtlMs: 50,
    token: "v04-secret",
    oauthResourceMetadata: { resource: "https://lab.example/bhms", authorization_servers: ["https://idp.example"] },
  });
  srv.setManual("# Lab Workcell\n\n## overview\nAutomated arm + projector bench.\n");

  let armStopped = 0;
  let scopeStopped = 0;
  let projectorBlanked = 0;
  const projectedFrames: Buffer[] = [];

  const arm = srv.device("arm-1", {
    capabilities: ["bhms.arm.6dof"],
    resources: ["arm-1/motion"],
    topology: { operates: { "arm-1": ["scope-1"] }, stopCoupledWith: { "arm-1": ["scope-1"] } },
  });
  arm.property("z_mm", { unit: "mm", evidence: "measured" }, () => 12.5);
  arm.property("temp_c", { unit: "Cel", evidence: "measured" }, () => 31.2);
  arm.action("move_pose", {
    effect: "reversible",
    idempotency: "absolute",
    requiresLease: true,
    resources: ["arm-1/motion"],
    maxDurationMs: 2000,
    input: {
      type: "object",
      additionalProperties: false,
      required: ["pose"],
      properties: {
        pose: {
          type: "object",
          additionalProperties: false,
          "x-bhms-frame": "arm_base",
          required: ["frame", "x"],
          properties: {
            frame: { type: "string" },
            x: range(0, 500, "mm"),
          },
        },
      },
    },
  }, async (_ctx, args) => ({ movedTo: (args.pose as { x: number }).x }));
  arm.onStop({ evidence: "reported" }, () => { armStopped += 1; });
  arm.setManual("# Arm Manual\n\n## startup\nHome arm before moving.\n\n## troubleshooting\nClear faults via stop.\n");

  const scope = srv.device("scope-1", {
    capabilities: ["bhms.microscope"],
    resources: ["scope-1/stage"],
    deviceKind: "passive-mediated",
    mediation: { operatedBy: [{ deviceId: "arm-1" }] },
  });
  scope.property("focus_um", { unit: "um", evidence: "estimated" }, () => 100);
  scope.stream("video", { mediaType: "image/png" });
  scope.onStop({ evidence: "reported" }, () => { scopeStopped += 1; });

  const proj = srv.device("projector-1", { capabilities: ["bhms.media.display"], resources: ["projector-1/screen"] });
  proj.sink("display", (_frame, raw) => { projectedFrames.push(Buffer.from(raw)); }, {
    mediaType: "image/png",
    onStop: () => { projectorBlanked += 1; },
  });

  // Register an Elicitation-gated extension
  srv.extension("io.bhms/confirm.v1", { version: "1" }, {
    "io.bhms.confirm.v1/apply": async (params, ctx) => {
      const p = srv.authenticate(ctx);
      const consumed = srv.elicitation.consume(params, p.id);
      if (!consumed) {
        return srv.elicitation.create({
          mode: "form",
          prompt: "Confirm relay activation?",
          principalId: p.id,
          schema: { type: "object", additionalProperties: false, required: ["approved"], properties: { approved: { type: "boolean" } } },
        });
      }
      return { approved: consumed.action === "accept" && consumed.content.approved === true };
    },
  });

  const addr = await srv.run("http://127.0.0.1:0/bhms");
  const baseUrl = `http://${addr}/bhms`;
  let client: Client | undefined;
  let browserClient: BrowserClient | undefined;

  try {
    // RFC 9728 OAuth protected resource metadata + DNS-rebinding Host check
    const metaResp = await fetch(`http://${addr}/.well-known/oauth-protected-resource`);
    assert.equal(metaResp.status, 200);
    const metaJson = (await metaResp.json()) as { resource: string };
    assert.equal(metaJson.resource, "https://lab.example/bhms");

    client = await Client.connect(baseUrl, { token: "v04-secret" });
    browserClient = await BrowserClient.connect(baseUrl, { token: "v04-secret" });
    assert.equal(client.protocolVersion, "2027-01-15");
    assert.ok(client.discovered?.capabilities.manuals);
    assert.ok(client.discovered?.capabilities.elicitation);

    // v0.3 downgrade strips manuals & elicitation
    const v3Disc = await client.request<Record<string, unknown>>("server/discover", { _meta: { "bhms/protocolVersion": "2026-12-15" } });
    assert.equal((v3Disc.capabilities as Record<string, unknown>).manuals, undefined);
    assert.equal((v3Disc.capabilities as Record<string, unknown>).elicitation, undefined);

    // Agent Manuals: TOC + live enforced_constraints + authored startup chapter
    const toc = await client.manualsToc("arm-1");
    const ids = (toc.sections as Array<{ id: string }>).map((s) => s.id);
    assert.equal(ids[0], "enforced_constraints");
    assert.ok(ids.includes("startup"));
    const readM = await client.manualsRead(["enforced_constraints", "startup"], "arm-1");
    const secs = readM.sections as Array<{ id: string; source: string; content: string }>;
    assert.equal(secs[0].source, "machine-synthesized");
    assert.match(secs[0].content, /move_pose/);
    assert.match(secs[1].content, /Home arm/);

    // Batch properties/read + partial devices/describe
    const batch = await client.propertiesReadBatch("arm-1", ["z_mm", "temp_c"]);
    const obsMap = batch.observations as Record<string, { value: number }>;
    assert.equal(obsMap.z_mm.value, 12.5);
    assert.equal(obsMap.temp_c.value, 31.2);
    const partial = await client.request<{ description: Record<string, unknown> }>("devices/describe", { deviceId: "arm-1", sections: ["safety", "deviceKind"] });
    assert.ok(partial.description.safety);
    assert.deepEqual(partial.description.actions, {});

    // x-bhms-frame mismatch -> FRAME_MISMATCH
    const lease = (await client.leasesAcquire(["arm-1/motion"], 5000)).lease;
    await assert.rejects(
      client.actionsDryRun("arm-1", "move_pose", { pose: { frame: "camera_optical", x: 10 } }, { leaseId: lease.leaseId }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "FRAME_MISMATCH",
    );

    // dryRun passes with matching frame without dispatching
    const dry = await client.actionsDryRun("arm-1", "move_pose", { pose: { frame: "arm_base", x: 42 } }, { leaseId: lease.leaseId });
    assert.equal(dry.dryRun, true);
    assert.equal(dry.wouldAdmit, true);
    assert.equal(dry.admitted, true);

    // Delegated sub-lease with allowedActions + listLeases
    const sub = await client.leasesDelegate(lease.leaseId, "token", { allowedActions: ["arm-1/move_pose"], ttlMs: 2000 });
    const subLeaseId = (sub.lease as { leaseId: string }).leaseId;
    await assert.rejects(client.leasesDelegate(subLeaseId, "token", { allowedActions: ["arm-1/other"] }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNAUTHORIZED");
    const nested = await client.leasesDelegate(subLeaseId, "token");
    assert.deepEqual((nested.lease as { allowedActions: string[] }).allowedActions, ["arm-1/move_pose"]);
    const listed = await client.leasesList();
    assert.ok((listed.leases as Array<{ leaseId: string }>).some((l) => l.leaseId === subLeaseId));

    // Invoke under delegated lease -> Ghost Hand emits device.state_perturbed on scope-1
    const inv = await client.actionsInvoke("arm-1", "move_pose", { pose: { frame: "arm_base", x: 42 } }, { leaseId: subLeaseId, waitMs: 2000 });
    assert.equal(inv.operation.state, "completed");
    await client.leasesRelease(subLeaseId);
    const parent = await client.actionsDryRun("arm-1", "move_pose", { pose: { frame: "arm_base", x: 15 } }, { leaseId: lease.leaseId });
    assert.equal(parent.wouldAdmit, true);
    const evs = await client.eventsRead({ types: ["device.state_perturbed"] });
    assert.ok(evs.events.some((e) => e.deviceId === "scope-1"));

    // MCP 2.0 MRTR Elicitation flow
    const step1 = await client.request<Record<string, unknown>>("io.bhms.confirm.v1/apply", {});
    assert.equal(step1.resultType, "input_required");
    const reqState = String(step1.requestState);
    const step2 = await client.request<Record<string, unknown>>("io.bhms.confirm.v1/apply", {
      elicitationResponse: { requestState: reqState, action: "accept", content: { approved: true } },
    });
    assert.equal(step2.approved, true);
    // Replay rejected
    await assert.rejects(
      client.request("io.bhms.confirm.v1/apply", { _meta: { "bhms/protocolVersion": "2027-01-15", [ELICITATION_META_KEY]: { requestState: reqState, action: "accept", content: { approved: true } } } }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "STALE",
    );

    // Bidirectional streams: streams/pipe (scope-1 video -> projector-1 display) + stop blanking
    await client.streamsPipe({ deviceId: "scope-1", stream: "video" }, { deviceId: "projector-1", stream: "display" });
    scope.pushFrame("video", Buffer.from("PNG-FRAME-1"));
    await new Promise((r) => setTimeout(r, 30));
    assert.equal(projectedFrames.length, 1);
    assert.equal(projectedFrames[0].toString(), "PNG-FRAME-1");

    // ws-binary v2 with ptsNs roundtrip
    const binV2 = encodeWsBinaryFrame("str-1", 7, "image/png", Buffer.from("abc"), 123_456_789n);
    const decV2 = decodeWsBinaryFrame(binV2);
    assert.equal(decV2.ptsNs, 123_456_789);
    assert.equal(decV2.payload.toString(), "abc");

    // Portable let.expr (Python ternary + ** + // + casts)
    assert.equal(evalExpr("'high' if x > 10 else 'low'", { x: 15 }), "high");
    assert.equal(evalExpr("int(2 ** 4 // 3)", {}), 5);

    // Cascading stopCoupledWith: stopping arm-1 also stops scope-1!
    const stopRes = await client.stop("cascade test", { deviceIds: ["arm-1"], waitMs: 1000 });
    assert.equal(armStopped, 1);
    assert.equal(scopeStopped, 1);
    assert.equal(stopRes.stops.length, 2);
    assert.equal(projectorBlanked, 1, "source loss must blank the dependent display");

    // BrowserClient.stop("all") sends { scope: "all" } cleanly and blanks projector!
    const allStop = await browserClient.stop("all", "browser e-stop", 1000);
    assert.ok(allStop.stops.length >= 3);
    assert.equal(projectorBlanked, 2, "a separate all-device stop must also blank it");

    // AgentBridge: default 8 core tools + opt-in manualTool + anthropicTools()
    const bridge = new AgentBridge(client, { manualTool: true });
    assert.equal(bridge.tools().length, 9);
    assert.equal(bridge.anthropicTools().length, 9);
    const manRes = await bridge.callTool("bhms_manual", { device_id: "arm-1", sections: ["enforced_constraints"] });
    assert.equal(manRes.isError, undefined);
    assert.equal(manRes.content[0].type, "text");
    assert.match((manRes.content[0] as { type: "text"; text: string }).text, /move_pose/);

    // CLI manual & dry-run smoke test
    const lines: string[] = [];
    const rc = await runCli(["--url", baseUrl, "--token", "v04-secret", "manual", "arm-1", "startup"], {
      out: (l) => lines.push(l),
      err: (l) => lines.push(l),
    });
    assert.equal(rc, 0);
    assert.match(lines.join("\n"), /Home arm/);
  } finally {
    await browserClient?.close();
    await client?.close();
    await srv.close();
  }
});

test("v0.4 HTTP-octet POST /streams/:id sink ingest and BlobStore creator ownership", async () => {
  const srv = new DeviceServer("octet-v04", {
    store: "memory",
    policy: (peer) => new Principal(peer.principal, ["read", "blobs:write"]),
  });
  const got: Buffer[] = [];
  const disp = srv.device("disp-1", { capabilities: ["bhms.media.display"], resources: ["disp-1/screen"] });
  disp.sink("video", (_f, raw) => { got.push(Buffer.from(raw)); });
  await srv.start();
  const octet = await serveHttpOctet("127.0.0.1", 0, srv.blobs, srv.streams);
  try {
    const desc = srv.streams.open({ deviceId: "disp-1", source: "video", direction: "sink", delivery: "http-octet" });
    const resp = await fetch(`http://${octet.address}/streams/${encodeURIComponent(desc.streamId)}`, {
      method: "POST",
      headers: { "Content-Type": "image/png", "BHMS-PTS-Ns": "9999" },
      body: new Uint8Array(Buffer.from("HTTP-SINK-FRAME")),
    });
    assert.equal(resp.status, 200);
    assert.equal(got.length, 1);
    assert.equal(got[0].toString(), "HTTP-SINK-FRAME");

    // Creator ownership on blobs/delete
    const b = srv.blobs.write(Buffer.from("mine"), "text/plain", 10_000, "alice");
    assert.throws(
      () => srv.blobs.delete(b.blobId, { principalId: "bob", isAdmin: false }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNAUTHORIZED",
    );
    assert.equal(srv.blobs.delete(b.blobId, { principalId: "alice", isAdmin: false }), true);
  } finally {
    await octet.close();
    await srv.close();
  }
});

test("v0.4 Compact HM framing, bytes and session negotiation", () => {
  // Pure codec unit check for HM framing + BHMS_BYTES
  const rawBytes = encodeCompactBytes(Buffer.from([0xaa, 0x7e, 0x7d, 0x55]));
  assert.deepEqual(decodeCompactBytes(rawBytes).data, Buffer.from([0xaa, 0x7e, 0x7d, 0x55]));
  const dec = new HmFrameDecoder();
  const wire = encodeHmFrame({ kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session: 0n, sequence: 1, payload: encodeHmHelloReq(0x12345678) });
  const frames = dec.feed(wire);
  assert.equal(frames.length, 1);
  assert.equal(frames[0].payload[0], HM_MSG.HELLO_REQ);

  const hello = Buffer.alloc(26);
  hello.set([HM_MSG.HELLO, 3]);
  hello.writeUInt32LE(7, 11);
  hello.writeUInt32LE(0xfedcba98, 15);
  assert.equal(hmHelloSession(decodeHmHello(hello)), 7n);
  hello[25] = HM_V3_SESSION_TAG;
  assert.equal(hmHelloSession(decodeHmHello(hello)), 0xfedcba9800000007n);
  assert.throws(() => decodeHmHello(hello.subarray(0, 24)), RangeError);
  assert.throws(() => decodeHmHello(Buffer.concat([hello, Buffer.alloc(1)])), RangeError);
  hello.writeUInt32LE(0, 15);
  assert.throws(() => hmHelloSession(decodeHmHello(hello)), RangeError);
});

test("HOLD binds the live handle and rejects truncated or wrapped fields", () => {
  assert.equal(encodeHmHold(1, 42).toString("hex"), "07012a000000");
  assert.equal(encodeHmHold(0, 0x87654321, 0x1234).toString("hex"), "0700214365873412");
  assert.deepEqual(decodeHmHoldAck(Buffer.from("8604013412", "hex")), { resourceMask: 4, status: 1, handle: 0x1234 });
  for (const hex of ["86040134", "8604010000", "860401341200", "8600013412"]) {
    assert.throws(() => decodeHmHoldAck(Buffer.from(hex, "hex")), RangeError);
  }
  assert.throws(() => encodeHmHold(257, 42), RangeError);
  assert.throws(() => encodeHmHold(1, 2 ** 32), RangeError);
  assert.throws(() => encodeHmHold(1, 1, 0), RangeError);
});

test("Compact v3 guarded motion wire vectors", () => {
  const r = decodeHmRunChallenge(Buffer.from("8734122143658703000000ee02", "hex"));
  assert.deepEqual(r, { handle: 0x1234, fence: 0x87654321, round: 3, durationMs: 750 });
  assert.equal(encodeHmInvoke(r.handle, 2, Buffer.alloc(0), { guarded: true, fence: r.fence, ttlMs: 500 }).toString("hex"),
               "0934120221436587f401");
  assert.equal(encodeHmRunPermit({ ...r, durationMs: 500 }).toString("hex"), "0834122143658703000000f401");
  assert.deepEqual(decodeHmGuardTrip(Buffer.from("8834122143658701", "hex")), { handle: r.handle, fence: r.fence, status: 1 });
  for (const bad of [{ handle: 0 }, { round: 2 ** 32 }, { fence: -1 }, { durationMs: 65536 }, { durationMs: 1.5 }]) {
    assert.throws(() => encodeHmRunPermit({ ...r, ...bad }), RangeError);
  }
  assert.throws(() => encodeHmInvoke(1, 2, Buffer.alloc(0), { guarded: true }), RangeError);
  assert.throws(() => decodeHmGuardTrip(Buffer.from("8834122143658702", "hex")), RangeError);
  assert.throws(() => decodeHmRunChallenge(Buffer.from("8734122143658700000000ee02", "hex")), RangeError);
});

test("TypeScript grants one permit to a native C bench and recovers the timeout", async (t) => {
  const bin = process.env.BHMS_SIM_BENCH;
  if (!bin) return t.skip("Set BHMS_SIM_BENCH to the built C bench simulator");
  assert.ok(existsSync(bin));
  const board = spawn(bin, ["--run-guard"], { stdio: ["pipe", "pipe", "pipe"] });
  const timer = setTimeout(() => board.kill(), 5000);
  const decoder = new HmFrameDecoder();
  let session = 0n;
  let sequence = 0;
  let sawRefresh = false;
  let result: ReturnType<typeof decodeHmResult> | undefined;
  const send = (payload: Buffer) => board.stdin.write(encodeHmFrame({
    kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session, sequence: ++sequence, payload,
  }));
  try {
    send(encodeHmHelloReq(47, { flags: HM_HELLO_SESSION_TAG }));
    for await (const chunk of board.stdout) {
      for (const frame of decoder.feed(chunk)) {
        const p = frame.payload;
        if (p[0] === HM_MSG.HELLO) {
          const hello = decodeHmHello(p);
          assert.equal(hello.nonce, 47);
          assert.ok(hello.v3Caps & HM_V3_RUN_GUARD);
          assert.equal(hello.digest8.toString("hex"), "b46c4a6b50ca0c5f");
          session = hmHelloSession(hello);
          assert.equal(frame.session, session);
          const args = Buffer.alloc(4);
          args.writeUInt16LE(3000);
          send(encodeHmInvoke(1, 1, args, { guarded: true, fence: 17 }));
          continue;
        }
        assert.equal(frame.session, session);
        if (p[0] === HM_MSG.RUN_CHALLENGE) {
          const challenge = decodeHmRunChallenge(p);
          assert.equal(challenge.handle, 1);
          assert.equal(challenge.fence, 17);
          assert.equal(challenge.durationMs, 750);
          if (challenge.round === 1) send(encodeHmRunPermit(challenge));
          else sawRefresh = true;
        } else if (p[0] === HM_MSG.RESULT) {
          result = decodeHmResult(p);
        } else if (p[0] === HM_MSG.GUARD_TRIP) {
          assert.ok(sawRefresh);
          assert.deepEqual(decodeHmGuardTrip(p), { handle: 1, fence: 17, status: 1 });
          assert.equal(result?.state, 5); // canceled
          assert.equal(result?.fault, HM_GUARD_EXPIRED);
          return;
        } else {
          assert.equal(p[0], HM_MSG.STATUS);
        }
      }
    }
    assert.fail("Native simulator exited before the trip report");
  } finally {
    clearTimeout(timer);
    board.kill();
  }
});

test("v0.4 C99 and TypeScript Compact v3 wire interop with sim_universal_mcu", async (t) => {
  const simBin = process.env.BHMS_SIM_UNIVERSAL ?? "/tmp/build_sdk_c/sim_universal_mcu";
  if (!process.env.BHMS_SIM_UNIVERSAL && !existsSync(simBin)) {
    t.skip("Set BHMS_SIM_UNIVERSAL to the built C simulator");
    return;
  }
  assert.ok(existsSync(simBin), "BHMS_SIM_UNIVERSAL does not point to a simulator");
  const child = spawn(simBin, [], { stdio: ["pipe", "pipe", "pipe"] });
  const rxDec = new HmFrameDecoder();
  const rxQueue: ReturnType<HmFrameDecoder["feed"]> = [];
  let notify: (() => void) | undefined;
  child.stdout.on("data", (chunk: Buffer) => {
    const got = rxDec.feed(chunk);
    if (got.length > 0) {
      rxQueue.push(...got);
      notify?.();
      notify = undefined;
    }
  });
  const nextFrame = async (timeoutMs = 2000) => {
    const deadline = Date.now() + timeoutMs;
    while (rxQueue.length === 0) {
      const rem = deadline - Date.now();
      if (rem <= 0) throw new Error("timeout waiting for C99 HM frame");
      await new Promise<void>((r) => {
        const t = setTimeout(r, rem);
        t.unref();
        notify = () => { clearTimeout(t); r(); };
      });
    }
    return rxQueue.shift()!;
  };

  try {
    // 1. Send real HM HDLC HELLO_REQ (v3) -> receive C99 HELLO v3!
    const helloWire = encodeHmFrame({ kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session: 1n, sequence: 1, payload: encodeHmHelloReq(42, { version: 3 }) });
    child.stdin.write(helloWire);
    const f1 = await nextFrame();
    const hello = decodeHmHello(f1.payload);
    assert.equal(hello.version, 3);
    assert.equal(hello.nonce, 42);
    assert.equal(hello.digest8.length, 8);

    // 2. Send real HM READ (prop 0 = uptime_ms) with v3 challenge -> receive C99 VALUE with echoed challenge!
    const readWire = encodeHmFrame({ kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session: 1n, sequence: 2, payload: encodeHmRead(7, 0, { fresh: true, challenge: 0xCAFEBABE }) });
    child.stdin.write(readWire);
    const f2 = await nextFrame();
    const val = decodeHmValue(f2.payload);
    assert.equal(val.request, 7);
    assert.equal(val.prop, 0);
    assert.equal(val.challenge, 0xCAFEBABE);

    // 3. Send real HM STOP -> receive C99 STOP_ACK confirmed!
    const stopWire = encodeHmFrame({ kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session: 1n, sequence: 3, payload: encodeHmStop(9, 1) });
    child.stdin.write(stopWire);
    const f3 = await nextFrame();
    const sack = decodeHmStopAck(f3.payload);
    assert.equal(sack.token, 9);
    assert.equal(sack.outcome, 1); // confirmed

    // Explicit negotiation changes the frame context while preserving the boot counter.
    const nonce = 0xedcba987;
    child.stdin.write(encodeHmFrame({ kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session: f1.session,
      sequence: 4, payload: encodeHmHelloReq(nonce, { flags: HM_HELLO_SESSION_TAG }) }));
    const f4 = await nextFrame();
    const tagged = decodeHmHello(f4.payload);
    assert.equal(tagged.nonce, nonce);
    assert.equal(tagged.epoch, hello.epoch);
    assert.ok(tagged.v3Caps & HM_V3_SESSION_TAG);
    const session = hmHelloSession(tagged);
    assert.equal(f4.session, session);
    child.stdin.write(readWire);
    const refused = await nextFrame();
    assert.equal(refused.session, session);
    assert.equal(refused.payload[0], HM_MSG.ERROR);
    assert.equal(refused.payload[4], 9); // SESSION_MISMATCH
    child.stdin.write(encodeHmFrame({ kind: HM_KIND_CONTROL, channel: HM_CHANNEL, session,
      sequence: 5, payload: encodeHmRead(8, 0, { fresh: true, challenge: 333 }) }));
    const f5 = await nextFrame();
    assert.equal(f5.session, session);
    assert.equal(decodeHmValue(f5.payload).challenge, 333);
  } finally {
    child.kill("SIGKILL");
  }
});

test("v0.4 Gateway TOCTOU lease serialization and cascading stopCoupledWith", async () => {
  const srv = new DeviceServer("gw-up", { store: "memory", leaseMinTtlMs: 50 });
  let stopsA = 0;
  let stopsB = 0;
  const devA = srv.device("arm", { capabilities: ["bhms.arm"], resources: ["arm/motion"], topology: { stopCoupledWith: { arm: ["scope"] } } });
  devA.property("x", { unit: "mm", evidence: "measured" }, () => 1);
  devA.onStop({ evidence: "reported" }, () => { stopsA += 1; });
  const devB = srv.device("scope", { capabilities: ["bhms.scope"], resources: ["scope/stage"] });
  devB.property("z", { unit: "um", evidence: "measured" }, () => 2);
  devB.onStop({ evidence: "reported" }, () => { stopsB += 1; });
  await srv.start();
  const [cUp, sUp] = memoryPair();
  srv.serve(sUp);
  const upClient = await Client.fromTransport(cUp);
  const gw = new Gateway({ name: "gw-v04" });
  await gw.mountClient("cell", upClient);
  const [cGw, sGw] = memoryPair();
  gw.serve(sGw);
  const gwClient = await Client.fromTransport(cGw);
  try {
    // Concurrent acquire race on same resource: exactly ONE succeeds, second gets LEASE_CONFLICT!
    const [r1, r2] = await Promise.allSettled([
      gwClient.leasesAcquire(["cell/arm/motion"], 3000, { waitMs: 0 }),
      gwClient.leasesAcquire(["cell/arm/motion"], 3000, { waitMs: 0 }),
    ]);
    const okCount = [r1, r2].filter((r) => r.status === "fulfilled").length;
    const failCount = [r1, r2].filter((r) => r.status === "rejected").length;
    assert.equal(okCount, 1);
    assert.equal(failCount, 1);

    // Stopping cell/arm cascades to cell/scope!
    const st = await gwClient.stop("gw cascade", { deviceIds: ["cell/arm"], waitMs: 1000 });
    assert.equal(st.stops.length, 2);
    assert.equal(stopsA, 1);
    assert.equal(stopsB, 1);
  } finally {
    await gwClient.close();
    await gw.close();
    await srv.close();
  }
});
