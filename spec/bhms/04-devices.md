# 4. Devices

A device is described twice: a **`DeviceSummary`** small enough to put dozens in
a model's context (returned by `devices/list`), and an immutable
**`DeviceDescription`** precise enough to generate code from (returned by
`devices/describe`).

## 4.1 Identifiers and names

| Item | Pattern | Example |
|---|---|---|
| `deviceId` | `^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$` | `pump-1`, `lab-a/arm-2` |
| action / property / event names | `^[a-z][a-z0-9_]{0,63}$` (event types may contain `.`) | `move_to`, `pressure`, `limit.hit` |
| capability ids | `^[a-z][a-z0-9-]*(\.[a-z0-9-]+)+$` | `bhms.axis.linear`, `com.acme.spectrometer` |
| resource ids | `^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$` | `arm-1/motion`, `cell-a/zone-1` |

Action and property names are snake_case so they can be used directly as parts
of model tool names. Capability ids are namespaced; `bhms.` is reserved for
capabilities defined by BHMS documents.

**BHMS-DEV-001** A `deviceId` MUST be unique within a server and MUST survive
address, transport and process changes of the device. A server MUST NOT bind an
existing `deviceId` to a replacement physical device without a change of
`digest` and an event `device.replaced`.

**BHMS-DEV-002** A gateway that aggregates servers MUST keep `deviceId`s unique
across upstreams; it SHOULD prefix upstream ids (`<upstream>/<deviceId>`) on
collision and MUST keep the mapping stable across restarts. A gateway serves its own
description of each device (prefixed `deviceId` and resource ids, its own `digest`,
BHMS-DEV-021); see §7.6.

## 4.2 `devices/list`

`{filter?: {capability?, tag?, text?, status?}, cursor?, limit?}` →
`{devices: DeviceSummary[], nextCursor?}`.

- `capability` matches an id exactly, a prefix when it ends in `.*`
  (`bhms.axis.*`), or every device when it is `*`.
- `tag` matches one tag exactly. `status` matches the summary status.
- `text` is a word search (BHMS-DEV-013).
- Filters combine with AND.

**BHMS-DEV-013** A server MUST evaluate the `text` filter as follows: the text is
split at whitespace into words; one-character words are ignored when a longer word
is present; a device matches when **at least one** word occurs, ignoring case, as a
substring of its `deviceId`, `name`, `summary`, one of its `tags` or one of its
`capabilities`. A gateway searches the `deviceId` it serves the device under. A
model that describes what it wants in a sentence, or that names a device by its
id, must find the device; a phrase therefore matches broadly, and a client that
shows results to a model SHOULD list the devices that match the most words first.

**BHMS-DEV-014** An `UNKNOWN_DEVICE` refusal SHOULD name, in `hint` and as the list
`bound`, the devices *visible to the caller* whose id equals the requested id
ignoring case or ends in `/<requested id>` (the same device behind a gateway
namespace: `notice-1` → `notice/notice-1`). It MUST NOT name a device the caller
may not read (BHMS-DEV-010).

`DeviceSummary`:

| Member | Type | Meaning |
|---|---|---|
| `deviceId` | string | |
| `name` | string ≤ 80 | Human name |
| `summary` | string ≤ 280 | One or two sentences; untrusted text |
| `capabilities` | string[] | Capability ids |
| `tags` | string[] | Free-form labels |
| `status` | `online` \| `offline` \| `degraded` \| `unknown` | Current reachability |
| `digest` | string | Digest of the current description |
| `actions` | string[] | Action names, sorted |
| `properties` | string[] | Property names, sorted |

**BHMS-DEV-010** `devices/list` MUST return only devices the principal may read,
and MUST NOT reveal through counts, cursors or errors that hidden devices exist.

**BHMS-DEV-011** A `DeviceSummary` SHOULD be at most 1 600 bytes of canonical
JSON (about 400 tokens), and MUST be at most 4 096 bytes.

**BHMS-DEV-012** `status: "online"` MUST mean the server has had evidence of the
device's reachability within its declared liveness interval. A device whose
reachability cannot be established MUST be `unknown`, not `online`.
A server SHOULD probe the reachability of a device behind a link that can fail
silently (a bridge to an instrument) periodically, not only when it starts;
evidence that the device does not answer SHOULD end `online` at once (`offline`)
rather than when the liveness interval runs out, and the return to `online`
triggers reconciliation (BHMS-OPS-082). Evidence of reachability is any answer the device
gave: a successful probe, a read, an action that completed or failed with the device's own
report (Task 8c: a completed action has to count, or a device visibly at work reads `offline`).

