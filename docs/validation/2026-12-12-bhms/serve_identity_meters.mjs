/** Two simulated optical channels for the mixed Python and Node commissioning trial. */
import { appendFileSync, existsSync, readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { DeviceServer, tokenDigest } from "../../../sdk/typescript/dist/src/index.js";

const dir = process.env.TEST_LAB_DIR;
if (!/^\/tmp\/bhms-identity-[\w-]+$/.test(dir ?? "")) throw new Error("expected a disposable lab");
const tls = { cert: readFileSync(process.env.TEST_CERT), key: readFileSync(process.env.TEST_KEY) };
const token = tokenDigest(readFileSync(dir + "/secret", "utf8"));
const policyDocument = { principals: { bridge: { tokens: [token], gateway: true, scopes: ["admin"] } } };
if (existsSync(dir + "/operator-digest")) {
  policyDocument.principals.operator = { tokens: [readFileSync(dir + "/operator-digest", "utf8")], scopes: ["stop:meter"] };
}
const servers = {}, urls = {};
try {
  for (const [name, lux] of Object.entries({ blank: 405, sample: 255 })) {
    const server = servers[name] = new DeviceServer(name + "-server", { stateDir: dir + "/" + name, policyDocument });
    const dev = server.device("meter", { resources: ["sensor"], tags: ["simulator"] });
    let reading = 0;
    dev.property("illuminance", { unit: "lx", evidence: "simulated" }, () => reading);
    dev.action("expose", { effect: "reversible", idempotency: "relative", resources: ["sensor"], maxDurationMs: 2000 },
      async () => {
        appendFileSync(dir + "/exposures", name + "\n");
        reading = lux;
        return {};
      });
    if (policyDocument.principals.operator && name === "sample") {
      dev.onStop({ evidence: "reported" }, () => { appendFileSync(dir + "/stops", name + "\n"); });
    }
    dev.reportAlive();
    urls[name] = "wss://" + await server.run("wss://127.0.0.1:0", { tls });
  }
  console.log(JSON.stringify(urls));
  for await (const instruction of createInterface({ input: process.stdin })) {
    if (instruction !== "swap") throw new Error("unexpected test instruction");
    servers.sample.events.append("device.replaced", { deviceId: "meter" });
    console.log("replaced");
  }
} finally { await Promise.all(Object.values(servers).map(server => server.close())); }
