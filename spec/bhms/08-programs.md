# 8. Programs

A **program** is a bounded, validated sequence of steps over device actions and
properties. It is plain JSON, has no unbounded loops and no arbitrary code, and
is validated in full — structure, references, authority, envelopes, resources and
worst-case duration — before its first step runs. One operation represents the
run; each action step is its own child operation.

Programs are the vehicle for **programs as tools**: a validated program is
content-addressed by its digest, can be registered once, and is then invoked by
digest with new arguments. Its `name`, `description` and `input` schema are
exactly what a model needs to use it as a tool.

## 8.1 Capability

`capabilities.programs = {registry: bool, limits: ProgramLimits}` enables
`programs/run`. With `registry: true` the server also implements
`programs/register`, `programs/get` and `programs/list`.

*Why registration is a capability, not core:* running an inline program needs no
storage beyond the operation journal every server already has. A registry needs
a durable, content-addressed catalog and a listing surface, which belongs on
gateways and larger servers, not on every device server. Inline runs and
digest-based runs have identical semantics, so nothing a client can express
depends on the registry.

`ProgramLimits` (servers MAY advertise lower values, never higher):

| Limit | Value | Meaning |
|---|---|---|
| `maxSteps` | 256 | Step objects in the program after flattening nested bodies: every step object, including `repeat` containers, counted once |
| `maxRepeat` | 1000 | Upper bound of any `repeat.times` |
| `maxDepth` | 4 | Nesting depth of `repeat` |
| `maxExecutedSteps` | 4096 | Worst-case number of step executions with every repeat multiplied out (repeat containers themselves are not counted) |
| `maxVariables` | 64 | Inputs, `saveAs` names and repeat indices together |
| `maxProgramBytes` | 65536 | Canonical JSON size of the program |
| `maxDurationMs` | server-defined, ≤ 86 400 000 | Largest declared `maxDurationMs` accepted |

## 8.2 Program format

```json
{
  "bhmsProgram": "2026-11-13",
  "name": "focus_scan",
  "description": "Step the focus axis and record sharpness at each position.",
  "input": {
    "type": "object", "additionalProperties": false,
    "required": ["start", "steps"],
    "properties": {
      "start": {"type": "number", "x-bhms-unit": "um", "minimum": 0, "maximum": 5000},
      "steps": {"type": "integer", "x-bhms-unit": "1", "minimum": 1, "maximum": 50}
    }
  },
  "maxDurationMs": 120000,
  "steps": [
    {"kind": "invoke", "deviceId": "focus-1", "action": "move_to",
     "arguments": {"position": "${start}"}},
    {"kind": "repeat", "times": "${steps}", "as": "i", "steps": [
      {"kind": "invoke", "deviceId": "focus-1", "action": "move_by",
       "arguments": {"distance": 10}},
      {"kind": "read", "deviceId": "camera-1", "property": "sharpness",
       "fresh": true, "saveAs": "s"},
      {"kind": "assert", "predicate": {"op": "ne", "left": "${s.quality}", "right": "invalid"},
       "message": "sharpness unavailable"}
    ]}
  ],
  "output": {"lastSharpness": "${s.value}"}
}
```

| Member | Type | Required | Meaning |
|---|---|---|---|
| `bhmsProgram` | string | yes | Protocol version the program is written for |
| `name` | `^[a-z][a-z0-9_]{0,63}$` | yes | Tool-friendly name |
| `description` | string ≤ 1000 | yes | Untrusted text |
| `input` | JSON Schema (closed object) | yes | Schema of `arguments` |
| `maxDurationMs` | integer ≥ 1 | yes | Declared worst-case duration; enforced |
| `descriptionDigests` | map of device ID to digest | no | All reviewed descriptions for the steps, from `2027-01-15` |
| `steps` | `Step[]` (1–256) | yes | |
| `output` | `{name: Value}` | no | The run's `result` |

Step kinds:

