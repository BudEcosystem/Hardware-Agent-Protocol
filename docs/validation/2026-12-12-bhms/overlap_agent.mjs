/** Second process in run_agent_overlap.py. The pipe controls only the order of sends. */
import assert from "node:assert/strict";
import { createInterface } from "node:readline";
import { AgentBridge, Client, OperationJournal } from "../../../sdk/typescript/dist/src/index.js";
import { LOOKUP_METHOD } from "../../../sdk/typescript/dist/src/operation-lookup.js";

const [, , url, file] = process.argv;
const lines = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const expect = async value => assert.equal((await lines.next()).value, value);
const client = await Client.connect(url, { strict: true });
const bridge = new AgentBridge(client, { operationJournal: await OperationJournal.open(file) });
const send = client.session.request.bind(client.session);
let submits = 0, lookups = 0;
client.session.request = async (method, ...args) => {
  if (method === LOOKUP_METHOD) ++lookups;
  if (method === "actions/invoke") {
    assert.equal(++submits, 1);
    assert.equal(args[0].operationKey, "node");
    console.log("reserved");
    await expect("send");
  }
  return send(method, ...args);
};
const call = (operation_key, count = 2) => bridge.callTool("bhms_invoke", {
  device_id: "axis-1", action: "pulse", arguments: { count }, operation_key, deadline_ms: 5000,
});
try {
  await expect("reserved");
  const miss = await call("python");
  assert.equal(miss.structuredContent.error.bhmsCode, "STALE");
  assert.equal(miss.structuredContent.error.mayHaveActed, true);
  const conflict = await call("python", 3);
  assert.equal(conflict.structuredContent.error.bhmsCode, "KEY_CONFLICT");
  assert.equal(submits, 0);
  assert.equal(lookups, 1);
  console.log("checked");
  await expect("complete");
  const replay = (await call("python")).structuredContent;
  assert.equal(replay.replayed, true);
  assert.equal(replay.operation.state, "completed");
  assert.equal(lookups, 2);
  console.log(replay.operation.operationId);
  const first = (await call("node")).structuredContent;
  assert.equal(first.replayed, false);
  assert.equal(first.operation.state, "completed");
  assert.equal(submits, 1);
  console.log(first.operation.operationId);
} finally {
  await lines.return();
  await bridge.close();
  await client.close();
}
