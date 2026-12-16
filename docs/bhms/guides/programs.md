# Writing programs

This guide shows how to write a bounded program (a validated sequence of device steps that runs as one operation),
have the server check it before anything moves, register it so it can be run by digest, and offer it to an agent as a
tool. Programs are defined in [spec 8](../../../spec/bhms/08-programs.md); every block below is executed by the docs test.

A program is the right tool when several steps must run back to back with no round trip to a client in between (a
focus scan, a dispense-then-measure sequence), and when you want a reviewed sequence that a model can call by name
without composing it itself. A program runs inside one server: all its devices must be served by that server.

## A server with two devices

A focus axis and a camera that measures sharpness (simulated: sharpness peaks when the focus is at 2500 um). Save as
`scan_server.py`:

```python file=scan_server.py
import math
import sys

from bhms import DeviceServer, Range


def build(**options) -> DeviceServer:
    srv = DeviceServer("scan-bench", **options)
    focus = srv.device("focus-1", name="Focus axis", capabilities=["bhms.axis.linear"], resources=["focus-1/axis"])
    camera = srv.device("camera-1", name="Camera", capabilities=["bhms.sensor.image"])
    for device in (focus, camera):
        device.report_alive()
    z = {"um": 0.0}

    @focus.property(unit="um", evidence="simulated")
    def position() -> float:
        return z["um"]

    @focus.action(effect="reversible", idempotency="absolute", max_duration_ms=5000)
    async def move_to(ctx, position: Range(0, 5000, unit="um")) -> {"position": "um"}:  # noqa: F821
        """Move the focus to an absolute position."""
        z["um"] = position
        return {"position": position}

    @focus.action(effect="reversible", idempotency="relative", max_duration_ms=2000)
    async def move_by(ctx, distance: Range(-100, 100, unit="um")) -> {"position": "um"}:  # noqa: F821
        """Move the focus by a relative distance."""
        z["um"] = min(max(z["um"] + distance, 0.0), 5000.0)
        return {"position": z["um"]}

    @camera.property(unit="1", evidence="simulated")
    def sharpness() -> float:
        """Image sharpness, 0 to 1."""
        return round(math.exp(-((z["um"] - 2500.0) / 40.0) ** 2), 4)

    return srv


if __name__ == "__main__":
    build().run(sys.argv[1])
```

```sh run background wait=scan.sock
BHMS_STATE_DIR=$PWD/scan-state python scan_server.py unix:scan.sock
```

## The program

Steps are JSON objects. Values written exactly as `"${name}"` are references to inputs or saved results; there is no
string interpolation and no code. `deviceId`, `action` and `property` are always literals, so the server knows every
device, resource and duration before it starts. Save as `focus_scan.json`:

```json file=focus_scan.json
{
  "bhmsProgram": "2026-11-13",
  "name": "focus_scan",
  "description": "Move the focus to start, then step it up and record the sharpness after each step.",
  "input": {
    "type": "object", "additionalProperties": false, "required": ["start", "steps"],
    "properties": {
      "start": {"type": "number", "x-bhms-unit": "um", "minimum": 2000, "maximum": 3000},
      "steps": {"type": "integer", "x-bhms-unit": "1", "minimum": 1, "maximum": 20}
    }
  },
  "maxDurationMs": 120000,
  "steps": [
    {"kind": "invoke", "deviceId": "focus-1", "action": "move_to", "arguments": {"position": "${start}"}},
    {"kind": "repeat", "times": "${steps}", "as": "i", "steps": [
      {"kind": "invoke", "deviceId": "focus-1", "action": "move_by", "arguments": {"distance": 10}},
      {"kind": "read", "deviceId": "camera-1", "property": "sharpness", "fresh": true, "saveAs": "s"},
      {"kind": "assert", "predicate": {"op": "ne", "left": "${s.quality}", "right": "invalid"},
       "message": "sharpness unavailable"}
    ]}
  ],
  "output": {"lastSharpness": "${s.value}"}
}
```

Rules worth knowing before you write your own (all checked by the server):

- `repeat.times` is a literal (1 to 1000) or a reference to a required integer input whose schema has `minimum >= 1` and
  a `maximum`: the maximum is what the worst case is computed with.