### 4.2.1 Optional ranked device search

`devices/list` preserves ascending ID order for every filter, including text
(BHMS-LIF-062). To rank across page boundaries, a server can advertise
`capabilities.extensions["io.bhms/catalog.v1"]` with `search: true` and
`ownerEpoch` equal to the `epoch` in the same discovery result. Use the
extension only when both fields match. This distinguishes the current catalog
from an upstream advertisement copied by an older gateway.

`io.bhms/catalog.v1/search` uses `DevicesListParams` with `filter.text`
required and returns `DevicesListResult`. The other filters and visibility
rules are the same as for `devices/list`. A gateway searches its own catalog
using the IDs and summaries it serves to the caller. It never sends this
request to the instruments. The method grants no additional permissions.

Apply all filters before paging. Rank by the number of distinct matching words
under BHMS-DEV-013, counting each word once across all fields. Discard zero
scores. Break ties by ascending `deviceId` in code point order. Return at
most the smaller of `limit` (default 100) and `limits.maxPageSize`.
Continue with unchanged filters and the opaque `nextCursor` in `cursor`.
The page size can change.

Scope cursors to the method, server, caller, filter and ranked matches.
If the IDs, order or description digests of matching devices change, reject
the continuation. Use `INVALID_ARGUMENT` with field `cursor` for invalid,
expired or foreign positions. Start a fresh search and recheck device
identity before acting. An enumeration does not reserve equipment.

## 4.3 `devices/describe`

`{deviceId, digest?}` → `{description: DeviceDescription}`.

**BHMS-DEV-020** A `DeviceDescription` MUST be immutable for a given `digest`:
two describe results with the same digest MUST be byte-identical in canonical
JSON.

**BHMS-DEV-021** `digest` MUST equal `"sha256:" + hex(sha256(JCS(description
without its digest member)))`. A client SHOULD verify it. The digest covers the
description exactly as served, defaults an SDK fills in (`safety.summary`,
`onDisconnect`, `readEffect`, `cancel`, `completionEvidence`, default `resources`) included:
two implementations give a device the same digest only when they serve the same bytes.

**BHMS-DEV-022** When `params.digest` is given and differs from the current
description, the server MUST answer `STALE` with `field: "digest"` and `bound`
set to the current digest (it MAY instead return the requested historical
description if it retains it). Clients cache descriptions by digest.

**BHMS-DEV-023** A change to anything in a description (an action bound, a unit,
firmware that changes behaviour, calibration that changes a schema bound) MUST
produce a new digest and SHOULD emit `notifications/devices/listChanged`.

Description members:

| Member | Type | Required | Meaning |
|---|---|---|---|
| `deviceId` | string | yes | |
| `name` | string ≤ 80 | yes | |
| `description` | string ≤ 4000 | yes | Untrusted text for people and models |
| `capabilities` | string[] | yes | |
| `tags` | string[] | yes | |
| `resources` | string[] | yes | Exclusive resources this device's actions may use (§7.1) |
| `identity` | `{manufacturer?, model?, serialNumber?, hardwareRevision?, firmwareVersion?}` | no | |
| `properties` | `{name: PropertyDescription}` | yes | May be empty |
| `actions` | `{name: ActionDescription}` | yes | May be empty |
| `events` | `{type: {description, data?}}` | no | Device-specific event types (§9.2) |
| `safety` | `SafetyDescription` | yes | Stop and disconnect behaviour |
| `extensions` | object | no | Keys are extension identifiers |
| `digest` | string | yes | §4.3 |

## 4.4 Actions

| Member | Type | Required | Meaning |
|---|---|---|---|
| `description` | string ≤ 1000 | yes | Untrusted text |
| `input` | JSON Schema | yes | Schema of `arguments` (§4.5) |
| `output` | JSON Schema | no | Schema of `operation.result` |
| `effect` | `none` \| `reversible` \| `irreversible` \| `hazardous` | yes | Physical effect class |
| `idempotency` | `idempotent` \| `absolute` \| `relative` \| `toggle` | yes | What repeating it does |
| `cancel` | `supported` \| `unsupported` | yes | Whether `operations/cancel` can terminate it |
| `completionEvidence` | `measured` \| `reported` \| `none` | yes | Evidence available for completion |
| `verifiedBy` | string[] | no | Properties whose measurement verifies the effect |
| `typicalDurationMs` | integer | no | |
| `maxDurationMs` | integer ≥ 1 | yes | Enforced upper bound on execution |
| `requiresLease` | bool | yes | Whether `leaseId` is required |
| `resources` | string[] | yes | Resources the action uses (subset of device `resources`) |
| `onLeaseLoss` | `finish` \| `cancel` \| `hold` | no (default `finish`) | Behaviour of a running operation whose lease expires or is revoked |
| `requiresFresh` | `[{property, maxAgeMs, deviceId?}]` | no | Each named property must have a `valid` observation no older than `maxAgeMs` at admission and dispatch (BHMS-OBS-030). Omitting `deviceId` selects this device. |
| `preconditions` | string ≤ 500 | no | Untrusted text describing required state; never machine-checked |
| `compact` | `CompactActionLayout` | no | Byte layout on a BHMS-Compact endpoint (§11) |