| `kind` | Members | Worst-case duration |
|---|---|---|
| `invoke` | `deviceId`, `action`, `arguments`, `require?`, `maxSampleAgeMs?`, `requireQuality?`, `saveAs?` | action `maxDurationMs` |
| `read` | `deviceId`, `property`, `requireQuality?`, `maxAgeMs?`, `fresh?`, `challenge?`, `timeoutMs?` (default 1000, ≤ 60000), `saveAs` | `timeoutMs` |
| `waitUntil` | `deviceId`, `property`, `predicate`, `timeoutMs` (≤ 3 600 000), `pollMs?` (≥ 10), `saveAs?` | `timeoutMs` |
| `assert` | `predicate`, `message` | 0 |
| `sleep` | `durationMs` (1–3 600 000) | `durationMs` |
| `repeat` | `times` (1–1000 or `"${input}"`), `as?`, `steps` | `times` × body |

An `invoke` step in a program written for `2027-01-15` or later can
require verification before a dependent step runs. For example, a detector
reading may depend on the filter reaching its requested wavelength.

```json
[
  {"kind": "invoke", "deviceId": "selector/filter", "action": "tune",
   "arguments": {"target": 550}, "require": {"effect": "verified"}},
  {"kind": "read", "deviceId": "meter/transmission", "property": "sample",
   "fresh": true, "saveAs": "signal"}
]
```

The only allowed `require` value is the literal `{"effect": "verified"}`.
Without it a completed action with an unverified effect permits the sequence
to continue. A requirement applies to its own child. The program's aggregate
effect still includes all effectful children (BHMS-PRG-016).

### Measurement quality

An `invoke` or `read` step can require a usable measurement before the next
step starts. A reference instrument might report a power even when its
signal was too weak. A second instrument could reproduce that power
perfectly and still give the wrong experimental result.

```json
[
  {"kind": "invoke", "deviceId": "reference", "action": "expose", "arguments": {},
   "requireQuality": "valid", "saveAs": "r"},
  {"kind": "invoke", "deviceId": "source", "action": "set_level",
   "arguments": {"level": "${r.value}"}}
]
```

Use `"requireQuality": "valid"` on the step producing the measurement.
It checks the returned indicators at that step. The caller still needs
to check the quantity, its age at use, evidence, units and acceptable
bounds. An `invoke` can also specify `require` to verify its physical
effect. Either condition can fail independently.

### Sample age at use

A saved observation records its age at acquisition or retrieval. Waiting
does not change `"${r.ageMs}"`. In a long sequence the source might act
on a reference that has since expired. Use `maxSampleAgeMs` on the
consuming `invoke` to limit the age of specific saved observations.

```json
[
  {"kind": "read", "deviceId": "reference", "property": "sample",
   "fresh": true, "requireQuality": "valid", "saveAs": "r"},
  {"kind": "waitUntil", "deviceId": "source", "property": "ready",
   "predicate": {"op": "eq", "left": "${observed.value}", "right": true},
   "timeoutMs": 5000, "saveAs": "ready"},
  {"kind": "invoke", "deviceId": "source", "action": "set_level",
   "arguments": {"level": "${r.value}"}, "maxSampleAgeMs": {"r": 2000, "ready": 500}}
]
```

The two limits start with the ages reported by the reference and the
source. If the reference expires while waiting for readiness, the
program stops before setting the level. After a unit conversion, still
name the original observation. Select every sample the action depends
on. The executor does not infer dependencies from expressions or check
that the requested arguments were derived from those observations.

### Reviewed device descriptions

A program can depend on a specific instrument calibration or unit. A
reference such as `"${sample.value}"` copies a number without converting it.
A reviewed program can include `descriptionDigests` to prevent a later
change of units, bounds or action semantics from changing its behavior.
For the two steps above, the map has one entry for `selector/filter` and
one for `meter/transmission`. Each value is the full `description.digest`
served by `devices/describe` to the intended runner. A gateway can apply
different bounds for different principals. A reviewer's digest may therefore
differ from the runner's. A description digest alone cannot prove physical
identity or capture a change that leaves the description unchanged.

The map is part of the program object and therefore of its digest.
Omitting it retains the existing behavior of validating against the
available descriptions at run time. A client MUST NOT silently replace or
remove a reviewed digest when retrying a program.

### Units across instruments

