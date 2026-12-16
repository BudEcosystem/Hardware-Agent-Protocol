# 5. Observations

An `Observation` is an immutable record of what was known about one property at
one time, and how it was known.

In `2026-12-15`, `properties/read` also accepts optional `leaseId` (passed when
reading `readEffect: "transaction"` properties or verifying lease ownership on
exclusive buses) and `challenge` (a nonce of 1–64 characters echoed in
`Observation.challenge` after a fresh acquisition). Shared physical
buses (`RS-485`, `I2C`, `SPI`) serialize concurrent reads/writes under a per-bus
mutex (chapter 17).

## 5.1 The Observation object

| Member | Type | Required | Meaning |
|---|---|---|---|
| `value` | any \| null | yes | The value, valid against the property schema; `null` when `quality` is `invalid` or `unknown` |
| `unit` | string | no | The UCUM unit of `value` (equal to the schema's `x-bhms-unit`) |
| `evidence` | `measured` \| `reported` \| `commanded` \| `estimated` \| `simulated` | yes | How this value was obtained |
| `quality` | `valid` \| `stale` \| `invalid` \| `unknown` | yes | |
| `acquiredAt` | time \| null | yes | When the device acquired it; `null` when unknown |
| `receivedAt` | time | yes | When the server received it |
| `ageMs` | integer \| null | yes | Conservative age at response time; `null` when unbounded |
| `uncertainty` | number | no | Standard uncertainty, in `unit` |
| `sequence` | integer ≥ 0 | yes | Monotonic per `(deviceId, property, epoch)` |
| `epoch` | string | yes | Producer epoch; changes when the device or its adapter restarts its sequence |
| `challenge` | string | conditional | Exact request nonce on a successful challenged read (BHMS-OBS-031) |
| `source` | string | no | Sensor or channel name; untrusted text |

Quality:

- `valid` — acquired within the device's validity interval, from a working source.
- `stale` — the last good value is older than its validity interval.
- `invalid` — the source reported a fault or produced no value (`value` is `null`).
- `unknown` — the server cannot tell (`value` is `null`).

**BHMS-OBS-001** A missing or failed measurement MUST be reported as
`quality: "invalid"` (or `"unknown"`) with `value: null`. A server MUST NOT
substitute zero, a default, the last commanded value or the previous sample.

**BHMS-OBS-002** `evidence` MUST NOT be stronger than what was actually obtained:
a commanded setpoint echoed by a driver is `commanded`; a value computed from a
model is `estimated`; any value from a simulator is `simulated`.

**BHMS-OBS-003** `ageMs` MUST be computed conservatively from a monotonic clock
(receipt age plus the bounded acquisition latency). When acquisition latency is
unbounded or the device clock is unsynchronised and unbounded, `acquiredAt` and
`ageMs` MUST be `null` and such an observation MUST fail any `maxAgeMs`
requirement. Re-reading a retained observation MUST NOT refresh `acquiredAt`.

For a batch, include the time each earlier member spent waiting for the
remaining reads. A forwarding gateway can conservatively add the elapsed
round trip to the upstream age, rounded up in milliseconds. This may
overestimate age when acquisition is slow. An in-process adapter that
shares the monotonic clock can instead compute age from the actual local
acquisition start and its latency bound. Match device, property, epoch and
sequence first. A wire timestamp does not establish a shared clock. Retain
the original sample and timing origin so later reads do not accumulate
that delay repeatedly. An
unknown age stays unknown. A transaction can have consumed a sample even
if its reply exceeds the age bound. Report that possibility to the caller.

**BHMS-OBS-004** `sequence` MUST increase by at least one for every new
acquisition within an `epoch`; a server MUST change `epoch` when the sequence
restarts or wraps.

Compare the full epoch string for equality. A recent sample can belong to an
earlier producer. On a reported reset or replacement, discard its samples,
including retained transaction results, and recheck any dependent command.
Do the same for affected devices after a gap in the event history. An
in-flight transaction can have consumed a sample even if the source changed
before it returned. Reconcile that read before requesting another.

**BHMS-OBS-005** When `value` is a number, `unit` MUST be present and equal to the
property schema's `x-bhms-unit`.

**BHMS-OBS-006** When an operation whose action's `effect` is not `none` settles on a
device, the server MUST NOT afterwards return, as the retained observation of one of
that device's properties that it can acquire on demand, a sample acquired before the
operation settled; the next read without `maxAgeMs` or `fresh` acquires a new one.
(Properties the device only publishes, and properties with `readEffect: "transaction"`,
keep their latest sample: its age says how old it is; a plain read of a transaction
property stays a retained read, BHMS-OBS-011.)

This also covers an acquisition that started before settlement and finished
afterwards. The reference servers discard that result, prevent it from reaching
subscribers and return `STALE` to the waiting reader.

A push can also be delayed across settlement. On a passive property
with a getter, the reference servers compare the earliest possible
acquisition time with the most recent effect. They exclude a push
that could predate that effect from retention and notifications,
including after a newer read. An ordered device sequence following
a known post-effect sample in the same epoch can establish that the
push is newer. Receipt time alone cannot. For a property with
`readEffect: "transaction"`, preserve the retained-read behavior
above to avoid consuming another sample.

## 5.2 `properties/read`

`{deviceId, property, maxAgeMs?, fresh?, leaseId?, challenge?}` → `{observation}`.

- Without a freshness constraint, the server returns its latest retained
  observation. If it has none it acquires one when possible, subject to
  BHMS-OBS-011. A push-only property starts with unknown quality and a null value.
- `maxAgeMs` requires an observation no older than this; the server acquires a
  fresh one when the retained one is too old.
- `fresh: true` requires a new acquisition started after the request arrived.
- `challenge` implies `fresh: true`. A retained sample cannot satisfy a challenge.
  The echo belongs only to this response. Omit it from subsequent ordinary
  reads and subscription notifications. Check the echo on every returned
  member of a challenged batch. Discard missing or mismatched echoes.
  See §17.2 for what an echo establishes.

**BHMS-OBS-010** If a server cannot produce an observation that satisfies
`maxAgeMs` or `fresh`, it MUST answer `STALE` with `field` naming the unmet
parameter and `bound` its value. It MUST NOT return an older observation as if it
satisfied the requirement. `fresh` asks for an acquisition that started after the request;
it does not ask for `quality: "valid"`: a fresh acquisition of a stalled sensor is returned
with the quality it has (`stale`, `invalid`), never refused as if no acquisition took place.

**BHMS-OBS-011** A fresh acquisition of a property with `readEffect:
"transaction"` MUST be authorized as an effect on that property's resources
(BHMS-AUTH-012) and, when `requiresLease` is true, MUST be refused with
`LEASE_REQUIRED` unless the caller holds a current lease on those resources.
Reading the retained observation of such a property needs only read authority.

An acquisition may consume a sample even when the response arrives too late
for `maxAgeMs` or its echo cannot be confirmed. In that case the reference
implementations report `mayHaveActed: true` and `retry: "never"`. Check the
instrument state before making another request.

**BHMS-OBS-012** An unknown property MUST be refused with `INVALID_ARGUMENT`,
`field: "property"`, and a hint listing the device's property names.

### Batch reads (implementation guidance)

With protocol `2027-01-15`, a caller can send `properties` in place of
`property`. The reference SDKs read each distinct name once and return an
`observations` map. Each acquisition has the same authorization, lease and
freshness rules as a single read. Samples can have different acquisition
times. Check the age of each member at use, including subsequent transport
and processing delays. Wall clocks on different producers can disagree.

A batch can fail after a transaction consumes a sample. Check for a refusal,
per-property `errors` and missing names before using a result. The Python
server signals a possible earlier effect with `mayHaveActed: true` and
`retry: "never"`. The TypeScript server can return observations alongside
errors for other names. If a reply is lost or incomplete, check the source
before requesting another transaction. Repeating the batch could advance
the instrument's sample queue again.

### Combining observations across instruments (implementation guidance)

A fresh challenge establishes a new acquisition. Two fresh observations
can still straddle a state change. For example, if a source drops from
180 mW to 90 mW between two reads, a 40% splitter can appear to transmit
20% or 80%, depending on which meter was read first.

Where the equipment provides a station revision covering **every** relevant
change, including changes that are later reversed, a host can use this
sequence for side-effect-free observations.

1. Check the intended devices, description digests and property contracts.
2. Acquire the revision, acquire each member in order, then acquire the
   revision again. Use a distinct challenge for every acquisition.
3. Require the same revision value and producer epoch, with an increased
   sequence number on the second acquisition of the revision. Sequences
   on different properties are independent.
4. Recheck the pinned descriptions. Check each observation's quality,
   evidence, value, unit and age at one local decision time. Account for
   elapsed monotonic time since each request began. Discard the entire
   group on disagreement or missing evidence.

This pattern depends on the equipment contract. Qualify the revision
against independent state changes and returns to prior settings. A
configuration label, a property sequence or two equal power readings
cannot establish that the station was stable. Where simultaneous sampling
is required, use a device-supported synchronized acquisition. A check
completed before a later command cannot establish conditions at dispatch.

## 5.3 Observation subscriptions

A client subscribes with `subscriptions/listen`
`notifications.observations: [{deviceId, property, minIntervalMs?}]` and receives
`notifications/observation {deviceId, property, observation}`.

**BHMS-OBS-020** Only properties with `observable: true` MAY be subscribed; others
MUST appear in the acknowledgement's `refused` list with `UNSUPPORTED`.

**BHMS-OBS-021** A server MUST deliver an observation notification when a new
acquisition occurs and the rate floor permits, and MUST deliver one when
`quality` changes (for example `valid` → `invalid`) even inside the rate floor.

**BHMS-OBS-022** A subscription MUST NOT by itself start device transactions on a
`readEffect: "transaction"` property unless the subscribing principal is
authorized for that effect.

## 5.4 Freshness for decisions

**BHMS-OBS-030** For every entry `{property, maxAgeMs}` of an action's
`requiresFresh` (§4.4), the server MUST, at admission and again immediately
before dispatch (BHMS-OPS-041), hold an observation of that property with
`quality: "valid"` and `ageMs ≤ maxAgeMs`, acquiring a fresh one when needed and
permitted (a `transaction` property is acquired under the action's own
authority and lease). Otherwise it MUST refuse with `STALE`,
`field: "requiresFresh[i]"`, `bound: {"property": …, "maxAgeMs": …}`, and a hint
naming the property and its current quality and age. Free-text
`preconditions` MUST NOT be used for this decision (BHMS-SEC-020).

Check all prerequisites together after the final acquisition. At a device
server the last check belongs immediately before calling the driver, including
after waiting for a shared bus. Recheck retained values there without
starting another acquisition while holding the bus. A preview can use a
retained transaction sample but cannot initiate the transaction.

For an explicit source (§4.4), check the named device's observation.
A gateway checks it before forwarding, including time spent writing the
journal and waiting for the upstream queue. The equipment server remains
responsible for checking its own sources before calling its driver.
These checks do not make observations on different servers simultaneous.
When a condition must hold at actuation, enforce it at the device.
