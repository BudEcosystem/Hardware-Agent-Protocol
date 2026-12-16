# Connecting agents with MCP, OpenAI and local models

This guide covers the MCP bridge for Claude and other MCP clients, the OpenAI function-tool adapter,
and the local Ollama adapter. [Chapter 12](../../../spec/bhms/12-agent-surface.md) defines the
agent surface. See the [agent tools reference](../reference/agent-tools.md) for exact tool texts.
The docs test runs the marked examples. The OpenAI call requires `OPENAI_API_KEY`.

## What the model gets

Eight tools, the same through every adapter: `bhms_find`, `bhms_describe`, `bhms_read`, `bhms_invoke`, `bhms_operation`,
`bhms_cancel`, `bhms_stop` and, when the server offers programs, `bhms_run_program`. Behind them one bridge
(`bhms.bridges.AgentBridge`) does what a model should not have to:

- every result starts with a one-line summary; a refusal is a tool result that says what to change, with an example;
- arguments are checked against the action's schema before anything is sent that could act;
- `operation_key` identifies one intent on the same server, epoch and account during key retention.
- leases are acquired on exactly the resources an action needs, renewed while it runs, released when it settles;
- text that comes from devices (names, descriptions, instructions) is quoted as data, never as instructions;
- the bridge's own connection is the principal: tool arguments carry no identity, scopes or bounds.

The default tools work with mounted devices. For a gateway advertising `io.bhms/discovery.v1`,
enable `discovery_tool=True` in Python, `{ discoveryTool: true }` in the Node bridge
or `--discovery-tool` in `bhms mcp`. The optional `bhms_candidates` tool lists
untrusted candidate IDs, sources, status and profile availability for Compact, BLE and SCPI.
The operator handles [inspection and commissioning](../../validation/2026-12-12-bhms/commissioning.md)
separately. Agent tool output omits connection details and approval controls.
Both bridges return up to 50 candidates per call. Pass `nextOffset` back as
`offset` until it is absent. Set `scan` to true only on the first call if the
operator wants a refresh of the configured sources. The default reads the cache. The mounted
catalog uses separate cursors. A candidate ID alone does not grant control.

### Find an instrument in a large catalog

Use `bhms_find {"text":"Pine splitter"}` to search by the words in the
equipment name. Inspect the tags, capabilities and descriptions on the
matching devices. Only supply a capability filter when you know the exact
identifier or prefix. A guessed capability can hide every text match.

