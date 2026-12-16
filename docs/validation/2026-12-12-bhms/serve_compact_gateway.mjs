/** Private stdio gateway in front of the local native Compact experiment. */
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { Principal } from "../../../sdk/typescript/dist/src/server/authority.js";

const url = process.env.TEST_SIM_URL;
if (!/^ws:\/\/127\.0\.0\.1:\d+$/.test(url ?? "")) throw new Error("expected a local Compact simulator");
const gw = new Gateway({
  gatewayId: "relay",
  policy: () => new Principal("controller", process.env.TEST_SIM_HOLD === "1"
    ? ["read", "lease", "invoke:rack/*/bench-rig/move"]
    : process.env.TEST_SIM_FILTER === "1"
      ? ["read", "lease", "invoke:rack/*/filter/tune", ...(process.env.TEST_SIM_PROGRAM === "1" ? ["programs:run"] : [])]
      : ["read", "invoke:rack/*/bench-rig/set_level"]),
});
try {
  await gw.mountClient("rack", await Client.connect(url, { token: process.env.TEST_SIM_TOKEN, strict: true }));
  await gw.run("stdio");
} finally {
  await gw.close();
}
