/** Two-hop photometry. Read the simulated node's short-lived configuration over the parent pipe. */
import assert from "node:assert/strict";
import { createInterface } from "node:readline";
import { setTimeout as sleep } from "node:timers/promises";
import { Client } from "../../../sdk/typescript/dist/src/index.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";

const input = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const { root, role, policy, mounts } = JSON.parse((await input.next()).value);
assert.match(root, /^\/tmp\/bhms-relay-[\w-]+$/);
assert.ok(["rack", "lab"].includes(role));
const gateway = new Gateway({ stateDir: root + "/" + role, gatewayId: role,
  programRecoveryMs: 3000, principals: { principals: policy } });
try {
  await Promise.all(mounts.map(async ({ name, url, token }) => {
    assert.match(url, /^ws:\/\/127\.0\.0\.1:\d+$/);
    if (process.argv.includes("--static")) {
      const client = await Client.connect(url, { strict: true, token });
      assert.equal(client.discovered.principal.id, "bridge");
      await gateway.mountClient(name, client);
      return;
    }
    const mount = await gateway.manage(name, {
      expected: { name: role === "rack" ? name + "-server" : "rack", principal: "bridge" },
      connect: () => Client.connect(url, { strict: true, token }),
    });
    const signal = AbortSignal.timeout(6000);
    while (mount.state !== "online" && mount.state !== "mismatch") await sleep(5, undefined, { signal });
  }));
  const address = await gateway.run("ws://127.0.0.1:0");
  console.log(Number(address.split(":").at(-1)));
  await input.next();
} finally {
  await gateway.close();
}
