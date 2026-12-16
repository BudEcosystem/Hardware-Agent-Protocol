import assert from "node:assert/strict";
import { test } from "node:test";
import { AgentBridge, BhmsError, digest, validateDef, type Program } from "../src/index.js";
import { rig } from "./harness.js";

function program(i: number): Program {
  return { bhmsProgram: "2027-01-15", name: "calibration_" + i, description: "reference00" + i,
    input: { type: "object", properties: {}, additionalProperties: false }, maxDurationMs: 2000,
    steps: [{ kind: "read", deviceId: "axis-1", property: "position", fresh: true, saveAs: "pos" }],
    output: { angle: "${pos.value}" } } as Program;
}

test("registry and device cursors advance independently, including empty filtered pages", async () => {
  const r = await rig({ maxPageSize: 1 });
  try {
    // Simulate the discovery document of an earlier server.
    delete r.client.discovered!.capabilities.extensions!["io.bhms/registry.v1"];
    const bridge = new AgentBridge(r.client);
    const programs = Array.from({ length: 7 }, (_, i) => program(i)).sort((a, b) => digest(a).localeCompare(digest(b)));
    for (const p of programs) assert.equal((await r.client.programsRegister(p)).info.digest, digest(p));
    const target = programs.at(-1)!;
    for (const query of [{ text: target.description }, {}]) {
      let args: Record<string, unknown> = { ...query };
      const saved: string[] = [], devices: string[] = [];
      for (let i = 0; i < 8; i++) {
        const page = await bridge.callTool("bhms_find", args);
        assert.ok(!page.isError, JSON.stringify(page.structuredContent));
        const data = page.structuredContent!;
        validateDef("AgentFindData", data);
        const summary = page.content[0];
        assert.ok(summary.type === "text" && summary.text.length <= 200);
        if (data.nextProgramCursor) assert.match(summary.text, /program_cursor/);
        if ("text" in query && !i) {
          assert.match(summary.text, /at least 1/);
          assert.ok(data.nextProgramCursor);
        }
        if ("text" in query) assert.ok(i < 2);
        if ("text" in query && !data.nextProgramCursor) assert.ok(summary.text.includes(target.name));
        devices.push(...(data.devices as {deviceId: string}[]).map(d => d.deviceId));
        saved.push(...((data.programs ?? []) as {digest: string}[]).map(p => p.digest));
        if (!data.nextCursor && !data.nextProgramCursor) break;
        args = { ...query, ...(data.nextCursor ? { cursor: data.nextCursor } : {}),
          ...(data.nextProgramCursor ? { program_cursor: data.nextProgramCursor } : {}) };
      }
      assert.deepEqual(saved, ("text" in query ? [target] : programs).map(p => digest(p)));
      assert.equal(new Set(devices).size, devices.length);
      if ("text" in query) assert.equal(devices.length, 0);
      else assert.ok(devices.length === 2);
    }
    for (const invalid of [0, 17, 1.5, NaN]) {
      assert.throws(() => new AgentBridge(r.client, { programSearchPages: invalid }), RangeError);
    }
    const wider = new AgentBridge(r.client, { programSearchPages: 16 });
    const ranked = await wider.callTool("bhms_find", { text: "calibration " + target.description });
    const matches = ranked.structuredContent?.programs as { digest: string }[];
    assert.equal(matches.length, 7);
    assert.equal(matches[0].digest, digest(target));
    assert.ok(!ranked.structuredContent?.nextProgramCursor);
    assert.ok((await wider.callTool("bhms_find", { program_search_pages: 16 })).isError);
    const described = await bridge.callTool("bhms_describe", { program_digest: digest(target) });
    assert.ok(!described.isError, JSON.stringify(described.structuredContent));
    validateDef("AgentDescribeData", described.structuredContent);
    assert.deepEqual(described.structuredContent?.program, target);
    const run = await bridge.callTool("bhms_run_program", { program_digest: digest(target), arguments: {}, operation_key: "one" });
    assert.ok(!run.isError, JSON.stringify(run.structuredContent));
  } finally { await r.close(); }
});

