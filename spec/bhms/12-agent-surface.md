# 12. Agent surface

Models reach BHMS through a bridge: the **MCP bridge** (an MCP server whose tools
call a BHMS server) and the **function-tool adapter** (the same tools as
OpenAI-style function definitions). Both expose exactly the eight tools below.
Their input schemas are normative and live in the schema's `x-bhms-agent-tools`
map; tool inputs use snake_case, and structured results are BHMS wire objects
(camelCase) that validate against the same schema as the protocol.

## 12.1 Tools

| Tool | Purpose | Input | Structured result | MCP annotations |
|---|---|---|---|---|
| `bhms_find` | Find devices, and saved programs when the server has a registry; with no arguments it lists every device | `{text?, capability?, tag?, status?, cursor?, program_cursor?}` | `{devices: DeviceSummary[], programs?: ProgramInfo[], nextCursor?, nextProgramCursor?, totalDevices?}` | readOnly, idempotent |
| `bhms_describe` | Inspect a device, a guide or a saved program | `{device_id \| topic \| program_digest}` | `{description: DeviceDescription}`, `{topic, text}` or `ProgramsGetResult` | readOnly, idempotent |
| `bhms_read` | Read one or more properties | `{device_id, property \| properties, max_age_ms?, fresh?, challenge?}` | `{observation}` or `{observations, errors?}` | destructive, not idempotent (see below) |
| `bhms_invoke` | Invoke an action and wait briefly for the outcome | `{device_id, action, arguments, operation_key?, wait_ms?, require_verified?}` | `{operation, replayed}` | destructive, not idempotent |
| `bhms_operation` | Get or wait for an operation | `{operation_id?, operation_key?, wait_ms?}` | `{operation}` | readOnly, idempotent |
| `bhms_cancel` | Ask an operation to stop | `{operation_id, reason?}` | `{operation}` | destructive, idempotent |
| `bhms_stop` | Stop devices now | `{device_ids? \| all?, reason}` | `{stops}` | destructive, idempotent |
| `bhms_run_program` | Run a bounded program inline or by digest | `{program? \| program_digest?, arguments, operation_key?, wait_ms?}` | `{operation, replayed}` | destructive, not idempotent |

A read of a property with `readEffect: "none"` is passive. A fresh read of a
`transaction` property is an effect and is authorized as one (BHMS-AUTH-012).
The tool annotation covers both cases. A `challenge` requires fresh sampling
and a matching echo on every returned observation (§5.2). A batch requests
1–64 names on one device. It can return samples taken at different times
and can fail after consuming a sample. Inspect errors and missing names
before using the observations. Never retry a possibly consumed sample automatically.

**BHMS-AGT-001** A bridge MUST expose at most these eight tools, with exactly these
names and the input schemas of `x-bhms-agent-tools`. `bhms_run_program` MUST be
omitted when the server does not advertise `programs`; programs in `bhms_find`
results MUST be omitted when it does not advertise `programs.registry`.

**BHMS-AGT-015** When a `bhms_find` filter matches no device, the bridge MUST NOT
leave the model to conclude that there are no devices: the structured result MUST
carry `totalDevices` (the number of devices an unfiltered `bhms_find` lists; its
first page when there are more) and the summary MUST state that number and that
`bhms_find` with no arguments lists everything. `text` follows BHMS-DEV-013 (any
word, ids included); devices that match more words come first; a program matches
when any word occurs in its name or description. Name matching programs in the summary up to the
200-character limit. Keep the full page in structured content.

