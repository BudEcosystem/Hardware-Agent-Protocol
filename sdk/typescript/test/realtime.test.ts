/**
 * Unit tests for `io.bhms/realtime.v1` TypeScript mirror (`src/extensions/realtime.ts`).
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  BhmsError,
  Client,
  DeviceServer,
  REALTIME_EXT_ID,
  REALTIME_EXT_KEY,
  RealtimeChannelSpec,
  RealtimeExtension,
  SafetyBarrier,
  UdpRealtimeClient,
  clockSnapshot,
  crc32c,
  decodeRtFrame,
  decodeRtFrameV2,
  encodeRtFrame,
  encodeRtFrameV2,
  memoryPair,
  rtRuntimeProfile,
} from "../src/index.js";

test("encodeRtFrame / decodeRtFrame compact binary codec roundtrip and validation", () => {
  const buf = encodeRtFrame("rt-abc123", 42n, 7n, [1.5, -2.25, 0.0], { executeAtNs: 987654321n, flags: 3 });
  assert.equal(buf.length, 30 + "rt-abc123".length + 3 * 8);
  const dec = decodeRtFrame(buf);
  assert.equal(dec.channelId, "rt-abc123");
  assert.equal(dec.sequence, 42n);
  assert.equal(dec.fence, 7n);
  assert.equal(dec.executeAtNs, 987654321n);
  assert.equal(dec.flags, 3);
  assert.deepEqual(dec.values, [1.5, -2.25, 0.0]);

  assert.throws(() => decodeRtFrame(Buffer.from("XX")), RangeError);
  assert.throws(() => encodeRtFrame("", 1, 1, []), RangeError);
  assert.throws(() => encodeRtFrame("rt-1", 1, 1, [Number.NaN]), RangeError);
});

test("SafetyBarrier clamps and rejects per-axis, L2 norm, non-finite, and custom CBF constraints", () => {
  const clampBarrier = new SafetyBarrier({
    limits: { vx: [-2, 2], vy: [-2, 2], z: [0.5, 10] },
    normLimits: [[["vx", "vy"], 2]],
    mode: "clamp",
  });
  const [sp1, clamped1] = clampBarrier.apply({ vx: 3, vy: 4, z: 0.1 });
  assert.equal(clamped1, true);
  assert.equal(sp1.z, 0.5);
  // After axis clamping (2, 2), norm = sqrt(8) > 2 -> scaled to norm == 2
  assert.ok(Math.abs(Math.hypot(sp1.vx, sp1.vy) - 2) < 1e-9);

  const rejectBarrier = new SafetyBarrier({
    limits: { vx: [-1, 1] },
    normLimits: [[["vx", "vy"], 1]],
    mode: "reject",
  });
  assert.throws(() => rejectBarrier.apply({ vx: 2, vy: 0 }), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "OUT_OF_RANGE");
  assert.throws(() => rejectBarrier.apply({ vx: 0.8, vy: 0.8 }), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "OUT_OF_RANGE");
  assert.throws(() => rejectBarrier.apply({ vx: Number.POSITIVE_INFINITY }), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
});

test("RealtimeExtension end-to-end: pre-arm warmup, CBF clamping, VLA action chunks, deadman watchdog, stop lockout + rearm", async () => {
  const srv = new DeviceServer("rt-drone-srv", { store: "memory", leaseMinTtlMs: 50 });
  const drone = srv.device("drone-1", {
    capabilities: ["bhms.uav.multirotor"],
    resources: ["drone-1/flight"],
    stopLockout: true,
  });
  drone.property("alt_m", { unit: "m", evidence: "measured" }, () => 1.2);
  drone.action("takeoff", {
    effect: "hazardous",
    idempotency: "absolute",
    requiresLease: true,
    maxDurationMs: 2000,
    input: { alt: { type: "number", minimum: 0.5, maximum: 5, "x-bhms-unit": "m" } },
  }, async (_ctx, args) => ({ alt: args.alt }));
  drone.onStop({ evidence: "measured", maxDurationMs: 500 }, () => {});

  const applied: Array<{ sp: Record<string, number>; meta: Record<string, unknown> }> = [];
  const failsafes: Array<{ action: string; reason: string }> = [];
  let rearmedCount = 0;

  const rt = new RealtimeExtension();
  rt.registerChannel(new RealtimeChannelSpec({
    deviceId: "drone-1",
    channelName: "vel_cmd",
    rateHz: 100,
    deadmanMs: 80,
    preArmDurationMs: 30,
    preArmMinFrames: 3,
    failsafeAction: "hover",
    fields: ["vx", "vy", "vz"],
    units: { vx: "m/s", vy: "m/s", vz: "m/s" },
    resources: ["drone-1/flight"],
    barrier: new SafetyBarrier({
      limits: { vx: [-2, 2], vy: [-2, 2], vz: [-1, 1] },
      normLimits: [[["vx", "vy"], 2]],
      mode: "clamp",
    }),
    onSetpoint: (sp, meta) => { applied.push({ sp, meta }); },
    onFailsafe: (action, reason) => { failsafes.push({ action, reason }); },
    onRearm: () => { rearmedCount += 1; },
    stopLockout: true,
  }));
  rt.attach(srv);

  await srv.start();
  const [cT, sT] = memoryPair();
  srv.serve(sT);
  const client = await Client.fromTransport(cT);

  try {
    // 1. Advertised under capabilities.extensions["io.bhms/realtime.v1"]
    assert.ok(client.discovered?.capabilities.extensions?.[REALTIME_EXT_KEY]);
    const listRes = await client.request<{ specs: unknown[]; active: unknown[] }>(`${REALTIME_EXT_ID}/channels/list`);
    assert.equal(listRes.specs.length, 1);
    assert.equal(listRes.active.length, 0);

    // 2. Acquire lease & open real-time channel -> starts in pre_arm
    const lease = (await client.leasesAcquire(["drone-1/flight"], 5000)).lease;
    const opened = await client.request<{ channel: { channelId: string; state: string; fence: number } }>(
      `${REALTIME_EXT_ID}/channels/open`,
      { deviceId: "drone-1", channel: "vel_cmd", leaseId: lease.leaseId },
    );
    const cid = opened.channel.channelId;
    assert.equal(opened.channel.state, "pre_arm");
    assert.equal(opened.channel.fence, lease.fence);

    // 3. Pre-arm warmup frames: not applied until >=3 frames AND >=30ms elapsed
    const w1 = await client.request<{ state: string; applied: boolean }>(`${REALTIME_EXT_ID}/channels/setpoint`, {
      channelId: cid, sequence: 1, fence: lease.fence, setpoint: { vx: 0, vy: 0, vz: 0 },
    });
    assert.equal(w1.state, "pre_arm");
    assert.equal(w1.applied, false);

    await new Promise((r) => setTimeout(r, 20));
    await client.request(`${REALTIME_EXT_ID}/channels/setpoint`, {
      channelId: cid, sequence: 2, fence: lease.fence, setpoint: { vx: 0, vy: 0, vz: 0 },
    });
    await new Promise((r) => setTimeout(r, 20));
    const w3 = await client.request<{ state: string; applied: boolean; clamped: boolean; effectiveSetpoint?: Record<string, number> }>(
      `${REALTIME_EXT_ID}/channels/setpoint`,
      { channelId: cid, sequence: 3, fence: lease.fence, setpoint: { vx: 10, vy: 0, vz: 0 } },
    );
    assert.equal(w3.state, "armed");
    assert.equal(w3.applied, true);
    assert.equal(w3.clamped, true);
    assert.equal(w3.effectiveSetpoint?.vx, 2);

    // Out-of-order sequence dropped cleanly
    const late = await client.request<{ droppedOutOfOrder: boolean; applied: boolean }>(`${REALTIME_EXT_ID}/channels/setpoint`, {
      channelId: cid, sequence: 2, fence: lease.fence, setpoint: { vx: 0, vy: 0, vz: 0 },
    });
    assert.equal(late.droppedOutOfOrder, true);
    assert.equal(late.applied, false);

    // Stale fence rejected with FENCED
    await assert.rejects(
      client.request(`${REALTIME_EXT_ID}/channels/setpoint`, {
        channelId: cid, sequence: 4, fence: lease.fence - 1, setpoint: { vx: 0, vy: 0, vz: 0 },
      }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "FENCED",
    );

    // 4. VLA action chunk ingestion & playback
    const beforeChunk = applied.length;
    const chunkRes = await client.request<{ applied: boolean; bufferedSteps: number }>(`${REALTIME_EXT_ID}/channels/setpoint`, {
      channelId: cid,
      sequence: 5,
      fence: lease.fence,
      chunkHz: 200,
      chunk: [{ vx: 0.5, vy: 0, vz: 0 }, { vx: 0.6, vy: 0, vz: 0 }, { vx: 0.7, vy: 0, vz: 0 }],
    });
    assert.equal(chunkRes.applied, true);
    assert.equal(chunkRes.bufferedSteps, 2);
    await new Promise((r) => setTimeout(r, 35));
    assert.ok(applied.length >= beforeChunk + 3, `expected >=3 chunk steps applied, got ${applied.length - beforeChunk}`);

    // 5. Monotonic deadman watchdog triggers failsafe when frames cease (> 80ms)
    await new Promise((r) => setTimeout(r, 120));
    const stats = await client.request<{ stats: { state: string; failsafeTriggers: number; failsafeReason: string } }>(
      `${REALTIME_EXT_ID}/channels/stats`,
      { channelId: cid },
    );
    assert.equal(stats.stats.state, "failsafe");
    assert.equal(stats.stats.failsafeTriggers, 1);
    assert.match(stats.stats.failsafeReason, /deadman/);
    assert.ok(failsafes.some((f) => f.action === "hover"));

    // Setpoints rejected once in failsafe
    await assert.rejects(
      client.request(`${REALTIME_EXT_ID}/channels/setpoint`, {
        channelId: cid, sequence: 6, fence: lease.fence, setpoint: { vx: 0, vy: 0, vz: 0 },
      }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "PRECONDITION_FAILED",
    );
    await client.request(`${REALTIME_EXT_ID}/channels/close`, { channelId: cid });

    // 6. Stop latches post-stop lockout on both RealtimeExtension and Device
    const reopened = await client.request<{ channel: { channelId: string } }>(`${REALTIME_EXT_ID}/channels/open`, {
      deviceId: "drone-1", channel: "vel_cmd", leaseId: lease.leaseId,
    });
    assert.ok(reopened.channel.channelId);

    await client.stop("emergency halt", { deviceIds: ["drone-1"], waitMs: 500 });
    assert.equal(rt.isStopLocked("drone-1"), true);
    assert.equal(drone.isStopLatched, true);

    const lease2 = (await client.leasesAcquire(["drone-1/flight"], 5000)).lease;
    // Opening channel or invoking action fails while stop-locked
    await assert.rejects(
      client.request(`${REALTIME_EXT_ID}/channels/open`, { deviceId: "drone-1", channel: "vel_cmd", leaseId: lease2.leaseId }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "PRECONDITION_FAILED",
    );
    await assert.rejects(
      client.actionsInvoke("drone-1", "takeoff", { alt: 1.0 }, { leaseId: lease2.leaseId }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "PRECONDITION_FAILED",
    );

    // Rearm without confirmSafe=true is refused
    await assert.rejects(
      client.request(`${REALTIME_EXT_ID}/rearm`, { deviceId: "drone-1", confirmSafe: false }),
      (e: unknown) => e instanceof BhmsError && e.bhmsCode === "PRECONDITION_FAILED",
    );

    // Rearm with confirmSafe=true clears lockout
    const rearmed = await client.request<{ rearmed: boolean; stopLocked: boolean }>(`${REALTIME_EXT_ID}/rearm`, {
      deviceId: "drone-1", confirmSafe: true,
    });
    assert.equal(rearmed.rearmed, true);
    assert.equal(rearmed.stopLocked, false);
    assert.equal(rearmedCount, 1);
    assert.equal(drone.isStopLatched, false);

    // Channel can now reopen cleanly
    const postRearm = await client.request<{ channel: { channelId: string } }>(`${REALTIME_EXT_ID}/channels/open`, {
      deviceId: "drone-1", channel: "vel_cmd", leaseId: lease2.leaseId,
    });
    assert.ok(postRearm.channel.channelId);
    await client.request(`${REALTIME_EXT_ID}/channels/close`, { channelId: postRearm.channel.channelId });
  } finally {
    await client.close();
    await srv.close();
  }
});

test("BHRT v2 UDP black-channel auth, CRC32C bit-exactness, and clockSnapshot", async () => {
  // Castagnoli CRC32C check vector ("123456789" -> 0xE3069283) matches C11 & Python bit-for-bit
  assert.equal(crc32c(Buffer.from("123456789", "ascii")), 0xe3069283);

  const key = Buffer.alloc(32, 0x42);
  const pkt = encodeRtFrameV2("rt-udp1", 5n, 3n, [1.5, -0.5, 0.25], key);
  const dec = decodeRtFrameV2(pkt, () => key);
  assert.equal(dec.channelId, "rt-udp1");
  assert.equal(dec.sequence, 5n);
  assert.deepEqual(dec.values, [1.5, -0.5, 0.25]);

  // Tampered payload fails CRC32C; tampered tag fails HMAC
  const badCrc = Buffer.from(pkt);
  badCrc[10] ^= 0xff;
  assert.throws(() => decodeRtFrameV2(badCrc, () => key), /CRC32C/);
  const badTag = Buffer.from(pkt);
  badTag[badTag.length - 1] ^= 0x01;
  assert.throws(() => decodeRtFrameV2(badTag, () => key), /HMAC/);

  // Live UDP BHRT v2 end-to-end against DeviceServer
  const srv = new DeviceServer("rt-udp-srv", { store: "memory" });
  const drone = srv.device("drone-u", { capabilities: ["bhms.uav.multirotor"], resources: ["drone-u/flight"] });
  drone.onStop({ evidence: "measured", maxDurationMs: 200 }, () => {});
  const applied: Array<Record<string, number>> = [];
  const rt = new RealtimeExtension();
  rt.registerChannel(new RealtimeChannelSpec({
    deviceId: "drone-u",
    channelName: "vel",
    rateHz: 200,
    deadmanMs: 200,
    preArmDurationMs: 0,
    preArmMinFrames: 0,
    failsafeAction: "hover",
    fields: ["vx", "vy", "vz"],
    resources: ["drone-u/flight"],
    barrier: new SafetyBarrier({ limits: { vx: [-2, 2], vy: [-2, 2], vz: [-1, 1] }, mode: "clamp" }),
    onSetpoint: (sp) => { applied.push(sp); },
  }));
  rt.attach(srv);
  const [cT, sT] = memoryPair();
  await srv.start();
  srv.serve(sT);
  const client = await Client.fromTransport(cT);
  try {
    await client.discover();
    const { lease } = await client.leasesAcquire(["drone-u/flight"], 15_000);
    const opened = await client.request<{ channel: { channelId: string; udpEndpoint: { host: string; port: number; sessionKey: string } } }>(
      `${REALTIME_EXT_ID}/channels/open`,
      { deviceId: "drone-u", channel: "vel", leaseId: lease.leaseId, transport: "udp-bhrt" },
    );
    const ep = opened.channel.udpEndpoint;
    const udp = new UdpRealtimeClient(ep.host, ep.port, opened.channel.channelId, lease.fence, ep.sessionKey);
    try {
      const ack = await udp.sendAck([5.0, 0.0, -3.0]);
      assert.equal(ack.acked, true);
      assert.equal(ack.clamped, true);
      assert.ok(applied.length >= 1);
      assert.equal(applied[applied.length - 1]!.vx, 2.0);
      assert.equal(applied[applied.length - 1]!.vz, -1.0);
    } finally {
      udp.close();
    }
    await client.request(`${REALTIME_EXT_ID}/channels/close`, { channelId: opened.channel.channelId });
  } finally {
    await client.close();
    await srv.close();
  }

  const clk = clockSnapshot();
  assert.ok(clk.monotonicNs > 0);
  const prof = rtRuntimeProfile();
  assert.ok((prof.cpuCount as number) >= 1);
});