test("program inspection rejects mixed selectors, stale responses and stalled pages", async () => {
  const r = await rig();
  try {
    const original = program(0);
    const { info } = await r.client.programsRegister(original);
    const saved = await r.client.programsGet(info.digest);
    const calls: string[] = [];
    const rpc = {
      discovered: r.client.discovered,
      async request<T>(method: string) {
        calls.push(method);
        if (method === "programs/list") return { programs: [], nextCursor: "same" } as T;
        if (method === "programs/get") return saved as T;
        throw new Error("unexpected call");
      },
    };
    const bridge = new AgentBridge(rpc);
    const input = { program_digest: info.digest };
    for (const extra of [{ names: ["position"] }, { sections: ["actions"] }, { device_id: "axis-1" }, { topic: "program-grammar" }]) {
      const result = await bridge.callTool("bhms_describe", { ...input, ...extra });
      assert.equal((result.structuredContent?.error as { bhmsCode: string }).bhmsCode, "INVALID_ARGUMENT");
    }
    assert.deepEqual(calls, []);
    const page = await bridge.callTool("bhms_find", { program_cursor: "same" });
    assert.equal((page.structuredContent?.error as { bhmsCode: string }).bhmsCode, "STALE");
    for (const change of [{ info: { ...info, name: "renamed" } }, { info: { ...info, digest: digest(program(1)) } },
      { info, program: { ...original, output: { angle: 99 } } }]) {
      Object.assign(saved, change);
      const result = await bridge.callTool("bhms_describe", input);
      assert.equal((result.structuredContent?.error as { bhmsCode: string }).bhmsCode, "STALE");
    }
    assert.deepEqual(calls, ["programs/list", "programs/get", "programs/get", "programs/get"]);
  } finally { await r.close(); }
});

test("registry search filters and ranks before the first page even with a single RPC budget", async () => {
  const r = await rig({ maxPageSize: 1 });
  try {
    const programs = Array.from({ length: 7 }, (_, i) => program(i)).sort((a, b) => digest(a).localeCompare(digest(b)));
    for (const p of programs) await r.client.programsRegister(p);
    const methods: string[] = [];
    const rpc = { get discovered() { return r.client.discovered; },
      async request<T>(method: string, params?: Record<string, unknown>) {
        methods.push(method);
        return r.client.request<T>(method, params);
      },
    };
    const bridge = new AgentBridge(rpc, { programSearchPages: 1 });
    const target = programs.at(-1)!;
    for (const text of [target.description, "a CALIBRATION " + target.description]) {
      const found = await bridge.callTool("bhms_find", { text });
      assert.ok(!found.isError, JSON.stringify(found.structuredContent));
      const results = found.structuredContent!.programs as { digest: string }[];
      assert.deepEqual(results.map(p => p.digest), [digest(target)]);
      assert.equal(!!found.structuredContent!.nextProgramCursor, text !== target.description);
    }
    assert.equal(methods.filter(m => m === "io.bhms/registry.v1/search").length, 2);
    assert.ok(!methods.includes("programs/list"));
  } finally { await r.close(); }
});

test("a refused advertised search is visible and never restarts listing", async () => {
  const r = await rig();
  try {
    const methods: string[] = [];
    const bridge = new AgentBridge({ discovered: r.client.discovered,
      async request<T>(method: string, params?: Record<string, unknown>) {
        methods.push(method);
        if (method === "io.bhms/registry.v1/search") throw new BhmsError("UNSUPPORTED", "search was removed");
        return r.client.request<T>(method, params);
      },
    });
    const result = await bridge.callTool("bhms_find", { text: "calibration" });
    assert.ok(result.isError);
    assert.equal((result.structuredContent?.error as { bhmsCode: string }).bhmsCode, "UNSUPPORTED");
    assert.equal(methods.filter(m => m === "io.bhms/registry.v1/search").length, 1);
    assert.ok(!methods.includes("programs/list"));
  } finally { await r.close(); }
});

