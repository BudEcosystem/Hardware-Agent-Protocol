/** Capture, re-open, inspect and consume device-produced bytes through an authenticated gateway. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { AgentBridge, Client, DeviceServer, decodeWsBinaryFrame, memoryPair } from "../src/index.js";
import { Gateway, clientUpstream } from "../src/gateway/index.js";
import { GatewayBlobs } from "../src/gateway/blobs.js";
import { gatewayPolicy, Principal } from "../src/server/authority.js";

const id = "lab/camera";
const encode = (value: string) => Buffer.from(value).toString("base64");
async function connect(server: Gateway | DeviceServer, principal = "bridge", scopes = ["admin"]) {
  const [client, peer] = memoryPair({ serverPeer: { principal, scopes } });
  server.serve(peer);
  return Client.fromTransport(client, { strict: true });
}
const worker = (gw: Gateway, name = "operator") => connect(gw, name, ["read", "lease", "invoke:lab/camera/*", "streams:write"]);

async function station() {
  const srv = new DeviceServer("imager", { store: "memory", policy: gatewayPolicy });
  const cam = srv.device("camera", { resources: ["sensor"] });
  srv.device("side", { resources: ["side-sensor"] });
  cam.stream("rgb", { mediaType: "image/png" });
  cam.property("contact_sheet", { schema: { type: "object", additionalProperties: true }, evidence: "simulated" }, () => {
    const frame = srv.blobs.write(Buffer.from("image tile"), "image/png");
    return { tiles: Array.from({ length: 512 }, () => ({ blobId: frame.blobId, mediaType: frame.mediaType })) };
  });
  const spec = { effect: "none", idempotency: "idempotent", maxDurationMs: 500 } as const;
  const captures: string[] = [];
  cam.action("snap", spec, () => {
    const blob = srv.blobs.write(Buffer.from("camera frame"), "image/png");
    captures.push(blob.blobId);
    return { images: [blob] };
  });
  cam.action("inspect", { ...spec, input: { type: "object", properties: { blobId: { type: "string" } },
    required: ["blobId"], additionalProperties: false } }, (_, args) => {
    return { text: srv.blobs.read(args.blobId as string).data.toString() };
  });
  await srv.start();
  return { srv, cam, captures };
}

async function capture(client: Client) {
  const { operation } = await client.actionsInvoke(id, "snap", {}, { waitMs: 2000, operationKey: "sample" });
  assert.equal(operation.state, "completed");
  return (operation.result as { images: { blobId: string }[] }).images[0].blobId;
}

test("a camera property, retained transaction and subscription route images to each viewer", { timeout: 10000 }, async () => {
  const srv = new DeviceServer("imager", { store: "memory", policy: gatewayPolicy });
  const cam = srv.device("camera", { resources: ["sensor"] });
  const gw = new Gateway();
  const captures: string[] = [];
  function snap() {
    const blob = srv.blobs.write(Buffer.from("optical frame"), "image/png");
    captures.push(blob.blobId);
    return { blobId: blob.blobId, mediaType: blob.mediaType };
  }
  const schema = { type: "object", additionalProperties: false, required: ["blobId", "mediaType"],
    properties: { blobId: { type: "string" }, mediaType: { type: "string" } } };
  cam.property("frame", { schema, evidence: "simulated", observable: true }, snap);
  cam.property("fifo", { schema, evidence: "simulated", readEffect: "transaction" }, snap);
  await srv.start();
  try {
    await gw.mountClient("lab", await connect(srv));
    const a = await worker(gw);
    const b = await connect(gw, "viewer", ["read"]);
    const first = (await a.propertiesRead(id, "fifo", { fresh: true })).observation;
    const retained = (await b.propertiesRead(id, "fifo")).observation;
    assert.equal(first.sequence, retained.sequence);
    assert.equal(captures.length, 1);
    const left = (first.value as { blobId: string }).blobId;
    const right = (retained.value as { blobId: string }).blobId;
    assert.notEqual(left, right);
    assert.ok(!captures.includes(left) && !captures.includes(right));
    assert.equal((await a.blobsRead(left)).dataBase64, encode("optical frame"));
    await assert.rejects(b.blobsRead(left), { bhmsCode: "INVALID_ARGUMENT" });
    assert.equal((await b.blobsRead(right)).dataBase64, encode("optical frame"));
    const bridge = new AgentBridge(b);
    const frame = await bridge.callTool("bhms_read", { device_id: id, properties: ["frame"], fresh: true });
    assert.ok(frame.content.some(c => c.type === "image" && c.data === encode("optical frame")));
    await bridge.close();
    const sub = await b.subscribe({ observations: [{ deviceId: id, property: "frame", minIntervalMs: 100 }] });
    try {
      const note = await sub.next();
      assert.equal(note?.method, "notifications/observation");
      const next = (note!.params.observation as {value: {blobId: string}}).value.blobId;
      assert.ok(!captures.includes(next));
      assert.equal((await b.blobsRead(next)).dataBase64, encode("optical frame"));
      await assert.rejects(a.blobsRead(next), { bhmsCode: "INVALID_ARGUMENT" });
    } finally { sub.cancel(); }
  } finally { await gw.close(); await srv.close(); }
});

test("4097 image references evict the oldest, and only authorized reads refresh a route", async () => {
  const { srv } = await station();
  const gw = new Gateway();
  try {
    await gw.mountClient("lab", await connect(srv));
    const routes = new GatewayBlobs(gw.catalog, gw.blobs);
    const peer = gw.catalog.upstreamFor("lab")!;
    const viewer = new Principal("viewer", ["read"]);
    const second = new Principal("second", ["read"]);
    const image = srv.blobs.write(Buffer.from("camera frame"), "image/png");
    const project = () => (routes.project(image, "lab", peer, viewer.id) as {blobId: string}).blobId;
    const oldest = project();
    const next = project();
    for (let i = 2; i < 4096; i++) project();
    assert.equal((await routes.read(viewer, oldest)).data.toString(), "camera frame");
    await assert.rejects(routes.read(second, next), { bhmsCode: "INVALID_ARGUMENT" });
    const newest = project();
    await assert.rejects(routes.read(viewer, next), { bhmsCode: "INVALID_ARGUMENT" });
    for (const id of [oldest, newest]) {
      assert.equal((await routes.read(viewer, id, 7, 5)).data.toString(), "frame");
    }
  } finally { await gw.close(); await srv.close(); }
});

test("action image survives gateway restart, remains private and never reaches a replacement", async () => {
  const stateDir = mkdtempSync(join(tmpdir(), "bhms-image-"));
  const { srv, captures } = await station();
  let gw = new Gateway({ stateDir });
  const next = await station();
  try {
    await gw.mountClient("lab", await connect(srv));
    const a = await worker(gw);
    const alias = await capture(a);
    assert.notEqual(alias, captures[0]);
    await assert.rejects(a.blobsRead(captures[0]), { bhmsCode: "INVALID_ARGUMENT" });
    await assert.rejects(a.actionsInvoke(id, "inspect", { blobId: captures[0] }), { bhmsCode: "INVALID_ARGUMENT" });
    const range = await a.blobsRead(alias, { offset: 2, length: 4 });
    assert.equal(range.blob.blobId, alias);
    assert.equal(range.dataBase64, encode("mera"));
    await assert.rejects(a.blobsDelete(alias), { bhmsCode: "UNAUTHORIZED" });
    const other = await worker(gw, "other");
    await assert.rejects(other.blobsRead(alias), { bhmsCode: "INVALID_ARGUMENT" });
    await assert.rejects(other.actionsInvoke(id, "inspect", { blobId: alias }), { bhmsCode: "INVALID_ARGUMENT" });
    for (let i = 0; i < 8; i++) await other.propertiesRead(id, "contact_sheet", { fresh: true });
    await assert.rejects(a.blobsRead(alias), { bhmsCode: "INVALID_ARGUMENT" });
    assert.equal(await capture(a), alias); // restore the recorded reference after eviction
    assert.equal((await a.blobsRead(alias)).dataBase64, encode("camera frame"));
    assert.equal(captures.length, 1);
    await gw.close();

    gw = new Gateway({ stateDir });
    await gw.mountClient("lab", await connect(srv));
    const b = await worker(gw);
    assert.equal(await capture(b), alias);
    assert.equal(captures.length, 1);
    assert.equal((await b.blobsRead(alias)).dataBase64, encode("camera frame"));
    await gw.unmount("lab");
    await gw.mountClient("lab", await connect(srv, "new-credential"));
    await assert.rejects(b.blobsRead(alias), { bhmsCode: "DEVICE_UNAVAILABLE" });
    await gw.unmount("lab");
    const replacement = clientUpstream(await connect(next.srv));
    const calls: string[] = [];
    await gw.mount("lab", { ...replacement, call: async (m, p) => { calls.push(m); return replacement.call(m, p); } });
    await assert.rejects(b.blobsRead(alias), { bhmsCode: "DEVICE_UNAVAILABLE" });
    assert.equal(calls.includes("blobs/read"), false);
    await gw.unmount("lab");
    await gw.mountClient("lab", await connect(srv));
    assert.equal((await (await connect(gw)).blobsDelete(alias)).deleted, true);
    assert.throws(() => srv.blobs.read(captures[0]), { bhmsCode: "INVALID_ARGUMENT" });
  } finally {
    await gw.close(); await srv.close(); await next.srv.close();
    rmSync(stateDir, { recursive: true, force: true });
  }
});

test("targeted upload is usable by an action, bound to one namespace, and deletable only by creator or admin", async () => {
  const { srv } = await station(), second = await station();
  const gw = new Gateway({ maxBlobBytes: 12 });
  try {
    await gw.mountClient("lab", await connect(srv));
    await gw.mountClient("other", await connect(second.srv));
    const a = await worker(gw), b = await worker(gw, "observer");
    const upload = (data: string, targetDeviceId = id) => a.blobsWrite(encode(data), "text/plain", { targetDeviceId });
    await assert.rejects(upload("0123456789abc"), { bhmsCode: "OUT_OF_RANGE" });
    await assert.rejects(upload("x", "unknown/camera"), { bhmsCode: "UNKNOWN_DEVICE" });
    const { blob } = await upload("calibration");
    const args = { blobId: blob.blobId };
    assert.throws(() => gw.blobs.read(args.blobId));
    assert.equal((await a.blobsRead(args.blobId)).dataBase64, encode("calibration"));
    const { operation } = await a.actionsInvoke(id, "inspect", args, { waitMs: 2000 });
    assert.deepEqual(operation.result, { text: "calibration" });
    assert.deepEqual(operation.arguments, args);
    await assert.rejects((await connect(gw)).actionsInvoke("other/camera", "inspect", args), { bhmsCode: "INVALID_ARGUMENT" });
    await assert.rejects(b.blobsDelete(args.blobId), { bhmsCode: "UNAUTHORIZED" });
    assert.equal((await a.blobsDelete(args.blobId)).deleted, true);
    await assert.rejects(a.blobsRead(args.blobId), { bhmsCode: "INVALID_ARGUMENT" });
  } finally { await gw.close(); await srv.close(); await second.srv.close(); }
});

for (const [field, value] of [["deviceId", "side"], ["source", "infrared"]] as const) {
  test(`gateway checks ${field} before relabeling stream descriptors and frames`, async () => {
    const { srv, cam } = await station();
    const gw = new Gateway();
    try {
      const upstream = clientUpstream(await connect(srv));
      let wrongOpen = true;
      await gw.mount("lab", { ...upstream, call: async (method, params) => {
        const reply = await upstream.call(method, params);
        if (method === "streams/open" && wrongOpen) (reply.stream as Record<string, unknown>)[field] = value;
        if (method === "streams/pull") {
          for (const frame of reply.frames as Record<string, unknown>[]) frame[field] = value;
        }
        return reply;
      } });
      const viewer = await worker(gw);
      const error = { bhmsCode: "INTERNAL", message: /producer/ };
      await assert.rejects(viewer.streamsOpen(id, "rgb"), error);
      wrongOpen = false;
      for (const delivery of ["inline-base64", "blob-ref"] as const) {
        const { stream } = await viewer.streamsOpen(id, "rgb", { delivery });
        cam.pushFrame("rgb", Buffer.from("frame"));
        await assert.rejects(viewer.streamsPull(stream.streamId, { timeoutMs: 100 }), error);
        await viewer.streamsClose(stream.streamId);
      }
    } finally { await gw.close(); await srv.close(); }
  });
}

test("a gateway counts remote streams and both pipe endpoints against the advertised limit", async () => {
  const { srv } = await station();
  const gw = new Gateway({ maxConcurrentStreams: 2 });
  try {
    await gw.mountClient("lab", await connect(srv));
    const operator = await worker(gw);
    const viewer = await worker(gw, "viewer");
    assert.equal(viewer.discovered!.capabilities.streams!.maxConcurrent, 2);
    const { stream } = await viewer.streamsOpen(id, "rgb");
    const pipe = () => operator.streamsPipe({ deviceId: id, stream: "rgb" }, { deviceId: "lab/side", stream: "display" });
    await assert.rejects(pipe(), { bhmsCode: "BUSY" });
    const agents = [operator, viewer];
    const results = await Promise.allSettled(agents.map(agent => agent.streamsOpen(id, "rgb")));
    assert.equal(results.filter(r => r.status === "fulfilled").length, 1);
    for (const [i, result] of results.entries()) {
      if (result.status === "rejected") assert.equal(result.reason.bhmsCode, "BUSY");
      else assert.ok((await agents[i].streamsClose(result.value.stream.streamId)).closed);
    }
    await viewer.streamsClose(stream.streamId);
    const result = await pipe();
    assert.ok((await operator.streamsClose({ pipeId: (result.pipe as { pipeId: string }).pipeId })).closed);
  } finally { await gw.close(); await srv.close(); }
});

test("a gateway without a descriptor channel cannot open shared memory remotely", async () => {
  const { srv } = await station();
  const gw = new Gateway();
  try {
    const upstream = clientUpstream(await connect(srv));
    let opens = 0;
    await gw.mount("lab", { ...upstream, call: async (method, params) => {
      if (method === "streams/open") opens++;
      return upstream.call(method, params);
    } });
    const viewer = await worker(gw);
    const transports = viewer.discovered!.capabilities.streams!.transports;
    assert.ok(transports.includes("inline-base64") && !transports.includes("unix-shm"));
    await assert.rejects(viewer.streamsOpen(id, "rgb", { delivery: "unix-shm" }), { bhmsCode: "UNSUPPORTED" });
    assert.equal(opens, 0);
  } finally { await gw.close(); await srv.close(); }
});

test("repeated upstream handle cannot give another viewer the same camera queue", async () => {
  const { srv, cam } = await station();
  const gw = new Gateway();
  try {
    const upstream = clientUpstream(await connect(srv));
    let saved: Record<string, unknown> | undefined;
    await gw.mount("lab", { ...upstream, call: async (method, params) => {
      if (method !== "streams/open") return upstream.call(method, params);
      return saved ??= await upstream.call(method, params);
    } });
    const viewer = await worker(gw);
    const other = await worker(gw, "second");
    const { stream } = await viewer.streamsOpen(id, "rgb", { delivery: "inline-base64" });
    await assert.rejects(other.streamsOpen(id, "rgb"), { bhmsCode: "INTERNAL", message: /in use/ });
    cam.pushFrame("rgb", Buffer.from("frame"));
    const { frames: [frame] } = await viewer.streamsPull(stream.streamId, { timeoutMs: 100 });
    assert.equal(frame.dataBase64, encode("frame"));
    await viewer.streamsClose(stream.streamId);
  } finally { await gw.close(); await srv.close(); }
});

test("a delayed camera reply cannot publish a blob after the viewer closes the stream", { timeout: 6000 }, async () => {
  const { srv, cam } = await station();
  const gw = new Gateway();
  let resume!: () => void;
  let arrived!: () => void;
  const hold = new Promise<void>(resolve => { resume = resolve; });
  const waiting = new Promise<void>(resolve => { arrived = resolve; });
  try {
    const upstream = clientUpstream(await connect(srv));
    await gw.mount("lab", { ...upstream, call: async (method, params) => {
      const reply = await upstream.call(method, params);
      if (method === "streams/pull") {
        arrived();
        await hold;
      }
      return reply;
    } });
    const viewer = await worker(gw);
    const sameOwner = await worker(gw);
    const { stream } = await viewer.streamsOpen(id, "rgb", { delivery: "blob-ref" });
    cam.pushFrame("rgb", Buffer.from("late"));
    const rejected = assert.rejects(viewer.streamsPull(stream.streamId, { timeoutMs: 100 }), { bhmsCode: "STALE" });
    await waiting;
    assert.equal((await sameOwner.streamsClose(stream.streamId)).closed, true);
    resume();
    await rejected;
  } finally { resume(); await gw.close(); await srv.close(); }
});

test("stream image crosses servers only after full integrity checks and valid sink lease", async () => {
  const { srv, cam } = await station();
  const view = new DeviceServer("monitor", { store: "memory" });
  view.device("screen", { resources: ["panel"] });
  await view.start();
  const frames: string[] = [];
  view.streams.registerSink("screen", "image", (_, data) => { frames.push(data.toString()); });
  const gw = new Gateway();
  try {
    const camera = clientUpstream(await connect(srv));
    let corrupt = true;
    await gw.mount("lab", { ...camera, call: async (m, p) => {
      const result = await camera.call(m, p);
      if (m === "blobs/read" && corrupt) result.dataBase64 = encode("other");
      return result;
    } });
    await gw.mountClient("view", await connect(view));
    const a = await connect(gw, "projection", ["read", "lease", "streams:write"]);
    await assert.rejects(a.actionsInvoke(id, "snap", {}), { bhmsCode: "UNAUTHORIZED" });
    await assert.rejects(a.blobsWrite(encode("test"), "text/plain"), { bhmsCode: "UNAUTHORIZED" });
    const source = await a.streamsOpen(id, "rgb", { delivery: "blob-ref" });
    cam.pushFrame("rgb", Buffer.from("frame"));
    const { frames: [frame] } = await a.streamsPull(source.stream.streamId, { timeoutMs: 100 });
    const blobId = frame.blobId!;
    assert.ok(blobId);
    const { lease } = await a.leasesAcquire(["view/panel"], 5000);
    const { stream } = await a.streamsOpen("view/screen", "image", { direction: "sink", leaseId: lease.leaseId });
    const push = () => a.streamsPush(stream.streamId, { blobId });
    await assert.rejects(push(), { bhmsCode: "INTERNAL", message: /integrity checks/ });
    assert.deepEqual(frames, []);
    corrupt = false;
    await push();
    assert.deepEqual(frames, ["frame"]);
    await a.leasesRelease(lease.leaseId);
    await assert.rejects(push());
    assert.deepEqual(frames, ["frame"]);
  } finally { await gw.close(); await srv.close(); await view.close(); }
});

test("a managed camera streams timestamped frames over the viewer WebSocket and stops on disconnect",
  { timeout: 8000 }, async () => {
    const { srv, cam } = await station();
    const gw = new Gateway({ token: "fixture-ws" });
    let viewer: Client | undefined;
    try {
      const link = await gw.manage("lab", { connect: () => connect(srv) });
      await link.whenOnline(AbortSignal.timeout(4000));
      const url = "ws://" + await gw.run("ws://127.0.0.1:0");
      let received!: (data: Buffer) => void;
      const next = new Promise<Buffer>(resolve => { received = resolve; });
      viewer = await Client.connect(url, { token: "fixture-ws", strict: true, onBinary: received });
      const { stream } = await viewer.streamsOpen(id, "rgb", { delivery: "ws-binary" });
      assert.equal(stream.delivery, "ws-binary");
      assert.equal(cam.pushFrame("rgb", Buffer.from("frame"), { ptsNs: 1234 }), 1);
      const frame = decodeWsBinaryFrame(await next);
      assert.equal(frame.streamId, stream.streamId);
      assert.equal(frame.ptsNs, 1234);
      assert.equal(frame.payload.toString(), "frame");
      await viewer.close();
      for (let i = 0; i < 100 && cam.pushFrame("rgb", Buffer.from("late")); i++) {
        await new Promise(resolve => setTimeout(resolve, 10));
      }
      assert.equal(cam.pushFrame("rgb", Buffer.from("late")), 0);
    } finally { await viewer?.close(); await gw.close(); await srv.close(); }
  });

test("a stateless HTTP caller cannot request automatic stream cleanup", { timeout: 8000 }, async () => {
  const { srv } = await station();
  const gw = new Gateway({ token: "fixture-http" });
  let agent: Client | undefined;
  try {
    await gw.mountClient("lab", await connect(srv));
    const url = "http://" + await gw.run("http://127.0.0.1:0") + "/bhms";
    agent = await Client.connect(url, { token: "fixture-http", strict: true });
    assert.equal(agent.supportsStreamCleanup, false);
    await assert.rejects(agent.streamsOpen(id, "rgb", { closeOnDisconnect: true }), { bhmsCode: "UNSUPPORTED" });
    await assert.rejects(agent.request("streams/open", {
      deviceId: id, source: "rgb", closeOnDisconnect: true,
    }), { bhmsCode: "UNSUPPORTED" });
    const { stream } = await agent.streamsOpen(id, "rgb");
    assert.equal(stream.closeOnDisconnect, undefined);
    assert.equal((await agent.streamsStats(stream.streamId)).stats.closed, false);
    assert.ok((await agent.streamsClose(stream.streamId)).closed);
  } finally { await agent?.close(); await gw.close(); await srv.close(); }
});

test("disconnect runs a bound sink's stop hook but keeps another connection of the same user", { timeout: 5000 }, async () => {
  const { srv, cam } = await station();
  let stopped!: () => void;
  const done = new Promise<void>(resolve => { stopped = resolve; });
  srv.streams.registerSink("camera", "preview", () => {}, stopped);
  const owner = await connect(srv);
  const second = await connect(srv);
  try {
    assert.ok(owner.supportsStreamCleanup);
    const sink = (await owner.streamsOpen("camera", "preview", { direction: "sink", closeOnDisconnect: true })).stream;
    const monitor = (await second.streamsOpen("camera", "rgb", { closeOnDisconnect: true })).stream;
    await owner.close();
    await done;
    assert.ok(srv.streams.stats(sink.streamId).closed);
    cam.pushFrame("rgb", Buffer.from("frame"));
    const { frames: [frame] } = await second.streamsPull(monitor.streamId, { timeoutMs: 100 });
    assert.equal(frame.dataBase64, encode("frame"));
  } finally { await second.close(); await srv.close(); }
});

for (const legacy of [false, true]) {
  test(`a delayed upstream open cannot outlive its client, legacy = ${legacy}`, { timeout: 8000 }, async () => {
    const { srv, cam } = await station();
    const gw = new Gateway({ maxConcurrentStreams: 1 });
    let resume!: () => void, arrived!: () => void, closed!: () => void;
    const hold = new Promise<void>(resolve => { resume = resolve; });
    const waiting = new Promise<void>(resolve => { arrived = resolve; });
    const released = new Promise<void>(resolve => { closed = resolve; });
    try {
      const up = clientUpstream(await connect(srv));
      assert.ok(up.supportsStreamCleanup);
      await gw.mount("lab", { ...up, supportsStreamCleanup: !legacy, call: async (method, params) => {
        const reply = await up.call(method, params);
        if (method === "streams/open") {
          assert.equal(params?.closeOnDisconnect, legacy ? undefined : true);
          arrived();
          await hold;
        }
        if (method === "streams/close") closed();
        return reply;
      } });
      const viewer = await worker(gw);
      const lost = assert.rejects(viewer.streamsOpen(id, "rgb", { closeOnDisconnect: true }));
      await waiting;
      await viewer.close();
      resume();
      await lost;
      await released;
      const next = await worker(gw);
      const { stream } = await next.streamsOpen(id, "rgb", { closeOnDisconnect: true });
      assert.ok(stream.closeOnDisconnect);
      cam.pushFrame("rgb", Buffer.from("next"));
      const { frames: [frame] } = await next.streamsPull(stream.streamId);
      assert.equal(frame.dataBase64, encode("next"));
      await next.close();
    } finally { resume(); await gw.close(); await srv.close(); }
  });
}

test("optional agent frame capture verifies one latest image and releases the queue on every path", async () => {
  const { srv, cam } = await station();
  const client = await connect(srv);
  const name = "bhms_capture_frame";
  const args = { device_id: "camera", stream: "rgb", timeout_ms: 100 };
  const disabled = new AgentBridge(client);
  const bridge = new AgentBridge(client, { streamTools: true });
  const limited = new AgentBridge(client, { streamTools: true, imageProjectionMaxBytes: 2 });
  let fault = "";
  const pull = client.streamsPull.bind(client);
  const opened: string[] = [];
  client.streamsPull = async (sid, options) => {
    opened.push(sid);
    if (fault !== "timeout") {
      for (const word of ["first", "second"]) cam.pushFrame("rgb", Buffer.from(word), { mediaType: "image/png" });
    }
    const result = await pull(sid, options);
    if (fault === "digest") result.frames[0].digest = "sha256:" + "0".repeat(64);
    if (fault === "source") result.frames[0].source = "other";
    return result;
  };
  try {
    assert(!disabled.tools().some(t => t.name === name));
    assert.ok((await disabled.callTool(name, args)).isError);
    assert.ok(bridge.tools().some(t => t.name === name));
    for (const invalid of [{ ...args, timeout_ms: 0 }, { ...args, source: "other" }, { device_id: "camera" }]) {
      assert.ok((await bridge.callTool(name, invalid)).isError);
    }
    assert.equal(opened.length, 0);
    for (fault of ["none", "over budget", "digest", "source", "timeout"]) {
      const result = await (fault === "over budget" ? limited : bridge).callTool(name, args);
      const images = result.content.filter(c => c.type === "image");
      assert.equal(images.length, Number(fault === "none"), fault);
      if (fault === "none" || fault === "over budget") {
        assert(!result.isError);
        assert.equal(result.structuredContent?.dropped, 1);
        if (images.length) assert.equal(images[0].data, encode("second"));
      } else assert.ok(result.isError, fault);
      assert.ok(srv.streams.stats(opened.at(-1)!).closed);
    }
    assert.equal(opened.length, 5);
  } finally { await bridge.close(); await client.close(); await srv.close(); }
});

test("the description tracks source and sink declarations separately and never serializes callbacks", async () => {
  const srv = new DeviceServer("monitor", { store: "memory", policy: gatewayPolicy });
  const dev = srv.device("panel", { resources: ["panel"], extensions: { "org.example/screen": { version: 1 } } });
  const initial = dev.description();
  dev.stream("panel_view", { mediaType: "image/png", description: "Sensor view" });
  const source = dev.description();
  dev.sink("panel_view", () => {}, { mediaType: "image/jpeg", description: "Display input", onStop: () => {} });
  const update = dev.description();
  const ext = "io.bhms/streams.v1";
  assert.equal(new Set([initial.digest, source.digest, update.digest]).size, 3);
  assert.equal(initial.extensions?.[ext], undefined);
  assert.deepEqual(source.extensions?.[ext]?.sinks, {});
  assert.deepEqual(update.extensions, {
    "org.example/screen": { version: 1 },
    [ext]: {
      sources: { panel_view: { mediaType: "image/png", description: "Sensor view" } },
      sinks: { panel_view: { mediaType: "image/jpeg", description: "Display input" } },
    },
  });
  await srv.start();
  const client = await connect(srv);
  const bridge = new AgentBridge(client);
  try {
    const reply = await bridge.callTool("bhms_describe", { device_id: "panel" });
    assert(!reply.isError);
    const text = reply.content.map(c => c.type === "text" ? c.text : "").join("\n");
    assert.match(text, /stream sources: panel_view/);
    assert.match(text, /stream sinks: panel_view/);
    assert.doesNotMatch(text, /Display input/);
  } finally { await bridge.close(); await client.close(); await srv.close(); }
});