In a program written for `2027-01-15`, a reference copies a value in
its declared unit. For instance, a meter might deliver 0.13 mW while a
source accepts µW. Passing `"${sample.value}"` directly would request
0.13 µW. Require an explicit conversion for this transfer.

```json
[
  {"kind": "read", "deviceId": "bench/reference", "property": "power",
   "fresh": true, "saveAs": "sample"},
  {"kind": "let", "expr": "${sample}", "convertTo": "uW", "saveAs": "target"},
  {"kind": "invoke", "deviceId": "bench/source", "action": "set_power",
   "arguments": {"level": "${target}"}}
]
```

`convertTo` is an optional literal UCUM code on a `let` step. The expression
references a **whole observation** saved by `read` or `waitUntil`, so the
executor can check the unit and quality. The converted value is a number
in the requested unit. The example passes 130 to the source. No unit is
inferred for an arithmetic expression. A conversion does not establish
freshness, transform a coordinate frame or change measurement evidence.
Use age controls on acquisition and check independent evidence where needed.

### Acquisition and references

A `read` step accepts a literal challenge under the observation rules in §5.
To recover a series of transaction reads after a caller restart, use a keyed
program with a distinct challenge per acquisition and include the full
observations in `output`. A repeated step with a fixed challenge reuses
that nonce. Choose separate steps for distinct challenges. A lookup of a
completed program returns the original results. The timestamps, ages and
challenges in the results describe the original acquisition. They do not
establish the current state of a device. A program can consume samples
while its aggregate action effect is `none` (§8.4).

Every step MAY carry `id` (`^[a-z][a-z0-9_]{0,63}$`, unique) for diagnostics.

**Values and references.** Inside `arguments`, predicate operands, `output` and
`repeat.times`, a string that is exactly `${path}` is a reference and is replaced
by the referenced value (type preserved). `path` is a variable name followed by
`.member` or `[index]` selectors. There is no string interpolation; a literal
string that starts with `${` is written with a leading `$` doubled (`"$${x}"`).
Variables are: program inputs, `saveAs` names (an `invoke` saves the action
`result`; a `read` or `waitUntil` saves the `Observation`), repeat indices (`as`,
0-based integers) and, inside a `waitUntil` predicate only, `observed` (the
latest observation).

**Scope.** Inputs and `saveAs` names share one program-wide namespace. A
`saveAs` inside a `repeat` body is one definition that is reassigned on every
iteration: later steps of the same iteration see this iteration's value, and
after the `repeat` the variable holds the value from the last iteration (a
`repeat` always runs at least once, BHMS-PRG-003). A `saveAs` is visible only to
steps after it in document order (including steps after its enclosing
`repeat`), never to earlier steps of the next iteration before it is reassigned.
A repeat index (`as`) is visible only inside its own body. `observed` is visible
only inside its `waitUntil` predicate.

`deviceId`, `action` and `property` are always literals, so devices, resources
and durations are known before the run.

**Predicates.** `{op, left, right}` with `op` ∈ `eq`, `ne`, `lt`, `le`, `gt`, `ge`;
`{op: "within", left, right, tolerance}` (|left − right| ≤ tolerance);
`{all: [P…]}`, `{any: [P…]}` (1–16 members); `{not: P}`. Nesting depth ≤ 4.
`eq`/`ne` compare canonical JSON; the ordering operators and `within` require
numbers.

## 8.3 Validation

**BHMS-PRG-001** A server MUST validate the whole program and its arguments before
starting any step, and MUST refuse an invalid program with a JSON-RPC error
(`INVALID_ARGUMENT` or `OUT_OF_RANGE`, `field` as a path into the program such as
`program.steps[1].steps[0].arguments.distance`) without creating an operation.

For a program with `descriptionDigests`, the server MUST require
`bhmsProgram` version `2027-01-15` or later and a nonempty map covering
exactly the distinct device IDs named by `invoke`, `read` and `waitUntil`
in every branch, loop and `finally` block. Missing or extra entries are
`INVALID_ARGUMENT`. During validation, registration and admission of new
work, compare each value to the current description served to the caller.
Apply the normal visibility checks. A mismatch MUST be refused with
`STALE`, the field `program.descriptionDigests.<deviceId>`, the current
digest in `bound` and no operation or acquisition. Lookup of a previously
admitted operation takes precedence (BHMS-OPS-033).

