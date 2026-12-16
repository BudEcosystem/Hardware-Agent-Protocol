import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { EventLog } from "../src/server/events.js";
import { JournalStore } from "../src/server/store.js";

for (const threshold of [1, 1_000_000]) {
  test(`the last acknowledged record survives reopen at journal threshold ${threshold}`, async () => {
    const dir = mkdtempSync(join(tmpdir(), "bhms-rotate-"));
    const path = join(dir, "journal.jsonl");
    const open = async () => {
      const store = new JournalStore(path, "auto", threshold);
      await store.acquire();
      const state = store.load();
      return { store, state };
    };
    let current = await open();
    async function reopen() {
      await current.store.close();
      current = await open();
    }
    try {
      current.store.writeFence(19);
      if (threshold === 1) assert.equal(current.store.rotations, 1);
      await reopen();
      assert.equal(current.state.fence, 19);
      current.store.metaSet("approval", "lab");
      await reopen();
      assert.equal(current.store.metaGet("approval"), "lab");
      current.store.writeProgram({ digest: "job", program: {}, info: {} });
      await reopen();
      assert.equal(current.state.programs[0].digest, "job");
      current.store.metaDelete("approval");
      await reopen();
      assert.equal(current.store.metaGet("approval"), undefined);
      const events = new EventLog(current.store, 3600, current.state.events);
      const event = events.append("device.online", { deviceId: "lab/scale" }, { key: "saved", value: "up-17" });
      await reopen();
      assert.deepEqual(current.state.events, [event]);
      assert.equal(current.store.metaGet("saved"), "up-17");
      current.store.prune(Date.now() + 60_000);
      current.store.metaSet("force-next-compaction", "ok");
      await reopen();
      assert.deepEqual(current.state.events, [event], "key retention must not discard retained events");
      current.store.pruneEvents(Date.now() + 60_000);
      await reopen();
      assert.deepEqual(current.state.events, []);
      const resumed = new EventLog(current.store, 3600, current.state.events);
      assert.equal(resumed.head, event.cursor);
      assert.equal(resumed.replay(EventLog.cursorOf(0)).gap, true);
      const next = resumed.append("device.offline", { deviceId: "lab/scale" });
      assert.deepEqual(resumed.replay(event.cursor), { events: [next], gap: false });
    } finally {
      await current.store.close();
      rmSync(dir, { recursive: true, force: true });
    }
  });
}
