/** Restart a disposable managed gateway in the four-channel photometry test. */
import { setTimeout as sleep } from "node:timers/promises";
import { readFileSync } from "node:fs";
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { Principal } from "../../../sdk/typescript/dist/src/server/authority.js";

const { TEST_LAB_DIR: dir, TEST_PHASE: phase } = process.env;
if (!/^\/tmp\/bhms-identity-[\w-]+$/.test(dir ?? "") || !["initial", "interrupted", "reviewed"].includes(phase))
  throw new Error("expected a disposable lab");
const scopes = ["read", "invoke:*/meter/expose"];
const registry = JSON.parse(readFileSync(dir + "/endpoints.json", "utf8")).servers;
const ca = readFileSync(dir + "/ca.pem");
const token = readFileSync(dir + "/secret", "utf8");
const gw = new Gateway({ stateDir: dir + "/node", gatewayId: "photometry-node",
  policy: () => new Principal("agent", scopes) });
try {
  await Promise.all(["dark", "blank", "sample", "control"].map(async name => {
    const changed = ["sample", "control"].includes(name) && phase !== "initial";
    const { url, spkiFingerprint } = registry.find(r => r.id === name);
    if (!/^wss:\/\/127\.0\.0\.1:\d+$/.test(url) || spkiFingerprint !== process.env.TEST_PIN)
      throw new Error("unexpected fixture endpoint");
    const options = {
      expected: { name: name + "-server", principal: "bridge" },
      connect: () => Client.connect(url, { strict: true, token, tls: { ca, spkiFingerprint } }),
    };
    const mount = await gw.manage(name, options);
    const deadline = AbortSignal.timeout(5000);
    if (!changed) return mount.whenOnline(deadline);
    while (mount.state !== "mismatch") await sleep(10, undefined, { signal: deadline });
    if (mount.connections || (phase === "interrupted" && mount.gaps !== Number(name === "control")))
      throw new Error("unexpected device admission or gap count");
    if (phase === "reviewed") {
      await gw.unmount(name);
      const next = await gw.manage("reviewed-" + name, options);
      await next.whenOnline(deadline);
    }
  }));
  await gw.run("stdio");
} finally { await gw.close(); }
