# BHMS — Bud HMS Protocol, version 2027-01-15 (v0.4)

BHMS lets AI agents, programs and people **discover, observe and operate physical
devices** through one small protocol. It borrows MCP's shape (JSON-RPC 2.0,
stateless requests, `server/discover`, `subscriptions/listen`) and adds the
semantics physical work needs and chat tools do not:

- **Durable operations.** Every action becomes an `Operation` with a server-minted
  id, an explicit state machine and an evidence-backed `effect`.
- **Idempotent replay.** The same `operationKey` with the same request returns the
  same operation; it never acts twice.
- **Leases with fencing.** Exclusive resources are held with a TTL and a
  monotonic fence, so a stale holder cannot act.
- **Evidence.** Observations say whether a value was measured, reported,
  commanded, estimated or simulated, how old it is, and its quality.
- **Stop.** A separate, always-available path that never waits behind leases or
  queues.
- **Bounded programs.** Validated step sequences with a declared worst-case
  duration; the vehicle for reusable "programs as tools", and, with a program-scoped
  grant, an agent's safety boundary.
- **Budgets.** A grant can limit totals, not only single calls: cumulative budgets
  are reserved at admission and spent unless the outcome proves nothing happened.

The normative chapters are:

| File | Contents |
|---|---|
| [01-overview.md](01-overview.md) | Roles, architecture, design principles, conventions |
| [02-transports.md](02-transports.md) | stdio, Unix/TCP, WebSocket, Streamable HTTP, BHMS-Compact |
| [03-lifecycle.md](03-lifecycle.md) | Messages, `_meta`, versioning, `server/discover`, capabilities, subscriptions, cancellation, pagination |
| [04-devices.md](04-devices.md) | `DeviceSummary`, `DeviceDescription`, actions, properties, units, digests |
| [05-observations.md](05-observations.md) | `properties/read`, `Observation`, freshness and evidence |
| [06-operations.md](06-operations.md) | `actions/invoke`, `operations/*`, state machine, idempotency, crash windows |
| [07-leases-and-authority.md](07-leases-and-authority.md) | `leases/*`, fencing, `stop`, scopes and effective envelopes |
| [08-programs.md](08-programs.md) | Bounded program format, validation, `programs/*` |
| [09-events-and-streams.md](09-events-and-streams.md) | `events/read`, event cursors, notification streams |
| [10-errors.md](10-errors.md) | Error object, BHMS codes, retry classes |
| [11-compact-binding.md](11-compact-binding.md) | BHMS-Compact byte layouts for microcontrollers |
| [12-agent-surface.md](12-agent-surface.md) | The ≤ 8 model-facing tools for MCP and function-calling APIs |
| [13-security.md](13-security.md) | Identity, scopes, untrusted text, stop authority |
| [14-conformance.md](14-conformance.md) | Every requirement ID and how it is tested |
| [15-mappings.md](15-mappings.md) | BHMS ↔ MCP, WoT TD 1.1, OPC UA, ROS 2 actions, Home Assistant |
| [16-streams-and-blobs.md](16-streams-and-blobs.md) | Binary blobs (`blobs/*`), streams (`streams/*`), `ws-binary`, `http-octet`, `unix-shm`, `ImageContent` |
| [17-drivers-and-topology.md](17-drivers-and-topology.md) | `ResourceTopology`, `schemaDigest`/`effectiveDigest`, bus locking, `bhms.drivers`, SBC profile |
| [CHANGELOG.md](CHANGELOG.md) | Version history |

Machine-readable sources:

- [`schema/bhms.schema.json`](schema/bhms.schema.json) — JSON Schema 2020-12 for every
  message, with the `x-bhms-methods`, `x-bhms-notifications`, `x-bhms-errors` and
  `x-bhms-agent-tools` maps. **The schema is the contract**: a message that fails it
  is a bug in its sender.
- [`examples/`](examples/) — one valid example per request, result, notification and
  error, plus labelled invalid examples ([convention](examples/README.md)).

## Methods

All methods are client → server requests. "Core" methods MUST be implemented by
every server; the others MUST be implemented exactly when the named capability is
advertised by `server/discover` (BHMS-LIF-020).

