/** A read-only subscriber in front of a local synthetic Guardian stack. */
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { Principal } from "../../../sdk/typescript/dist/src/server/authority.js";

const url = process.env.TEST_SIM_URL;
if (!/^ws:\/\/127\.0\.0\.1:\d+$/.test(url ?? "")) throw new Error("expected a local Guardian simulator");
const gw = new Gateway({ gatewayId: "event-demo", policy: () => new Principal("viewer", ["read"]) });
try {
  const room = await gw.manage("room", {
    connect: () => Client.connect(url, { token: process.env.TEST_SIM_TOKEN, strict: true }),
    expected: { name: "bhms-qubo-guardian-gateway", principal: "gpu-watcher" },
    retryMs: 100, maxRetryMs: 500,
  });
  await room.whenOnline(AbortSignal.timeout(8000));
  await gw.run("stdio");
} finally {
  await gw.close();
}
