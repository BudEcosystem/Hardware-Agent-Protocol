// The outer TypeScript gateway loses its reply from the Python hub too.
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
import { Client } from "../../../sdk/typescript/dist/src/client.js";
import { AgentBridge } from "../../../sdk/typescript/dist/src/agent/index.js";
import { Gateway, clientUpstream } from "../../../sdk/typescript/dist/src/gateway/index.js";
import { memoryPair } from "../../../sdk/typescript/dist/src/transport/memory.js";

const gateway = new Gateway({ gatewayId: "lab" });
const hub = clientUpstream(await Client.connect(process.argv[2], { strict: true }));
const calls = [];
let dispatched;
try {
  await gateway.mount("room", { ...hub, async call(method, params, options) {
    calls.push(method);
    if (method === "actions/invoke") dispatched = structuredClone(params);
    const answer = await hub.call(method, params, options);
    if (method === "actions/invoke") throw new Error("lost hub acknowledgement");
    return answer;
  } });
  const [agent, server] = memoryPair({serverPeer: {principal: "worker", scopes: ["read", "invoke:*/*"]}});
  gateway.serve(server);
  const client = await Client.fromTransport(agent, { strict: true });
  const bridge = new AgentBridge(client);
  try {
    const key = "pulse-once";
    const request = { device_id: "room/rack/axis-1", action: "pulse", arguments: { count: 3 }, operation_key: key };
    const first = await bridge.callTool("bhms_invoke", request);
    const original = first.structuredContent?.operation;
    assert.equal(original?.state, "unknown", JSON.stringify(first.structuredContent));
    let recovered;
    for (let i = 0; i < 20; i++) {
      const read = await bridge.callTool("bhms_operation", { operation_key: key, wait_ms: 500 });
      recovered = read.structuredContent?.operation;
      assert.equal(recovered?.operationId, original.operationId, JSON.stringify(read.structuredContent));
      if (recovered.state === "completed") break;
      await delay(100);
    }
    assert.equal(recovered.state, "completed");
    assert.equal(recovered.upstream, undefined);
    assert.equal(calls.filter(m => m === "actions/invoke").length, 1);
    const lookups = calls.filter(m => m === "io.bhms/operations.v1/lookup").length;
    assert.ok(lookups > 0 && !calls.includes("operations/list"));
    // Only after recovery, check a live principal remapping on the same Unix connection.
    console.log("recovered");
    const [signal] = await import("node:events").then(({ once }) => once(process.stdin, "data"));
    assert.equal(String(signal), "rotated\n");
    await assert.rejects(hub.call("actions/invoke", dispatched), e => e.bhmsCode === "UNAUTHORIZED" && !e.mayHaveActed);
    const stop = await hub.call("stop", { deviceIds: ["rack/axis-1"], reason: "end of simulation" });
    assert.equal(stop.resultType, "complete");
    console.log(JSON.stringify({initial: original.state, recovered: recovered.state, outerForwards: 1,
      outerLookups: lookups, staleCaller: "UNAUTHORIZED", stopAllowed: true}));
  } finally { await bridge.close(); await client.close(); }
} finally { await gateway.close(); }
