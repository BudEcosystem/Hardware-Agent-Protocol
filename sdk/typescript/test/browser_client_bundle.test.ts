/**
 * Verify `@bhms/sdk/client` (`BrowserClient`) has ZERO `node:*` or `ws` imports in its compiled closure
 * and functions cleanly over custom WebSocket/HTTP transports.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { test } from "node:test";
import { BrowserClient } from "../src/browser/client.js";
import type { Transport, TransportSink } from "../src/jsonrpc/session.js";
import { SDK_PROTOCOL_VERSION } from "../src/version.js";

test("dist/src/browser/client.js closure imports zero node:* modules or ws", () => {
  const entry = resolve("dist/src/browser/client.js");
  const visited = new Set<string>();
  const queue = [entry];
  const badImports: string[] = [];

  while (queue.length > 0) {
    const file = queue.shift()!;
    if (visited.has(file)) continue;
    visited.add(file);
    const src = readFileSync(file, "utf8");
    for (const match of src.matchAll(/\bfrom\s+["']([^"']+)["']|\bimport\s*\(\s*["']([^"']+)["']\s*\)/g)) {
      const spec = match[1] ?? match[2];
      if (!spec) continue;
      if (spec.startsWith("node:") || spec === "ws" || ["fs", "net", "tls", "http", "https", "crypto", "child_process", "path", "os"].includes(spec)) {
        badImports.push(`${file} -> ${spec}`);
      } else if (spec.startsWith(".")) {
        queue.push(resolve(dirname(file), spec));
      }
    }
  }
  assert.deepEqual(badImports, []);
  assert.ok(visited.size >= 3);
});

test("BrowserClient executes discover, propertiesRead challenge, blobs, and streams over Transport", async () => {
  const handled: string[] = [];
  const transport: Transport = {
    peer: { principal: "browser:test", kind: "ws" },
    maxMessageBytes: 1024 * 1024,
    start(sink: TransportSink): void {
      this._sink = sink;
    },
    async send(text: string): Promise<void> {
      const req = JSON.parse(text) as { id: number; method: string; params: Record<string, unknown> };
      handled.push(req.method);
      let result: Record<string, unknown> = { resultType: "complete" };
      if (req.method === "server/discover") {
        result = {
          resultType: "complete",
          supportedVersions: [SDK_PROTOCOL_VERSION],
          serverInfo: { name: "mock-browser-srv", version: "0.3.0" },
          capabilities: {
            devices: { listChanged: true },
            observations: { subscribe: false, minIntervalMs: 10 },
            operations: { durable: false, cancel: false, keyRetentionS: 0 },
            stop: {},
            subscriptions: { maxObservations: 8, maxOperationIds: 8 },
            blobs: { maxBytes: 1024 },
            streams: { maxConcurrent: 4, transports: ["inline-base64"] },
          },
          epoch: "e1",
          limits: { maxMessageBytes: 1048576, maxPageSize: 100, maxWaitMs: 5000 },
        };
      } else if (req.method === "properties/read") {
        result = {
          resultType: "complete",
          observation: {
            value: 42,
            unit: "Cel",
            evidence: "measured",
            quality: "valid",
            acquiredAt: new Date().toISOString(),
            receivedAt: new Date().toISOString(),
            ageMs: 0,
            sequence: 1,
            epoch: "e1",
            challenge: req.params.property === "wrong" ? "old" : req.params.challenge,
          },
        };
      } else if (req.method === "blobs/write") {
        result = {
          resultType: "complete",
          blob: { blobId: "b-1", mediaType: req.params.mediaType, byteLength: 3, digest: "sha256:00", createdAt: new Date().toISOString() },
        };
      } else if (req.method === "streams/open") {
        result = {
          resultType: "complete",
          stream: { streamId: "s-1", deviceId: req.params.deviceId, source: req.params.source, delivery: "inline-base64", dropPolicy: "drop-oldest", maxBuffered: 4 },
        };
      }
      queueMicrotask(() => (this as Transport & { _sink?: TransportSink })._sink?.message(JSON.stringify({ jsonrpc: "2.0", id: req.id, result })));
    },
    async close(): Promise<void> { /* noop */ },
  } as Transport & { _sink?: TransportSink };

  const client = new BrowserClient(transport, { bearer: "tok" });
  const disc = await client.discover();
  assert.equal(disc.serverInfo.name, "mock-browser-srv");
  const obsRes = await client.propertiesRead("d1", "temp", { challenge: "c-123" });
  assert.equal(obsRes.observation.challenge, "c-123");
  await assert.rejects(client.propertiesRead("d1", "wrong", { challenge: "new" }),
    { bhmsCode: "STALE", field: "challenge", mayHaveActed: true, retry: "never" });
  const bw = await client.blobsWrite(Buffer.from("abc").toString("base64"), "application/octet-stream");
  assert.equal(bw.blob.blobId, "b-1");
  const so = await client.streamsOpen("d1", "cam0");
  assert.equal(so.stream.streamId, "s-1");
  assert.ok(handled.includes("properties/read"));
  await client.close();
});