| Method | Tier | Params → Result | Chapter |
|---|---|---|---|
| `server/discover` | core | `{}` → `{supportedVersions, serverInfo, capabilities, epoch, limits, instructions?, principal?}` | 03 |
| `devices/list` | core | `{filter?, cursor?, limit?}` → `{devices: DeviceSummary[], nextCursor?}` | 04 |
| `devices/describe` | core | `{deviceId, digest?, sections?, names?}` → `{description: DeviceDescription}` | 04 |
| `properties/read` | core | `{deviceId, property \| properties, maxAgeMs?, fresh?, leaseId?, challenge?}` → `{observation \| observations, deviceId?, errors?}` | 05, 17 |
| `actions/invoke` | core | `{deviceId, action, arguments, operationKey?, leaseId?, deadlineMs?, waitMs?, require?, descriptionDigest?, dryRun?}` → `{operation, replayed}` | 06 |
| `operations/get` | core | `{operationId}` → `{operation}` | 06 |
| `operations/wait` | core | `{operationId, timeoutMs}` → `{operation}` | 06 |
| `operations/list` | core | `{deviceId?, state?, parentOperationId?, cursor?, limit?}` → `{operations, nextCursor?}` | 06 |
| `operations/cancel` | core | `{operationId, reason?}` → `{operation}` | 06 |
| `stop` | core | `{deviceIds \| scope: "all", reason, waitMs?}` → `{stops: DeviceStop[]}` | 07 |
| `subscriptions/listen` | core | `{notifications}` → stream of notifications, then `{endReason}` when the server ends it | 03 |
| `leases/acquire` | `leases` | `{resources, ttlMs, waitMs?, priority?}` → `{lease}` | 07 |
| `leases/renew` | `leases` | `{leaseId, ttlMs}` → `{lease}` | 07 |
| `leases/release` | `leases` | `{leaseId}` → `{lease}` | 07 |
| `events/read` | `events` | `{after?, limit?, deviceId?, types?}` → `{events, cursor, gap}` | 09 |
| `programs/run` | `programs` | `{program \| digest, arguments, operationKey?, leaseId?, deadlineMs?, waitMs?}` → `{operation, replayed}` | 08 |
| `programs/register` | `programs.registry` | `{program}` → `{info: ProgramInfo}` | 08 |
| `programs/get` | `programs.registry` | `{digest}` → `{program, info}` | 08 |
| `programs/list` | `programs.registry` | `{cursor?, limit?}` → `{programs: ProgramInfo[], nextCursor?}` | 08 |
| `operations/resolve` | `operations.resolve` | `{operationId, resolution?}` → `{operation}` | 06 |
| `blobs/write` | `blobs` | `{dataBase64, mediaType, ttlMs?, targetDeviceId?}` → `{blob}` | 16 |
| `blobs/read` | `blobs` | `{blobId, offset?, length?}` → `{blob, dataBase64}` | 16 |
| `blobs/delete` | `blobs` | `{blobId}` → `{deleted}` | 16 |
| `streams/open` | `streams` | `{deviceId, source, delivery?, maxBuffered?, dropPolicy?, mimeType?, direction?, leaseId?, onLeaseLoss?, closeOnDisconnect?}` → `{stream}` | 16 |
| `streams/pull` | `streams` | `{streamId, maxFrames?, timeoutMs?}` → `{frames, dropped, closed}` | 16 |
| `streams/stats` | `streams` | `{streamId}` → `{stats}` | 16 |
| `streams/close` | `streams` | `{streamId \| pipeId}` → `{closed}` | 16 |
| `leases/delegate` | `leases` | `{parentLeaseId, delegateTo, resources?, ttlMs?, allowedActions?}` → `{lease}` | 07 |
| `leases/list` | `leases` | `{resource?}` → `{leases, queueDepth?}` | 07 |
| `programs/validate` | `programs` | `{program, arguments?}` → `{valid, digest?, issues?, info?, error?}` | 08 |
| `manuals/toc` | `manuals` | `{deviceId?}` → `{target, title, provenance, stale, ttlMs, cacheScope, sections, pinnedTo?, format?}` | 12 |
| `manuals/read` | `manuals` | `{deviceId?, sections?}` → `{target, title, provenance, stale, ttlMs, cacheScope, sections, pinnedTo?, format?}` | 12 |
| `streams/push` | `streams` | `{streamId, dataBase64?, blobId?, mediaType?, ptsNs?, metadata?, eos?}` → `{frame, creditsRemaining, accepted?, sequence?, creditsAvailable?}` | 16 |
| `streams/pipe` | `streams` | `{source, sink, maxBuffered?, onSourceLost?, leaseId?}` → `{pipe}` | 16 |

Every result additionally carries `resultType: "complete"` and MAY carry `_meta`.
Every request's `params` carries `_meta` with `bhms/protocolVersion`.

For `actions/invoke` with `dryRun: true`, the alternative result is
[`ActionsDryRunResult`](06-operations.md#612-preflight). It has no operation ID.

## Notifications

| Notification | Direction | Delivered on | Chapter |
|---|---|---|---|
| `notifications/subscriptions/acknowledged` | server → client | `subscriptions/listen` stream (first message) | 03 |
| `notifications/devices/listChanged` | server → client | `subscriptions/listen` (`devicesListChanged`) | 04 |
| `notifications/operation` | server → client | `subscriptions/listen` (`operations`) | 06 |
| `notifications/observation` | server → client | `subscriptions/listen` (`observations`) | 05 |
| `notifications/event` | server → client | `subscriptions/listen` (`events`) | 09 |
| `notifications/stream/frame` | server → client | `subscriptions/listen` / `streams/open` | 16 |
| `notifications/cancelled` | client → server | Abandon an in-flight request (including a subscription) | 03 |

## Conventions

The key words MUST, MUST NOT, REQUIRED, SHALL, SHALL NOT, SHOULD, SHOULD NOT,
RECOMMENDED, MAY and OPTIONAL are to be interpreted as described in BCP 14
(RFC 2119, RFC 8174) when, and only when, they appear in all capitals.

Every normative statement carries an identifier `BHMS-<AREA>-<NNN>`
(areas: LIF lifecycle, TRN transports, DEV devices, OBS observations, OPS
operations, LSE leases, AUTH authority, PRG programs, EVT events, ERR errors,
CMP compact binding, AGT agent surface, SEC security, CNF conformance).
[14-conformance.md](14-conformance.md) lists every identifier with its test.
Identifiers are never reused; a withdrawn requirement keeps its number with the
note "withdrawn".

The protocol version string for this revision is **`2027-01-15`** (v0.4). Servers of this
revision also serve **`2026-12-15`** (v0.3), **`2026-11-15`** (v0.2) and **`2026-11-13`** (v0.1) requests with backwards-compatible behaviour (§3.3, BHMS-LIF-026).
What v0.4 adds — Agent Manuals, MCP 2.0 MRTR Elicitation, bidirectional streams/piping, fair/delegated leases, `dryRun`/batch reads, coordinate frames, mediation/Ghost Hand safety, and opt-in `io.bhms/*` Layer 2 extensions — is summarized in [CHANGELOG.md](CHANGELOG.md).
