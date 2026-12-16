// One local tool host per simulated inspection station. Only the private stdin
// pipe receives credentials. The inspection policy runs in run_legacy_lab.py.
import assert from "node:assert/strict";
import { writeSync } from "node:fs";
import { createInterface } from "node:readline";
import { AgentBridge, Client, OperationJournal } from "../../../sdk/typescript/dist/src/index.js";

const input = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const { url, token, journal, interrupt, ttlMs } = JSON.parse((await input.next()).value);
assert.match(url, /^ws:\/\/127\.0\.0\.1:\d+$/);
const client = await Client.connect(url, { token, strict: true });
let bridge, renewals = 0, calls = 0, searches = 0, programLists = 0;
try {
  const operationJournal = journal && (interrupt
    ? await OperationJournal.create(journal, client)
    : await OperationJournal.open(journal));
  const request = client.request.bind(client);
  client.request = async (method, args, options) => {
    if (method === "io.bhms/registry.v1/search") searches++;
    if (method === "programs/list") programLists++;
    const result = await request(method, args, options);
    if (method === "leases/renew") {
      assert.equal(result.lease.leaseId, args.leaseId);
      assert.equal(result.lease.ttlMs, ttlMs);
      renewals++;
    }
    if (interrupt && method === "actions/invoke" && args.action === "load") {
      assert.equal(result.operation.state, "completed");
      // The harness can check the ID after the experiment. No tool result reaches
      // the controller. Exit without release, bridge cleanup or a second send.
      writeSync(1, JSON.stringify({ interrupted: result.operation.operationId, calls, renewals }) + "\n");
      process.exit(86);
    }
    return result;
  };
  bridge = new AgentBridge(client, { discoveryTool: true, sessionLeaseTool: true, operationJournal });
  for await (const line of input) {
    const { tool, args } = JSON.parse(line);
    calls++;
    const result = await bridge.callTool(tool, args);
    console.log(JSON.stringify({ result, calls, renewals, searches, programLists }));
  }
} finally {
  await bridge?.close();
  await client.close();
}
