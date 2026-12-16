// In-memory reference instrument and simulated classification stage. No hardware inputs.
import { fileURLToPath } from "node:url";
import { Client, DeviceServer } from "../../../sdk/typescript/dist/src/index.js";
import { gatewayPolicy } from "../../../sdk/typescript/dist/src/server/authority.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { spawnServer } from "../../../sdk/typescript/dist/src/transport/stdio.js";

async function station() {
  const server = new DeviceServer("test-filter", { policy: gatewayPolicy, store: "memory" });
  const meter = server.device("meter", { resources: ["lamp"] });
  const stage = server.device("stage", { resources: ["wheel"] });
  const action = { effect: "reversible", idempotency: "absolute", maxDurationMs: 2000 };
  meter.property("light", { unit: "lx", evidence: "simulated" });
  meter.action("expose", { ...action, input: { illuminated: { type: "boolean" } } }, async (_, { illuminated }) => {
    await meter.publish("light", illuminated ? 160 : null, { quality: illuminated ? "valid" : "invalid" });
  });
  let moves = 0, passed = false;
  stage.property("moves", { unit: "1", evidence: "simulated" }, () => moves);
  stage.property("passed", { schema: { type: "boolean" }, evidence: "simulated" }, () => passed);
  stage.action("route", { ...action, requiresLease: true, input: { accept: { type: "boolean" } },
    requiresFresh: [{ deviceId: "meter", property: "light", maxAgeMs: 10000 }] }, (_, { accept }) => {
    moves++;
    passed = accept;
  });
  meter.reportAlive();
  stage.reportAlive();
  try { await server.run("stdio"); } finally { await server.close(); }
}

async function gateway() {
  const gw = new Gateway({ gatewayId: "light-lab" });
  const children = [];
  try {
    for (const [name, command, args] of [
      ["ref", "python3", [fileURLToPath(new URL("run_freshness_lab.py", import.meta.url)), "--station"]],
      ["test", process.execPath, [fileURLToPath(import.meta.url), "--station"]],
    ]) {
      const { child, transport } = spawnServer(command, args);
      children.push(child);
      await gw.mountClient(name, await Client.fromTransport(transport, { strict: true }));
    }
    await gw.run("stdio");
  } finally {
    await gw.close();
    for (const child of children) if (child.exitCode === null) child.kill();
  }
}

if (process.argv[2] === "--station") await station();
else if (process.argv[2] === "--gateway") await gateway();
else throw new Error("use run_freshness_lab.py");
