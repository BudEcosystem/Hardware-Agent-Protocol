/** TypeScript caller for the local restart experiment. Credentials only arrive over stdin. */
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { AgentBridge, Client, OperationJournal } from "../../../sdk/typescript/dist/src/index.js";
import { LOOKUP_METHOD } from "../../../sdk/typescript/dist/src/operation-lookup.js";

const [, , mode, path] = process.argv;
assert.ok(["--start", "--resume"].includes(mode));
const [port, token, program, scopes] = JSON.parse(readFileSync(0, "utf8"));
assert.ok(Number.isInteger(port) && port > 0 && port < 65536);
const client = await Client.connect(`ws://127.0.0.1:${port}`, { token, strict: true });
let bridge;
try {
  assert.equal(client.discovered.principal.id, "agent");
  assert.deepEqual(new Set(client.discovered.principal.scopes), new Set(scopes));
  const resume = mode === "--resume";
  const journal = resume ? await OperationJournal.open(path) : await OperationJournal.create(path, client);
  bridge = new AgentBridge(client, { operationJournal: journal });
  const calls = [];
  const send = client.session.request.bind(client.session);
  client.session.request = (method, ...args) => {
    calls.push(method);
    return send(method, ...args);
  };
  const keys = await journal.keys();
  assert.equal(keys.length, resume ? 1 : 0);
  const request = { program, operation_key: resume ? keys[0] : randomBytes(20).toString("hex"), wait_ms: 7000 };
  console.log("ready");
  const result = await bridge.callTool("bhms_run_program", request);
  assert.ok(resume, "original caller obtained a result before termination");
  assert.ok(!result.isError && result.structuredContent.replayed, result.structuredContent?.error?.bhmsCode);
  const op = result.structuredContent.operation;
  assert.equal(op.state, "completed");
  const conflict = await bridge.callTool("bhms_run_program", { ...request, program: { ...program, name: "changed" } });
  assert.equal(conflict.structuredContent?.error?.bhmsCode, "KEY_CONFLICT");
  const count = name => calls.filter(m => m === name).length;
  assert.equal(count(LOOKUP_METHOD), 1);
  assert.ok(calls.every(m => m === LOOKUP_METHOD || m === "operations/wait"));
  console.log(JSON.stringify({
    id: op.operationId, replayed: result.structuredContent.replayed,
    lookupRequests: count(LOOKUP_METHOD), newRuns: count("programs/run"),
    changedPlan: conflict.structuredContent.error.bhmsCode, lux: op.result,
  }));
} finally {
  await bridge?.close();
  await client.close();
}
