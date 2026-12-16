// Local optics simulator only. The parent sends its disposable policy and paths by private pipe.
import assert from "node:assert/strict";
import { createInterface } from "node:readline";
import { Client } from "../../../sdk/typescript/dist/src/index.js";
import { Gateway } from "../../../sdk/typescript/dist/src/gateway/index.js";

const input = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const { root, principals, pageSize, listOnly, groups, catalogListOnly } = JSON.parse((await input.next()).value);
assert.match(root, /^\/tmp\/bhms-polar-[\w-]+$/);
const gateway = new Gateway({ stateDir: root + "/node", gatewayId: "optics", maxPageSize: pageSize,
  principals: { principals } });
if (listOnly || catalogListOnly) {
  // Model an older peer on every discovery, including principal refreshes.
  const capabilities = gateway.capabilities.bind(gateway);
  gateway.capabilities = version => {
    const result = capabilities(version);
    if (listOnly) delete result.extensions["io.bhms/registry.v1"];
    if (catalogListOnly) delete result.extensions["io.bhms/catalog.v1"];
    return result;
  };
}
const clients = [];
try {
  for (const name of groups ?? ["stage", "dark", "meter"]) {
    assert.match(name, /^[a-z]+$/);
    const client = await Client.connect("unix:" + root + "/" + name + ".sock", { strict: true });
    clients.push(client);
    await gateway.mountClient(name, client);
  }
  const address = await gateway.run("ws://127.0.0.1:0");
  console.log("ws://" + address);
  await input.next();
} finally {
  await gateway.close();
  await Promise.all(clients.map(c => c.close()));
}