Effect classes:

- `none` — no physical effect (configuration readback, computation).
- `reversible` — a physical effect another action can undo (a move, a setpoint).
- `irreversible` — an effect that cannot be undone (dispensing, cutting, a photo
  exposure of a sample).
- `hazardous` — an effect that can injure people or damage property if misused
  (heating above ambient, lasers, high force).

Idempotency classes say what a *duplicate execution* would do — the reason
server-side deduplication exists:

- `idempotent` — repeating has no further effect.
- `absolute` — drives to an absolute target; repeating returns to the target
  (it may move again or extend exposure).
- `relative` — each execution adds an increment (move-by, dispense); a duplicate
  doubles the effect.
- `toggle` — each execution flips a state; a duplicate undoes the first.

**BHMS-DEV-030** An action whose `effect` is not `none` MUST declare
`maxDurationMs`, and the server MUST enforce it: an operation still running after
`maxDurationMs` MUST be cancelled if the action supports cancellation and MUST
end `failed` (error `DEADLINE_EXCEEDED`) or `unknown`, never `completed`.

**BHMS-DEV-036** An action's `maxDurationMs` MUST be at most 86 400 000 (one day), the
bound of a program's `maxDurationMs` and of `stopMaxDurationMs` (schema `maximum`): a server
must honour a declared bound, so an unbounded integer would let a description make a server
wait arbitrarily long. SDKs refuse a larger bound when the description is built. (Since
2026-11-15; Task 12b report, Ruling R54.)

**BHMS-DEV-031** `completionEvidence: "measured"` MUST be declared only when the
server obtains an independent measurement (for example an encoder, a scale, a
flow meter) that confirms the effect, and `verifiedBy` SHOULD name it.
A command echo or the driver's return value is `reported`, not `measured`.

**BHMS-DEV-032** An action's `resources` MUST be a subset of the device's
`resources`. An action with `requiresLease: true` MUST declare at least one
resource.

**BHMS-DEV-033** An action with `effect: "hazardous"` MUST declare
`requiresLease: true` (and therefore at least one resource, BHMS-DEV-032): a
hazardous effect is never started by a caller that does not hold exclusive control
of what it acts on. The schema enforces it; a description that violates it is
invalid.

**BHMS-DEV-034** Each `requiresFresh` entry MUST reference an existing property
on the selected device. The list MUST NOT repeat a (device, property) pair.
The default is the device declaring the action. From `2027-01-15`, an explicit
`deviceId` can select another device in the same server inventory. For example,
a stage can require `{"deviceId":"meter","property":"level","maxAgeMs":200}`.
A gateway mounting the server under `rack` advertises the reference as
`rack/meter` so a caller can look up the source. Already qualified references
are resolved in the gateway inventory. Earlier versions use only local properties.

**BHMS-DEV-035** An action whose result carries a measurement (a value computed
from a sensor acquisition: a focus score, a mean intensity, a mass, an absorbance)
SHOULD return with it a validity indicator that says whether the numbers describe
the thing that was meant to be measured: a member `quality` with the values of an
observation's `quality` (`valid`, `stale`, `invalid`, `unknown`, §5.1), or a
boolean `valid`, preferably with the quantity that decides it (contrast, signal
level, a specimen-present flag). When the indicator is not `valid`, the numeric
members SHOULD be omitted or `null` rather than filled with a plausible value
(compare BHMS-OBS-001). An operation that `completed` says the device did what
was asked; it does not say that the reading means anything. Without the indicator
a client cannot tell "no specimen" from a real reading.

