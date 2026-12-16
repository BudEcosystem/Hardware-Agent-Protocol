import assert from "node:assert/strict";
import { test } from "node:test";
import { AgentBridge, BhmsError, Client, DeviceServer, memoryPair, type Peer } from "../src/index.js";
import { Gateway } from "../src/gateway/index.js";
import { gatewayPolicy } from "../src/server/authority.js";
import { CATALOG_EXTENSION, CATALOG_METHOD } from "../src/catalog-search.js";

const query = "a meter IRIS";
const invalidCursor = (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT" && e.field === "cursor" && !!e.hint;

async function connect(server: Gateway | DeviceServer, options: Partial<Peer> = {}) {
  const [client, peer] = memoryPair({ serverPeer: options });
  server.serve(peer);
  return Client.fromTransport(client, { strict: true });
}

function attach(server: DeviceServer) {
  for (const id of ["zz", "a", "b", "Z", "z", "d"]) {
    const name = id.startsWith("z") ? "Iris" : "Pine";
    const d = server.device(id, { name: name + " meter", tags: [name], capabilities: ["lab.optics.light"] });
    d.reportAlive();
  }
}

for (const gateway of [true, false]) {
  test("preserve core ID order and page the ranked catalog independently, gateway=" + gateway, async () => {
    const server = new DeviceServer("light", { store: "memory", programs: false, maxPageSize: 2,
      ...(gateway ? { policy: gatewayPolicy } : {}) });
    attach(server);
    const gw = gateway ? new Gateway({ maxPageSize: 2 }) : undefined;
    await server.start();
    try {
      if (gw) await gw.mountClient("rack", await connect(server));
      const prefix = gw ? "rack/" : "";
      const c = await connect(gw ?? server);
      const bridge = new AgentBridge(c);
      try {
        const ids = [];
        for await (const d of c.iterDevices({ filter: { text: query } })) ids.push(d.deviceId);
        assert.deepEqual(ids, ["Z", "a", "b", "d", "z", "zz"].map(x => prefix + x));
        const selected = await c.devicesSearch(query, { tag: "Iris", status: "online", capability: "lab.optics.*" });
        assert.deepEqual(selected.devices.map(d => d.deviceId), [prefix + "z", prefix + "zz"]);
        assert.equal(selected.nextCursor, undefined);
        assert.deepEqual((await c.devicesSearch(query, { capability: "lab.other.*" })).devices, []);
        const results = [];
        let cursor: string | undefined;
        for (let i = 0; i < 3; i++) {
          const found = await bridge.callTool("bhms_find", { text: query, ...(cursor ? { cursor } : {}) });
          assert.ok(!found.isError, JSON.stringify(found.structuredContent));
          const page = found.structuredContent!;
          results.push(...(page.devices as { deviceId: string }[]).map(d => d.deviceId));
          cursor = page.nextCursor as string | undefined;
          assert.equal(!!cursor, i < 2);
        }
        assert.deepEqual(results, ["z", "zz", "Z", "a", "b", "d"].map(x => prefix + x));
        const info = c.discovered!.capabilities.extensions![CATALOG_EXTENSION];
        assert.equal(info.ownerEpoch, c.discovered!.epoch);
        info.ownerEpoch = "another-server";
        await assert.rejects(c.devicesSearch(query), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "UNSUPPORTED");
        const fallback = await bridge.callTool("bhms_find", { text: query });
        assert.equal((fallback.structuredContent!.devices as { deviceId: string }[])[0].deviceId, prefix + "Z");
      } finally {
        await bridge.close();
        await c.close();
      }
    } finally {
      await gw?.close();
      await server.close();
    }
  });
}

test("catalog membership, principal and filter changes invalidate a search cursor", async () => {
  const server = new DeviceServer("light", { store: "memory", maxPageSize: 2 });
  attach(server);
  await server.start();
  const c = await connect(server, { principal: "a", scopes: ["read"] });
  const other = await connect(server, { principal: "b", scopes: ["read"] });
  const stopper = await connect(server, { principal: "c", scopes: ["stop"] });
  try {
    const hidden = await stopper.devicesSearch(query);
    assert.deepEqual(hidden.devices, []);
    assert.equal(hidden.nextCursor, undefined);
    const cursor = (await c.devicesSearch(query, { limit: 1 })).nextCursor!;
    assert.ok(cursor);
    await assert.rejects(other.devicesSearch(query, { cursor }), invalidCursor);
    await assert.rejects(c.devicesSearch("meter", { cursor }), invalidCursor);
    await assert.rejects(c.devicesSearch(query, { tag: "Iris", cursor }), invalidCursor);
    await assert.rejects(c.devicesList({ cursor }), invalidCursor);
    const ordinary = (await c.devicesList()).nextCursor!;
    await assert.rejects(c.devicesSearch(query, { cursor: ordinary }), invalidCursor);
    for (const args of [{}, { filter: {} }, { filter: { text: "" } }, { filter: { text: "a" }, limit: 0 }]) {
      await assert.rejects(c.request(CATALOG_METHOD, args), (e: unknown) => e instanceof BhmsError && e.bhmsCode === "INVALID_ARGUMENT");
    }
    server.device("new", { name: "other instrument" });
    assert.deepEqual((await c.devicesSearch(query, { cursor })).devices.map(d => d.deviceId), ["zz", "Z"]);
    server.device("fresh", { name: "Iris meter" });
    await assert.rejects(c.devicesSearch(query, { cursor }), invalidCursor);
  } finally {
    await Promise.all([c.close(), other.close(), stopper.close()]);
    await server.close();
  }
});


test("empty nonterminal page does not trigger a fallback count or suggest removing filters", async () => {
  const calls: string[] = [];
  const bridge = new AgentBridge({
    async request<T>(method: string) {
      calls.push(method);
      return { resultType: "complete", devices: [], nextCursor: "resume" } as T;
    }
  }, { catalogPageSize: 1 });
  const first = await bridge.callTool("bhms_find", { text: query });
  assert.deepEqual(first.structuredContent, { devices: [], nextCursor: "resume" });
  assert.deepEqual(calls, ["devices/list"]);
  const line = first.content[0];
  assert.ok(line.type === "text" && line.text.includes("nextCursor") && !line.text.includes("no arguments"));
});

test("list iterators stop before yielding a repeated cursor page", async () => {
  const server = new DeviceServer("light", { store: "memory", programs: false });
  attach(server);
  await server.start();
  try {
    const client = await connect(server);
    try {
      const devices = (await client.devicesList({ limit: 1 })).devices;
      const cursors = ["a", "b", "a"];
      client.devicesList = async () => ({ resultType: "complete", devices, nextCursor: cursors.shift() });
      const pages = client.iterDevices();
      await pages.next();
      await pages.next();
      const stale = (e: unknown) => e instanceof BhmsError && e.bhmsCode === "STALE" && e.field === "cursor";
      await assert.rejects(pages.next(), stale);
      const empty = ["c", "c"];
      client.operationsList = async () => ({ resultType: "complete", operations: [], nextCursor: empty.shift() });
      await assert.rejects(client.iterOperations().next(), stale);
      const cycle = ["d", "e", "d"];
      client.programsList = async () => ({ resultType: "complete", programs: [], nextCursor: cycle.shift() });
      await assert.rejects(client.iterPrograms().next(), stale);
    } finally { await client.close(); }
  } finally { await server.close(); }
});
