# 16. Streams and binary blobs (v0.3 — 2026-12-15)

BHMS v0.1/v0.2 observations carry JSON scalar values, numbers, strings, or small
structured objects. Scientific instruments (cameras, spectrometers, oscilloscopes,
fluorescence microscopes, HPLC detectors) additionally produce large binary payloads
and high-rate frame streams that MUST NOT be forced through JSON-RPC base64 bloat or
stall JSON control operations.

This chapter defines `blobs/*`, `streams/*`, binary/shared-memory frame delivery,
backpressure drop policies, and agent projection (`ImageContent`).

## 16.1 Capabilities (`capabilities.blobs`, `capabilities.streams`)

Servers offering `blobs/*` or `streams/*` advertise them in `server/discover` when
answering a `2026-12-15` request (per BHMS-LIF-026, earlier protocol versions omit these
fields):

```json
{
  "blobs": { "maxBytes": 67108864, "defaultTtlMs": 300000 },
  "streams": {
    "maxConcurrent": 16,
    "transports": ["inline-base64", "blob-ref", "ws-binary", "http-octet", "unix-shm"]
  }
}
```

Calls to `blobs/*` or `streams/*` when the matching capability is absent MUST fail with
`UNSUPPORTED` (`BHMS-LIF-013`).

## 16.2 Blobs (`blobs/read`, `blobs/write`, `blobs/delete`)

A **blob** is an immutable binary object keyed by an opaque server-minted `blobId`
and integrity-protected by its lowercase SHA-256 `digest` (`"sha256:<64 hex>"`),
MIME `mediaType`, `byteLength`, `createdAt`, and optional `expiresAt`.

- **`blobs/write`** `{dataBase64, mediaType, ttlMs?, targetDeviceId?}` → `{blob: BlobDescriptor}`
  Requires `invoke` or `blobs:write` / `admin`. Rejects oversized payloads with
  `OUT_OF_RANGE` (`field: "dataBase64"`).
  A gateway can use `targetDeviceId` to place the bytes on the server hosting a visible device.
  The returned ID is opaque to the client, including when the gateway maps it to a different upstream ID.
- **`blobs/read`** `{blobId, offset?, length?}` → `{blob: BlobDescriptor, dataBase64}`
  Requires `read`. Supports byte-range slicing (`offset`, `length`). Missing or expired
  `blobId` fails with `INVALID_ARGUMENT` (`field: "blobId"`).
- **`blobs/delete`** `{blobId}` → `{deleted: boolean}`
  Requires creator/admin authority. Evicts the blob and reclaims storage immediately.

Blobs are stored in a bounded LRU/TTL pool (memory or backing disk directory) so a
long-running server never exhausts Raspberry Pi / SBC RAM.

## 16.3 Streams (`streams/open`, `streams/close`, `streams/pull`, `streams/stats`)

A **stream** attaches to a device property or driver frame source (e.g. camera channel,
waveform trace) and buffers bounded discrete frames for pull or push delivery.

- **`streams/open`** `{deviceId, source, delivery?, maxBuffered?, dropPolicy?, mimeType?, direction?, leaseId?, onLeaseLoss?, closeOnDisconnect?}` → `{stream}`
  Returns a `StreamDescriptor` with `streamId`, `deviceId`, `source`, negotiated
  `delivery`, `dropPolicy` and `maxBuffered`. Sequence numbers appear on the frames.
  - `delivery`:
    - `"inline-base64"` — frames pushed or pulled inline as base64 in JSON-RPC.
    - `"blob-ref"` — frame bytes stored in `BlobStore`, notification/pull carries `blobId` + `digest` + metadata.
    - `"ws-binary"` — a versioned binary WebSocket message containing one frame (§16.3.1).
    - `"http-octet"` — raw HTTP `GET`/`POST /streams/{streamId}/frames/{seq}` / `/blobs/{blobId}` authenticated with `Authorization: Bearer <token>`.
    - `"unix-shm"` — POSIX shared-memory slab allocated via `memfd_create` (Linux) and transferred over the local Unix socket using `SCM_RIGHTS`, publishing `(seq, offset, length, timestampNs, digest)` metadata descriptors so multi-megapixel frames transfer with zero copying.
  - `dropPolicy`: `"drop-oldest"` (default ring buffer semantics), `"drop-newest"`, or `"block-producer"`.