- An argument that references an input is checked against the action's bounds through the input's own bounds: `start`
  above may range 2000 to 3000 um, inside `move_to`'s 0 to 5000 um. A wider input is refused at validation.
- The worst-case duration is the sum of the steps' bounds with every repeat multiplied out (an `invoke` counts its
  action's `maxDurationMs`, a `read` its `timeoutMs`, default 1000). Here: 5000 + 20 x (2000 + 1000) = 65000 ms, inside
  the declared 120000.
- A `saveAs` inside a `repeat` holds the last iteration's value after it; inputs and saved names share one namespace.

## Validation happens before the first step

A program that cannot fit its declared duration is refused with the computed bound, and nothing runs:

```python run
import asyncio
import json

from bhms import BhmsError
from bhms.client import Client


async def main():
    program = json.load(open("focus_scan.json"))
    program["maxDurationMs"] = 30_000
    async with await Client.connect("unix:scan.sock") as client:
        try:
            await client.programs_run(program=program, arguments={"start": 2400, "steps": 5})
        except BhmsError as refusal:
            print(refusal.bhms_code, refusal.field, refusal.bound, refusal.may_have_acted)
        print(len([op async for op in client.iter_operations()]), "operations")


asyncio.run(main())
```

```text output
OUT_OF_RANGE program.maxDurationMs 65000 False
0 operations
```

## Register and run by digest

Registration validates exactly as a run would and stores the program under its digest (sha256 over its canonical JSON).
Running by digest re-checks the caller's scopes, bounds and lease every time: registering grants nothing.

```python run
import asyncio
import json

from bhms.client import Client


async def main():
    program = json.load(open("focus_scan.json"))
    async with await Client.connect("unix:scan.sock") as client:
        info = (await client.programs_register(program)).info
        print(info.name, info.effect, info.worst_case_duration_ms, info.devices)
        run = await client.programs_run(digest=info.digest, arguments={"start": 2450, "steps": 5},
                                        operation_key="scan-1", wait_ms=10_000)
        op = run.operation
        print(op.kind, op.state, op.effect, op.result, op.progress)
        steps = [child async for child in client.iter_operations(parent_operation_id=op.operation_id)]
        print(len(steps), "step operations, keys", {s.key_origin for s in steps})


asyncio.run(main())
```

```text output
focus_scan reversible 65000 ['camera-1', 'focus-1']
program completed unverified {'lastSharpness': 1.0} steps_completed=16 steps_total=61
6 step operations, keys {'derived'}
```

`progress` counts executed steps against the worst case: 1 + 5 x 3 of at most 1 + 20 x 3. The registered `effect` is the most severe step effect; each `invoke` step is its own operation with a derived key, so
the run is idempotent as a whole (the same `operation_key` returns the same run) and every step is in the journal.
In a sequence, a failing step or false assertion ends the main body. Completed
effects remain in place. Check the device before running compensation.

## Bind a program to the instruments you reviewed

When a program passes a measurement from one device to another, check both
devices' units. A reference like `"${sample.value}"` copies the raw number.
For programs written for `2027-01-15` or later, put a `descriptionDigests`
map at the top level. Use the full device IDs as keys and the reviewed
`description.digest` values from `devices/describe` as values. Include
every device addressed by an action, read or wait, even in cleanup and
branches that might be skipped.

If validation returns `STALE`, review the changed description, including
units, limits and calibration. Check it with the intended runner's policy.
Bounds can change the digest seen through a gateway. Register the reviewed
revision and update any digest-specific grant. Replaying the original
operation key still returns the earlier result. A fresh run needs a new key.

