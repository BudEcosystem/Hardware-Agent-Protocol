/** Test harness only. Run the TypeScript gateway with the Python runner's disposable Unix simulators and policy. */
import { execFileSync } from "node:child_process";
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";

function config() {
  const parse = "import json,sys,tomllib; print(json.dumps(tomllib.load(open(sys.argv[1], 'rb'))))";
  return JSON.parse(execFileSync("python3", ["-c", parse, process.argv[2]], { encoding: "utf8" }));
}

const { gateway, upstream, principals } = config();
if (!gateway.listen[0].match(/^(ws|http):\/\/127\.0\.0\.1:/) || !upstream.every((u) => u.url?.startsWith("unix:"))) {
  throw new Error("This fixture requires loopback and the runner's local simulators");
}
const gw = new Gateway({ gatewayId: gateway.id, stateDir: gateway.state_dir, principals: { principals } });
try {
  for (const { name, url } of upstream) {
    const connect = () => Client.connect(url, { strict: true });
    if (process.env.BHMS_TEST_MANAGED === "1") {
      const link = await gw.manage(name, { connect, retryMs: 100, maxRetryMs: 500, probeMs: 1000 });
      await link.whenOnline(AbortSignal.timeout(5000));
    } else {
      await gw.mountClient(name, await connect());
    }
  }
  process.on("SIGHUP", () => {
    try { gw.reloadPrincipals({ principals: config().principals }); }
    catch (error) { console.error("Policy rejected", error.message); }
  });
  await gw.run(gateway.listen[0]);
  await new Promise((done) => { process.once("SIGINT", done); process.once("SIGTERM", done); });
} finally {
  await gw.close();
}