For each `invoke` with `require`, including nested steps and cleanup, the
server MUST check the program version and the action's `completionEvidence`
at validation. A program written for an earlier version MUST be refused
with `INVALID_ARGUMENT`. An action without measured completion cannot meet
this requirement. Refuse it with `UNSUPPORTED` (BHMS-OPS-007) at the step's
`require` path, before any step runs. Recheck on admission of the child.

**BHMS-PRG-002** Validation MUST reject: unknown step kinds or members; unknown
devices, actions or properties; references to undefined variables or variables
defined later; a variable name defined twice (including shadowing an input);
predicates nested deeper than 4; and any limit of §8.1 exceeded.

**BHMS-PRG-003** A `repeat.times` reference MUST name a required integer input
whose schema `minimum` is at least 1 and `maximum` at most `maxRepeat`;
validation MUST use that maximum for worst-case calculations. (An input that
allows 0 is refused, so every `repeat` body runs at least once and variables
saved inside it are always defined after it.)

**BHMS-PRG-004** The server MUST compute the worst-case duration as the sum, over
the flattened steps with repeats multiplied out, of the per-kind durations in
§8.2, and MUST refuse the program with `OUT_OF_RANGE`
(`field: "program.maxDurationMs"`, `bound` the computed value) when it exceeds the
declared `maxDurationMs`, or when the declared value exceeds
`limits.maxDurationMs`.

**BHMS-PRG-005** For every literal argument the server MUST check the action
`input` and the caller's effective envelope at validation time. For every argument
that is exactly a reference to a program input, the input's bounds MUST lie
inside the action's effective envelope for that argument; otherwise validation
MUST fail with `OUT_OF_RANGE`. Arguments built from saved results MUST be checked
when the step is admitted.

From program version `2027-01-15`, when a numeric action argument is
an exact reference with a known declared unit, compare the units at
validation. This includes references inside argument objects, arrays and
quantity values. Follow `properties` and `items` in input and action result
schemas, `.value` of saved observations, direct reference aliases in `let`,
converted values and indexed `appendTo` members. If a known source unit
differs from the declared target unit, the server MUST refuse with
`UNIT_MISMATCH` at the argument path and the target unit in `bound`.
The server does not convert implicitly. A bare literal still uses the
declared unit. This rule does not establish dimensional correctness of
formulas, untyped results or arbitrary JSON Schema alternatives.

