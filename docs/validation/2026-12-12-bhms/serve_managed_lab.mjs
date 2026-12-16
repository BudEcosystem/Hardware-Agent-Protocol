/** Three disposable instrument servers on separate local Unix sockets, served to one scripted controller. */
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { Principal, tokenDigest } from "../../../sdk/typescript/dist/src/server/authority.js";

const dir = process.env.TEST_LAB_DIR;
if (!/^\/tmp\/bhms-managed-[\w-]+$/.test(dir ?? "")) throw new Error("expected a disposable lab");
const scopes = ["read", "lease", "invoke:lab/microscope-1/move_stage", "invoke:lab/microscope-1/snap"];
const video = process.argv.includes("--video");
const policy = video ? { principals: { principals: {
  inspection: { tokens: [tokenDigest(process.env.TEST_OPERATOR)], scopes },
  viewer: { tokens: [tokenDigest(process.env.TEST_VIEWER)], scopes: ["read"] },
} } } : { policy: () => new Principal("inspection", scopes) };
const gw = new Gateway({ stateDir: dir + "/node", gatewayId: "focus-lab", ...policy });
try {
  for (const ns of ["lab", "thermal", "smu"]) {
    const link = await gw.manage(ns, {
      expected: { name: ns + "-srv", principal: "gateway" },
      connect: () => Client.connect("unix:" + dir + "/" + ns + ".sock", { strict: true }),
    });
    await link.whenOnline(AbortSignal.timeout(5000));
  }
  if (video) {
    console.log(await gw.run("ws://127.0.0.1:0"));
    for await (const _ of process.stdin) { /* wait for the simulator to close stdin */ }
  } else {
    await gw.run("stdio");
  }
} finally { await gw.close(); }
