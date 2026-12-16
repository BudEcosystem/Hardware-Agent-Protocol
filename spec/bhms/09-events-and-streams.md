# 9. Events and streams

Events are an ordered, cursor-addressed log of things that happened: devices
going online or offline, faults, stops, lease revocations, operation state
changes and device-specific occurrences. They are available by polling
(`events/read`) and live (`subscriptions/listen` with `events`).

## 9.1 The Event object

| Member | Type | Required | Meaning |
|---|---|---|---|
| `cursor` | string | yes | Server-minted position of this event |
| `time` | time | yes | When the server recorded it |
| `type` | string | yes | §9.2 |
| `severity` | `info` \| `warning` \| `error` \| `critical` | yes | |
| `deviceId` | string | no | |
| `operationId` | string | no | |
| `message` | string ≤ 1000 | no | Untrusted text |
| `data` | object | no | Valid against the type's `data` schema when the device declares one |

## 9.2 Event types

Core types (`data` members in parentheses):

| Type | Meaning |
|---|---|
| `device.online`, `device.offline`, `device.degraded` | Reachability changed |
| `device.replaced` | A device id was bound to different hardware (`previousDigest`) |
| `device.epoch` | The device restarted its sequence or session (`epoch`, and optionally `persistent`, `purged`) |
| `device.fault` | The device reported a fault (`code?`) |
| `operation.state` | An operation changed state (`state`, `previousState`) |
| `operation.resolved` | An `unknown` operation was resolved (`state`, `source`: `device` or `operator`, `principal?`; §6.10) |
| `operation.late_report` | A terminal report arrived after the operation had ended and did not change it (`outcome`, `evidence`, `state`; BHMS-OPS-072; since 2026-11-15) |
| `stop` | A stop was requested or its outcome became known (`outcome`, `reason`, optional `phase`) |
| `lease.revoked`, `lease.expired` | A lease ended other than by release (`leaseId`) |
| `policy.changed` | The server's authorization policy changed |
| `stream.frame` | A frame became available on an open stream (`streamId`, `sequence`, `blobId?`, `mediaType`; since 2026-12-15) |

A server that has already recorded a stop request can mark its later
`confirmed` or `failed` event with `data.phase` set to `"outcome"`. This
identifies a follow-up to that request. Leave the marker absent when the
terminal report is the first notice of a stop, including an unsolicited
Compact stop. Preserve the marker when forwarding the event.

For program interruption (§8), treat every other `stop` event as a request.
A stop without a `deviceId` covers the reporting server's equipment. A gateway
forwarding such a stop records the affected devices by their gateway IDs so
another gateway can distinguish them from equipment on other connections.

A gateway can have a complete local log while an upstream connection has
lost events. For a detected upstream gap, record a `device.fault` with
`data.code` set to `UPSTREAM_EVENTS_GAP` for each affected device under its
gateway ID. A relay preserves the code and translates each device ID again.
An optional `data.namespace` describes the source of the diagnostic. Use
`deviceId` to determine which instruments are affected. The `gap` flag on
`events/read` still describes the queried log. A later `device.online`
event cannot establish what happened in the missing interval (§8).

Device-specific types are declared in the description's `events` map and MUST
NOT equal a core type.