Place these indicators at the top level of an action result when it is
intended for use by a [guarded program step](08-programs.md#measurement-quality).
If reporting both, set `valid` to true exactly when `quality` is `"valid"`.

## 4.5 Schemas, units and arguments

`input`, `output` and property `schema` are JSON Schema 2020-12 documents with
these BHMS rules:

**BHMS-DEV-040** An action `input` MUST be `{"type": "object", …}` with
`additionalProperties: false`. Embedded schemas MUST NOT contain `$ref` to any
URI outside the schema itself, and servers MUST NOT dereference remote
references.

**BHMS-DEV-041** Every `number` or `integer` schema in an action `input` or
`output`, a property `schema`, an event `data` schema and a program `input` MUST
carry `x-bhms-unit` with a case-sensitive UCUM code — counts, indices and other
dimensionless numbers use `"1"`, percentages `"%"` — so that every numeric
observation and argument has a unit (BHMS-OBS-005). Physical quantities SHOULD
also carry `minimum` and `maximum`. A coordinate value MAY carry `x-bhms-frame`
naming its frame.

**BHMS-DEV-042** Units SHOULD come from the BHMS unit registry below. A client
MUST NOT convert a unit that is not in the registry.

| Dimension | Codes |
|---|---|
| length | `m`, `km`, `dm`, `cm`, `mm`, `um`, `nm`, `pm`, `[in_i]`, `[ft_i]` |
| area | `m2`, `cm2`, `mm2` |
| angle | `rad`, `deg`, `mrad`, `urad` |
| time | `s`, `ms`, `us`, `ns`, `min`, `h`, `d` |
| velocity | `m/s`, `cm/s`, `mm/s`, `um/s`, `km/h` |
| acceleration | `m/s2`, `mm/s2`, `[g]` |
| angular velocity | `rad/s`, `deg/s` |
| temperature | `K`, `Cel`, `[degF]` |
| volume | `L`, `dL`, `cL`, `mL`, `uL`, `nL`, `pL`, `m3`, `cm3`, `mm3` |
| mass | `kg`, `g`, `mg`, `ug`, `ng`, `t` |
| force | `N`, `kN`, `mN`, `uN` |
| torque | `N.m`, `mN.m` |
| pressure | `Pa`, `hPa`, `kPa`, `MPa`, `bar`, `mbar`, `[psi]`, `Torr`, `mm[Hg]` |
| flow | `L/min`, `mL/min`, `uL/min`, `nL/min`, `L/h`, `mL/h`, `L/s`, `mL/s`, `uL/s` |
| current / voltage / slew | `A`, `mA`, `uA`, `nA`, `V`, `kV`, `mV`, `uV`, `V/s`, `mV/s` |
| resistance / capacitance / inductance / charge / conductance | `Ohm`, `kOhm`, `MOhm`, `mOhm`, `F`, `mF`, `uF`, `nF`, `pF`, `H`, `mH`, `uH`, `C`, `mC`, `uC`, `S`, `mS`, `uS` |
| frequency | `Hz`, `kHz`, `MHz`, `GHz` |
| rotational speed | `{rev}/s`, `{rev}/min` |
| power / energy / irradiance | `W`, `kW`, `mW`, `uW`, `nW`, `J`, `kJ`, `mJ`, `uJ`, `W/m2`, `mW/cm2`, `uW/cm2` |
| amount / substance concentration | `mol`, `mmol`, `umol`, `nmol`, `mol/L`, `mmol/L`, `umol/L`, `nmol/L` |
| photometrics / attenuation / acidity | `lx`, `lm`, `cd`, `dB`, `[pH]` |
| dimensionless | `%`, `1`, `[ppm]`, `[ppb]` |

The registry is implemented by `bhms.protocol.units` (exact rational
conversion) and expanded in v0.3 (`2026-12-15`) with 95+ UCUM units (including
force `N`, `mN`, `kN`, torque `N.m`, velocity `m/s`, `mm/s`, acceleration `m/s2`,
energy/irradiance `J`, `mW/cm2`, `uW/cm2`, vacuum pressures `Torr`, `mm[Hg]`,
amount of substance `mol`, `mmol`, `umol`, capacitance/resistance/inductance `F`,
`Ohm`, `H`, photometrics `lx`, `lm`, `cd`, acidity `pH`, attenuation `dB`) plus
compound dimensional algebra (`<num>/<den>` and `<a.b>` products/quotients).
Codes are UCUM, case-sensitive: revolutions per minute are written
`{rev}/min` (the UCUM annotation `{rev}` says what is counted; `rpm`, `r/min` and a
bare `/min` are not registry codes), parts per million `[ppm]`, millimolar
`mmol/L`. Rotational speed is its own dimension, as angle is: a client converts
`{rev}/min` to `{rev}/s` but never to `Hz` or `rad`/time, so a rotor speed cannot be
mistaken for a signal frequency.

In `2026-12-15`, `DeviceDescription` MAY additionally declare `topology` (`aliases`,
`partOf`, `exclusiveWith`, see chapter 17) plus compatibility digests
`schemaDigest` (canonical interface digest excluding prose) and `effectiveDigest`
(digest narrowed to the authenticated caller's policy).

Common spellings that are **not** registry codes, and the code to write instead. An SDK
MUST refuse them where a unit is declared (BHMS-DEV-042 makes the registry the vocabulary)
and SHOULD name the code in its refusal, so that `Range(..., unit="rpm")` fails when the
description is built rather than when a client meets it:

| Written | Code |
|---|---|
| `rpm`, `RPM`, `r/min` | `{rev}/min` |
| `rps` | `{rev}/s` |
| `ppm` | `[ppm]` |
| `M`, `mM`, `uM` | `mol/L`, `mmol/L`, `umol/L` |
| `degC`, `°C` | `Cel` |
| `m^3`, `m³` | `m3` |
| `l/h` | `L/h` |
| `psi` | `[psi]` |

**Quantity arguments.** Wherever a schema declares `x-bhms-unit`, a client MAY
send a quantity object `{"value": <number>, "unit": "<ucum>"}` instead of a bare
number. This lets a model state the unit it believes it is using.

**BHMS-DEV-043** A server MUST accept a quantity object only when its `unit`
equals the declared unit exactly, and MUST then treat it as the bare `value`.
For any other unit it MUST answer `UNIT_MISMATCH` with `field` naming the
argument and `bound` set to the declared unit; when the units are convertible
the `hint` SHOULD state the converted value. A server MUST NOT convert silently.

**BHMS-DEV-044** A server MUST validate `arguments` against `input` before
admission and MUST NOT coerce, round, clamp or default a value the client sent:
a wrong type or unknown member is `INVALID_ARGUMENT`; a violated `minimum`,
`maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `minLength`, `maxLength`,
`minItems`, `maxItems` or `enum` is `OUT_OF_RANGE` with `bound` set to the
violated keyword(s) and value(s). A `multipleOf` violation is `INVALID_ARGUMENT`
with `bound: {"multipleOf": …}` (as BHMS-CMP-010). Defaults declared in the schema MAY
be applied to *absent* members and MUST then be recorded in the operation's
`admittedArguments` (§6.2); `arguments` keeps the request exactly as sent.

## 4.6 Properties

| Member | Type | Required | Meaning |
|---|---|---|---|
| `description` | string ≤ 1000 | yes | Untrusted text |
| `schema` | JSON Schema | yes | Schema of the value (`x-bhms-unit` on numbers) |
| `evidence` | `measured` \| `reported` \| `commanded` \| `estimated` \| `simulated` | yes | What a value of this property is |
| `observable` | bool | yes | Whether it may be subscribed to |
| `maxRateHz` | number | no | Highest rate the device can produce new values |
| `readEffect` | `none` \| `transaction` | yes | Whether a fresh read starts a device transaction with side effects |
| `requiresLease` | bool | no (default false) | Fresh reads require a lease (only with `transaction`) |
| `resources` | string[] | no | Resources a fresh read uses |
| `compact` | `CompactValue` | no | Encoding on a BHMS-Compact endpoint |

**BHMS-DEV-050** A property MUST declare `readEffect: "transaction"` when a fresh
acquisition changes shared device state (selects a multiplexer, consumes a FIFO,
clears a latch, starts a bus transaction another owner could observe). Such a
fresh read is subject to the same authority and lease checks as an action that
uses the same resources (BHMS-AUTH-012).

**BHMS-DEV-051** `evidence` MUST describe the weakest evidence the property can
deliver. A property that reports a commanded setpoint MUST be `commanded`, even
when the device usually reaches it.

## 4.7 Safety description

| Member | Type | Required | Meaning |
|---|---|---|---|
| `stop` | `supported` \| `unsupported` | yes | Whether the device has a commissioned stop procedure |
| `stopEvidence` | `measured` \| `reported` \| `none` | yes | Evidence a stop result can carry |
| `stopMaxDurationMs` | integer 0..86 400 000 | no | Upper bound on the stop procedure (at most one day) |
| `onDisconnect` | `continue` \| `hold` \| `stop` \| `unknown` | yes | What the device does when it loses its server or gateway |
| `summary` | string ≤ 1000 | yes | Untrusted text describing stop behaviour |

**BHMS-DEV-060** A device with any action whose `effect` is `irreversible` or
`hazardous` SHOULD declare `stop: "supported"`. A device MUST NOT declare
`onDisconnect` other than `unknown` unless that behaviour is implemented on the
device side of the link (not only in the server).

## 4.8 Compact layouts

A description served on behalf of a BHMS-Compact endpoint carries the byte
layout of each action and property, so the gateway can translate. The layout is
part of the description and therefore of its digest.

`CompactActionLayout = {index, args: CompactField[], result: CompactField[], runGuardMs?, checks?: CompactCheck[]}`;
`CompactCheck = {property, argument, tolerance?} | {property, equals, tolerance?}`;
`CompactField = {name, type, scale?}`; `CompactValue = {index, type, scale?}`;
`type` ∈ `u8, i8, u16, i16, u32, i32, f32, bool`. Semantics are in §11.4.

On leased actions with `onLeaseLoss: "hold"`, the optional integer
`runGuardMs` declares a local run permit window of 100 through 60,000 ms.
Include it in the digest. Its presence selects [guarded execution](11-compact-binding.md#guarded-execution)
even for a gateway that could otherwise use ordinary HOLD. Omit the field
when the board does not implement the guard. A per-action window cannot
establish a device-wide `safety.onDisconnect` policy.

**BHMS-DEV-070** The `args` of a compact layout MUST map every member of the
action's `input` exactly once (a fixed-width frame cannot omit a member), and
every mapped member MUST be either `required` or declare a `default`, which the
gateway applies and records (BHMS-DEV-044). Every `result` field MUST name a
member of `output`. `index` values MUST be unique per device among actions and
among properties.

An action with `compact.checks` MUST have an effect other than `none`,
declare `completionEvidence: "measured"` and list each property in
`verifiedBy` exactly once. Its nonempty checks MUST cover those properties
exactly once. Each property MUST have a Compact layout, `evidence: "measured"`
and `readEffect: "none"`. Each check specifies exactly one of the following.

- `argument` names a mapped input member. Use the admitted argument after
  applying defaults and unwrapping quantities in the declared unit (BHMS-DEV-043).
- `equals` gives a literal boolean or finite number in the property's units.

A boolean property requires a boolean target and forbids `tolerance`. A numeric
property requires a numeric target and a declared `x-bhms-unit`. A numeric
argument MUST declare the same unit. Numeric tolerance is finite, nonnegative
and expressed in that unit. It defaults to zero. These rules are checked
before mounting the device. No check evaluates code supplied by the endpoint.

For example, a filter that measures its output wavelength in nm and its lock
state can require both checks in the same action layout.

```json
{"checks": [
  {"property": "observed", "argument": "target", "tolerance": 0.5},
  {"property": "locked", "equals": true}
]}
```

**BHMS-DEV-071** A compact field with `scale` MUST be mirrored in the
description: the corresponding `input` member (and, for result fields, the
`output` member; for properties, the property `schema`) MUST declare
`multipleOf` equal to `scale`, and its `minimum`/`maximum` MUST lie inside the
field type's range times `scale`. This makes every gateway refusal under
BHMS-CMP-010 predictable from the description. Because decimal steps such as 0.1
are not exact in binary floating point, BHMS validators MUST evaluate
`multipleOf` on floats via `|q - round(q)| <= max(1e-9, 1e-12 * |q|)` (or exact
decimal arithmetic), so `0.3` / `0.1` and `50.1` / `0.1` pass while `50000000.03` /
`0.1` is rejected properly (BHMS-DEV-071 / BHMS-CMP-010).
A compact field of an integer wire type (`u8`, `i8`, `u16`, `i16`, `u32`, `i32`)
without `scale` carries the value unchanged, so its mirrored schema MUST be
`type: "integer"` or declare `multipleOf: 1`, with `minimum` and `maximum` inside
the type's range; a bare `number` schema would admit fractions the wire cannot
carry. A `bool` field mirrors `type: "boolean"`; an `f32` field mirrors `number`.
A description that omits this mirroring is invalid, so a gateway never has to
round a value (BHMS-CMP-010).

## 4.9 Projections and batch reads

**BHMS-DEV-073** From `2027-01-15`, when requested, servers MUST project selected description sections and return batch observations keyed by property name.