test("search scopes, query-bound cursors and stable membership while registering programs", async () => {
  const r = await rig({ maxPageSize: 2 });
  try {
    const programs = Array.from({ length: 9 }, (_, i) => program(i)).sort((a, b) => digest(a).localeCompare(digest(b)));
    for (const p of programs) await r.client.programsRegister(p);
    const reader = await r.connect({ principal: "observer", scopes: ["read"] });
    const runner = await r.connect({ principal: "runner", scopes: ["programs:run"] });
    const target = programs.at(-1)!;
    const text = "a CALIBRATION " + target.description;
    const first = await reader.programsSearch(text, { limit: 1 });
    assert.deepEqual(first.programs.map(p => p.digest), [digest(target)]);
    assert.ok(first.nextCursor);
    const cursor = first.nextCursor;
    const ordinary = await reader.programsList({ limit: 1 });
    const invalidCursor = (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT" && e.field === "cursor";
    await assert.rejects(reader.programsList({ cursor }), invalidCursor);
    await assert.rejects(reader.programsSearch("calibration", { cursor }), invalidCursor);
    await assert.rejects(reader.programsSearch(text, { cursor: ordinary.nextCursor }), invalidCursor);
    await assert.rejects(r.client.programsSearch(text, { cursor }), (e: unknown) =>
      invalidCursor(e) && e instanceof BhmsError && e.hint.includes("without a cursor") && !e.hint.includes(cursor));
    await assert.rejects(runner.programsSearch(text), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNAUTHORIZED" && e.hint.includes("read"));
    for (const bad of [{ text: "" }, { text: "x".repeat(201) }, { text, cursor: "abc" }, { text, principal: "other" },
      { text, limit: 0 }, { text, limit: 1001 }]) {
      await assert.rejects(reader.request("io.bhms/registry.v1/search", bad),
        (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
    }
    const extra = { ...program(100), description: target.description };
    await r.client.programsRegister(extra);
    await r.client.programsRegister(program(101));
    const seen: string[] = [];
    let next = first.nextCursor as string | undefined;
    while (next) {
      const page = await reader.programsSearch(text, { cursor: next, limit: 100 });
      assert.ok(page.programs.length > 0 && page.programs.length <= 2);
      seen.push(...page.programs.map(p => p.digest));
      assert.ok(seen.length < 10);
      next = page.nextCursor;
    }
    assert.deepEqual(seen, programs.slice(0, -1).map(p => digest(p)));
    assert.deepEqual((await reader.programsSearch(text)).programs.map(p => p.digest), [digest(extra), digest(target)].sort());
    assert.equal((await r.client.operationsList()).operations.length, 0);
  } finally { await r.close(); }
});

test("a dense registry search honors the 50 match limit and resumes at exactly the next match", async () => {
  const r = await rig({ maxPageSize: 17 });
  try {
    const entries: string[] = [];
    for (let n = 0; n < 75; n++) entries.push((await r.client.programsRegister(program(n))).info.digest);
    const bridge = new AgentBridge(r.client);
    const query = { text: "calibration" };
    const first = (await bridge.callTool("bhms_find", query)).structuredContent!;
    const rest = (await bridge.callTool("bhms_find", { ...query, program_cursor: first.nextProgramCursor })).structuredContent!;
    const hashes = (page: typeof first) => (page.programs as { digest: string }[]).map(p => p.digest);
    assert.equal(hashes(first).length, 50);
    assert.equal(hashes(rest).length, 25);
    assert.deepEqual(hashes(first).concat(hashes(rest)), entries.sort());
    assert.ok(!rest.nextProgramCursor);
  } finally { await r.close(); }
});


test("host page size bounds both find catalogs and empty-search counts, including fallback", async () => {
  const r = await rig();
  try {
    for (const invalid of [0, 51, 1.5, NaN]) {
      assert.throws(() => new AgentBridge(r.client, { catalogPageSize: invalid }), RangeError);
    }
    const programs = [program(0), program(1), program(2)];
    for (const p of programs) await r.client.programsRegister(p);
    const ids = (await r.client.devicesList()).devices.map(d => d.deviceId);
    assert.ok(ids.length > 1);
    for (const ranked of [true, false]) {
      if (!ranked) {
        delete r.client.discovered!.capabilities.extensions!["io.bhms/catalog.v1"];
        delete r.client.discovered!.capabilities.extensions!["io.bhms/registry.v1"];
      }
      const bridge = new AgentBridge(r.client, { catalogPageSize: 1 });
      for (const query of [{}, { text: "calibration " + ids.join(" ") }]) {
        let args: Record<string, unknown> = { ...query };
        const devices: string[] = [], saved: string[] = [];
        for (let i = 0; i < ids.length + programs.length; i++) {
          const page = await bridge.callTool("bhms_find", args);
          assert.ok(!page.isError, JSON.stringify(page.structuredContent));
          const data = page.structuredContent!;
          const ds = data.devices as {deviceId: string}[];
          const ps = (data.programs ?? []) as {digest: string}[];
          assert.ok(ds.length <= 1 && ps.length <= 1);
          devices.push(...ds.map(d => d.deviceId));
          saved.push(...ps.map(p => p.digest));
          if (!data.nextCursor && !data.nextProgramCursor) break;
          args = { ...query, ...(data.nextCursor ? { cursor: data.nextCursor } : {}),
            ...(data.nextProgramCursor ? { program_cursor: data.nextProgramCursor } : {}) };
        }
        assert.deepEqual(devices.sort(), [...ids].sort());
        assert.deepEqual(saved.sort(), programs.map(p => digest(p)).sort());
      }
      const miss = await bridge.callTool("bhms_find", { text: "calibration", capability: "measurement.*" });
      assert.equal(miss.structuredContent!.totalDevices, 1);
      const first = miss.content[0];
      assert.ok(first.type === "text" && first.text.length <= 200);
      assert.match(first.text, /at least 1.*text alone.*program_cursor/);
      const legacy = await bridge.callTool("bhms_list_devices", { limit: 10 });
      assert.equal((legacy.structuredContent!.devices as unknown[]).length, 1);
      const narrowed = await new AgentBridge(r.client, { catalogPageSize: 4 }).callTool("bhms_find", { limit: 1 });
      assert.equal((narrowed.structuredContent!.devices as unknown[]).length, 1);
    }
  } finally { await r.close(); }
});
