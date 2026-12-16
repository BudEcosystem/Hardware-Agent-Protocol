// Minimal stdio framing for the conformance runner. All tool behavior lives in the Node SDK.
import { createInterface } from "node:readline";
import { AgentBridge, Client } from "../../../sdk/typescript/dist/src/index.js";

const client = await Client.connect(process.env.BHMS_FIXTURE_URL, { token: process.env.BHMS_TOKEN, strict: true });
const bridge = new AgentBridge(client);
try {
  if (process.argv.includes("--definitions")) {
    console.log(JSON.stringify(bridge.openAiTools()));
  } else {
    for await (const line of createInterface({ input: process.stdin })) {
      const { id, method, params } = JSON.parse(line);
      if (id === undefined) continue;
      let result;
      if (method === "initialize") {
        result = { protocolVersion: params.protocolVersion, capabilities: { tools: {} },
          serverInfo: { name: "bhms-agent-fixture", version: "0.4.0" } };
      } else if (method === "tools/list") {
        result = { tools: bridge.tools() };
      } else if (method === "tools/call") {
        result = await bridge.callTool(params.name, params.arguments);
      } else {
        console.log(JSON.stringify({ jsonrpc: "2.0", id, error: { code: -32601, message: "unknown method" } }));
        continue;
      }
      console.log(JSON.stringify({ jsonrpc: "2.0", id, result }));
    }
  }
} finally {
  await bridge.close();
  await client.close();
}
