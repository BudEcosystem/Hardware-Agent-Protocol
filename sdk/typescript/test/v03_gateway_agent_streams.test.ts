/**
 * Tests for BHMS v0.3 Gateway, CompactBridge v3, Blobs & Streams (inline/blob-ref/ws-binary/http-octet),
 * AgentBridge (sessionLeaseTool + MCP ImageContent), and CLI runner.
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { gatewayPolicy } from "../src/server/authority.js";
import {
  AgentBridge,
  Client,
  COMPACT_CHANNEL_EVT,
  COMPACT_CHANNEL_MULTIDROP,
  COMPACT_MSG,
  COMPACT_TAG,
  COMPACT_VERSION_V3,
  CompactBridge,
  DeviceServer,
  Gateway,
  Principal,
  decodeCobs,
  type ObjectSchema,
  decodeCompactFrame,
  decodeCompactValue,
  decodeWsBinaryFrame,
  encodeCompactFrame,
  encodeCompactValue,
  encodeHello,
  encodeWsBinaryFrame,
  hashDigest8,
  httpOctetGetBlob,
  httpOctetPullFrame,
  httpOctetPutBlob,
  memoryPair,
  range,
  runCli,
  serveHttpOctet,
} from "../src/index.js";

test("closing camera sessions releases their queues and bounds history without retiring an active feed", async () => {
  const srv = new DeviceServer("history", { store: "memory" });
  await srv.start();
  const m = srv.streams;
  try {
    const keep = m.open({ deviceId: "cam", source: "keep" });
    const ids: string[] = [];
    for (let i = 0; i < 100; ++i) {
      const s = m.open({ deviceId: "cam", source: "output" });
      ids.push(s.streamId);
      m.push("cam", "output", Buffer.from("payload"));
      assert.equal(m.close(s.streamId), true);
      assert.equal(m.stats(s.streamId).buffered, 0);
    }
    assert.equal(m.stats(keep.streamId).closed, false);
    assert.throws(() => m.stats(ids[35]), /unknown stream/);
    assert.equal(m.stats(ids[36]).closed, true);
    const sink = m.open({ deviceId: "panel", source: "display", direction: "sink" });
    await m.pushSink(sink.streamId, Buffer.from("final"), { eos: true });
    assert.equal((await m.pullRaw(sink.streamId))[0].raw.toString(), "final");
  } finally { await srv.close(); }
});

test("device and HTTP media share stream ownership, sink grants and upload ownership", async () => {
  const srv = new DeviceServer("viewers", { store: "memory" });
  const scopes = ["read", "streams:write", "blobs:write"];
  srv.device("cam", { resources: ["sensor"] });
  srv.device("screen", { resources: ["panel"] });
  await srv.start();
  const connect = async (principal: string) => {
    const [peer, server] = memoryPair({ serverPeer: { principal, scopes } });
    srv.serve(server);
    return Client.fromTransport(peer);
  };
  const a = await connect("one"), b = await connect("two");
  const actors = new Map(["one", "two"].map(id => [id, new Principal(id, scopes)]));
  const http = await serveHttpOctet("127.0.0.1", 0, srv.blobs, srv.streams, {
    authenticatePrincipal: token => token ? actors.get(token) : undefined,
  });
  const base = "http://" + http.address;
  const request = (token: string, path: string, method = "GET") => fetch(base + path, {
    headers: { Authorization: "Bearer " + token }, method, body: method === "POST" ? "picture" : undefined,
  });
  try {
    const id = (await a.streamsOpen("cam", "rgb", { delivery: "http-octet" })).stream.streamId;
    srv.streams.push("cam", "rgb", Buffer.from("frame"));
    await assert.rejects(b.streamsPull(id), /another principal/);
    await assert.rejects(b.streamsStats(id), /another principal/);
    await assert.rejects(b.streamsClose(id), /another principal/);
    assert.equal((await request("missing", "/streams/" + id)).status, 401);
    assert.equal((await request("two", "/streams/" + id)).status, 403);
    assert.equal((await httpOctetPullFrame(base, id, { token: "one" }))?.data.toString(), "frame");
    const sink = (await a.streamsOpen("screen", "image", { direction: "sink" })).stream.streamId;
    await assert.rejects(b.streamsPush(sink, { dataBase64: "YWJj" }), /another principal/);
    assert.equal((await request("two", "/streams/" + sink, "POST")).status, 403);
    assert.equal((await request("one", "/streams/" + sink, "POST")).status, 200);
    const blob = await httpOctetPutBlob(base, Buffer.from("frame"), "image/png", { token: "one" });
    assert.equal((await request("two", "/blobs/" + blob.blobId, "DELETE")).status, 403);
    assert.equal((await request("one", "/blobs/" + blob.blobId, "DELETE")).status, 200);
    actors.set("one", new Principal("one", ["read"]));
    assert.equal((await request("one", "/streams/" + sink, "POST")).status, 403);
    const { pipe } = await a.streamsPipe({ deviceId: "cam", stream: "rgb" }, { deviceId: "screen", stream: "image" });
    const pipeId = (pipe as { pipeId: string }).pipeId;
    await assert.rejects(b.streamsClose({ pipeId }), /another principal/);
    assert.equal((await a.streamsClose({ pipeId })).closed, true);
  } finally {
    await http.close();
    await a.close();
    await b.close();
    await srv.close();
  }
});

test("Blobs & Streams across inline-base64, blob-ref, ws-binary, and http-octet", async () => {
  const srv = new DeviceServer("stream-dev", { store: "memory" });
  const cam = srv.device("cam-1", { capabilities: ["bhms.vision.camera"], resources: ["cam-1"] });
  cam.stream("rgb", { mediaType: "image/png" });
  cam.property("gain", { unit: "1", evidence: "reported" }, () => 1);
  cam.action("snap", { effect: "none", idempotency: "idempotent", maxDurationMs: 500 }, async () => {
    const png = Buffer.from([137, 80, 78, 71, 1, 2, 3, 4]);
    const b = srv.blobs.write(png, "image/png");
    return { blobId: b.blobId, mediaType: "image/png" };
  });

  const addr = await srv.run("ws://127.0.0.1:0");
  const octet = await serveHttpOctet("127.0.0.1", 0, srv.blobs, srv.streams);
  const token = srv.opts.token!;
  const wsBinFrames: Array<ReturnType<typeof decodeWsBinaryFrame>> = [];
  const client = await Client.connect(`ws://${addr}`, {
    token,
    onBinary: (buf) => { wsBinFrames.push(decodeWsBinaryFrame(buf)); },
  });

  try {
    // Blobs RPC roundtrip + slicing
    const payload = Buffer.from("hello-binary-blob");
    const wr = await client.blobsWrite(payload.toString("base64"), "application/octet-stream");
    assert.equal(wr.blob.byteLength, payload.length);
    const rd = await client.blobsRead(wr.blob.blobId, { offset: 6, length: 6 });
    assert.equal(Buffer.from(rd.dataBase64, "base64").toString("utf8"), "binary");
    assert.equal((await client.blobsDelete(wr.blob.blobId)).deleted, true);

    const transports = client.discovered!.capabilities.streams!.transports;
    assert.ok(transports.includes("inline-base64") && !transports.includes("unix-shm"));
    await assert.rejects(client.streamsOpen("cam-1", "rgb", { delivery: "unix-shm" }), { bhmsCode: "UNSUPPORTED" });

    // Inline base64 stream + drop-oldest policy
    const sInline = await client.streamsOpen("cam-1", "rgb", { delivery: "inline-base64", maxBuffered: 2, dropPolicy: "drop-oldest" });
    cam.pushFrame("rgb", Buffer.from("f1"));
    cam.pushFrame("rgb", Buffer.from("f2"));
    cam.pushFrame("rgb", Buffer.from("f3"));
    const pulled = await client.streamsPull(sInline.stream.streamId, { maxFrames: 4, timeoutMs: 50 });
    assert.equal(pulled.dropped, 1);
    assert.equal((await client.streamsPull(sInline.stream.streamId, { timeoutMs: 1 })).dropped, 1);
    assert.equal(pulled.frames.length, 2);
    assert.equal(Buffer.from(pulled.frames[0].dataBase64!, "base64").toString(), "f2");
    await client.streamsClose(sInline.stream.streamId);

    // blob-ref stream
    const sBlob = await client.streamsOpen("cam-1", "rgb", { delivery: "blob-ref", maxBuffered: 4 });
    cam.pushFrame("rgb", Buffer.from("blob-frame"));
    const pBlob = await client.streamsPull(sBlob.stream.streamId, { maxFrames: 1, timeoutMs: 50 });
    assert.ok(pBlob.frames[0].blobId);
    const br = await client.blobsRead(pBlob.frames[0].blobId!);
    assert.equal(Buffer.from(br.dataBase64, "base64").toString(), "blob-frame");
    await client.streamsClose(sBlob.stream.streamId);

    // ws-binary live frame delivery (and codec parity)
    const sWs = await client.streamsOpen("cam-1", "rgb", { delivery: "ws-binary", maxBuffered: 4 });
    cam.pushFrame("rgb", Buffer.from("ws-fast-bytes"), { ptsNs: 987654321 });
    await new Promise((r) => setTimeout(r, 40));
    assert.equal(wsBinFrames.length, 1);
    assert.equal(wsBinFrames[0].streamId, sWs.stream.streamId);
    assert.equal(wsBinFrames[0].ptsNs, 987654321);
    assert.equal(wsBinFrames[0].payload.toString(), "ws-fast-bytes");
    assert.equal(decodeWsBinaryFrame(encodeWsBinaryFrame("sid", 9n as unknown as number, "image/jpeg", Buffer.from("x"))).mediaType, "image/jpeg");
    await client.streamsClose(sWs.stream.streamId);

    // http-octet sideband
    const octetBase = `http://${octet.address}`;
    const ob = await httpOctetPutBlob(octetBase, Buffer.from("octet-payload"), "application/octet-stream");
    assert.equal((await httpOctetGetBlob(octetBase, ob.blobId)).toString(), "octet-payload");
    const sHttp = await client.streamsOpen("cam-1", "rgb", { delivery: "http-octet", maxBuffered: 4 });
    cam.pushFrame("rgb", Buffer.from("octet-frame"));
    const pulledOctet = await httpOctetPullFrame(octetBase, sHttp.stream.streamId, { timeoutMs: 200 });
    assert.ok(pulledOctet);
    assert.equal(pulledOctet!.data.toString(), "octet-frame");
    await client.streamsClose(sHttp.stream.streamId);
  } finally {
    await client.close();
    await octet.close();
    await srv.close();
  }
});

test("Gateway mounts multiple upstreams, enforces cross-namespace topology/leases/programs, and propagates stop", async () => {
  const srvA = new DeviceServer("srv-a", { store: "memory", leaseMinTtlMs: 50, policy: gatewayPolicy });
  const devA = srvA.device("stage", { capabilities: ["bhms.axis"], resources: ["motor_a"] });
  let stopsA = 0;
  let samples = 0;
  devA.property("fifo", { unit: "1", evidence: "reported", readEffect: "transaction",
    requiresLease: true, resources: ["motor_a"] }, () => ++samples);
  devA.action("mark", { effect: "reversible", idempotency: "absolute", maxDurationMs: 500,
    requiresLease: true, resources: ["motor_a"], requiresFresh: { fifo: 5000 } }, () => assert.fail("preview dispatched"));
  devA.property("pos", { unit: "mm", evidence: "measured" }, () => 12);
  devA.action("move", { effect: "reversible", idempotency: "absolute", maxDurationMs: 500, requiresLease: true, resources: ["motor_a"], input: { target: range(0, 100, "mm") } }, async (_, { target }) => ({ pos: target }));
  devA.onStop({ evidence: "reported" }, () => { stopsA += 1; });

  const srvB = new DeviceServer("srv-b", { store: "memory", leaseMinTtlMs: 50, policy: gatewayPolicy });
  const devB = srvB.device("laser", { capabilities: ["bhms.laser"], resources: ["beam"] });
  let stopsB = 0;
  devB.property("power", { unit: "mW", evidence: "measured" }, () => 50);
  devB.action("fire", { effect: "reversible", idempotency: "absolute", maxDurationMs: 500, requiresLease: true, resources: ["beam"] }, async () => ({ fired: true }));
  devB.onStop({ evidence: "reported" }, () => { stopsB += 1; });

  await srvA.start();
  await srvB.start();
  const [ca, sa] = memoryPair();
  const [cb, sb] = memoryPair();
  srvA.serve(sa);
  srvB.serve(sb);
  const upClientA = await Client.fromTransport(ca);
  const upClientB = await Client.fromTransport(cb);

  const gw = new Gateway({ name: "lab-gw" });
  await gw.mountClient("alpha", upClientA);
  await gw.mountClient("beta", upClientB);
  gw.addTopology({ exclusiveWith: { "alpha/motor_a": ["beta/beam"] } });

  const [cgw, sgw] = memoryPair();
  gw.serve(sgw);
  const gwClient = await Client.fromTransport(cgw);

  try {
    const disc = await gwClient.discover();
    assert.equal(disc.capabilities.gateway?.upstreams, 2);
    assert.equal(disc.capabilities.topology, true);
    const list = await gwClient.devicesList();
    assert.deepEqual(list.devices.map((d) => d.deviceId), ["alpha/stage", "beta/laser"]);

    // Cross-namespace exclusiveWith blocks conflicting lease acquisition
    const locked = await gwClient.propertiesReadBatch("alpha/stage", ["pos", "fifo"], { fresh: true });
    assert.equal(locked.errors?.fifo.bhmsCode, "LEASE_REQUIRED");
    assert.equal(samples, 0);
    const lA = await gwClient.leasesAcquire(["alpha/motor_a"], 5000);
    await assert.rejects(
      gwClient.leasesAcquire(["beta/beam"], 5000, { waitMs: 0 }),
      (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === "LEASE_CONFLICT",
    );

    // Properties/read with challenge + actions/invoke using gateway leaseId
    const rd = await gwClient.propertiesRead("alpha/stage", "pos", { challenge: "gw-nonce" });
    assert.equal(rd.observation.challenge, "gw-nonce");
    const pin = (await gwClient.devicesDescribe("alpha/stage")).description.digest;
    const opts = { leaseId: lA.lease.leaseId, descriptionDigest: pin };
    const code = (expected: string) => (e: unknown) => (e as { bhmsCode?: string }).bhmsCode === expected;
    await assert.rejects(gwClient.actionsDryRun("alpha/stage", "mark", {}, opts), code("STALE"));
    const batch = await gwClient.propertiesReadBatch("alpha/stage", ["pos", "fifo", "fifo"],
      { fresh: true, leaseId: opts.leaseId });
    assert.equal(batch.errors, undefined);
    assert.equal(batch.observations?.fifo.value, 1);
    assert.equal((await gwClient.actionsDryRun("alpha/stage", "mark", {}, opts)).admitted, true);
    assert.equal(samples, 1);
    const unsupported = { ...opts, require: { effect: "verified" as const } };
    await assert.rejects(gwClient.actionsDryRun("alpha/stage", "move", { target: 25 }, unsupported), code("UNSUPPORTED"));
    await assert.rejects(gwClient.actionsInvoke("alpha/stage", "move", { target: 25 }, unsupported), code("UNSUPPORTED"));
    await assert.rejects(gwClient.actionsDryRun("alpha/stage", "move", { target: 25 },
      { ...opts, descriptionDigest: devA.description().digest }), code("STALE"));
    const inv = await gwClient.actionsInvoke("alpha/stage", "move", { target: 25 }, { ...opts, operationKey: "pinned", waitMs: 2000 });
    assert.equal(inv.operation.state, "completed");
    await assert.rejects(gwClient.actionsInvoke("alpha/stage", "move", { target: 25 },
      { ...unsupported, operationKey: "pinned" }), code("KEY_CONFLICT"));

    // Gateway multi-upstream program execution
    const progRes = await gwClient.programsRun({
      leaseId: lA.lease.leaseId,
      waitMs: 5000,
      arguments: { step: 30 },
      program: {
        bhmsProgram: "2026-12-15",
        name: "gw_combo",
        description: "Move alpha and read beta",
        input: { type: "object", additionalProperties: false, required: ["step"], properties: { step: { type: "number", minimum: 0, maximum: 50, "x-bhms-unit": "mm" } } } as unknown as ObjectSchema,
        maxDurationMs: 2000,
        steps: [
          { kind: "invoke", deviceId: "alpha/stage", action: "move", arguments: { target: "${step}" }, saveAs: "mv" },
          { kind: "read", deviceId: "beta/laser", property: "power", saveAs: "pwr" },
        ],
        output: { moved: "${mv.pos}", power: "${pwr.value}" },
      },
    });
    assert.equal(progRes.operation.state, "completed");
    assert.equal(progRes.operation.effect, "unverified");
    assert.deepEqual(progRes.operation.result, { moved: 30, power: 50 });

    // Emergency stop propagates to both upstreams and revokes gateway leases
    const stopped = await gwClient.stop("e-stop", { scope: "all", waitMs: 2000 });
    assert.equal(stopped.stops.length, 2);
    assert.equal(stopsA, 1);
    assert.equal(stopsB, 1);
  } finally {
    await gwClient.close();
    await gw.close();
    await srvA.close();
    await srvB.close();
  }
});

test("CompactBridge v3 encodes/decodes multi-drop HELLO v3, READ challenge, HOLD, and U64/I64/BYTES", async () => {
  // Value tag roundtrip: U64, I64, BYTES, Q16, MAP
  for (const val of [9_007_199_254_740_993n, -9_007_199_254_740_993n, Buffer.from([1, 2, 3, 255]), { k: "v", n: 42 }]) {
    const enc = encodeCompactValue(val);
    const dec = decodeCompactValue(enc);
    if (Buffer.isBuffer(val)) assert.deepEqual(dec.value, val);
    else assert.deepEqual(dec.value, val);
  }

  // Simulated Compact v3 multi-drop node=7
  let bridge!: CompactBridge;
  bridge = new CompactBridge((txFrame) => {
    const pkt = decodeCompactFrame(txFrame);
    assert.equal(pkt.version, COMPACT_VERSION_V3);
    assert.equal(pkt.channel, COMPACT_CHANNEL_MULTIDROP);
    assert.equal(pkt.nodeId, 7);
    const rid = pkt.payload.readUInt16BE(0);
    if (pkt.type === COMPACT_MSG.READ) {
      const challenge = (pkt.payload[6] & 0x80) !== 0 ? pkt.payload.readUInt32BE(7) : undefined;
      const valBuf = encodeCompactValue(Buffer.from("raw-sensor-bytes"));
      const hdr = Buffer.allocUnsafe(challenge !== undefined ? 12 : 8);
      hdr.writeUInt16BE(rid, 0);
      hdr[2] = 0; // valid
      hdr[3] = challenge !== undefined ? 0x80 : 0;
      hdr.writeUInt32BE(0, 4); // ageMs = 0
      if (challenge !== undefined) hdr.writeUInt32BE(challenge === 99 ? 98 : challenge, 8);
      bridge.feed(encodeCompactFrame({ version: 3, channel: COMPACT_CHANNEL_MULTIDROP, nodeId: 7, type: COMPACT_MSG.VALUE, payload: Buffer.concat([hdr, valBuf]) }));
    } else if (pkt.type === COMPACT_MSG.HOLD) {
      const ack = Buffer.allocUnsafe(3);
      ack.writeUInt16BE(rid, 0);
      ack[2] = 0;
      bridge.feed(encodeCompactFrame({ version: 3, channel: COMPACT_CHANNEL_MULTIDROP, nodeId: 7, type: COMPACT_MSG.HOLD_ACK, payload: ack }));
    }
  }, { nodeId: 7, preferV3: true });

  // Feed HELLO v3 + async event
  const hello = encodeHello({
    version: 3, epoch: 5, uptimeMs: 1200, capFlags: 0x0f,
    deviceIdHash: hashDigest8("sensor-7"), nodeId: 7, flags: 1, schemaDigestPrefix: Buffer.from([0xaa, 0xbb, 0xcc, 0xdd]),
  });
  bridge.feed(encodeCompactFrame({ version: 3, channel: COMPACT_CHANNEL_MULTIDROP, nodeId: 7, type: COMPACT_MSG.HELLO, payload: hello }));
  assert.equal(bridge.lastHello?.nodeId, 7);
  assert.equal(bridge.lastHello?.epoch, 5);

  const rd = await bridge.readProperty(100, 0x12345678);
  assert.equal(rd.challenge, 0x12345678);
  await assert.rejects(bridge.readProperty(100, 99), { bhmsCode: "STALE", mayHaveActed: true, retry: "never" });
  await assert.rejects(bridge.readProperty(100, 2 ** 32), { bhmsCode: "OUT_OF_RANGE" });
  assert.deepEqual(rd.value, Buffer.from("raw-sensor-bytes"));
  assert.equal((await bridge.sendHold(9)).status, 0);

  // Corrupted CRC detection
  const bad = Buffer.from(encodeCompactFrame({ version: 3, channel: COMPACT_CHANNEL_EVT, type: COMPACT_MSG.EVENT, payload: Buffer.from([1, 2, 3]) }));
  bad[2] ^= 0xff;
  assert.throws(() => decodeCompactFrame(bad));
  bridge.close();
});

test("AgentBridge (8 vs 9 tools, image projection, openAiTools) and runCli", async () => {
  const srv = new DeviceServer("agent-srv", { store: "memory", leaseMinTtlMs: 50 });
  const dev = srv.device("microscope", { capabilities: ["bhms.vision"], resources: ["scope"] });
  const smallImg = Buffer.from("tiny-png-bytes").toString("base64");
  const bigImg = Buffer.alloc(2048, 0x41).toString("base64");
  dev.property("temp", { unit: "Cel", evidence: "measured" }, () => 23.5);
  dev.action("snap_small", { effect: "none", idempotency: "idempotent", maxDurationMs: 500 }, () => ({ dataBase64: smallImg, mediaType: "image/png" }));
  dev.action("snap_blob", { effect: "none", idempotency: "idempotent", maxDurationMs: 500 }, () => {
    const b = srv.blobs.write(Buffer.from("blob-png-bytes"), "image/png");
    return { blobId: b.blobId, mediaType: "image/png" };
  });
  dev.action("snap_huge", { effect: "none", idempotency: "idempotent", maxDurationMs: 500 }, () => ({ dataBase64: bigImg, mediaType: "image/png" }));

  const addr = await srv.run("ws://127.0.0.1:0");
  const token = srv.opts.token!;
  const client = await Client.connect(`ws://${addr}`, { token });

  try {
    const bridge8 = new AgentBridge(client, { sessionLeaseTool: false, imageProjectionMaxBytes: 512 });
    assert.equal(bridge8.tools().length, 8);
    assert.equal(bridge8.openAiTools().length, 8);
    const denied = await bridge8.callTool("bhms_lease", { op: "acquire", resources: ["scope"], ttlMs: 1000 });
    assert.equal(denied.isError, true);

    const bridge9 = new AgentBridge(client, { sessionLeaseTool: true, imageProjectionMaxBytes: 512 });
    assert.equal(bridge9.tools().length, 9);
    const leased = await bridge9.callTool("bhms_lease", { op: "acquire", resources: ["scope"], ttlMs: 2000 });
    assert.ok((leased.structuredContent?.lease as { leaseId: string }).leaseId);
    await bridge9.callTool("bhms_lease", { op: "release", leaseId: (leased.structuredContent?.lease as { leaseId: string }).leaseId });

    // ImageContent projection (inline + blob-ref) and threshold suppression
    const rSmall = await bridge9.callTool("bhms_invoke_action", { deviceId: "microscope", action: "snap_small", waitMs: 2000 });
    assert.equal(rSmall.content.some((c) => c.type === "image" && c.mimeType === "image/png" && c.data === smallImg), true);

    const rBlob = await bridge9.callTool("bhms_invoke_action", { deviceId: "microscope", action: "snap_blob", waitMs: 2000 });
    assert.equal(rBlob.content.some((c) => c.type === "image" && c.mimeType === "image/png"), true);

    const rHuge = await bridge9.callTool("bhms_invoke_action", { deviceId: "microscope", action: "snap_huge", waitMs: 2000 });
    assert.equal(rHuge.content.some((c) => c.type === "image"), false);

    // CLI runner smoke test
    const lines: string[] = [];
    const code = await runCli(["--url", `ws://${addr}`, "--token", token, "read", "microscope", "temp"], {
      out: (l) => lines.push(l),
      err: (l) => lines.push(l),
    });
    assert.equal(code, 0);
    assert.match(lines.join("\n"), /23\.5/);
  } finally {
    await client.close();
    await srv.close();
  }
});

test("gateway forwards a leased camera-to-display pipe and closes both endpoints", async () => {
  const a = new DeviceServer("scope", { store: "memory" });
  const b = new DeviceServer("monitor", { store: "memory" });
  const camera = a.device("camera", { resources: ["sensor"] });
  b.device("screen", { resources: ["panel"] });
  const frames: string[] = [];
  let blanked = 0;
  const gateway = new Gateway();
  await a.start();
  await b.start();
  b.streams.registerSink("screen", "image", (_, data) => { frames.push(data.toString()); }, () => { blanked++; });
  const [ac, as] = memoryPair(), [bc, bs] = memoryPair(), [gc, gs] = memoryPair();
  a.serve(as);
  b.serve(bs);
  await gateway.mountClient("optics", await Client.fromTransport(ac));
  await gateway.mountClient("view", await Client.fromTransport(bc));
  gateway.serve(gs);
  const client = await Client.fromTransport(gc);
  const source = { deviceId: "optics/camera", stream: "video" };
  const sink = { deviceId: "view/screen", stream: "image" };
  const [readerEnd, gatewayEnd] = memoryPair({ serverPeer: { principal: "observer", scopes: ["read"] } });
  gateway.serve(gatewayEnd);
  const reader = await Client.fromTransport(readerEnd);
  try {
    await assert.rejects(reader.streamsOpen(sink.deviceId, sink.stream, { direction: "sink" }), { bhmsCode: "UNAUTHORIZED" });
    await assert.rejects(reader.streamsPipe(source, sink), { bhmsCode: "UNAUTHORIZED" });
    const root = (await client.leasesAcquire(["view/panel"], 5000)).lease;
    const leaseId = root.leaseId;
    await assert.rejects(client.streamsPipe(source, sink), { bhmsCode: "LEASE_CONFLICT" });
    const opened = await client.streamsOpen(sink.deviceId, sink.stream, { direction: "sink", leaseId });
    assert.equal(opened.stream.leaseId, leaseId);
    const blob = (await client.blobsWrite("YWJj", "image/jpeg")).blob;
    const pushed = await client.streamsPush(opened.stream.streamId, { blobId: blob.blobId });
    assert.equal((pushed.frame as {deviceId: string}).deviceId, sink.deviceId);
    assert.equal((await client.streamsClose(opened.stream.streamId)).closed, true);
    const result = await client.streamsPipe(source, sink, { leaseId });
    await assert.rejects(reader.streamsClose({ pipeId: (result.pipe as {pipeId: string}).pipeId }), { bhmsCode: "UNAUTHORIZED" });
    camera.pushFrame("video", Buffer.from("test"));
    for (let i = 0; i < 100 && frames.length < 2; i++) await new Promise((r) => setTimeout(r, 10));
    assert.deepEqual(frames, ["abc", "test"]);
    assert.equal((await client.streamsClose({ pipeId: (result.pipe as {pipeId: string}).pipeId })).closed, true);
    await client.streamsPipe(source, sink, { leaseId });
    await client.leasesRelease(leaseId);
    camera.pushFrame("video", Buffer.from("late"));
    await new Promise((r) => setTimeout(r, 50));
    assert.deepEqual(frames, ["abc", "test"]);
    assert.equal(blanked, 3);
    const pull = a.streams.pull.bind(a.streams);
    for (const fault of [{ digest: "sha256:" + "0".repeat(64) }, { source: "infrared" }]) {
      const expected: number = blanked + 1;
      a.streams.pull = async (...args) => {
        const result = await pull(...args);
        for (const frame of result.frames) Object.assign(frame, fault);
        return result;
      };
      await client.streamsPipe(source, sink);
      camera.pushFrame("video", Buffer.from("corrupt"));
      for (let i = 0; i < 200 && blanked < expected; i++) await new Promise(r => setTimeout(r, 10));
      assert.equal(blanked, expected);
      assert.deepEqual(frames, ["abc", "test"]);
    }
  } finally {
    await reader.close();
    await client.close();
    await gateway.close();
    await a.close();
    await b.close();
  }
});