See the [two-gateway experiment](../../validation/2026-12-12-bhms/README.md#replaying-a-program-after-an-instrument-changes-units)
for registration and replay with a restricted agent.

## Check a measurement before using it

A source can reproduce a bad reading exactly. Check the reference
instrument's result before setting the source, even if both use mW.
For a property, use a step like this in a v0.4 program.

```json file=reference_read.json
{"kind": "read", "deviceId": "reference", "property": "sample",
 "fresh": true, "requireQuality": "valid", "saveAs": "r"}
```

If acquiring the measurement takes an action, put the same check on the
action. Here the reference and source both declare mW.

```json file=reference_transfer.json
[
  {"kind": "invoke", "deviceId": "reference", "action": "expose",
   "arguments": {}, "requireQuality": "valid", "saveAs": "r"},
  {"kind": "invoke", "deviceId": "source", "action": "set_level",
   "arguments": {"level": "${r.value}"}}
]
```

The reference action must return `"quality": "valid"` or `"valid": true`
at the top level. If it returns both, they must agree. Missing, malformed
or negative indicators stop the sequence with `STALE`. Read the child
operation before retrying. The reference may already have taken an
exposure. A separate `require` can verify the action's effect. Check
freshness, units, evidence and range for your experiment as well.

Save the two examples as `reference_read.json` and `reference_transfer.json`.
This in-process simulation runs each against the same source. The property
reports a usable reading. The exposure reports an invalid one. In a third
run the property reading expires before the source can use it. Count
the actual settings to confirm that only the first run reached the source.

```python run
import asyncio
import json
from pathlib import Path

from bhms import DeviceServer, Range
from bhms.testing import connect


async def main():
    server = DeviceServer("transfer", store=None)
    reference = server.device("reference")
    source = server.device("source")
    settings = []

    @reference.property(unit="mW", evidence="simulated")
    def sample() -> float:
        return 34.0

    @reference.action(effect="reversible", idempotency="relative", max_duration_ms=1000,
                      output={"valid": bool, "value": Range(0, 100, unit="mW", nullable=True)})
    async def expose(ctx):
        return {"valid": False, "value": None}

    @source.action(effect="reversible", idempotency="absolute", max_duration_ms=1000)
    async def set_level(ctx, level: Range(0, 100, unit="mW")):
        settings.append(level)
        return {}

    reading = json.loads(Path("reference_read.json").read_text())
    transfer = json.loads(Path("reference_transfer.json").read_text())
    async with connect(server) as client:
        immediate = dict(transfer[1], maxSampleAgeMs={"r": 2000})
        delayed = dict(transfer[1], maxSampleAgeMs={"r": 50})
        for steps in ([reading, immediate], transfer, [reading, {"kind": "sleep", "durationMs": 100}, delayed]):
            program = {
                "bhmsProgram": "2027-01-15", "name": "match", "description": "Match a reference.",
                "input": {"type": "object", "properties": {}, "additionalProperties": False},
                "maxDurationMs": 5000, "steps": steps,
            }
            run = await client.programs_run(program=program, arguments={}, wait_ms=3000)
            op = run.operation
            print(op.state, op.error.bhms_code if op.error else "OK", len(settings))
    assert settings == [34]


asyncio.run(main())
```

```text output
completed OK 1
failed STALE 1
failed STALE 1
```

### Limit the age of a saved observation

A `read` with `maxAgeMs` checks the age when it returns. The saved
`"${r.ageMs}"` stays the same during a wait. On the consuming action,
`"maxSampleAgeMs": {"r": 2000}` requires the saved observation to be valid
and younger than two seconds, including elapsed time. A null age fails
the check. For two measurements, include both names and their budgets.
Use the original `read` or `waitUntil` name even after a conversion.
An action result has no standard observation clock and cannot be used
as an age source.

Leave time for the child action. Its deadline is capped by the first
sample to expire. A deadline can pass after dispatch, so inspect child
operations before trying again. For strict timing at a remote instrument,
enforce the limit there too. The [24-device study](../../validation/2026-12-12-bhms/README.md#using-a-saved-measurement-after-a-wait)
shows why the age check matters. After a restart, acquire a new observation
explicitly if the operation can safely repeat that read.

Adding the check changes the program digest. Validate it on the intended
coordinator and review the new digest before granting access. If a peer
lacks this option, use explicit `assert` steps for the indicators the
device declares or stop the workflow. Never silently drop the check.
See the [48-device transfer experiment](../../validation/2026-12-12-bhms/README.md#checking-measurements-before-setting-another-instrument).

## Convert a measurement before passing it on

A numeric reference such as `"${sample.value}"` retains the sample's
declared unit. A v0.4 program copying a value in µm directly into an action
that takes mm fails validation with `UNIT_MISMATCH`. Put `convertTo` on a
`let` step and reference the whole saved observation. The server can then
check both the reported unit and the quality. Use `"${distance}"` for the
converted number in a subsequent action.

This example sets the simulated focus axis to 2,500 µm and reads it in mm.

```python run
import asyncio

from bhms.client import Client


async def main():
    program = {
        "bhmsProgram": "2027-01-15", "name": "report_mm", "description": "Read position in mm.",
        "input": {"type": "object", "properties": {}, "additionalProperties": False},
        "maxDurationMs": 8000,
        "steps": [
            {"kind": "invoke", "deviceId": "focus-1", "action": "move_to", "arguments": {"position": 2500}},
            {"kind": "read", "deviceId": "focus-1", "property": "position", "fresh": True, "saveAs": "sample"},
            {"kind": "let", "expr": "${sample}", "convertTo": "mm", "saveAs": "distance"},
        ],
        "output": {"position_mm": "${distance}"},
    }
    async with await Client.connect("unix:scan.sock") as client:
        result = await client.programs_run(program=program, arguments={}, wait_ms=5000)
        print(result.operation.state, result.operation.result["position_mm"], "mm")


asyncio.run(main())
```

```text output
completed 2.5 mm
```

Only [registered units](../../../spec/bhms/04-devices.md#45-schemas-units-and-arguments)
of the same dimension can be converted. A stale or invalid reading stops
the sequence. Check the bounds on the receiving action and review any
arithmetic separately. Conversion leaves the original acquisition time
unchanged. The [calibration experiment](../../validation/2026-12-12-bhms/README.md#calibrating-instruments-in-different-units)
includes an independent meter that detected a source error after verification.

## Build a measurement program from a selection

To request measurements without writing program steps, give an agent a
`MeasurementCatalog` built from approved, complete device descriptions.
The Python SDK accepts numeric properties with registry units and passive
reads. It excludes commanded values and properties that require a lease.
The agent can choose a device, a property and a compatible unit per output.
The host must independently review that choice. A meter and reference can
report the same quantity but answer different questions.

This example requests two units for the position set above. The SDK reads
the property once and applies both conversions to that same observation.

```python run
import asyncio
import secrets

from bhms.client import Client, MeasurementCatalog
from bhms.protocol.canonical import digest


async def main():
    async with await Client.connect("unix:scan.sock") as client:
        desc = (await client.devices_describe("focus-1")).description
        catalog = MeasurementCatalog([desc])
        plan = catalog.plan({"measurements": [
            {"device": "focus-1", "property": "position", "unit": "mm"},
            {"device": "focus-1", "property": "position", "unit": "um"},
        ]})
        approved = [("focus-1", "position", "mm"), ("focus-1", "position", "um")]
        if plan is None or [(c.device_id, c.property, u) for c, u in plan.requests] != approved:
            raise ValueError("Review the measurement choices")
        program = plan.program
        check = await client.programs_validate(program, arguments={})
        if not check.valid or check.digest != digest(program):
            raise ValueError("Review the program against the current descriptions")
        key = secrets.token_hex(16)
        result = await client.programs_run(program=program, arguments={}, operation_key=key, wait_ms=5000)
        if result.operation.state != "completed":
            print(result.operation.operation_id, result.operation.state)
            return
        a, b = plan.readings(result.operation, operation_key=key)
        print(f"{a.value:g} {a.unit} = {b.value:g} {b.unit}")
        print(a.observation == b.observation, a.observation.evidence)


asyncio.run(main())
```

```text output
2.5 mm = 2500 um
True simulated
```

For another model provider, supply `catalog.choices()` and
`catalog.selection_schema()` as the context and response schema. Pass
the returned object to `catalog.plan()`. An empty array means the agent
abstained. Invalid choices raise `ValueError`. Keep the plan, including
its challenges, and the key for recovery. Rebuilding a plan creates new
challenges and a different digest. A pending, failed or uncertain operation
can have taken some samples. Check its status before doing more work.

`plan.readings` verifies the completed operation, key, program digest,
observation challenges, quality, evidence, schema, units and converted
numbers. Preserve original timing. Replaying a result cannot establish
present conditions or prove that separate readings were simultaneous.
For changing instruments, [check a station revision](connecting-agents.md#combine-measurements-from-several-instruments).
The [96-device trial](../../validation/2026-12-12-bhms/README.md#choosing-measurements-in-a-changing-lab)
shows how a completed program can still produce an unusable pair.

## Require a measured effect before another step

When a detector reading depends on a setting, inspect the first action's
`completionEvidence` and its verification method. In a program with
`bhmsProgram` set to `2027-01-15`, add `"require": {"effect": "verified"}`
to that `invoke` step alongside `arguments`. A program containing such a
step on a reported-only action is refused before execution. The focus
example above uses simulated position and has no measured completion.

If the measurement fails, the program fails with `UNVERIFIED`. Use
`operations/get` on the program, then on the step's `childOperationId`
to see the readings. The device may have acted. Check its state before
recovery. If you change the requirement on a registered program, review
and register its new digest. A modified program needs a new operation key.

See the [filter experiment](../../validation/2026-12-12-bhms/README.md#requiring-verification-in-a-multi-instrument-program)
for a working example with a second instrument.

## Recovering a measurement

An agent can call `programs/validate` with the reviewed program and its arguments
before submitting it. A grant for that digest applies to validation as well as
execution. Keep the same operation key across retries and look up the original
operation after a lost connection.

For simultaneous measurements, put disjoint instruments in `parallel` branches.
At the join, `appendTo` values follow the order of the branches in the program,
even when the instrument in the second branch finishes first. If one branch
fails, the coordinator interrupts the others and waits for them before cleanup.
A declared `finally` runs after ordinary cancellation. A device stop prevents
further dispatch. Cleanup can time out or fail, so inspect the parent and child
operations before relying on a final position or reading.

Check `capabilities.programs.resumable` and validate the specific plan before
setting `resumable: true`. Both SDKs support opt-in recovery on device servers
and gateways with durable journals. Memory-only coordinators refuse this flag.
By default a restart settles an interrupted program.

With opt-in, recovery retains the original time limits, principal, bounds and
budgets. Keep the same equipment connected. A gateway checks the upstream
identity, device description and retained events before continuing. This
includes stops, replacements, disconnections, device restarts and reports of
lost history from another gateway.
A restart invalidates a lease. An older checkpoint, a missing meter, a gap in
its history or an interrupted transaction can prevent recovery. Inspect the
recorded operation and children before starting another run. The
[four-meter example](../../validation/2026-12-12-bhms/README.md#restarting-a-four-meter-program)
shows what happens on either side of a parallel join.

An operator can stop an instrument directly during a run. Once the gateway
observes the request, it stops the entire program, even if that instrument
has already supplied its reading. This also skips `finally`. If the gateway
was down, the retained request prevents it from resuming the program.
Check the instrument's own stop outcome separately. An `unsupported` outcome
can still interrupt the program. Inspect the equipment and completed work
before deciding whether to start a new run. Retrying the original operation
key retrieves the original run. The [operator trials](../../validation/2026-12-12-bhms/README.md#stopping-an-experiment-at-the-instrument)
show the device counts and the program history for both paths.

## Programs as tools for agents

The agent bridge offers `bhms_run_program` when the server advertises programs, and `bhms_find` lists registered
programs next to devices. A model can fetch the grammar with `bhms_describe {"topic": "program-grammar"}`; a malformed
program is refused with the failing step's path and the grammar.

With [registry search](../../../spec/bhms/08-programs.md#851-optional-search-of-a-large-registry)
the server ranks matches before applying its page limit. The
[bridge also supports older peers](connecting-agents.md#find-and-review-a-saved-procedure).
In either case, follow every program cursor before deciding a name is unique.
This example checks the registered steps against the local file before running them.

```python run
import asyncio
import json
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.client import Client


async def main():
    async with await Client.connect("unix:scan.sock") as client:
        bridge = AgentBridge(client)
        try:
            found = await bridge.call("bhms_find", {"text": "focus"})
            print(found.summary)
            matches = list(found.data["programs"])
            seen = set()
            while cursor := found.data.get("nextProgramCursor"):
                if cursor in seen:
                    raise RuntimeError("registry cursor repeated")
                seen.add(cursor)
                found = await bridge.call("bhms_find", {"text": "focus", "program_cursor": cursor})
                matches.extend(found.data["programs"])
            program, = matches
            print(program["name"], program["digest"][:15])
            digest = program["digest"]
            inspected = await bridge.call("bhms_describe", {"program_digest": digest})
            assert inspected.data["info"] == program
            assert inspected.data["program"] == json.loads(Path("focus_scan.json").read_text())
            ran = await bridge.call("bhms_run_program", {"program_digest": digest, "arguments": {"start": 2480, "steps": 2},
                                                         "operation_key": "agent-scan-1", "wait_ms": 10_000})
            print(ran.summary)
            grammar = await bridge.call("bhms_describe", {"topic": "program-grammar"})
            print(grammar.summary)
        finally:
            await bridge.aclose()


asyncio.run(main())
```

```text output
1 device, 1 program: program "focus_scan"; focus-1 "Focus axis" online Next, use bhms_describe before acting
focus_scan sha256:...
program ... completed: lastSharpness 1 (effect unverified, ...)
program-grammar: the format of the program member of bhms_run_program follows
```

## Program-scoped grants

A principal with `programs:run` needs an `invoke:` scope for every step, so it may also call those actions directly.
A **program-scoped grant**, the scope `programs:run:<digest>`, authorizes exactly one reviewed program instead: the
agent can run that program (inline or by digest) and nothing else on its devices, because the digest fixes every step,
its device, action and literal arguments (spec BHMS-PRG-023). A changed program has another digest and is refused.
Leases, the principal's bounds, budgets and the hazardous-action rules still apply to every step:

```python run
import asyncio
import os

from bhms import BhmsError, DeviceServer, Range
from bhms.protocol.canonical import digest
from bhms.runtime.authority import Policy
from bhms.testing import connect

RINSE = {"bhmsProgram": "2026-11-15", "name": "rinse", "description": "Rinse the line with 50 uL.", "maxDurationMs": 10_000,
         "input": {"type": "object", "additionalProperties": False, "properties": {}},
         "steps": [{"kind": "invoke", "deviceId": "pump-1", "action": "dispense", "arguments": {"volume": 50}}]}


def build() -> DeviceServer:
    policy = Policy({"agent": {"uids": [os.getuid()], "scopes": ["read", f"programs:run:{digest(RINSE)}"]}},
                    trust_same_uid=False)
    srv = DeviceServer("rinse-bench", store=None, policy=policy)
    pump = srv.device("pump-1", name="Syringe pump", resources=["pump-1/plunger"])
    pump.report_alive()

    @pump.action(effect="irreversible", idempotency="relative", max_duration_ms=10_000)
    async def dispense(ctx, volume: Range(1, 500, unit="uL")) -> {"dispensed": "uL"}:  # noqa: F821
        """Dispense a volume."""
        return {"dispensed": volume}

    return srv


async def main():
    async with connect(build()) as client:
        op = (await client.programs_run(program=RINSE, arguments={}, wait_ms=5000)).operation
        print("reviewed program:", op.state)
        for what, call in (("raw dispense", client.actions_invoke("pump-1", "dispense", {"volume": 50})),
                           ("changed program", client.programs_run(program={**RINSE, "name": "rinse_more"}, arguments={}))):
            try:
                await call
            except BhmsError as exc:
                print(f"{what}: {exc.bhms_code}")


asyncio.run(main())
```

```text output
reviewed program: completed
raw dispense: UNAUTHORIZED
changed program: UNAUTHORIZED
```

With a budget on `pump-1/dispense` in the same grant, the reviewed program also cannot run more often than the total
allows: each step is charged when it is admitted.

## Leases in programs

When a step's action requires a lease, pass `lease_id` to `programs_run`: the lease must be the caller's, active, and
cover the union of those steps' resources. A step whose action does not require a lease but uses a resource the lease
holds runs under it too, and the lease must then cover all of that step's resources. `stop` of any device a running
program uses stops the program. See [leases and safety](leases-and-safety.md).

## Limits

The server advertises its program limits in `server/discover` (`capabilities.programs.limits`): at most 256 steps, a
repeat bound of 1000, nesting depth 4, 4096 executed steps in the worst case, 64 variables and 64 KiB of canonical JSON,
and a server-chosen largest `maxDurationMs` (the Python SDK's default is one hour; `DeviceServer(program_limits=...)`
lowers it). A gateway can coordinate a program across mounted servers. Use the device
identifiers returned by the gateway and check its advertised limits.