With neither cursor, start both catalogs available to this principal.
For devices with `text` and [ranked discovery](04-devices.md#421-optional-ranked-device-search)
available on this peer, forward the filters to `io.bhms/catalog.v1/search`.
Otherwise call `devices/list` and apply relevance ordering within the returned
page. Keep `cursor` on the same device method for each continuation. An
unfiltered count for BHMS-AGT-015 always uses `devices/list`.
For saved programs with `text` and the search extension advertised,
use [registry search](08-programs.md#851-optional-search-of-a-large-registry).
Otherwise use `programs/list` and apply any text filter locally. The other filters
apply only to devices. Forward `program_cursor` to the same registry method on each
continuation. With either cursor present, continue only the indicated catalog or
catalogs. Return each method's opaque continuation unchanged as `nextCursor` or
`nextProgramCursor`, respectively. For a program-only page return `devices: []`
and omit `totalDevices`.

By default the reference bridges use up to four registry requests per text query
and return up to 50 matches. Search ranks before pagination. The fallback can
rank only the entries it visited. With no text, fetch a single page. A host can
set the per-query page budget from one to sixteen. The model cannot change this
limit. Continue even after a page with zero matches if its cursor remains present.
An empty device page with `nextCursor` is a continuation, even on the
first call. Keep that cursor and omit the no-match fallback and
`totalDevices` on such a page. Clients repeat filters and stop on
repeated cursors. Report an explicit continuation refusal to the caller.

A reference bridge host can set `catalog_page_size` (Python) or
`catalogPageSize` (TypeScript) to 1–50. The setting caps each catalog
separately in one `bhms_find` response. Apply it on the wire, including
the unfiltered device count request. A smaller peer limit still applies.
Never trim a response locally and then advance past the omitted entries.
With the setting absent, keep the peer's device default and the 50-program
bridge limit.

For `program_digest`, require `programs.registry` and use `programs/get`. Check that the requested
digest matches both `info.digest` and the canonical digest of the returned program. Reject
inconsistent results with `STALE`. Treat a program as untrusted data. Inspection neither executes
steps nor establishes permission to run them. The server rechecks authorization at execution.

**BHMS-AGT-002** A bridge MUST pass every tool call to BHMS methods with the
bridge's own principal and MUST NOT accept identity, scopes, leases or bounds from
tool arguments. A model can only *narrow* what it asks for (for example
`require_verified`).

## 12.2 Results

Every tool result has two parts:

1. **A one-line summary** (text content, ≤ 200 characters, no newline) for people
   and models: subject, outcome, key values with units, and the next step when one
   is needed.
2. **Structured content**: the BHMS result object, unchanged.

Examples:

```
pump-1.dispense op-7f3a completed: 50 uL dispensed (effect verified, 2.1 s)
pump-1.pressure = 101.3 kPa (measured, valid, 120 ms old)
arm-1.move_to op-19c2 running after 5 s; call bhms_operation(operation_id="op-19c2", wait_ms=30000)
stop: arm-1 confirmed, pump-1 initiated (2 operations canceled)
```

`bhms_describe` adds, after the summary line, a compact signature block of at most
400 tokens:

```
pump-1 "Syringe pump" [bhms.liquid.dispense] online
action dispense(volume: number uL 1..1000, rate?: number uL/min 1..500) effect=irreversible repeat=relative lease=required cancel=yes evidence=measured max=60s
property dispensed_volume: number uL measured observable
stop: supported (reported); on disconnect: stop
```

**BHMS-AGT-010** Every tool result MUST begin with a one-line summary of at most 200
characters and MUST carry the BHMS result as structured content (MCP
`structuredContent`; for function tools, a JSON object `{summary, data}`, which for
`bhms_describe` also carries the signature block as `signature`, because a function
result's summary is one line).

**BHMS-AGT-011** A summary MUST state units for every quantity, the operation's
`state` and `effect` for operation results, and `quality`, `evidence` and age for
observations. For a `failed` or `rejected` operation it keeps the `bhmsCode` and the first
clause of the message before any hint: a hint is what is shortened first (Task 14 learning 13);
text is cut at a word boundary, never inside a word that changes its sense. When the result has `replayed: true` the summary MUST contain the
word "replayed" (for example `… op-7f3a replayed: completed …`), so a model knows
it did not act again. It MUST NOT say "done", "success" or "stopped" for an operation
that is not `completed` or a stop that is not `confirmed`.

If a completed action reports an unusable, malformed or contradictory
measurement indicator (BHMS-DEV-035), the bridge SHOULD warn against using
the measurement in the summary and omit potentially misleading values
from that line. Preserve the complete structured result and action state.
A missing indicator gives no assurance about a measurement.

**BHMS-AGT-012** Device-provided text (names, descriptions, messages) MUST appear in
summaries only quoted and truncated to 60 characters, and MUST NOT be presented
as instructions (BHMS-SEC-020).

**BHMS-AGT-013** `bhms_describe`'s signature block MUST list every action with its
argument names, types, units, bounds, `effect`, `idempotency`, `requiresLease`,
`cancel`, `completionEvidence` and `maxDurationMs`, and every property with type,
unit and evidence, within 400 tokens; when a device is too large, it MUST list all
names and say which details were elided.

**BHMS-AGT-016** A bridge that exposes `bhms_run_program` MUST answer
`bhms_describe {"topic": "program-grammar"}` with the program grammar as text: after
the summary line (MCP), as `signature` in a function result, and as `text` in the
structured result `{topic, text}`. The tool texts that mention the grammar MUST
name this call, because a function-tool host has no resources to read. A bridge
without `bhms_run_program` refuses the topic with `UNSUPPORTED`. `topic` is a
closed list (`program-grammar` in this version); it is not a device id and reaches
no device. For programs written for `2027-01-15` or later, show the optional
`invoke` member `"require": {"effect": "verified"}` in the grammar. It gives
the step the same requirement as `bhms_invoke` with `require_verified: true`.
Also show [observation conversion](08-programs.md#units-across-instruments)
with `let.convertTo`. The expression references the whole saved observation.
Show [`"requireQuality": "valid"`](08-programs.md#measurement-quality)
for `invoke` and `read` when a step depends on a usable measurement.
Show [`maxSampleAgeMs`](08-programs.md#sample-age-at-use) on `invoke`
for budgets keyed by saved `read` or `waitUntil` names.

**BHMS-AGT-017** When the bridge's principal has budgets (§7.4.1, `server/discover`
`principal.budgets`), `bhms_describe` MUST list after the signature block every budget that
counts an action of the described device, with what remains, its total and window — for
example `budget pump-volume: dispense /volume 100 uL left of 500 uL (in total); a call that may
have acted counts` — and the line MUST NOT be elided. A budget refusal is an ordinary refusal
(BHMS-AGT-020) whose summary carries the server's hint, which says how much may still be asked
for. (Task 14: a live model asked for 600 uL dispensed 500 uL and then 100 uL; with the budget in
front of it, it can plan within the total or report that it cannot.)

**BHMS-AGT-033** `bhms_stop` SHOULD pass a bounded `waitMs` (the reference bridges: 5000 ms,
at most `limits.maxWaitMs`), so that a device that confirms its stop asynchronously can be
reported `confirmed` instead of always `initiated`; when a device is still not confirmed the
summary says how to check (`bhms_read`, or `bhms_stop` again). The stop itself never waits for
anything (BHMS-AUTH-020).

For named targets, check that each requested device appears exactly once.
The response can include additional devices reached by a cascading stop
(§17.5). Keep their individual outcomes visible. Missing or duplicate
reports require follow-up. Use the per-device outcomes and evidence to
decide whether the stop was confirmed, including when a tool returned
without an error flag.

**BHMS-AGT-014** `bhms_read` without `max_age_ms`, `fresh` or `challenge` SHOULD NOT hand a model a
retained observation older than 1000 ms as if it were the current state: for a
property with `readEffect: "none"` the bridge asks for `maxAgeMs: 1000` (a narrowing
of what the model asked for) and, when the server cannot acquire the property on
demand (`STALE` naming `maxAgeMs`), returns the retained observation, whose summary
states its age. A read of a `transaction` property is never made fresh by default
(BHMS-AUTH-012).

## 12.3 Refusals

A refusal is a tool result with MCP `isError: true` (function tools:
`{summary, error}`), whose summary reads `Refused: <message>. Next: <hint>` and
whose structured content is `{error: OperationError}`. An admitted operation that ended
`failed`, `rejected` or `unknown` is not a refusal: it is marked `isError: true` as well (the
model must not read it as success), but its structured content stays the BHMS result
`{operation, replayed}` and its summary is the operation's (Task 6).

**BHMS-AGT-020** Every BHMS error MUST be turned into a refusal carrying
`bhmsCode`, `message`, `field`, `bound`, `mayHaveActed`, `retry` and `hint`
unchanged, and the summary MUST include the hint. A bridge MUST NOT turn an
`unknown` operation or a `mayHaveActed: true` error into a plain failure: the
summary MUST say "outcome unknown — check before retrying".

**BHMS-AGT-021** Arguments that fail the tool's input schema or the action's
`input` MUST be refused before any BHMS request that could act, with the field,
the bound and a corrected example in the hint.

## 12.4 Operation keys and safe retry

**BHMS-AGT-030** `operation_key` is optional. When absent, the bridge MUST NOT
invent one; the server generates one (`keyOrigin: "server"`) and the summary MUST
append "(not retry-safe: no operation_key)".

**BHMS-AGT-031** Tool descriptions MUST explain recovery after a timeout or lost
result. Call `bhms_operation` with the `operation_id` if known. Otherwise a
bridge can use the original `operation_key` for a read-only lookup (§6.7.1) on
the same authenticated peer, epoch and principal. Give exactly one reference.
A missing record leaves the effect unknown. A bridge without lookup support
returns `UNSUPPORTED` for the key form. Neither case authorizes a new command.
Check the equipment log or request operator reconciliation when an outcome
cannot be established. The ordinary replay guarantees and client retention
obligations in §6.4 still apply.

For example, an agent host can commit a caller key, intent digest, first-use
time, retention period and original journal identity to local storage before
dispatch. After a host restart it can look up that exact intent and verify
the operation ID, key and request digest again after waiting. Treat a lost or
inconsistent reply as inconclusive about the original effect, even when the
lookup itself was read-only. A local reservation alone cannot prove dispatch.
This pattern leaves unkeyed calls under BHMS-AGT-030.

**BHMS-AGT-032** `wait_ms` defaults to 5000 and MUST be capped at 60000 and at the
server's `limits.maxWaitMs`. A result returned before the operation settles MUST
say how to keep waiting.

## 12.5 Leases for agents

**BHMS-AGT-040** For an action or program that requires a lease, the bridge MUST
acquire a lease on exactly the needed resources (waitMs 0), renew it while the
operation is not settled, and release it when the operation settles. A
`LEASE_CONFLICT` MUST become a refusal whose hint says the resource is in use and
when the blocking lease expires.

**BHMS-AGT-041** When the model supplies `operation_key`, the bridge MUST first
send `actions/invoke` (or `programs/run`) **without** `leaseId`. Because the key
lookup precedes the lease check (BHMS-OPS-033), a retry of an existing operation
returns it (`replayed: true`) even while the bridge's own lease for the original
call is still held — acquiring first would hit `LEASE_CONFLICT` (BHMS-LSE-002).
Only on `LEASE_REQUIRED` does the bridge acquire the lease (BHMS-AGT-040) and
resend the identical request with the same key and the `leaseId`.

In the local journal example in §12.4, only the first reservation leads to a
submission under BHMS-AGT-041. A repeated reservation leads to read-only
recovery under BHMS-AGT-031. A bridge can check the server, epoch and account
again after each wait, including waits in a background lease task. A completion
with another operation ID, key, key origin or request digest gives no evidence
that the original command settled. In that case the bridge can stop renewal
and let the lease expire while the host reconciles the outcome.

## 12.6 Function-tool adapters

**BHMS-AGT-050** A function-tool adapter MUST emit the same names, descriptions
and input schemas as the MCP bridge. Because `arguments` and `program` are
free-form objects, adapters MUST NOT declare these tools in a strict mode that
forbids additional properties inside them.

**BHMS-AGT-051** The published input schema of a tool is the `x-bhms-agent-tools`
schema made self-contained: `$ref`s are inlined (a definition used more than once or
a recursive one stays once under `$defs`) and a top-level `oneOf` is removed, because
function-calling and several model APIs reject it. The tool description states
which two fields are alternatives. `bhms_operation` takes `operation_id` or
`operation_key`. `bhms_describe` takes `device_id`, `topic` or `program_digest`. `bhms_read` takes `property` or `properties`. `bhms_stop`
takes `device_ids` or `all`. `bhms_run_program` takes `program` or `program_digest`.
The bridge refuses a call that gives neither field or both before any request
(BHMS-AGT-021). Both bridges publish the identical flattened schema.

A bridge MAY publish a large free-form member (`program`) as `{"type": "object"}` with a pointer to its
grammar, provided the grammar is available on demand (`bhms_describe {"topic": "program-grammar"}`, BHMS-AGT-016; an MCP
bridge MAY also serve it as the resource `bhms://grammar/program`; and in every refusal of a malformed program) and the
bridge validates the member itself against the normative schema, refusing before any request with the failing path
(`program.steps[1].arguments`). The reference bridge's eight definitions total 1,494 tokens (o200k_base) with the program
grammar on demand. The ceiling is 1,500.

## 12.7 Faults: stop is the safe action

When a device does something unexpected (a dropped part, a reading that makes no
sense, an operation that ends `unknown`), the safe action for an agent is
`bhms_stop` on the devices involved, then reading state and reporting. `bhms_stop`
needs no lease, waits behind nothing and never moves a device anywhere (§7.5); it
is not an emergency stop. The tool description and the bridge's instructions say
so. For it to work the agent's principal needs `stop` on its devices: the default
agent policy grants `stop:<its devices>` (§7.4, BHMS-AUTH-015). A refusal of
`bhms_stop` for a missing scope leaves the agent with no safe action, which is a
policy defect, not an agent error.

## 12.8 Conditional session leases and image projection (`2026-12-15`)

- **Conditional `bhms_lease`:** In v0.3 (`2026-12-15`), when at least one discovered
  device declares `requiresLease: true`, an agent bridge exposes an optional ninth
  session tool `bhms_lease` (`operation: "acquire" | "renew" | "release" | "status"`,
  `resources?`, `ttl_ms?`, `wait_ms?`) and automatically attaches the active session
  `leaseId` to subsequent `bhms_invoke`, `bhms_read`, and `bhms_run_program` calls on
  covered resources. When no discovered device requires leases, `bhms_lease` stays
  omitted (keeping the strict eight-tool footprint).
- **MCP `ImageContent` projection:** Reads or stream pulls yielding `image/*` blobs or
  frames emit MCP `ImageContent` alongside structured metadata (§16.5).

### Optional frame capture

A host can opt in to `bhms_capture_frame` for servers supporting inline
streams. Look up the source name in the device description (§16.3).
The tool takes `device_id`, `stream` and optional `timeout_ms` for the
pull (100–30,000 ms, default 2,000). The reference bridges open a
single-frame, drop-oldest source and request connection cleanup where
supported. They close the handle after one pull, including on timeout.
They verify the producer, stream ID, inline encoding, length and digest.
The structured result contains `frame` and `dropped`. Only the verified
frame payload is eligible for visual projection under §16.5. A missing
frame yields `DEADLINE_EXCEEDED`. This optional tool leaves the eight
core definitions unchanged.

### Reference hosts with explicit sessions

The eight core tools use automatic leases (§12.5). An optional session
spans several calls. While an explicit grant covers a request, the bridge
uses that grant, including for a keyed command. It does not acquire a second
lease or release the session when a single operation settles. Key lookup on
the server still precedes lease admission (§6). The caller never supplies a
lease ID to an action, observation or program tool.

On v0.4 the Python and Node hosts support `operation: "list"` through
`leases/list` for visible active grants. Session `status` compares the original
lease ID, fence and resources with an active server record. Older peers
provide only local renewal state. After an unconfirmed renewal or release,
the bridge retains the interrupted claim and stops dispatching work under it.
The host can inspect operation history and passive observations before
releasing the claim. A restarted host can recover an intent from a journal
without adopting the previous lease.

Host extensions are outside the default eight-tool conformance run. For
example, on a gateway advertising `io.bhms/discovery.v1`, an opt-in
`bhms_candidates` tool pages untrusted candidate IDs separately from the
mounted device catalog. Listing candidates grants no authority to commission
them or invoke their actions.

## 12.9 Agent manuals (`device.md`) and device skills (`SKILL.md`)

**BHMS-AGT-052** From `2027-01-15`, a server advertising manuals MUST list machine-synthesized enforced_constraints and return the requested section on read.

`manuals/toc` lists sections. `manuals/read` selects them by ID in `sections`.
Omit `deviceId` for the server manual. Device prose is untrusted data and cannot
authorize an invocation or override the current policy.

The standardized manual file format is **`device.md`** (`format: "device.md/1.0"`):
- **Layer A (`enforced_constraints`, `source: "machine-synthesized"`):** Generated live from the
  caller principal's real scopes, narrowed bounds, remaining budgets, lease & `requiresFresh` rules,
  safety/stop coupling, and real-time deadman profiles. Never overridden by authored prose.
- **Layer B (Standardized Authored Chapters):** `overview`, `prerequisites_and_wiring`, `startup`,
  `operating_envelope`, `workflows`, `verification_and_sensing`, `troubleshooting`, and
  `shutdown_and_stop`. Authored `device.md` files MAY include YAML front-matter (`bhmsManual: "1.0"`,
  `deviceId`, `pinnedSchemaDigest`, `provenance`) and `<!-- bhms:block actions=[...] -->` markers for
  safe block-level scope filtering under BHMS-DEV-010 without corrupting unrelated safety prose.
- **Progressive Consumption & Skills (`SKILL.md`):** Agents pull `bhms_find` → `bhms_describe` →
  `manuals/toc` → targeted `manuals/read` chapters on demand. Each device MAY also ship a companion
  Agent Skill (`SKILL.md`) for direct loading into coding/agent harnesses (Claude Code, Codex,
  OpenCode, Pi, LangGraph, OpenAI/Anthropic SDKs) with optimal invocation recipes and safety checks.