- **`streams/pull`** `{streamId, maxFrames?, timeoutMs?}` → `{frames: StreamFrame[], dropped, closed}`
- **`streams/stats`** `{streamId}` → `{stats: {produced, delivered, dropped, buffered, closed}}`
- **`streams/close`** `{streamId}` → `{closed: true}`

Stream IDs are local to their issuing server. Independent servers can issue the
same ID. A gateway can assign its own downstream ID and translate it on every
request and frame. Clients use the ID returned by the server they opened the
stream on. The reference gateways bind streams and pipes to the opening principal.
An ID alone conveys no permission to consume, modify or close another user's feed.

**Declared channels.** A device can publish its channels in
`description.extensions["io.bhms/streams.v1"]`. This device extension
contains `sources` and `sinks` objects keyed by channel name (§4 names).
Each value contains `mediaType` and `description` strings. Both tables
can contain the same name. A duplex declaration populates both. A
consumer uses a source for capture and a sink for delivery. Declaration
changes participate in the device description digest. A missing extension
means the channel inventory is unknown. A declaration grants no access
and does not imply that the device is producing frames. Channel metadata
is independent of the host capability below.

**Optional connection lifetime.** In `2027-01-15` the
`io.bhms/streams.v1` extension lets a caller request
`closeOnDisconnect: true` on an individual stream. The caller first
checks that `capabilities.extensions["io.bhms/streams.v1"]` contains
`closeOnDisconnect: true` and an `ownerEpoch` equal to the serving
host's discovery epoch. A gateway advertises its own support on the
client connection. An upstream's advertisement cannot establish that
the gateway implements this behavior.

On acceptance, the descriptor echoes `closeOnDisconnect: true`.
When the opening RPC connection ends, the serving host closes that
stream, discards buffered samples, releases its slot, and runs the
usual sink cleanup. This includes opens that finish after the
connection ends. Ownership and lease checks still apply. Other
streams of the same principal stay open. A persistent host that
cannot bind the requested lifetime and a stateless HTTP endpoint
return `UNSUPPORTED` before allocating a queue. Omit the field for
ordinary cross-connection pulls, including separate CLI commands.
Binary WebSocket delivery already ends with its opening connection.
A caller should still close promptly when finished.

A gateway negotiates this lifetime independently on a supporting
upstream connection. It explicitly closes the upstream endpoint
when its downstream client disconnects. An older upstream may retain
an orphan if the gateway or upstream link fails before that close.
After link loss, reopen the affected feeds and verify a fresh sample.
A gateway cannot replace an unavailable instrument stream or pipe
endpoint with an empty local queue. It reports `DEVICE_UNAVAILABLE`
while that instrument is unreachable. Detection of a broken link can
take time. The extension does not guarantee a disconnect deadline.

`maxConcurrent` counts open stream endpoints across the server, including
forwarded endpoints at a gateway. A pipe occupies a source and a sink. The
reference gateways reserve capacity while opening each endpoint, report
`BUSY` when full and release the first endpoint if the second cannot open.

An open session binds the issuing server's stream ID to one device and source.
The descriptor echoes the requested device and source. Each `StreamFrame` carries
that same triple. A gateway checks these fields before replacing identifiers,
forwarding to a sink or converting a pull to a binary message. An already bound
upstream ID cannot identify a second independent queue on that server.

`dropped` in both pull and stats is the cumulative queue loss since this stream
opened. Reading it does not reset it. For example, two pulls reporting 7 and 9
indicate two additional dropped frames. A new opening has its own counter.
The counter cannot measure samples lost before reaching the producer's queue.

Only advertise `unix-shm` on a binding that can deliver the shared-memory
descriptor to the reader. The descriptor is passed out of band. A JSON offset
alone cannot give the reader access to the shared bytes.

Control requests (`actions/invoke`, `stop`, `leases/*`) MUST remain isolated from stream
frame congestion: backpressure on a slow consumer MUST apply `dropPolicy` and MUST NEVER
block software `stop` (which is never an emergency stop, per BHMS-SEC-042).

### 16.3.1 Binary WebSocket frames

The connection that negotiated `ws-binary` carries the stream. JSON-RPC continues to use text
messages. The first byte of a binary message selects the fixed header. All integers are unsigned
and use network byte order. Each row gives fields in wire order.

| Version | Header bytes | Fields |
| --- | ---: | --- |
| 1 | 13 | `1:u8`, `streamIdBytes:u16`, `sequence:u64`, `mediaTypeBytes:u16` |
| 2 | 22 | `2:u8`, `flags:u8`, `streamIdBytes:u16`, `sequence:u64`, `ptsNs:u64`, `mediaTypeBytes:u16` |