For `let.convertTo`, the server MUST validate that the program is v0.4 or
later, that `expr` refers directly to a whole observation with one known
numeric source unit and that both units occur in the registry table in
[§4.5](04-devices.md#45-schemas-units-and-arguments). Reject violations
with `INVALID_ARGUMENT`. Reject incompatible dimensions with
`UNIT_MISMATCH` at `convertTo`. Check this before work starts, including
in branches and cleanup.

For `requireQuality`, the server MUST check the entire program, including
branches and cleanup, before starting work. Only the literal `"valid"` on
a `read` or `invoke` in a program for `2027-01-15` or later is allowed.
Refuse other uses with `INVALID_ARGUMENT` at the offending step or member.

For `maxSampleAgeMs`, the server MUST validate the entire program before
starting work. The optional member belongs only to `invoke` in a program
for `2027-01-15` or later. It maps 1–256 literal variable names to integer
budgets of 1–86 400 000 ms each. Each name MUST be in scope and defined by
an earlier `read` or `waitUntil` through `saveAs`. Reject inputs, action
results, aliases, selectors, lists and other invalid uses with
`INVALID_ARGUMENT` at the offending step or member.

**BHMS-PRG-006** Before the first step, the server MUST verify that the caller has
`programs:run` and an `invoke` scope for every `invoke` step and every fresh
`transaction` read — or the program-scoped grant for the program's digest, which takes
the place of both (BHMS-PRG-023) — and that `leaseId` (when any step's action requires a lease)
is an active lease of the caller covering the union of those steps' resources.
A step whose action does not require a lease but uses a resource that `leaseId`
holds runs under that lease (BHMS-LSE-014); the lease MUST then cover all of that
step's resources, otherwise `programs/run` is refused with `LEASE_CONFLICT`,
`field: "leaseId"`, `bound` listing the resources the lease lacks, and a message
naming the step. (A step on resources leased by someone else fails when it is
reached, like any action.)

**BHMS-PRG-007** The program `digest` MUST be the BHMS digest of the program
object. Two programs are the same program exactly when their digests are equal.

**BHMS-PRG-023** A **program-scoped grant** `programs:run:<digest>` (since 2026-11-15)
authorizes running exactly the program with that digest, inline or by registered digest,
without `programs:run` and without an `invoke` scope on its steps: a run under it is
authorized for that program's steps and nothing else. Because `deviceId`, `action` and
`property` are literals in every program (§8.2), the grant names each step's action
literally, which satisfies BHMS-AUTH-003 for a hazardous step. Everything else still
applies to every step as to any action: leases (BHMS-PRG-006, BHMS-LSE-010/014, so a
hazardous step needs its lease, BHMS-DEV-033), the effective envelope with the principal's
policy bounds (BHMS-AUTH-010, BHMS-PRG-005), budgets (§7.4.1), `requiresFresh`, inhibition
and capacity. A program with another digest — any change, even of its name or description —
MUST be refused with `UNAUTHORIZED` naming the scope it would need, and the grant MUST NOT
authorize any `actions/invoke`, fresh `transaction` read or other program. Registration
grants nothing (BHMS-PRG-021): the grant comes from the policy, written by whoever reviewed
the program. A server that honours program grants advertises `capabilities.programs.grants:
true` to 2026-11-15 requests.

A reviewed program can therefore be an agent's safety boundary: an agent whose principal
holds `programs:run:<digest>` and `read` (and `lease` when a step needs one) can run the
reviewed dose, scan or sequence, and nothing else on those devices; with a budget on the
step's action (§7.4.1) it cannot run it more often than the total allows.

## 8.4 Execution

**BHMS-PRG-010** Steps within a sequence MUST execute in order. A v0.3
`parallel` step permits concurrency between branches, with each branch executing
its own sequence in order. Each
`invoke` step MUST create a child operation with `parentOperationId` set,
`keyOrigin: "derived"` and `operationKey` = `"d-"` followed by the first 40 hex
digits of sha256(`parentOperationId + "/" + executionPath`), where
`executionPath` lists step indices and repeat iterations (`"1/3/0"`).

For a program with reviewed descriptions, the server MUST recheck the
relevant device before each acquisition and before using its result.
An `invoke` step carries the matching `descriptionDigest` in its child
intent. Gateways compare the externally served digest and forward the
corresponding upstream digest. On a mismatch during execution, stop the
affected sequence with `STALE` under BHMS-PRG-011. A reading already in
flight may have consumed a sample.

For a `let` with `convertTo`, the server MUST fail the step with `STALE`
unless the observation has valid quality and a numeric value. A unit
different from the one used in validation MUST fail with `UNIT_MISMATCH`.
Apply registry factors and offsets to the shortest decimal representation
of the number, rounding once to nearest binary64 with ties to even. If the
result overflows or a nonzero result rounds to zero, fail with
`OUT_OF_RANGE`. Subsequent actions still enforce all their own bounds.

Before admitting a child with `maxSampleAgeMs`, the coordinator MUST
check every named observation in the current execution context. Require
valid quality and a known age. Add elapsed monotonic time since the
coordinator received the observation to its reported `ageMs`. Each
sample MUST have positive time left. If any check fails or the age
cannot be established, fail the step with `STALE` before child admission.
This includes a restored observation without a continuous age bound.
Do not reset a timer on assignment, parallel join, checkpoint or restart.
Do not silently read again. An explicit later acquisition has its own
age. Preserve the original observation in variables, output and replay.

The earliest sample expiry MUST also bound the child deadline at the
coordinator. Apply §6 deadline behavior if that deadline expires during
admission, dispatch or execution. A forwarding coordinator checks again
before sending and limits the forwarded relative deadline to the time
available when preparing the upstream request. Network and downstream
processing have their own timing uncertainty. A relative deadline alone
cannot establish the age at a remote physical effect. Enforce any such
requirement locally at the instrument. `maxSampleAgeMs` contributes to the
program digest and MUST NOT appear as a member of `actions/invoke`.
Omitting it adds no age check on saved values.

When `requireQuality` is present, the program executor MUST check the
result after a successful acquisition or completed child and before
assignment, append, checkpoint or step completion. Check even if the
program discards the result.

- A `read` requires an observation with `quality` equal to `"valid"`.
- An `invoke` requires a result object with at least one top-level
  [measurement indicator](04-devices.md) (BHMS-DEV-035). Each supplied
  `quality` MUST equal the string `"valid"` and each supplied `valid`
  MUST equal the boolean `true`. Do not infer quality from effect
  evidence, nested members, nonzero numbers or truthy strings.

If this check fails, the step MUST fail with `STALE` under BHMS-PRG-011.
Keep the completed child, its original result, effect and evidence.
Account for dispatched actions and potentially consuming reads as usual.
The field contributes to the program digest. It is local to the executor
and MUST NOT be forwarded as a child request parameter. When omitted,
the step retains its existing behavior, allowing programs to inspect and
branch on poor quality explicitly.

When the step specifies `require`, the server MUST include it in the child
intent digest and operation and forward it on every device hop. A completed
child MUST meet the requirement (BHMS-OPS-007). A failed verification
preserves the observations in the child operation. The caller can find that
operation via `childOperationId` in the program history.

**BHMS-PRG-011** When a step fails, the program MUST start no further main
step. The v0.3 cleanup rules below apply to a declared `finally` block. The
program operation ends `failed` with the step's error (`mayHaveActed: true` if any
effectful step was dispatched), or `unknown` if the failing step is `unknown`.
Completed effects are never rolled back; compensation is a new program.

**BHMS-PRG-012** A server MUST enforce the declared `maxDurationMs` at run time:
when it elapses, no further step starts, a running step is cancelled where
supported, and the program ends `failed` with `DEADLINE_EXCEEDED` (or `unknown`).

**BHMS-PRG-013** A `waitUntil` step MUST evaluate its predicate only on
observations with `quality: "valid"`, and MUST fail the program with
`DEADLINE_EXCEEDED` (`mayHaveActed` per earlier steps) when `timeoutMs` elapses.
An `assert` whose predicate is false MUST fail the program with `STALE` and the
assert's `message` as `hint`.

**BHMS-PRG-014** `operations/cancel` on a program operation MUST stop further
main steps and forward the cancellation to all running children. `stop` of a
device used by a running program MUST stop the program and prevent further
dispatch, including cleanup on any branch.

This includes a stop observed through the upstream event stream (§9.2).
The program uses the devices in its plan, including an instrument that
already finished its part. On observing a request, interrupt the whole
program even if the instrument reports `unsupported`. Do not send a second
physical stop in response to the event. A program interruption alone
provides no evidence that equipment has halted.

**BHMS-PRG-015** The program operation's `history` MUST contain a `step` entry for
every started step (with `stepIndex` and, for `invoke`, `childOperationId`), and
`progress` MUST report steps completed and the worst-case total.

**BHMS-PRG-016** The program operation's `effect` MUST be `none` if no effectful
child was dispatched, `unknown` if any child is `unknown`, `verified` if every
effectful child is `verified`, and `unverified` otherwise. Its `result` is the
evaluated `output` (or `{}`).

**BHMS-PRG-017** By default a server MUST NOT resume a program after a restart.
The only exception is a valid opt-in checkpoint as described below for v0.3
and later. After children have been handled per BHMS-OPS-080, each unsettled
program operation that cannot resume MUST be settled from its step history:

- if no step had started (`accepted`), the program becomes `rejected` with
  `INTERNAL` and `mayHaveActed: false`;
- if a child is `unknown`, the program becomes `unknown` (error per
  BHMS-OPS-004);
- otherwise (a crash between steps, or the current child is terminal) the program
  ends `failed` with `INTERNAL`, message "server restarted during the program",
  `mayHaveActed: true` if any effectful child was dispatched, and a hint naming
  the last completed step (`stepIndex`). It never ends `completed` after a
  restart, because saved variables and `output` are not durable in v0.1.

When the `unknown` children of an `unknown` program are all reconciled, the
server MUST settle the program the same way (a `reconciliation` entry, then
`failed` with `INTERNAL`). A program therefore never stays `unknown` longer than
its unknown children.

In `2026-12-15` (Programs v0.3), programs retain strict bounding (compile-time
worst-case step/duration caps and acyclic control graphs) while adding structured
branching and safety cleanup constructs:
- `if` (`predicate`, `then` steps, optional `else` steps) — worst-case duration
  and executed steps count `max(duration(then), duration(else))`;
- `let` (`name`, `expr` over finite numbers, booleans, strings, arrays, and
  `${var}` references, evaluated without arbitrary code execution);
- `appendTo` on `invoke`/`read`/`waitUntil`/`let` steps to collect iteration results
  into a bounded list variable;
- `breakIf` (`predicate`) inside `repeat` to exit scanning/calibration loops early;
- `parallel` (`branches` of step arrays whose expanded `ResourceTopology` sets are
  strictly pairwise disjoint);
- `finally` (top-level cleanup step block executed when any preceding step runs, even
  after failure or cancellation within an optional `cleanupDurationMs` budget); and
- opt-in `resumable: true` durable checkpoints between steps (default `false`,
  preserving BHMS-PRG-017 no-resume-by-default semantics unless the program explicitly
  opts in and steps carry idempotent replay semantics).

### Parallel results, cleanup and restart

Each parallel branch sees the variables at entry and its own writes. After a
successful join, merge saved values and concatenate each branch's additions to
an `appendTo` list in branch declaration order. Preserve the existing list
prefix once. On failure, interrupt unfinished siblings and account for their
outcomes before cleanup or parent settlement. Unknown child outcomes take
precedence over ordinary failures.

Run declared cleanup once after the main body succeeds, fails or is ordinarily
canceled, provided execution started. The remaining program deadline still
applies. An explicit `cleanupDurationMs` can only shorten it. A cleanup failure
precludes a successful result. A device stop or coordinator shutdown does not
start cleanup. A restart during cleanup does not re-enter the main sequence.

For a program requesting `resumable: true`, check
`capabilities.programs.resumable` before dispatch. A coordinator without this
capability reports `UNSUPPORTED`. A checkpoint belongs to one admitted operation,
program digest and set of devices. Resume only with the recorded principal,
bounds and budgets, matching device contracts and upstream identities, no
outstanding cancellation or invalid lease, and time left on the original clock.
Include downtime when computing the remaining duration and request deadline.

A gateway may allow a bounded interval for its host to restore mounts within
that deadline. Preserve resource claims and honor stops and cancellation while
waiting. A matching address, device identifier and description alone cannot
exclude replacement. For example, a gateway using event history to establish
continuity checks the saved upstream cursor for replacements and gaps before
resuming. A lost interval leaves continuity unproven.

Check the entire retained interval since admission for stop requests that
cover any device in the program. Such a request precludes resume, including
when another controller issued it while the gateway was down. Settle the
program under BHMS-PRG-017. A stop confined to other devices, a request
before admission or a marked follow-up alone (§9.2) does not invalidate
the checkpoint.

Continuity extends through intermediate gateways. An observed
`device.offline`, a `device.epoch` restart or a `device.fault` with code
`UPSTREAM_EVENTS_GAP` (§9.2) for a participating instrument breaks that
continuity. Interrupt further dispatch, including cleanup, when it happens
during execution. If the evidence is discovered when checking a checkpoint,
settle under BHMS-PRG-017 even if the instrument is online again. Preserve
the completed steps and their child outcomes in both cases. These signals
do not establish that a physical stop occurred.

A checkpoint records completed work, including the associated child operation
identifiers, and the values and control decisions needed to continue.
A count of started steps cannot identify the last completed step in parallel
branches. Record the actual completion index with progress so the restart hint
can identify the last finished step. A checkpoint with fewer completed steps
than the operation record may lack a measurement even when every child matches.
Execution can restart only at a boundary where replay is
idempotent. A missing or damaged record, an unaccounted child operation, or an
interrupted acquisition that may consume a sample requires settlement under
BHMS-PRG-017. A transaction read can have an effect even on a cache miss.
In this case report `mayHaveActed: true` on failure. The aggregate `effect`
continues to describe child operations per BHMS-PRG-016.

## 8.5 Methods

- `programs/run {program | digest, arguments, operationKey?, leaseId?, deadlineMs?, waitMs?}`
  → `{operation, replayed}`. Exactly one of `program` and `digest`.
- `programs/register {program}` → `{info: ProgramInfo}`; validates exactly as
  `programs/run` would (using the caller's authority for envelopes) and stores
  the program. Registering an already registered digest returns the same info.
- `programs/get {digest}` → `{program, info}`.
- `programs/list {cursor?, limit?}` → `{programs: ProgramInfo[], nextCursor?}`.

`ProgramInfo = {digest, name, description, input, effect, worstCaseDurationMs,
maxDurationMs, stepCount, maxExecutedSteps, devices, resources, requiresLease}`,
`effect` being the most severe action effect class among its steps.
In `2026-12-15`, aggregating gateways MUST expose `programs/run`,
`programs/register`, `programs/get`, and `programs/list` across downstream devices and
honour `programs:run:<digest>` grants alongside policy bounds narrowing.

**BHMS-PRG-020** A `digest` that is not registered MUST be refused with
`INVALID_ARGUMENT`, `field: "digest"`. Registered programs MUST be immutable.

**BHMS-PRG-021** Registration MUST NOT grant authority: running a registered
program re-checks the runner's scopes, envelope and lease (BHMS-PRG-005,
BHMS-PRG-006) at each run.

**BHMS-PRG-022** Idempotency for `programs/run` follows §6.4 with the intent
`{method, digest, arguments, deadlineMs?}`; an inline program and its registered
digest with the same arguments are the same intent.

### 8.5.1 Optional search of a large registry

A server or gateway with `programs.registry` can advertise
`capabilities.extensions["io.bhms/registry.v1"].search = true` (§3.10).
The reference implementations also publish `ownerEpoch` alongside `search`.
When present it must equal the discovery result's `epoch` to use the method.
A different value can indicate an advertisement copied from an upstream.
The extension supplies one read-only method,
`io.bhms/registry.v1/search {text, cursor?, limit?}`. Use the ordinary request
metadata. The input conforms to `ProgramsSearchParams` and the response to
`ProgramsListResult`. A gateway searches the registry it serves. It does not
send this request on to the equipment. The same `read` permission as for
`programs/list` is required. A match grants no permission to execute.

Search the program name and description using the word rules of BHMS-DEV-013.
Count each distinct matching word once, even if both fields contain it. Discard
zero scores. Rank all matches by decreasing score with ascending digest as a
tie breaker, then apply the requested page size and server limit. With no
explicit limit use up to 100 results within that limit. This search order is
specific to the extension. Ordinary `programs/list` retains its digest order.

The first page fixes the set of registered programs for the rest of the search.
A new search includes subsequent registrations. Cursors are opaque, local to
the registry, caller and exact text. Repeat the same text and copy `nextCursor`
unchanged to `cursor`. The page size may change. Reject an invalid, expired or
foreign cursor with `INVALID_ARGUMENT`, field `cursor`. A server restart may
invalidate cursors. Restart the search from its first page after losing a
cursor. Do not continue across different methods or principals.

## 8.6 Control flow and validation

**BHMS-PRG-024** From `2026-12-15`, servers advertising programs.v3 MUST preserve branch selection, loop termination and append order in bounded control flow.

**BHMS-PRG-025** From `2027-01-15`, a server advertising programs MUST report an invalid program as invalid during preflight without starting an operation.

Use `programs/validate` with a `program` and optional `arguments`. The result includes
`valid` and may include `issues` or a digest. Apply the same exact program grant
and input checks used at admission when arguments are supplied. A program grant
also applies when validating the program without arguments. Validation reserves no resources and
provides no guarantee that a later run will be admitted.