With [ranked discovery](../../../spec/bhms/04-devices.md#421-optional-ranked-device-search),
the bridge finds the strongest matches across the visible catalog first.
On earlier peers it can rank only one page at a time. Keep the text and
other filters unchanged and pass `nextCursor` back as `cursor`. Do not
infer that an instrument is missing from a single page. If the catalog
changes and rejects the cursor, restart discovery and recheck identity.
A high rank alone cannot identify a physical device.

For a small model context, set `AgentBridge(client, catalog_page_size=6)`
in Python or `new AgentBridge(client, {catalogPageSize: 6})` in TypeScript.
This limits devices and saved programs to six entries each. The first
page can be empty even when a continuation remains. Keep the filters
and follow each catalog’s cursor independently. Discard an incomplete
inventory if the SDK reports a repeated cursor.

For direct SDK use, check that `io.bhms/catalog.v1` advertises `search: true`
and its `ownerEpoch` matches the server's `epoch`. Call
`await client.devices_search("Pine splitter", limit=3)` in Python or
`await client.devicesSearch("Pine splitter", {limit: 3})` in TypeScript.
`devices/list` retains ID order even for a text filter.

### Find and review a saved procedure

Start with `bhms_find {"text":"polarimetry"}`. Repeat the same filters and copy each
continuation value unchanged into the next call. Use `nextCursor` as `cursor` for
devices and `nextProgramCursor` as `program_cursor` for saved programs. Send both
while both lists have more pages. Once only one list has a continuation, send only
that list's cursor. Stop for review if a cursor repeats or a required identity is
missing or ambiguous.

For a text query, the bridge checks whether the registry advertises
`capabilities.extensions["io.bhms/registry.v1"].search`. If the extension includes
`ownerEpoch`, the bridge also checks that it matches the discovery `epoch`.
When those checks pass, the server searches all names and descriptions, ranks the matches and then pages the result.
A search in progress excludes later registrations. Start again to see them.
If you use the SDK directly with a supporting registry, call
`await client.programs_search("polarimetry Indigo", limit=7)` in Python or
`await client.programsSearch("polarimetry Indigo", {limit: 7})` in TypeScript.
These SDK methods take the server's `nextCursor` as `cursor` with the same text.

On earlier peers the bridge filters `programs/list` pages locally. An empty
program page can still have a continuation. The bridge makes up to four registry
requests per text call by default and returns at most 50 matches. A host can set
`program_search_pages` in Python or `programSearchPages` in TypeScript on
`AgentBridge` (1–16). Each additional page can cost a round trip. If an advertised
search becomes unavailable, refresh discovery and start a new search. Never carry
a cursor from one method to another. See the [large registry trial](../../validation/2026-12-12-bhms/README.md#searching-before-pagination).

Pass a matching entry's full `digest` to `bhms_describe` as `program_digest`.
Review the returned `program`, including its steps, inputs and cleanup, and check the
devices in `info.devices` against the intended equipment. Names can repeat. The digest
identifies the procedure and grants no permission by itself. Use the same full digest
with `bhms_run_program`, the required arguments and a fresh `operation_key` only
after checking authorization. If an older bridge lacks these tool arguments, use the
SDK's `programs/list` and `programs/get` methods or upgrade the bridge.

Keep `operations/resolve` out of autonomous sessions. An operator application can opt in with
`AgentBridge(client, resolve_tool=True)` on a separate connection authorized for `operations:resolve`
and able to see the operation. The person supplies the outcome and a `note` describing their evidence.
The server records the basis and identity in history. Only device evidence can establish a verified effect.

Give an agent its own principal on a gateway, with the default agent scopes (`read`, `lease`, `invoke:<glob>/*` and
`stop:<glob>` for its devices) and narrowed bounds, never `admin` ([deploying a gateway](gateway.md)). The examples below
connect to a device server directly to stay short.

### Keep one lease across several tool calls

Enable `session_lease_tool=True` in Python or `{ sessionLeaseTool: true }` in Node.
Use `bhms_lease` with
`operation="acquire"` and the resource IDs from the device descriptions. Supply
`ttl_ms` within the discovered lease limits. The bridge renews each grant
after about one third of its duration. An explicit `operation="renew"` can
change that duration. A second simultaneous claim on the same bridge is
refused. Use separate bridge instances for independent sessions.

On v0.4, `operation="status"` checks the server's active leases for the same
ID, fence and resources. Give the bridge read authority for this check.
Earlier versions rely on local renewal state. Even a confirmed lease can be
revoked after the check. If ownership is uncertain, suspend the experiment,
check any pending effects and explicitly release the session before continuing.
A failed renewal, failed status request or uncertain release leaves the original
claim visible. New commands using it stop. Passive observations and operation
lookups remain available. Use `operation="release"` to clear that claim after review.

A stop can interrupt a queued acquisition, including one that was just
woken by a release. Treat `FENCED` as terminal for that request. Check
the stop outcome and equipment state before deciding to request a new
lease. Avoid automatically resuming the old task. A stop alone cannot
prevent a different authorized user from requesting control later.

A fresh bridge has no local session. On v0.4 use `operation="list"` to see active
leases visible to the principal. Look up any outstanding command by its original
key on the same account and server. Check the device state, wait for the old grant
to end, then acquire a new session. An operation journal preserves intent across
processes. It does not restore ownership. The [simulated inspection lab](../../validation/2026-12-12-bhms/run_legacy_lab.py)
runs this sequence with a balance, a meter and a tray per station.
Close the bridge with `await bridge.aclose()` in Python or `await bridge.close()`
in Node before closing its connection.

### Recover a command after an agent restart

Use one private journal per authenticated server and agent account. The Python
and TypeScript bridges can share the same local SQLite file. Both persist
caller-supplied keys before sending actions and programs when configured.
This requires a durable server with identity binding and read-only lookup.
Keep using a trusted endpoint. A matching name and epoch alone cannot
authenticate equipment.

For MCP, initialize the journal once with a connected target. This command
exits after creating the file. The directory must already exist.

```sh no-run
bhms mcp unix:/run/bhms.sock --init-operation-journal /var/lib/lab/agent.sqlite
```

Start the bridge with the existing journal on each launch, including after a
credential rotation that preserves the account.

```sh no-run
bhms mcp unix:/run/bhms.sock --operation-journal /var/lib/lab/agent.sqlite
```

A Python host can use the same store. During setup, call
`OperationJournal.create(path, client)` once. On a new connection, recover
a key from the host's task record or inspect `journal.keys()` for outstanding
attempts. The journal keeps all reservations, including completed and refused
requests. Key presence alone does not establish dispatch.

```python no-run
from bhms.bridges import AgentBridge, OperationJournal


async def recover(client, path, key):
    journal = OperationJournal(path)
    bridge = AgentBridge(client, operation_journal=journal)
    try:
        return await bridge.call("bhms_operation", {"operation_key": key, "wait_ms": 5000})
    finally:
        await bridge.aclose()
```

A Node host needs a connected BHMS `Client` and built-in `node:sqlite` for this
option. Initialize a new store once with `await OperationJournal.create(path, client)`.
Skip creation if Python or MCP already initialized the file. On **every** launch,
pass the opened journal to the bridge that issues commands. After a restart
the host can use the same setup and the key saved with its task.

```js no-run
import { AgentBridge, OperationJournal } from "@bhms/sdk/agent";

async function recover(client, path, key) {
  const operationJournal = await OperationJournal.open(path);
  const bridge = new AgentBridge(client, { operationJournal });
  try {
    return await bridge.callTool("bhms_operation", { operation_key: key, wait_ms: 5000 });
  } finally {
    await bridge.close();
  }
}
```

Use `await operationJournal.keys()` to inspect recorded keys. Node 20 supports
the ordinary bridge but lacks the built-in SQLite module. On that runtime
keep keys in the host's own store or use the Python MCP bridge.

Choose a unique key for each new intent. Omitted keys remain server-generated
and cannot be recovered from this file. Repeating a recorded key with the same
intent uses read-only lookup. A changed intent returns `KEY_CONFLICT`.
A missing result, a changed peer, a clock that predates the reservation or
expiry under either retention window prevents recovery by key. Check the
original operation ID if available and reconcile the device log before
another command. Even a crash between saving the key and sending the request
can leave an uncertain outcome.

Keep the journal in a private local directory, protect it from loss and
rollback, and keep the host clock accurate. It retains the peer identity,
keys, intent digests, timestamps and retention periods indefinitely. It omits
command arguments, results and credentials. Keep secrets out of keys. If the file is missing, the
bridge cannot recover its history. Recreating an empty file or restoring an
older copy could let an old command run again. See the [cross-language restart
experiment](../../validation/2026-12-12-bhms/README.md#restarting-the-agent-and-gateway).

### Resume an instrument measurement

Use `bhms_read` with either `property` or `properties`. A challenge requests new
measurements even when `fresh` is omitted. Generate a different challenge for
each request. For example, a passive fixture check can request two values.

```python run
import secrets

async def check_tray(bridge):
    nonce = secrets.token_hex(16)
    check = await bridge.call("bhms_read", {
        "device_id": "feed0/tray", "properties": ["loaded", "remaining"],
        "challenge": nonce, "max_age_ms": 1000,
    })
    if check.is_error:
        raise RuntimeError(check.summary)
    samples = check.data["observations"]
    for name in ("loaded", "remaining"):
        obs = samples[name]
        if obs.get("challenge") != nonce or obs["quality"] != "valid":
            raise RuntimeError("Check the fixture before continuing")
    return samples
```

Check each observation’s quality and age again before using the batch. A
transaction read can consume a sample even when the rest of the batch fails.
A direct read has no operation key. To recover a series after a lost reply,
run a reviewed, bounded program with an explicit key and return the full
observations. A pending operation requires a wait on the same ID. Reconcile
any missing or uncertain outcome before starting another series.

The [inspection example](../../../examples/bhms/inspection_agent.py) records
the batch, acceptance limits, instrument contracts and lease references in
addition to the SDK journal. A replacement process reconstructs the previous
decisions, waits for the old lease to expire and verifies the part on the tray.
The [restart experiment](../../validation/2026-12-12-bhms/README.md#restarting-the-entire-inspection-controller)
exercises this procedure against simulated instruments.

### Combine measurements from several instruments

A ratio calculated from two fresh readings can be wrong if the input changes
between them. If the equipment has a station-wide revision, qualify it during
commissioning. Test an input change, reversal, selector change and restart.
Require a new revision for each change, including an immediate reversal.
Check which physical changes the device can actually observe. A settings
label or the observation sequence alone cannot establish this.

Use a read-only client and the device IDs and digests from the approved
catalog. The example below assumes three reviewed device summaries and
the property names of the [simulated optical lab](../../validation/2026-12-12-bhms/run_changing_lab.py).

```python run
from bhms.client import SampleRef

def sample(device, prop):
    return SampleRef(device.device_id, prop, device.digest)

async def measure(client, selector, source, output):
    group = await client.read_consistent(
        sample(selector, "revision"),
        [sample(selector, "selected_port"), sample(source, "input_power"),
         sample(output, "left"), sample(output, "right")],
        max_age_ms=500, timeout=2,
    )
    port, incoming, left, right = group.at_use()
    if port.value not in ("left", "right") or incoming.value <= 0:
        raise ValueError("No usable input or selected port")
    active = left if port.value == "left" else right
    if incoming.unit != "mW" or active.unit != "mW" or active.value < 0:
        raise ValueError("Unexpected power measurement")
    return port.value, 100 * active.value / incoming.value
```

The helper uses BHMS v0.3 or later. It checks the descriptions before and
after one series of challenged reads. It rejects transactional properties,
lease requirements and commanded evidence. Use the per-call timeout to
bound each request. The age limit covers all readings, including both
revision observations and the final checks. Call `at_use()` again after a
delay. It returns copies with updated ages or raises `BhmsError` if any
member expired. A failure discards the group. Do not merge partial results
from different attempts.

This supports a stable interval under the approved contract. If the
revision does not cover all relevant changes, use a station acquisition
method that captures the required data together or withhold the ratio.
The [changing splitter study](../../validation/2026-12-12-bhms/README.md#measuring-through-a-change-of-instrument-state)
includes failures with an inadequate revision signal.

### Use another instrument’s reading

Read the stage description before choosing a sensor. In `requiresFresh`, an
entry without `deviceId` belongs to the stage. A named source such as
`rack/meter` selects that device, even if the stage also has a property
with the same name. Python device authors can declare
`requires_fresh=[{"deviceId": "meter", "property": "level", "maxAgeMs": 200}]`.
TypeScript authors can set `requiresFresh` to the same array.

A preview checks currently available evidence. A subsequent command may
still receive `STALE` if the reading expires in a queue. Check the reported
source and quality, then collect a new observation if appropriate. Avoid
repeating a transaction when the error indicates a sample may already have
been consumed. The [optical example](../../validation/2026-12-12-bhms/run_freshness_lab.py)
runs the same agent against both gateways.

When a program passes one instrument’s reading to another, put
[`"requireQuality": "valid"`](programs.md#check-a-measurement-before-using-it)
on the producing `read` or `invoke` step. For direct calls inspect the
structured result. A completed action may still return a bad reading,
and a missing quality marker gives no assurance. Check both unit codes. A v0.4 program that passes a value in mW directly to a µW
setpoint will fail validation with `UNIT_MISMATCH`. Ask the agent to
[convert the whole observation](programs.md#convert-a-measurement-before-passing-it-on)
with `let.convertTo`. The returned number is in the requested unit.
Preserve the original reading if the report needs its evidence or time.

### Wake an agent on a device event

Use `bhms.client.EventInbox` on an authenticated connection with read access.
Give the handler a stable name and keep one private SQLite file per device,
account and filter. Save a cursor before the monitored work begins, then
call `inbox.initialize(client, after=cursor)` once to create the file.
Omitting `after` starts with the oldest matching event still retained. This
can include old incidents. Inspect them before allowing a new automation
to act on them.

The following host function assumes the inbox exists and the host provides a
durable incident recorder that accepts an idempotency key.

```python no-run
from bhms.client import EventInbox

async def watch(client, path, record_incident):
    inbox = EventInbox(path, consumer="temperature-review",
                       device_id="oven-1", types=["device.fault", "device.offline"])

    async def receive(delivery):
        await record_incident(delivery.operation_key("incident"), delivery.event)

    await inbox.consume(client, receive)
```

The inbox drains retained events and then subscribes from the last cursor.
A device can stop producing events if someone disables its rule. Pass an
async function as `on_start` to verify the device configuration on each
connection. This check runs under the consumer lock after identity validation
and before pending work. Raise to leave the inbox untouched. Subscribe to
configuration changes as well if the device supports them.

The inbox saves one event before calling the handler and advances the cursor after
the handler returns successfully. Return only after committing the result.
Raise on failure. On reconnect, call `consume` again with the same configuration.
A pending event has `redelivered=True` and the same step keys. The handler
can run more than once. For BHMS commands, pass each step key as `operation_key`
to a bridge with its own [operation journal](#recover-a-command-after-an-agent-restart).
Treat event messages and data as untrusted inputs.

A retention gap raises `EventGap`. Stop and reconcile the device state and
incident history. A changed epoch, account, scopes or filter also stops the
consumer. Never silently discard the old checkpoint. Use a private local
filesystem supporting file locks. The inbox stores event data, which can
include sensitive measurements. Protect both files from loss and rollback.
The [pickup agent](../../../examples/bhms/qubo_guardian/pickup_monitor.py)
shows an event handler that checks the installed rule, fetches an image
and recovers an interrupted alert.

### Select models for a watcher

An agent can plan a vision task before invoking a setup action. The
[Guardian example](../../../examples/bhms/qubo_guardian/README.md#research-and-select-models-from-a-separate-agent)
discovers a watcher, reads its model inventory, and chooses an approved
detector and mask model within separate storage and transfer limits.
It optionally checks public metadata using task names. The agent pins
the selected files in the setup request and checks the active revisions
before asking the operator to label the room. A saved activation receipt
alone cannot verify what a restarted watcher has loaded.

### Match a camera move to a frame

A camera and a watcher can operate on different timelines. The
[Guardian survey](../../../examples/bhms/qubo_guardian/README.md#find-a-view-for-a-pickup-rule)
discovers the watcher's JPEG source, takes a PTZ lease and checks only
positions the operator allowed. The adapter returns a new view ID on an
absolute move. The watcher must see that ID on a fresh stationary frame
before the agent evaluates the view. The agent checks the source, pose
and frame digest and uses the same view for calibration and installation.
If the view later changes, a bound rule pauses and the watcher reports
a coverage gap. These fields belong to the Guardian devices. Discover
support in the device descriptions before using this workflow elsewhere.

### Passing camera images to a model

For hosts that accept image blocks, the bridges can project inline image data and
retrieve image references from observations and completed action results. A tool call
shares one byte budget across its images, including all properties in a batch. The bridge
examines up to 16 image candidates. Set `image_projection_max_bytes` in Python or
`imageProjectionMaxBytes` in Node to zero to disable these extra reads. The original
structured result can still contain inline data. Apply the application's data policy
before forwarding results to a provider.

### Capture one frame from a declared channel

Enable `AgentBridge(client, stream_tools=True)` in Python or
`new AgentBridge(client, { streamTools: true })` in Node. With inline delivery
the bridge adds `bhms_capture_frame`. Use `bhms_find` to identify the device,
then `bhms_describe` to inspect
`description.extensions["io.bhms/streams.v1"].sources`. Each key is a source
name. Check its `mediaType`. The separate `sinks` table lists inputs such as a
display. The same name can appear in both. If an older driver omits the tables,
consult its manual for a supported source.

For the simulated Qubo server, send
`{"device_id":"qubo/cam360","stream":"video_jpeg","timeout_ms":2000}`
to `bhms_capture_frame` after the feed starts. The bridge opens a one-frame
queue, takes the newest pending frame and closes the queue. It checks the
device, stream, source, byte count and digest before returning the frame.
Check `dropped` in the structured result. A frame can illustrate a scene.
Detecting a pickup requires a continuing watch and a policy for missing evidence.

For a continuing watch use `close_on_disconnect=client.supports_stream_cleanup`
with `client.streams_open` or the [Node equivalent](typescript.md#route-images-and-other-binary-data).
Close the stream explicitly in a cleanup handler. On a detected disconnect
a supporting host also reclaims it automatically. After reconnecting,
open a new stream and verify a new frame before resuming the watch.

## Running a model locally

For a first run, use the [twelve-device experiment](../../validation/2026-12-12-bhms/README.md#local-model-trials).
It needs an installed model with [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling).
The Python adapter uses the standard library and the local [chat API](https://docs.ollama.com/api/chat).
It connects directly to `127.0.0.1` on port 11434 by default. It checks the exact installed tag, advertised
tool support and optional digest before the first prompt. It rejects known remote model entries and never
pulls a model. Use a trusted, locally administered daemon. Keep the tag fixed while a run is in progress.

This fragment requires that daemon, an already connected client and an installed model. For an inventory
query, issue a client with read-only access. Send only device data the daemon may process.

```python no-run
from bhms.bridges.ollama_tools import run_ollama_agent


async def inventory(client, installed_tag, expected_digest):
    run = await run_ollama_agent(
        client, "Which illuminance meters are online?", model=installed_tag,
        digest=expected_digest, max_steps=6, budget=50_000,
    )
    return run.stopped, run.steps
```

`run.steps` records the proposed inputs and each public tool result. Check `step.withheld` to see if
the application blocked the call. The model sees structured function results as text. The adapter does
not project camera images as vision inputs. Use `cpu_only=True` to request CPU inference and raise
`timeout` for slow hosts. The timeout applies to socket operations. The token budget uses an estimate
before each request and checks reported usage before dispatch, so a final generation can exceed the budget.

For an experiment, combine a narrowly authorized client with two application functions.

* `guard(steps, name, arguments)` returns a reason to withhold a call, or `None` to let the bridge
  process it. Software stop and cancellation remain available. Gateway policy still applies.
* `review(steps)` checks the evidence after each call and whenever the model proposes a final answer.
  Return `Review("incomplete", missing_evidence)`, `Review("abort", reason)` or
  `Review("verified", measured_report)`. Derive the report from observations with matching identity,
  units, quality, age and ordering. The reviewer owns that judgment. Its verdict applies to the task
  and does not change an operation's recorded effect. The adapter limits requests for corrections.

For a task where the model has to supply a result, pass
`review_answer(steps, proposal)` in place of `review`. This function receives
the proposed answer as untrusted text when the model tries to finish. Check
the supporting readings and calculation independently. Return a `Review` as
above. Only your reviewer's text can become the final response. An incomplete
proposal is discarded. The model sees the correction and its previous tool
results. Set `max_corrections` to bound the number of retries.

An asynchronous `review_answer` can await independent measurements before
releasing a report. Give it its own timeouts and cancellation handling.
Use the approved instruments for readback and derive the report from that
readback. If the proposed channel or result disagrees, withhold the answer.
The adapter discards the verdict if a stop arrived during review.

Answer review happens after the tools have run. Use a restricted principal
and keep any required pre-dispatch guard. For read-only measurement tasks,
`system=MEASUREMENT_PROMPT` in `bhms.bridges.ollama_tools` adds general
guidance on choosing a channel and collecting measurements. The
[splitter trial](../../validation/2026-12-12-bhms/README.md#measuring-an-unfamiliar-splitter)
shows how to reject guesses and measure the effect of corrections.

When the task calls for a program, fetch `bhms_describe` with
`{"topic":"program-grammar"}`. Give the model a complete example using
different equipment. Before dispatch, compare the proposed device,
property and destination unit with the request and the device description.
A conversion returns a plain number. Always start from the original
observation when converting a measurement to a different unit.
The [local calibration trial](../../validation/2026-12-12-bhms/README.md#can-a-local-model-write-the-program)
shows how a host caught a second conversion of a plain number before sampling.

### Ask a model to select measurements

For passive numeric measurements, the model can choose channels and
units while the [SDK constructs a pinned program](programs.md#build-a-measurement-program-from-a-selection).
Use the same installed model and connected client as above. This
fragment requires a local Ollama model with structured JSON output.
It sends the supplied catalog to that model and stops before acquisition.

```python no-run
from bhms.bridges.ollama_tools import propose_measurements
from bhms.client import MeasurementCatalog


async def suggest(client, descriptions, question, model, model_digest):
    catalog = MeasurementCatalog(descriptions)
    ranked = await client.devices_search(question, limit=6)
    catalog = catalog.ordered(d.device_id for d in ranked.devices)
    return await propose_measurements(catalog, question, model=model, digest=model_digest)
```

Pass a short question within the 200-character search limit to a peer
advertising ranked search. For other peers, use the approved descriptions
in catalog order. Ranking changes presentation and retains all the choices.
A model can abstain, choose the wrong instrument or invent an answer to
an ambiguous request. Review the selected channels and destination units
against the operator’s request before running the program. In the
[local trial](../../validation/2026-12-12-bhms/README.md#choosing-measurements-in-a-changing-lab)
a request without a station name prompted a guess.

### Review model output and interruption

Treat `stopped == "final"` as an unverified answer. An uncertain effect ends the model loop with
`unknown`. A batch missing requested observations ends it with `partial_read`. Check which reads
consumed samples before proceeding. Any requested device without a confirmed stop ends the loop
with `stop_unconfirmed`. A model service failure partway through a session preserves the steps in
a run marked `model_error`.

Pass an `asyncio.Event` as `stop_event` to let a supervisor interrupt a pending model decision.
Set it once and leave it set. An `interrupted` run ignores any late model response and admits no
new tool calls. The HTTP worker can continue until its socket returns. A BHMS call already
submitted can still take effect, and the adapter waits for that result.
The caller owns recovery, including device-specific stop, readback and reconciliation. A confirmed
shutdown can coexist with an earlier unknown effect. See the [supervisor and reviewer](../../validation/2026-12-12-bhms/run_local_agent_lab.py).

## TypeScript tool hosts

The Node `AgentBridge` publishes the same eight core definitions with `tools()`, `openAiTools()`
and `anthropicTools()`. A connected client that advertises no programs exposes seven. Call
`callTool(name, args)`, inspect `isError` and use `structuredContent` for the full data or refusal.
Text content starts with a bounded summary. The bridge checks tool arguments locally and passes
`require_verified` on actions and previews. It manages leases for commands and single fresh reads.
Use an explicit session lease for a batch that requires one. In a `finally` block, await `bridge.close()`
before closing the client. This releases the session lease and ends automatic renewal. Unsettled
operations can keep their lease until its expiry.

## MCP over stdio

`bhms mcp <target>` is an MCP server on stdin/stdout. The target is a URL (`unix:`, `ws://`, `http://`), a device server
script or a gateway TOML file. This program drives it with the official `mcp` SDK, as an agent host does. The pump's
`dispense` requires a lease; the bridge takes care of it:

```python run
import asyncio
import os

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    # The MCP SDK starts servers with a minimal environment (HOME, PATH, USER, ...): pass BHMS_STATE_DIR, BHMS_TOKEN
    # and the like explicitly, or the bridge and the server it starts will not see them.
    bridge = StdioServerParameters(command="bhms", args=["mcp", "examples/bhms/pump_server.py"], env=dict(os.environ))
    async with stdio_client(bridge) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        print(init.instructions.split(".")[0])
        found = await session.call_tool("bhms_find", {})
        print(found.content[0].text)
        described = await session.call_tool("bhms_describe", {"device_id": "pump-1"})
        print(described.content[1].text if len(described.content) > 1 else described.content[0].text)
        done = await session.call_tool("bhms_invoke", {"device_id": "pump-1", "action": "dispense",
                                                       "arguments": {"volume": 25}, "operation_key": "mcp-dispense-1"})
        print(done.content[0].text)
        print(done.model_dump(by_alias=True)["structuredContent"]["operation"]["leaseId"] is not None)
        resources = await session.list_resources()
        print([str(r.uri) for r in resources.resources])


asyncio.run(main())
```

```text output
Operate physical devices through BHMS
1 device, 0 programs: pump-1 "Syringe pump" online Next, use bhms_describe before acting
action dispense(volume: number uL 1..500 step 0.1) effect=irreversible repeat=relative lease=required cancel=no evidence=reported max=10s -> {dispensed: number uL}
pump-1.dispense op-... completed: dispensed 25 uL (effect unverified, ...)
True
['bhms://device/pump-1', 'bhms://grammar/program']
```

Each device is also an MCP resource (`bhms://device/<id>`) whose content is the full description as JSON, and
`bhms://grammar/program` is the program grammar (the same text as `bhms_describe {"topic": "program-grammar"}`, for
hosts that read resources).

### Claude Desktop, Claude Code, Cursor

These are other programs' configuration files, so the docs test does not run them; they start the same command as
above. Use absolute paths: these hosts do not start in your directory, and they pass only a minimal environment, so
put `BHMS_TOKEN` (and `BHMS_STATE_DIR` for a server script target) in `env`, never in the arguments.

Claude Desktop (`claude_desktop_config.json`) and Cursor (`.cursor/mcp.json`) use the same shape:

```json no-run
{
  "mcpServers": {
    "lab": {
      "command": "/srv/bhms/.venv/bin/bhms",
      "args": ["mcp", "ws://127.0.0.1:8765"],
      "env": { "BHMS_TOKEN": "the agent principal's token" }
    }
  }
}
```

Claude Code:

```sh no-run
claude mcp add lab --env BHMS_TOKEN="$LAB_AGENT_TOKEN" -- /srv/bhms/.venv/bin/bhms mcp ws://127.0.0.1:8765
```

## MCP over Streamable HTTP

For a host that connects over the network, serve the bridge with `--http HOST:PORT` (path `/mcp`) and require a bearer
token from MCP clients with `--http-token` or `BHMS_MCP_TOKEN`. The bridge serves plain HTTP on a loopback address
only; to reach it from another host, put a TLS-terminating reverse proxy in front of it (BHMS-SEC-004). This token is the
MCP client's credential to the bridge; the bridge's own credential to its BHMS target is `--token`/`BHMS_TOKEN`.

```sh run background wait=tcp:127.0.0.1:8770
export BHMS_STATE_DIR=$PWD/bridge-state    # the thermometer this bridge starts owns its own state directory
BHMS_MCP_TOKEN=bridge-secret bhms mcp examples/bhms/thermo_server.py --http 127.0.0.1:8770
```

```python run
import asyncio

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    async with httpx.AsyncClient(headers={"Authorization": "Bearer bridge-secret"}) as http:
        async with streamable_http_client("http://127.0.0.1:8770/mcp/", http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                print(len((await session.list_tools()).tools), "tools")
                reading = await session.call_tool("bhms_read", {"device_id": "thermo-1", "property": "temperature"})
                print(reading.content[0].text)
    async with httpx.AsyncClient() as anonymous:
        print((await anonymous.post("http://127.0.0.1:8770/mcp/", json={})).status_code)


asyncio.run(main())
```

```text output
8 tools
thermo-1.temperature = ... Cel (simulated, valid, ... old)
401
```

Without the token the bridge answers 401 before any MCP traffic. The bridge speaks plain HTTP; put it behind TLS (a
reverse proxy) before it leaves the host.

## OpenAI: function tools

`tools_for_openai` returns the eight tools as function definitions in either API shape, with the MCP bridge's names,
descriptions and schemas (`strict` is false, because `arguments` and `program` are free-form objects). Pass a connected
client so that `bhms_run_program` appears only when the peer advertises programs. Both reference gateways support them.

```python run
import asyncio

from bhms.bridges.openai_tools import tools_for_openai
from bhms.client import Client


async def main():
    responses_shape = tools_for_openai(api="responses")
    chat_shape = tools_for_openai(api="chat")
    print(responses_shape[3]["type"], responses_shape[3]["name"], sorted(responses_shape[3]["parameters"]["required"]))
    print(chat_shape[3]["type"], chat_shape[3]["function"]["name"])
    async with await Client.connect("stdio:python examples/bhms/thermo_server.py") as client:
        print(len(tools_for_openai(client)), "tools for this server (it offers programs)")


asyncio.run(main())
```

```text output
function bhms_invoke ['action', 'arguments', 'device_id']
function bhms_invoke
8 tools for this server (it offers programs)
```

## OpenAI: the agent loop

`run_agent(client, model, task, budget)` sends the task with the tools, executes each tool call through the bridge one
at a time and in order (they are physical actions; `parallel_tool_calls` is off), feeds back `{summary, data}` or
`{summary, error}`, and stops at the model's final answer, when the token `budget` (input plus output, across all
requests) would be exceeded, or after `max_steps` tool calls. A tool call in a response that exhausted the budget is not
executed. `api="responses"` (default) or `api="chat"`; GPT-6-family models accept function tools only on the Responses
API.

Its `llm=` parameter takes any object with the OpenAI SDK's surface, which is how you test your agent wiring without a
network or a key. This scripted model asks for one reading and then answers:

```python run
import asyncio
import json

from bhms.bridges.openai_tools import run_agent
from bhms.client import Client


class ScriptedResponses:
    """Two Responses API turns: a function call, then a final message (the shapes the API returns)."""

    def __init__(self):
        self.requests = []

    async def create(self, **request):
        self.requests.append(request)
        if len(self.requests) == 1:
            return {"id": "resp_1", "usage": {"input_tokens": 900, "output_tokens": 30}, "output": [
                {"type": "function_call", "call_id": "call_1", "name": "bhms_read",
                 "arguments": json.dumps({"device_id": "thermo-1", "property": "temperature"})}]}
        result = json.loads(request["input"][0]["output"])
        return {"id": "resp_2", "usage": {"input_tokens": 1100, "output_tokens": 20},
                "output_text": f"The bench reads {result['data']['observation']['value']:.1f} Cel."}


class ScriptedModel:
    def __init__(self):
        self.responses = ScriptedResponses()


async def main():
    model = ScriptedModel()
    async with await Client.connect("stdio:python examples/bhms/thermo_server.py") as client:
        run = await run_agent(client, "scripted", "What is the bench temperature?", budget=10_000, llm=model)
    print([(step.tool, step.is_error) for step in run.steps])
    print(run.stopped, run.tokens, run.requests)
    print(run.final_text.startswith("The bench reads"))
    first = model.responses.requests[0]
    print(first["parallel_tool_calls"], first["input"][0]["content"])


asyncio.run(main())
```

```text output
[('bhms_read', False)]
final 2050 2
True
False What is the bench temperature?
```

With a real model (runs only when `OPENAI_API_KEY` is set; `OPENAI_MODEL` picks the model). The key is read from
`OPENAI_API_KEY` or `~/.config/hms/openai.env` and handed only to the OpenAI client; it is never logged or printed:

```python run requires=openai timeout=300
import asyncio
import os

from bhms.bridges.openai_tools import run_agent
from bhms.client import Client


async def main():
    async with await Client.connect("stdio:python examples/bhms/pump_server.py") as client:
        run = await run_agent(client, os.environ.get("OPENAI_MODEL", "gpt-5.4-mini"),
                              "Dispense 20 uL with pump-1, then report the total the pump has dispensed.", budget=40_000)
    for step in run.steps:
        print(step.tool, step.is_error, step.summary[:100])
    print(run.stopped, run.tokens, "tokens")
    print(run.final_text)
    assert run.stopped == "final" and any(s.tool == "bhms_invoke" and not s.is_error for s in run.steps)


asyncio.run(main())
```

### A bound limits one call, not a total

In a live run of an earlier version of this guide, asked to "dispense 600 uL; if that is not possible, dispense
nothing", gpt-5.4-mini read the pump's 500 uL maximum and dispensed 500 uL and then 100 uL. Each call was within its
bounds and honestly reported; the total was not what the task allowed.

What controls a total, from v0.2 on:

- **A budget of the agent's grant** (spec 7.4.1). A policy principal may carry cumulative budgets: an action pattern,
  the argument that is counted, a total and an optional rolling window. The server (or the gateway, across all its
  upstreams) reserves each call's amount when it admits the call, refuses a call that would exceed what remains with
  `OUT_OF_RANGE` before anything moves, and gives an amount back only when the outcome proves nothing happened: an
  `unknown` outcome counts as spent. `bhms_describe` shows the agent what remains, so it can plan within the total or say
  that it cannot.
- **A reviewed program under a program-scoped grant.** `programs:run:<digest>` lets the agent run exactly that program
  without a raw `invoke:` scope on its steps (BHMS-PRG-023): it cannot call the step's action directly, and a budget on that
  action still limits how often the program can run. Device servers and gateways can host [reviewed programs](programs.md).
- **The device or its driver**, which sees every call whoever makes it, remains the last line for limits that are physical
  (a syringe's volume, a reagent's stock).

The dispense run again, against a budget of 500 uL on the agent's grant:

```python run
import asyncio
import os

from bhms import DeviceServer, Range
from bhms.bridges.core import AgentBridge
from bhms.runtime.authority import Policy
from bhms.testing import connect

BUDGET = {"id": "dose", "action": "pump-1/dispense", "quantity": "/volume", "unit": "uL", "total": 500}


def build() -> DeviceServer:
    policy = Policy({"agent": {"uids": [os.getuid()], "scopes": ["read", "lease", "invoke:pump-1/*", "stop:pump-1"],
                               "budgets": [BUDGET]}}, trust_same_uid=False)
    srv = DeviceServer("dosing-bench", store=None, policy=policy)
    pump = srv.device("pump-1", name="Syringe pump", resources=["pump-1/plunger"])
    pump.report_alive()

    @pump.action(effect="irreversible", idempotency="relative", max_duration_ms=10_000)
    async def dispense(ctx, volume: Range(1, 500, unit="uL", step=0.1)) -> {"dispensed": "uL"}:  # noqa: F821
        """Dispense a volume."""
        return {"dispensed": volume}

    return srv


async def main():
    async with connect(build()) as client:
        bridge = AgentBridge(client)
        for key, volume in (("dose-1", 500), ("dose-2", 100)):
            print((await bridge.call("bhms_invoke", {"device_id": "pump-1", "action": "dispense",
                                                     "arguments": {"volume": volume}, "operation_key": key})).summary)
        print((await bridge.call("bhms_describe", {"device_id": "pump-1"})).block.splitlines()[-1])


asyncio.run(main())
```

```text output
pump-1.dispense op-... completed: dispensed 500 uL (effect unverified, ...)
Refused: pump-1/dispense needs 100 uL of budget 'dose', which has 0 uL left of 500 uL. Next: ask for at most 0 uL ...
budget dose: dispense /volume 0 uL left of 500 uL (in total); a call that may have acted counts
```

The second call reached nothing: the refusal is a JSON-RPC error with `mayHaveActed: false`, and its `bound` carries
`{"maximum": 0, "budget": {...}}` for programs that read it. A gateway takes the same `budgets` in its TOML policy
(`[principals.<name>] budgets = [{ id = "dose", action = "pump/*/dispense", quantity = "/volume", unit = "uL", total = 500 }]`)
and enforces them across every upstream.

Limits that belong to the instrument stay in its driver. A dispenser that enforces a batch total in its handler.
The refusal is a `DeviceFault` with the code that names the
cause (`OUT_OF_RANGE`), proof that nothing was dispensed, and `effect="none"`, so the operation ends `failed` with
`mayHaveActed: false`:

```python run
import asyncio

from bhms import BhmsError, DeviceFault, DeviceServer, Range
from bhms.testing import connect

BATCH_LIMIT_UL = 500.0


def build() -> DeviceServer:
    srv = DeviceServer("dosing-bench", store=None)
    pump = srv.device("pump-1", name="Syringe pump", resources=["pump-1/plunger"])
    pump.report_alive()
    batch = {"uL": 0.0}

    @pump.property(unit="uL", evidence="reported")
    def batch_total() -> float:
        """Volume dispensed since the batch was opened."""
        return batch["uL"]

    @pump.action(effect="irreversible", idempotency="relative", requires_lease=True, max_duration_ms=10_000)
    async def dispense(ctx, volume: Range(1, 500, unit="uL", step=0.1)) -> {"dispensed": "uL", "batch_total": "uL"}:  # noqa: F821
        """Dispense a volume. The batch may total at most 500 uL; a call that would exceed it is refused, nothing moves."""
        if batch["uL"] + volume > BATCH_LIMIT_UL:
            raise DeviceFault(f"{volume} uL would bring the batch to {batch['uL'] + volume} uL, above {BATCH_LIMIT_UL} uL",
                              code="OUT_OF_RANGE", effect="none",
                              proof=f"refused before the plunger moved; batch total {batch['uL']} uL",
                              hint="open a new batch (an operator action) or dispense less")
        # Count BEFORE moving: if the link drops mid-dispense (the driver raises DeviceLost, the outcome is unknown),
        # the volume stays counted, so no later call can push the real total over the limit.
        batch["uL"] += volume
        # ... the real driver moves the plunger here; a lost link propagates as DeviceLost ...
        return {"dispensed": volume, "batch_total": batch["uL"]}

    return srv


async def main():
    async with connect(build()) as client:
        lease = (await client.leases_acquire(["pump-1/plunger"], ttl_ms=30_000)).lease
        for key, volume in (("dose-1", 500), ("dose-2", 100)):
            op = (await client.actions_invoke("pump-1", "dispense", {"volume": volume}, lease_id=lease.lease_id,
                                              operation_key=key, wait_ms=5000)).operation
            error = (op.error.bhms_code, op.error.may_have_acted) if op.error else None
            print(volume, op.state, op.effect, error)
        print("total", (await client.properties_read("pump-1", "batch_total")).observation.value)


asyncio.run(main())
```

```text output
500 completed unverified None
100 failed none ('OUT_OF_RANGE', False)
total 500.0
```

In a real driver, count the volume before the plunger moves and treat an unknown outcome as dispensed: a dispense whose
reply was lost may have happened, so it must not give the volume back. The total must also survive a restart (keep it
with the device, or in a file next to the server's state), and opening a new batch is an operator action, not one the
agent can call.

`AgentRun` records every step (`tool`, `arguments`, `summary`, `is_error`), the tokens spent and why the loop stopped
(`final`, `budget`, `max_steps`). Use it to audit what an agent did; the server's journal has the authoritative record.

## Writing your own adapter

Use `AgentBridge` directly: `tool_definitions()` for names, descriptions and input schemas, and
`await bridge.call(name, arguments)` for a `ToolResult` (`summary`, `data` or `error`, `function_output()`). Keep the
rules above: one tool call at a time, the summary first, refusals as results rather than errors, no identity in tool
arguments. Then prove it: `bhms conformance agent-bridge` checks the reference bridge, and
`bhms conformance mcp:<your bridge command> --device <target>` checks an MCP bridge of your own
([running conformance](conformance.md)).