`device.epoch` `data`: `epoch` (the new epoch value), `persistent` (boolean, the
endpoint's `PERSISTENT_EPOCH` flag), `purged` (boolean, default `false`) and, with
`purged: true`, `operationIds` (array of operation ids, at most 200) and
`truncated` (boolean, default `false`).
`purged: true` is the *endpoint-proven purge* of BHMS-OPS-042: the party that
owns the link to the endpoint (a BHMS-Compact bridge, BHMS-CMP-022) asserts that
the endpoint provably discarded the work of the operations named in `operationIds`
(its not-yet-terminal operations dispatched before the proof). Only that owner may
emit it, and only on the evidence BHMS-CMP-022 lists; a device server that cannot
prove a purge MUST omit the member or send `false`. If more than 200 operations
qualify, the emitter names 200 and sets `truncated: true`.

A gateway that ingests `device.epoch` with `purged: true` MUST, for exactly the
operations named in `operationIds` (mapped to its own ids), keep their state and
`unknown` outcome but stop treating them as blocking their resources
(BHMS-OPS-042), and MUST journal this with the operation. An event with
`purged: true` and no `operationIds` lifts nothing. Operations not named
(dispatched after the proof, beyond the cap, or unknown to the gateway) stay
inhibited until a confirmed `stop` or an operator resolves them; a gateway SHOULD
log when `truncated` is set. The gateway never lifts by time: lifting on "everything dispatched before the event" would
be unsafe when an event is replayed after a restart. If a gateway restarts between
the emitter's event and its own lift, it replays the event from its stored cursor
and lifts then; until then (and for anything the event does not name) it
under-lifts, which is always allowed; lifting without proof is not.

**BHMS-EVT-001** Cursors MUST be opaque, server-minted and totally ordered per
server; an event read twice MUST have the same cursor and content.

**BHMS-EVT-002** A server MUST record `stop`, `device.fault`, `device.epoch`,
`device.replaced`, `lease.revoked` and `operation.state` transitions into
`unknown` as events whenever it advertises `events`.

**BHMS-EVT-003** Device-specific event types MUST be declared in the device
description, and their `data` MUST validate against the declared schema.

## 9.3 `events/read`

`{after?, limit?, deviceId?, types?}` → `{events, cursor, gap}`.

- Without `after`, reading starts at the oldest retained event.
- `cursor` in the result is the position to pass as `after` next time; when no
  events are returned it equals the given `after` (or the current head).
- `gap: true` means events between `after` and the first returned event were
  lost (retention expired or the log was reset).

**BHMS-EVT-010** A server MUST return events in cursor order, starting strictly
after `after`.

**BHMS-EVT-011** When `after` is older than the oldest retained event, or the log
was reset (new `epoch`), the server MUST set `gap: true`. It MUST NOT invent
events or present a discontinuous history as continuous.

**BHMS-EVT-012** A server MUST retain events for at least
`capabilities.events.retentionS` seconds.

**BHMS-EVT-013** Event visibility MUST follow device read authority: an event
about a device the principal cannot read MUST be skipped, without affecting
cursor continuity (`gap` stays false).

When serving devices through a durable gateway, save a position for each
event source before admitting work, including sources that have been quiet
since connection. Restore the retained interval on reconnect and subscribe
from the resulting cursor. Advance the saved position after recording the
corresponding downstream evidence. A fresh binding starts at the current
head so that earlier events do not interrupt a new program.

## 9.4 Live events

**BHMS-EVT-020** With `subscriptions/listen` `events.after`, the server MUST first
deliver retained events after that cursor, then live events, with no duplicate
and no omission between the two; if the cursor is too old, the acknowledgement
MUST carry `eventsGap: true`.

For example, a host can save an event before waking an agent, then commit
its cursor once the handler has recorded the result. If the process stops
in between, the handler can receive the same event again. A host can derive
a stable operation key for each step from the original server, epoch,
account, consumer, cursor and step name. Keep the original intent and
first-use time under §6.4. Reconcile an uncertain command by read-only
lookup before proceeding. A saved event cannot reconstruct other events
lost to a gap or restore expired media references.

## 9.5 Streams

v0.1 defines no bulk-data streaming (camera frames, waveforms). Actions that
produce bulk data return a reference in their `result` (for example a URI and a
digest) defined by the device's `output` schema. In `2026-12-15` (v0.3), bulk data
and live frame streams are standardized by [Chapter 16](16-streams-and-blobs.md)
(`blobs/*`, `streams/*`, `ws-binary`, `http-octet`, `unix-shm`).

**BHMS-EVT-030** Observation notifications MUST NOT carry values larger than
64 KiB of canonical JSON; larger data MUST be returned by reference.
