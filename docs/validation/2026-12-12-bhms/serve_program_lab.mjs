/** Serve the four WSS photometers until the harness closes stdin or kills the coordinator. */
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { Client, tokenDigest } from "../../../sdk/typescript/dist/src/index.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";

const { TEST_LAB_DIR: dir, TEST_PIN: pin, TEST_PROGRAM: grant } = process.env;
if (!/^\/tmp\/bhms-identity-[\w-]+$/.test(dir ?? "") || !/^sha256:[a-f0-9]{64}$/.test(grant ?? "")) {
  throw new Error("expected a disposable program lab");
}
const registry = JSON.parse(readFileSync(dir + "/endpoints.json", "utf8")).servers;
const ca = readFileSync(dir + "/ca.pem");
const token = readFileSync(dir + "/secret", "utf8");
const credential = randomBytes(24).toString("hex");
const gateway = new Gateway({ stateDir: dir + "/node", gatewayId: "optics",
  principals: { principals: { agent: { tokens: [tokenDigest(credential)], scopes: ["read", "programs:run:" + grant] } } } });
try {
  await Promise.all(["dark", "blank", "sample", "control"].map(async name => {
    const { url, spkiFingerprint } = registry.find(row => row.id === name);
    if (!/^wss:\/\/127\.0\.0\.1:\d+$/.test(url) || spkiFingerprint !== pin) throw new Error("unexpected fixture endpoint");
    const mount = await gateway.manage(name, {
      expected: { name: name + "-server", principal: "bridge" },
      connect: () => Client.connect(url, { strict: true, token, tls: { ca, spkiFingerprint } }),
    });
    const signal = AbortSignal.timeout(7500);
    while (mount.state !== "online" && mount.state !== "mismatch") await sleep(5, undefined, { signal });
  }));
  const address = await gateway.run("ws://127.0.0.1:0");
  console.log(JSON.stringify([Number(address.split(":").at(-1)), credential]));
  process.stdin.resume();
  await once(process.stdin, "end");
} finally {
  await gateway.close();
}
