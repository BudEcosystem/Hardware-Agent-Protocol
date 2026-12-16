import assert from "node:assert/strict";
import test from "node:test";
import {
  BHMSConnectionManager,
  DeviceServer,
  RealtimeChannelSpec,
  RealtimeClient,
  RealtimeExtension,
  SafetyBarrier,
  memoryPair,
  num,
} from "../src/index.js";

test("BHMSConnectionManager supervises endpoints, realtime warmup/streaming, and emergencyStopAll", async () => {
  const srv = new DeviceServer("ts-fleet-drone", { store: "memory" });
  const dev = srv.device("drone-ts", {
    name: "TS Quadcopter",
    resources: ["drone-ts"],
    stopLockout: true,
  });
  let stopped = false;
  let applied = 0;
  dev.property("altitude", { schema: num("m"), evidence: "measured" }, () => 5.0);
  dev.onStop({ evidence: "measured", maxDurationMs: 500 }, () => {
    stopped = true;
  });

  const rt = new RealtimeExtension();
  rt.registerChannel(
    new RealtimeChannelSpec({
      deviceId: "drone-ts",
      channelName: "velocity_body",
      rateHz: 200,
      deadmanMs: 250,
      preArmDurationMs: 20,
      preArmMinFrames: 3,
      failsafeAction: "hover",
      fields: ["vx", "vy", "vz"],
      barrier: new SafetyBarrier({ limits: { vx: [-8, 8], vy: [-8, 8], vz: [-3, 4] } }),
      onSetpoint: () => {
        applied += 1;
      },
    }),
  );
  rt.attach(srv);
  await srv.start();

  const mgr = new BHMSConnectionManager();
  try {
    mgr.add({
      name: "drone-cell",
      target: "memory://drone",
      connector: () => {
        const [a, b] = memoryPair();
        srv.serve(b);
        return a;
      },
    });
    const conn = await mgr.connectAll();
    assert.deepEqual(conn, { "drone-cell": true });

    const health = await mgr.healthAll();
    assert.equal(health["drone-cell"].healthy, true);
    assert.equal(health["drone-cell"].serverName, "ts-fleet-drone");

    const client = await mgr.get("drone-cell").ensureConnected();
    const rtCli = new RealtimeClient(client, "drone-ts", "velocity_body", ["drone-ts"], 5_000);
    await rtCli.open({ warmupSetpoint: { vx: 0, vy: 0, vz: 0 }, warmupHz: 200 });
    assert.equal(rtCli.state, "armed");
    const ack = await rtCli.sendSetpoint({ vx: 20, vy: 0, vz: 0 });
    assert.equal(ack.clamped, true);
    assert.ok(applied >= 1);
    await rtCli.close();

    const stops = await mgr.emergencyStopAll("ts-fleet-drill");
    assert.equal(stops[0].ok, true);
    assert.equal(stopped, true);
  } finally {
    await mgr.closeAll();
    await srv.close();
  }
});
