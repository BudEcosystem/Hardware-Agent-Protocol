/** Independent controller for the fixed 16x16 grayscale PNG cameras in run_frame_lab.py. */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";
import { AgentBridge, Client } from "../../../sdk/typescript/dist/src/index.js";

const [address, token] = JSON.parse(readFileSync(0, "utf8"));
assert.match(address, /^ws:\/\/127\.0\.0\.1:\d+$/);
const client = await Client.connect(address, { token, strict: true });
const bridge = new AgentBridge(client, { streamTools: true });
const reads = [], rows = [];

const channels = new Map();
async function discover() {
  let cursor;
  do {
    const found = await bridge.callTool("bhms_find", { tag: "optical", ...(cursor ? { cursor } : {}) });
    assert(!found.isError, found.content[0].text);
    for (const item of found.structuredContent.devices) {
      assert.equal(item.status, "online");
      const reply = await bridge.callTool("bhms_describe", { device_id: item.deviceId });
      assert(!reply.isError, reply.content[0].text);
      const d = reply.structuredContent.description;
      assert.equal(d.deviceId, item.deviceId);
      assert.equal(d.digest, item.digest);
      const roles = d.tags.filter(t => ["dark", "reference", "sample"].includes(t));
      const stations = d.tags.filter(t => t.startsWith("station-"));
      assert.equal(roles.length, 1);
      assert.equal(stations.length, 1);
      const sources = d.extensions["io.bhms/streams.v1"].sources;
      for (const [name, info] of Object.entries(sources)) {
        if (info.mediaType !== "image/png") continue;
        const mode = info.description.replaceAll(" ", "_");
        const key = [stations[0], roles[0], mode].join("/");
        assert(!channels.has(key));
        assert(reply.content.some(c => c.type === "text" && c.text.includes(name)));
        channels.set(key, [item.deviceId, name]);
      }
    }
    cursor = found.structuredContent.nextCursor;
  } while (cursor);
  assert.equal(channels.size, 48);
}

async function measure(station, role, mode) {
  const [device, stream] = channels.get(["station-" + station, role, mode].join("/"));
  const result = await bridge.callTool("bhms_capture_frame", { device_id: device, stream });
  assert(!result.isError, result.content[0].text);
  const { frame, dropped } = result.structuredContent;
  assert.deepEqual([frame.deviceId, frame.source, frame.sequence, dropped], [device, stream, 1, 0]);
  const images = result.content.filter(c => c.type === "image");
  assert.equal(images.length, 1);
  assert.equal(images[0].mimeType, "image/png");
  const png = Buffer.from(images[0].data, "base64");
  assert.equal(frame.digest, "sha256:" + createHash("sha256").update(png).digest("hex"));
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  assert.equal(png.subarray(16, 29).toString("hex"), "00000010000000100800000000");
  assert.equal(png.subarray(37, 41).toString(), "IDAT");
  const scan = inflateSync(png.subarray(41, 41 + png.readUInt32BE(33)), { maxOutputLength: 272 });
  assert.equal(scan.length, 272);
  let sum = 0, high = 0;
  for (const [i, value] of scan.entries()) {
    if (i % 17 === 0) assert.equal(value, 0);
    else { sum += value; high = Math.max(high, value); }
  }
  reads.push([device, stream, frame.digest]);
  return [sum / 256, high];
}

try {
  assert(bridge.tools().some(t => t.name === "bhms_capture_frame"));
  await discover();
  for (let i = 0; i < 8; ++i) {
    let mode = "long_exposure";
    let [reference, high] = await measure(i, "reference", mode);
    if (high === 255) {
      mode = "short_exposure";
      [reference, high] = await measure(i, "reference", mode);
    }
    const [dark] = await measure(i, "dark", mode);
    const [sample, top] = await measure(i, "sample", mode);
    assert(high < 255 && top < 255 && dark < sample && sample < reference);
    rows.push([i, mode, dark, reference, sample, 100 * (sample - dark) / (reference - dark)]);
  }
  console.log(JSON.stringify({ rows, reads }));
} finally {
  await bridge.close();
  await client.close();
}
