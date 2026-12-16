import { test } from "node:test";
import assert from "node:assert/strict";
import { AgentBridge } from "../src/index.js";

function fixture(version: number | null = 1) {
  const calls: string[] = [];
  const extensions = version ? { "io.bhms/discovery.v1": { version } } : {};
  const otp = "operator-only";
  const rpc = {
    discovered: { capabilities: { extensions } },
    async request<T>(method: string, params?: Record<string, unknown>) {
      assert.deepEqual(params, {});
      calls.push(method);
      const meter = { source: "scpi", status: "commissioned", scpi: { bindingFingerprint: otp }, url: otp };
      return {
        candidates: [
          null, { ...meter, candidateId: "bad id" }, { ...meter, candidateId: "X".repeat(33) },
          { ...meter, candidateId: "invalid", status: otp }, { ...meter, candidateId: "unrecognized", source: otp },
          ...Array.from({ length: 50 }, (_, i) => ({ ...meter, candidateId: "meter-" + i })),
          { candidateId: "led", status: "quarantined", source: "ble", ble: { label: otp }, compact: [] },
        ],
        unavailableSources: [otp, "mdns", "ble", "ble"],
      } as T;
    },
  };
  return { rpc, calls };
}

test("discovery requires host opt-in and advertised v1 support even for a direct call", async () => {
  for (const version of [null, 1, 2]) {
    const { rpc, calls } = fixture(version);
    const agent = new AgentBridge(rpc, { discoveryTool: version !== 1 });
    assert.ok(!agent.tools().some(t => t.name === "bhms_candidates"));
    assert.ok((await agent.callTool("bhms_candidates")).isError);
    assert.deepEqual(calls, []);
  }
});

test("only valid scan and paging arguments reach discovery", async () => {
  const { rpc, calls } = fixture();
  const agent = new AgentBridge(rpc, { discoveryTool: true });
  assert.ok(agent.tools().some(t => t.name === "bhms_candidates"));
  for (const args of [{ offset: -1 }, { offset: 0.5 }, { offset: 2 ** 53 }, { scan: "false" }, { method: "commission" }]) {
    assert.ok((await agent.callTool("bhms_candidates", args)).isError);
  }
  assert.deepEqual(calls, []);
});

test("candidate offsets count only projected records and do not rescan automatically", async () => {
  const { rpc, calls } = fixture();
  const agent = new AgentBridge(rpc, { discoveryTool: true });
  const first = await agent.callTool("bhms_candidates", { scan: true });
  assert.ok(!first.isError);
  assert.equal(first.structuredContent?.nextOffset, 50);
  const page = first.structuredContent?.candidates as unknown[];
  assert.equal(page.length, 50);
  assert.deepEqual(page[0], { source: "scpi", candidateId: "meter-0", status: "commissioned",
    hasCompactProfile: false, hasScpiProfile: true });
  const last = await agent.callTool("bhms_candidates", { offset: 50 });
  assert.deepEqual(last.structuredContent, {
    candidates: [{ candidateId: "led", status: "quarantined", source: "ble", hasCompactProfile: false, hasBleProfile: true }],
    total: 51, unavailableSources: ["ble", "mdns"],
  });
  assert.doesNotMatch(JSON.stringify([first, last]), /operator-only/);
  assert.deepEqual(calls, ["io.bhms.discovery.v1/candidates/scan", "io.bhms.discovery.v1/candidates/list"]);
});
