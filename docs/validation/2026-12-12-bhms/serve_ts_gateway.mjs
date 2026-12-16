/** Mixed-SDK stdio fixture. Both instruments are fresh in-memory simulator processes. */
import { fileURLToPath } from "node:url";
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { spawnServer } from "../../../sdk/typescript/dist/src/transport/stdio.js";

const gateway = new Gateway({ gatewayId: "mixed-lab" });
const device = fileURLToPath(new URL("../../../sdk/typescript/dist/src/testing/conformanceDevice.js", import.meta.url));
const peers = [];
try {
  for (const [name, command, args] of [
    ["py", "python3", ["-m", "bhms.testing.conformance_device"]],
    ["ts", process.execPath, [device]],
  ]) {
    const { child, transport } = spawnServer(command, [...args, "--memory", "--gateway"]);
    peers.push(child);
    await gateway.mountClient(name, await Client.fromTransport(transport, { strict: true }));
  }
  await gateway.run("stdio");
} finally {
  await gateway.close();
  for (const child of peers) if (child.exitCode === null) child.kill();
}
