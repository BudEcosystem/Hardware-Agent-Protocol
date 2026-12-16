# TypeScript SDK

This guide shows how to write a BHMS device server and a client in TypeScript with `@bhms/sdk` (`sdk/typescript`), and
how it interoperates with the Python tools: the `bhms` CLI, the MCP bridge, the gateway and the conformance runner all
work against a TypeScript server unchanged. The SDK follows the Python reference behaviour for behaviour (operations,
leases, stop, journal); its API is in the [TypeScript reference](../reference/typescript-api.md). Every block below is
executed by the docs test with Node.js 20.

## Install

The package is not published to npm yet; build it from the checkout and depend on it by path (not run by the docs
test, which uses the checkout's build directly):

```sh no-run
(cd sdk/typescript && npm ci && npm run build)        # Node.js >= 20
mkdir my-device && cd my-device
npm init -y && npm install ../sdk/typescript typescript @types/node
```

The project is ESM (`"type": "module"`) compiled with `tsc`. Save as `package.json` and `tsconfig.json`:

```json file=package.json
{ "name": "my-device", "private": true, "type": "module" }
```

```json file=tsconfig.json
{
  "compilerOptions": {
    "target": "ES2022", "module": "NodeNext", "moduleResolution": "NodeNext",
    "strict": true, "skipLibCheck": true, "outDir": "out", "types": ["node"]
  },
  "include": ["*.ts"]
}
```

## A device server

The same stage as the [quickstart](../quickstart.md), declared with method calls instead of decorators. Schemas come from
small builders (`range`, `num`, `int`, `str`, `bool`, `arrayOf`); every number needs a unit. Save as `stage.ts`:

```ts file=stage.ts
import { Canceled, DeviceServer, range } from "@bhms/sdk";

const srv = new DeviceServer("ts-stage", { instructions: "One simulated linear stage, stage-z, travel 0 to 200 um." });
const stage = srv.device("stage-z", {
  name: "Z stage", description: "Simulated motorised linear stage.",
  capabilities: ["bhms.axis.linear"], resources: ["stage-z/axis"],
});
stage.reportAlive(); // a real driver reports life when its link is up (or declares stage.liveness(...))
const z = { um: 0 };  // the simulation: replace with your driver

stage.property("position", { unit: "um", evidence: "simulated", description: "Current position of the carriage." }, () => z.um);

stage.action("move_to", {
  description: "Move the carriage to an absolute position.",
  effect: "reversible", idempotency: "absolute", maxDurationMs: 5000, cancel: "supported",
  input: { target: range(0, 200, "um") }, output: { position: "um" },
}, async (ctx, { target }) => {
  const start = z.um;
  for (let step = 1; step <= 10; step++) {
    if (await ctx.waitCancelled(10)) throw new Canceled({ effect: "unverified", detail: `stopped at ${z.um} um` });
    z.um = start + ((target as number) - start) * step / 10;
  }
  return { position: z.um };
});

stage.onStop({ evidence: "reported", maxDurationMs: 500 }, async () => { /* halt the motor */ });

await srv.run(process.argv[2]); // stdio by default; "unix:<path>" or "ws://127.0.0.1:<port>" listen
```

Compile it, and use it with the Python CLI exactly like a Python server (`stdio:<command>` starts it for the command):

```sh run requires=node
npx tsc -p tsconfig.json
bhms describe "stdio:node out/stage.js" stage-z
bhms call "stdio:node out/stage.js" stage-z move_to target=42.5 --key ts-move-1
```

```text output
action move_to(target: number um 0..200) effect=reversible repeat=absolute lease=no cancel=yes evidence=reported max=5s -> {position: number um}
property position: number um simulated observable
stop: supported (reported); on disconnect: unknown
stage-z.move_to op-... completed: position 42.5 um (effect unverified, ...)
```

## A client

`Client.connect` takes the same targets as the Python client (`stdio:`, `unix:`, `tcp://`, `ws://`); there is a typed
method for every protocol method, and errors are `BhmsError` with `bhmsCode`, `field`, `bound`, `mayHaveActed`, `retry` and
`hint`. Save as `client.ts`:

```ts file=client.ts
import { BhmsError, Client } from "@bhms/sdk";

const client = await Client.connect("stdio:node out/stage.js", { strict: true });
try {
  const { operation } = await client.actionsInvoke("stage-z", "move_to", { target: 120 },
    { operationKey: "ts-client-1", waitMs: 5000 });
  console.log(operation.state, operation.effect, JSON.stringify(operation.result));
  const again = await client.actionsInvoke("stage-z", "move_to", { target: 120 }, { operationKey: "ts-client-1" });
  console.log("replayed:", again.replayed, again.operation.operationId === operation.operationId);
  try {
    await client.actionsInvoke("stage-z", "move_to", { target: 500 });
  } catch (error) {
    if (!(error instanceof BhmsError)) throw error;
    console.log(error.bhmsCode, error.field, error.mayHaveActed);
  }
  const { observation } = await client.propertiesRead("stage-z", "position");
  console.log(observation.value, observation.unit, observation.evidence);
} finally {
  await client.close();
}
```

```sh run requires=node
npx tsc -p tsconfig.json
node out/client.js
```

```text output
completed unverified {"position":120}
replayed: true true
OUT_OF_RANGE arguments.target false
120 um simulated
```

`strict: true` validates every result against the schema, which is what you want in tests. The server's journal is
under `$BHMS_STATE_DIR` (default `~/.local/state/bhms`), like the Python SDK's; one server owns one state directory.

### Combine instrument readings

On BHMS v0.3 and later, use `client.readConsistent(revision, samples, { maxAgeMs: 500, timeoutMs: 2000 })`
for a station with a [qualified, non-reused revision](connecting-agents.md#combine-measurements-from-several-instruments).
Each `SampleRef` supplies `{ deviceId, property, digest }` from the approved instrument description.
Use a read-only connection. The timeout applies to each call. The helper checks the
pinned descriptions on both sides of a series of distinct challenged reads.
It rejects properties requiring a lease, transactional reads and commanded evidence.

The returned `ConsistentRead` includes `before`, `after` and `observations` in sample order.
Call `group.atUse()` before combining values. It rechecks every age, including
both revision observations. Discard the group on any failure. A station revision
cannot establish simultaneous acquisition or protect against an unobserved change.
The [simulated client](../../validation/2026-12-12-bhms/capture_splitter.mjs)
exercises the helper across both gateways.

### Find a saved program

For a registry with `client.discovered?.capabilities.extensions?.["io.bhms/registry.v1"]?.search === true`,
use `await client.programsSearch("polarimetry Indigo", { limit: 7 })`. Repeat the text
with each `nextCursor` passed as `cursor`. For other registries, use
`client.programsList` and filter locally. Both methods return metadata. Fetch
the full procedure with `client.programsGet(digest)` before selecting it.
The [agent bridge](connecting-agents.md#find-and-review-a-saved-procedure)
negotiates the search method itself.

## Everything else works unchanged

- **Agents**: `bhms mcp "stdio:node out/stage.js"` serves the agent tools for this server
  ([connecting agents](connecting-agents.md)).
- **Gateway**: an upstream `stdio = "node {config_dir}/out/stage.js"` ([deploying a gateway](gateway.md)).
- **Conformance**: the runner launches the SDK's conformance device with `--device-command`
  ([running conformance](conformance.md)):

```sh run requires=node timeout=300 exit=3
bhms conformance conformance-device --device-command "node sdk/typescript/dist/src/testing/conformanceDevice.js" --only lifecycle
```

```text output
requirements: ... passed, 0 failed, ... skipped, ...
claim core: NOT supported (0 MUST failed, ... MUST unproven) (... MUST rows need review evidence)
```

A run limited with `--only` proves only part of each profile, so nothing failed but the claims are not supported, and
the exit status is 3; the full run, which supports the claims, is in [running conformance](conformance.md).

## Mount several servers on a Node gateway

Import `Gateway` from `@bhms/sdk/gateway`. Give each gateway a stable, unique `gatewayId` and its own writable
`stateDir`. Call `await gateway.mountClient("rack", client)` with an authenticated, connected client. A device
named `axis-1` on that client becomes `rack/axis-1`. Use `await gateway.run("stdio")` for a trusted parent or
configure a listener with `gateway.run(url, { tls })`. Close it with `await gateway.close()`.
The [mixed simulator](../../validation/2026-12-12-bhms/serve_ts_gateway.mjs) shows both SDKs mounted together.

Configure the upstream to recognize its dedicated gateway credential. A TypeScript device server in an isolated
fixture can use `policy: gatewayPolicy` on the gateway-only connection. This policy permits the reserved `g-` keys.
Keep ordinary device clients on their own policy. On the downstream side, a single transport token gives callers a
shared identity by default. For multiple callers on a WebSocket or HTTP listener, pass a `principals` policy document
with separate token digests, scopes, bounds and optional budgets. Use `reloadPrincipals(document)` to replace that
policy after validating bounds against the mounted devices. The [gateway tests](../../../sdk/typescript/test/gateway_journal.test.ts)
exercise two callers using the same operation key.

### Keep an upstream connected

Use `const link = await gateway.manage("rack", { connect, expected })` for a supervised connection.
The host supplies `connect(signal)`, which must open a fresh, authenticated `Client` on each attempt.
Honor cancellation when opening the transport. Restrict the endpoint and verify its credentials in the host.
The optional `expected` object checks the reported server `name` and optionally `epoch` and `principal`.
These checks alone cannot authenticate equipment. See the [three-server lab](../../validation/2026-12-12-bhms/serve_managed_lab.mjs)
and the [WebSocket camera example](../../validation/2026-12-12-bhms/serve_vision_gateway.mjs).

For a known device key on `wss://` or `tcps://`, pass
`tls: { ca, spkiFingerprint }` to `Client.connect`. The fingerprint is `sha256:`
followed by the 64 lowercase hexadecimal digits of SHA-256 over the DER SubjectPublicKeyInfo.
Verify the expected value independently. Pinning keeps the certificate chain and hostname checks
and runs before sending the bearer on that connection. The [photometer gateway](../../validation/2026-12-12-bhms/serve_identity_lab.mjs)
uses a temporary CA and a pin supplied by the test controller. The Node client rejects a pin on other transports.

The call returns while equipment may still be offline. Use `await link.whenOnline(AbortSignal.timeout(5000))`
before starting an experiment. Monitor `link.state`, `link.connections` and `link.gaps`.
By default, retries start at 250 ms and back off to 15 seconds. The gateway probes every 5 seconds,
uses a 10-second timeout and limits ordinary requests to 32 per upstream. Adjust `retryMs`, `maxRetryMs`,
`probeMs`, `timeoutMs` and `maxInflight` per connection. A stop can still be requested at the limit.

The first accepted inventory pins the server name, epoch, reported principal and scope set,
event support and device contracts.
The gateway verifies each description digest. Event declarations may change and update the served digest.
A different control contract, identity or device set leaves the station unavailable until a matching inventory
returns. A device with a volatile epoch may need review on each reboot.

First contact starts at the head of the upstream event log. After a disconnect the gateway reads retained
pages from its checkpoint, subscribes and checks for replacements again before publishing online status.
An explicit `device.replaced` or lost history retires the entire namespace, even for identical descriptions.
A `device.fault` warning with `data.code = "UPSTREAM_EVENTS_GAP"` identifies missing history. The gateway
can report retained diagnostic faults on that page while the station stays offline. Servers without event
support cannot report a swap through this mechanism.

Inspect the instruments, unmount the affected namespace and assign a new one after approval. Review any
scope rules and programs that refer to the previous names. Older saved pins that lack the scope set also
require this migration. Retain the gateway journal so that outstanding operations remain traceable.

On an ordinary reconnect, the gateway tries to restore compatible passive observations. Affected leases, streams and running programs
end on link loss. Verify the equipment, acquire new leases and reopen streams explicitly.
Use `await gateway.unmount("rack")` to stop retries and remove the devices.

With `mountClient`, the host owns reconnection. If the live event subscription
ends unexpectedly, the gateway marks the mounted devices offline, discards
cached observations and interrupts affected programs, leases and streams.
Review the equipment, unmount the old client and mount a freshly authenticated
client. With a durable journal, `mountClient` saves a cursor even for a quiet
instrument when the authenticated server advertises events and has a recovery
identity. After a restart the gateway reads that history before exposing the
mounted devices online. A changed recovery identity or lost history produces
a `device.fault` with code `UPSTREAM_EVENTS_GAP` for each affected device.
If the server offers no event stream, the host needs a separate way
to detect interruptions. Use `manage` for automatic reconnects.

### Route images and other binary data

A driver can declare a camera output with
`camera.stream("preview", { mediaType: "image/jpeg" })`.
Look for `preview` in the device description under
`extensions["io.bhms/streams.v1"].sources`. For a one-frame agent tool,
see [capture one frame](connecting-agents.md#capture-one-frame-from-a-declared-channel).

For a longer feed on a connected client, pass
`{ closeOnDisconnect: client.supportsStreamCleanup }` as the third argument of
`client.streamsOpen("rack/camera", "preview", options)`. Always call
`await client.streamsClose(stream.streamId)` in a `finally` block. The option
also releases the queue if the connection goes away. Omit it when a later
request on another connection must keep using the handle. Stateless HTTP
supports only explicit close. A legacy upstream may retain a queue when its
link to the gateway breaks.

Read the `blobId` in a camera observation, completed action or stream frame with `client.blobsRead(id)`.
The gateway maps a reference
containing `blobId` and `mediaType` to its originating server. Only the recipient or an administrator can
read it. Deleting device-produced data requires an administrator. A full read checks the SHA-256 digest.
A range read checks the descriptor and byte count, so use a full read for independent integrity verification.

Use `client.blobsWrite(dataBase64, mediaType, { targetDeviceId: "rack/camera" })` to place an input on a
specific server. Without a target the gateway stores the bytes locally. Pass the returned gateway ID in
the `blobId` field of an action on that server. Raw upstream IDs are refused.
To send a frame across servers, use `streamsPush` on an authorized sink.
The gateway verifies and relays the bytes and rechecks the lease. A caller with `read` and `streams:write`
may write visible sinks. Prefer `invoke:rack/screen/image` to limit access to a single sink.
The proxy keeps up to 4,096 mappings. Upload, observation and stream mappings are temporary.
A keyed replay can restore a recorded action-result mapping after eviction or gateway restart,
subject to journal retention, expiry and availability of the original bytes.

For a live source, pass `onBinary` to `Client.connect` on a WebSocket and open the stream with
`delivery: "ws-binary"`. Match the decoded stream ID to the one returned by `streamsOpen`.
Use `decodeWsBinaryFrameExact` for lossless 64-bit sequence numbers and timestamps, or
`decodeWsBinaryFrame` for values that fit JavaScript safe integers. The [binary layout](../../../spec/bhms/16-streams-and-blobs.md#1631-binary-websocket-frames)
now includes the v2 flags byte on both SDKs. Upgrade older Node endpoints together.
The gateway pulls one inline frame at a time from the instrument, checks its byte count and digest,
and writes it to the viewer's socket. Upstream message limits still apply. This subscription ends
with the WebSocket. Use `streamsPush` for writing to a sink through the gateway.

Each stream and pipe opened over RPC belongs to the opening principal. Each additional
viewer opens its own stream. Explicit close discards queued camera frames. The device
server retains statistics for the last 64 closed streams. A gateway route ends at close.

For HTTP media on a device server, pass `authenticatePrincipal` to `serveHttpOctet`.
Map each bearer token to the same `Principal` as RPC and return `undefined` for unknown
credentials. This lets the listener enforce stream ownership, sink grants, lease admission
and blob creation and deletion permissions. Use the device server's own `streams` and
`blobs` objects. A boolean `authenticate` callback alone gives every accepted client
the same trusted access. Reserve it for a single trusted operator. The helper requires
TLS and authentication outside loopback.

### Restart the gateway

With a state directory, the gateway records the caller, request, resource claims and budget reservation before sending
an action. Keep the directory and gateway ID together across restarts. Call `manage` again with the same namespace
and a trusted connector to reuse its pin and event checkpoint. The gateway can look up a missing result in the
original upstream's journal when its server name, epoch and reported principal match. An unresolved effect
remains `unknown`. Check the operation and device state before issuing another
command. Without `stateDir`, a restart loses the gateway's mappings and changes its epoch.

**Upgrade caution** — Earlier TypeScript gateways generated different forwarded keys and kept the mappings in memory.
Drain work and reconcile outstanding commands before upgrading. Reusing an old key after the switch can execute
the action again. Active leases, subscriptions and media sessions must be established again after restart.

For a program written for `2027-01-15`, an `invoke` step can include
`require: { effect: "verified" }`. Use it on a measured action before a
dependent step. Check `programsValidate` before registering the program.
When a run fails with `UNVERIFIED`, look up the failed child's
`evidence.observations` with `operationsGet`. The measurements can help you
decide whether a recovery action is needed. See
[measured effects](programs.md#require-a-measured-effect-before-another-step).

Both the gateway and device server support opt-in program checkpoints with a
durable journal. At gateway startup, restore the program's mounts with
`manage` or `mountClient`. The gateway waits up to 10 seconds by default
(`GatewayOptions.programRecoveryMs`), limited by the original program deadline.
While the gateway waits, conflicting resources remain reserved. Each mount
needs a stable upstream identity and retained event history. A custom
`UpstreamTransport` must supply a `recoveryId` tied to the authenticated peer,
epoch, principal and scopes and support `events/read` to qualify.

The gateway checkpoints between completed top-level steps. A pause keeps its
original wake time. A crash during an exposure, a parallel block with unfinished
branches or cleanup can leave the run unable to resume. A changed instrument,
missing replacement history, a stop or an invalid lease also prevents recovery.
See [recovering a measurement](programs.md#recovering-a-measurement).

## Recovering a caller's operation

With a connected `Client` and built-in `node:sqlite`, an `AgentBridge` can
reserve caller keys in an `OperationJournal` before dispatch. A restarted
Python or TypeScript agent can open that file and request the original result
by key. This is separate from the gateway and device journals. See the
[setup and recovery example](connecting-agents.md#recover-a-command-after-an-agent-restart).

## Stopping an action during dispatch

The Node file journal writes an action intent and waits for asynchronous
`fsync` before calling the handler or forwarding the request. A second
connection can issue `stop` during that wait. An action already visible
as queued stays visible as `accepted` until the dispatch record is durable.
Use the original operation key to learn how the request settled. A stop
confirmation alone does not establish whether an earlier action had an effect.

Other file operations can still block the event loop, including appends,
rotation, lease counters, program writes and gateway outcome records.
The [simulator results](../../validation/2026-12-12-bhms/README.md#stopping-a-measurement-during-a-journal-write)
show the tested paths and timing limits.

## Reading a Compact v3 connection tag

The C firmware uses the SDK's HM frame codec. Request a tag by passing
`{ flags: HM_HELLO_SESSION_TAG }` to `encodeHmHelloReq` with a fresh nonzero
u32 nonce. Decode the reply with `decodeHmHello`. Check the requested nonce,
the commissioned digest and the `HM_V3_SESSION_TAG` bit of `hello.v3Caps`.
Require `frame.session === hmHelloSession(hello)`. Keep this value as a
`bigint` when encoding commands. A JavaScript number can lose upper bits.

The low 32 bits identify the board's boot epoch. The upper bits identify
the current tagged connection. A restart clears the tag. Discard obsolete
measurements and repeat HELLO if the session changes. A command may
already have executed, so check its outcome before sending more work.
See the [C simulator integration test](../../../sdk/typescript/test/v04_full_parity.test.ts)
and [wire layout](../../../spec/bhms/11-compact-binding.md#tagged-sessions).

## Differences from the Python SDK

- Declarations are method calls (`device.property(name, options, getter)`, `device.action(name, options, handler)`), and
  input schemas are member maps of builders (`{ target: range(0, 200, "um") }`) or full JSON Schemas.
- On Linux the journal lock is a kernel `flock(2)` held by a `flock(1)` helper; without `flock(1)` it falls back to a
  listening socket, which breaks BHMS-SEC-003 for stdio servers. See `sdk/typescript/README.md`.
- The Node SDK exports `Gateway` and `AgentBridge`. The Python CLI provides the MCP and OpenAI integrations.
- Named gateway bearer policies currently use WebSocket or HTTP. Raw TLS listeners use a shared token.
- Policy documents with `uids` are validated but not enforced (Node.js cannot read a Unix-socket peer's credentials).