Both headers are followed by the full stream ID, the media type and the raw payload, in that order.
The two lengths count UTF-8 bytes of the respective nonempty strings. The rest of the message is
payload. A gateway that assigns a new stream ID writes the downstream ID into the delivered frame.
Version 1 omits the timestamp. Version 2 carries the monotonic presentation time in nanoseconds,
including zero. Senders use zero flags unless an extension defines their meaning. A receiver
rejects unknown versions, truncated headers or strings, and malformed UTF-8.

The [interoperability test](../../sdk/typescript/test/interop-python.test.ts) exchanges both layouts
between Python and TypeScript. Older Node builds omitted the flags byte in version 2. Upgrade both
endpoints together or use version 1 without timestamps. The two v2 layouts cannot be reliably
distinguished by inspecting the payload.

## 16.4 Notifications (`stream.frame`) and Event Mapping

When a client opens an active push stream alongside `subscriptions/listen` or pulls
frames, each `StreamFrame` carries:

```json
{
  "streamId": "str-...",
  "deviceId": "cam-1",
  "source": "image",
  "sequence": 42,
  "acquiredAt": "2026-12-15T00:00:01.123Z",
  "mediaType": "image/png",
  "byteLength": 148290,
  "digest": "sha256:...",
  "delivery": "blob-ref",
  "blobId": "blob-...",
  "width": 1920,
  "height": 1080
}
```

## 16.5 Agent Image Projection (`ImageContent`)

When an MCP / agent bridge reads a `blobId` or receives a `stream.frame` with
`mediaType` matching `image/*` (e.g. `image/png`, `image/jpeg`, `image/webp`) within
its configured image projection byte budget, the bridge projects the payload directly as
an MCP `ImageContent` block (`{"type": "image", "data": "<base64>", "mimeType": "..."}`)
alongside a compact JSON text descriptor containing metadata (`digest`, `sequence`,
dimensions), enabling vision-capable models to inspect physical samples natively.

## 16.6 Bidirectional Streams, Piping & Media Sinks (v0.4 — 2027-01-15)

In `2027-01-15`, `streams/open` adds an optional `direction` (`"source"` default, `"sink"`, or `"duplex"`),
`StreamFrame` adds optional monotonic presentation timestamp `ptsNs`, and `ws-binary` adds v2 frames
carrying `ptsNs`:

- **`streams/push`** `{streamId, dataBase64? | blobId?, mediaType?, ptsNs?, metadata?}` → `{frame, creditsRemaining}`
  Requires `invoke`, `streams:write`, or `admin`. Delivers frames to a device sink (display, projector, speaker, waveform generator) or duplex stream; HTTP-octet accepts `POST /streams/{streamId}` with optional `BHMS-PTS-Ns`.
- **`streams/pipe`** `{source: {deviceId, stream}, sink: {deviceId, stream}, maxBuffered?, leaseId?, onSourceLost?}` → `{pipe}`
  Routes frames directly from a source stream to a sink stream inside the server/gateway without bouncing bulk bytes through LLM context.
- **Mandatory Stop/Lease-Loss Safety:** Calling `stop` on a device or losing its lease MUST close active pipes/sinks and invoke each sink's safe blanking/muting hook. Codec/EDID/WebRTC negotiation lives in the opt-in Layer 2 extension `io.bhms/media.v1`, keeping Layer 0 streams 100% byte-agnostic.

## 16.7 Lifecycle checks

**BHMS-EVT-031** From `2026-12-15`, servers advertising blobs MUST preserve bytes and SHA-256 digests, support byte slices and refuse deleted IDs and malformed base64.

**BHMS-EVT-032** From `2026-12-15`, servers advertising streams MUST expose open, pull, stats and close for a supported source and refuse unknown stream IDs.

**BHMS-EVT-033** From `2027-01-15`, servers advertising streams MUST return frame metadata and remaining credits on push, and close an identified pipe through streams/close.

For a sink or duplex stream, `streams/open` accepts `leaseId`. A pipe accepts
`leaseId` for its sink. The gateway maps that ID to the upstream reservation while
enforcing the calling principal's grant. Push exactly one of `dataBase64` and
`blobId`. Set `eos` on the final frame to end a stream. To close a pipe pass only
`pipeId` to `streams/close`. Releasing the lease ends associated sinks and pipes.
