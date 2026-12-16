# 17. Drivers, Resource Topology, and SBC Profile (v0.3 — 2026-12-15)

BHMS v0.3 closes the gap between the abstract protocol server and physical hardware
buses (RS-485, UART, I2C, SPI, GPIO, Modbus RTU, SCPI, GigE/V4L2 cameras), multi-axis
coupled safety dependencies, and constrained single-board computers (Raspberry Pi /
Linux SBCs).

## 17.1 Resource Topology (`resources`, `topology`)

Physical machines frequently couple resources asymmetrically or hierarchically:
- An emergency-stop contactor or laser shutter interlock shares mutual exclusion with
  sub-axes.
- A multi-axis XYZ stage or microscope turret shares physical envelopes even when actions
  target sub-resources (`stage/x`, `stage/xy`, `stage/xyz`).
- Legacy or hardware driver aliases map multiple resource names to one lockable unit.

In `2026-12-15`, a `DeviceDescription` MAY include an optional `topology` object:

```json
{
  "aliases": { "x": "stage/x" },
  "partOf": { "stage/x": "stage/xyz", "stage/y": "stage/xyz" },
  "exclusiveWith": { "laser/shutter": ["chamber/door_open"] }
}
```

- **Acyclicity & Validity:** `aliases` MUST resolve non-cyclically; `partOf` MUST form
  a DAG (no cycles). Servers MUST validate `topology` at device startup and reject
  cyclic graphs.
- **Transitive Lock & Fence Expansion:** Whenever `leases/acquire`, `leases/admit`,
  `leases/revokeCovering`, or `actions/invoke` checks overlap or computes fences for a
  resource set `R`, the runtime MUST expand `R` using the transitive closure of
  `aliases`, `partOf` ancestors/descendants (if any descendant/ancestor is held, the
  compound resource conflicts), and symmetric `exclusiveWith` neighbors.
- **Compatibility Digests (`schemaDigest`, `effectiveDigest`):**
  A `DeviceDescription` in v0.3 MAY additionally publish:
  - `schemaDigest` — `"sha256:..."` over canonical interfaces (`properties`, `actions`,
    `events`, `topology`, without purely cosmetic text such as `summary` or
    `description` prose). Stable across documentation edits.
  - `effectiveDigest` — `"sha256:..."` over the description **as narrowed by the
    authenticated principal's effective policy** (`bounds`, allowed actions/scopes).

## 17.2 Shared Bus Serialization & Transactional Reads (`leaseId`, `challenge`)

Physical serial, RS-485, SPI, and I2C buses share a single half-duplex channel across
multiple devices or properties. Without explicit arbitration, concurrent `properties/read`
and `actions/invoke` calls corrupt wire framing.

- **Per-bus lock (`BusLock`):** Devices and properties sharing a physical bus SHOULD
  bind a shared `bus` mutex so at most one transaction occupies the wire at a time.
- **`properties/read` `leaseId`:** In `2026-12-15`, `PropertiesReadParams` accepts an
  optional `leaseId`. When a property has `readEffect: "transaction"`, callers SHOULD pass
  the active `leaseId`; servers enforce `BHMS-LSE-010`/`LEASE_REQUIRED` or `LEASE_CONFLICT`
  against the expanded topology resources.
- **`properties/read` `challenge`**. Callers MAY supply a unique nonce of 1–64
  characters. The server starts an acquisition and echoes the nonce in the
  response (§5.2). A driver can forward it to an instrument that supports
  challenges. An SDK echo alone only correlates a request with the server's
  acquisition attempt. Authentication, quality, measurement age and the
  physical source of the reading require separate checks.

The Python Compact bridge checks for negotiated v3 `READ_CHALLENGE` support
before dispatch. It returns `UNSUPPORTED` when that capability is absent.
For each challenged read it maps the caller's string to a random 32-bit
link nonce, checks the requested property and echoed nonce in the matching
`VALUE`, then returns the original string to the caller. The commissioned
link and endpoint still need to be trusted.

## 17.3 First-Party Driver Lifecycle (`bhms.drivers`)

The Python reference SDK uses `Driver.connect`, `disconnect`, `health_check` and
`emergency_stop`. `ManagedDevice` supervises connection, backoff, health and
reachability (BHMS-DEV-012). Its optional asynchronous `on_reconnect` callback
runs before the supervisor returns to `ready` on a subsequent connection attempt.
A failed callback leaves the device unavailable. Applications remain responsible
for reconciling operations from instrument evidence (BHMS-OPS-082).

A request to `ManagedDevice.emergency_stop` latches the watchdog in `stopped`
until an explicit `start`. A driver without a physical stop procedure raises
`NotImplementedError`. A stopped supervisor provides no evidence of a physical
stop. The device server declares stop and hold support separately.

The SDK includes `SerialDriver`, `I2CDriver`, `SPIDriver`, `GPIOChip`, `ModbusDriver`,
`CANOpenDriver`, `CameraDriver` and `SCPIDriver`. The Modbus RTU register helpers
check the unit, function, CRC and response length against the request. A single
register write needs a matching address and value. The expedited CANopen
32-bit SDO helpers check node, index, subindex and response type and surface aborts.
Neither protocol's write acknowledgement proves the physical effect.

The [Python Modbus TCP adapter](../../sdk/python/src/bhms/drivers/modbus_tcp.py)
maps an operator-assigned unit to single-word properties and absolute
setpoints. It checks transaction, unit, function, length, write echo and
exact readback. Acknowledged setpoints remain unverified. The
[deployment guide](../../docs/bhms/guides/wrap-an-instrument.md#modbus-tcp)
covers register scaling, leases and the optional readback reconciliation
policy. The assignment cannot establish physical identity.

## 17.4 Raspberry Pi / SBC Deployment Profile

Long-running SBC deployments on SD/eMMC flash require bounded write amplification,
clock-jump resilience, and stall-proof software stop dispatch (note: per BHMS-SEC-042, software `stop` complements but never replaces wired hardware safety interlocks or emergency stops):
1. **Group-Commit & Coalesced WAL:** Journal writes batch concurrent non-barrier appends
   through a dedicated writer/sync thread while guaranteeing synchronous durability
   (`fdatasync`) before returning any admission/dispatch/stop commit. Compact Gateway +
   upstream bridges MAY coalesce into one SQLite WAL to cut fsync pressure in half.
2. **Periodic Pruning:** Completed/terminal records older than `keyRetentionS` and
   old events MUST be pruned periodically in bounded batches, while keeping lifetime
   budget reservations finalized and intact.
3. **Out-of-Band Stop Watchdog Thread:** A dedicated OS thread monitors priority hardware
   GPIO / pipe triggers directly so software `stop` dispatches even if the main asyncio event loop
   is saturated or stalled (using thread-safe scheduling into the running event loop).
4. **Monotonic Deadlines & Budgets:** Active operation deadlines and rolling budget windows
   track elapsed time via `time.monotonic()` so NTP wall-clock steps at boot on clockless
   SBCs never expire active operations or wipe rolling quota windows.

## 17.5 Mediation, Physical Coupling & Layer 2 Extensions (v0.4 — 2027-01-15)

When one BHMS device physically operates or observes another device (whether a non-BHMS manual instrument or a second BHMS server), `DeviceDescription` MAY declare `deviceKind` (`"native"` | `"passive-mediated"` | `"coupled-bhms"` | `"coupled-mediated"` | `"composite"` | `"virtual"`), `mediation` (`operatedBy`, `observedBy`), and topology edges `operates`, `operatedBy`, `observes`, `observedBy`, and `stopCoupledWith`:

- **Cascading Stop (`stopCoupledWith`):** Stopping any device automatically expands to stop every reachable `stopCoupledWith` neighbor the principal is authorized to stop.
- **Ghost Hand Perturbation (`operates`):** When an effectful action completes on an operator device, servers/gateways MUST invalidate cached observations on all `operates` target devices and emit `device.state_perturbed`, forcing the next read to acquire fresh state.
- **Coordinate Frames (`x-bhms-frame` & `io.bhms/frames.v1`):** Structured pose schemas MAY carry `"x-bhms-frame"`; mismatched frames MUST be rejected with `FRAME_MISMATCH` (`-32602`) without silent transformation. `io.bhms/frames.v1` supports 3D points, 6-DOF poses (position + orientation quaternion), vectors/velocities, and dynamic live-kinematic edges.
- **Real-Time Control Channels (`io.bhms/realtime.v1`):** For high-frequency System-1 physical AI devices (drones, humanoids, impedance arms at 50–1000 Hz), `io.bhms/realtime.v1` separates one-time WAL-fenced channel admission (`realtime/open` with `leaseId`, `fence`, `preArmDurationMs`, `deadmanTimeoutMs`, `failsafeAction`, and Control Barrier Function limits) from zero-fsync, sub-millisecond setpoint/action-chunk streaming (`realtime/setpoint`) with monotonic deadman failsafe and optional post-stop lockout (`stopLockout: true` + `realtime/rearm`).
- **Layer 2 Opt-in Extensions:** Domain-specific services register under `capabilities.extensions` (`BHMS-LIF-070`): `io.bhms/media.v1`, `io.bhms/discovery.v1`, `io.bhms/mediation.v1`, `io.bhms/frames.v1`, `io.bhms/provisioning.v1`, and `io.bhms/realtime.v1`.

## 17.6 Description and read checks

**BHMS-OBS-031** From `2026-12-15`, a successful challenged property read MUST echo the challenge in the returned observation.

**BHMS-DEV-072** From `2026-12-15`, when present, schemaDigest and effectiveDigest MUST be SHA-256 digests and topology relations MUST be maps.

## 17.7 Optional commissioning and recovery

An implementation advertising `capabilities.extensions["io.bhms/discovery.v1"]` uses
`io.bhms.discovery.v1/` as the RPC prefix. Discovery places candidates in quarantine.
The `candidates/list`, `candidates/scan` and `candidates/inspect` methods convey no
authority to mount a server. The `candidates/commission` method binds an approval to
the candidate, endpoint, gateway namespace, trust tier and applicable identity
evidence. For a WSS server that evidence includes its public key.

When the extension advertises `rememberCommission`, a caller can include the boolean
`remember` in the commission request. Its default is `false`. The setting is part of
the approval. A successful remembered grant is reported as `candidate.remembered`
and lets the gateway reconnect to the approved identity after restart. A change of
endpoint, key, trust tier or persistence choice requires a new approval. A
`guest-read` grant excludes fresh transactional reads as well as action invocation,
lease acquisition and sink writes. Authorization for software stop remains separate.

The gateway checks the server identity on each connection. If required local trust
material is missing or conflicts with the approval, the candidate can appear as
`suspended` with a `restoreError` and no exposed devices. A commissioned but
unreachable server can remain offline while connection attempts continue.
`upstreams/remove` revokes the startup grant for the named namespace. It does
not erase operation history or certify the outcome of an outstanding request.
Recovery associates operations with their original commissioned identity. Reuse
of a namespace alone provides no basis to retry a command against a replacement.

For a discovered WSS endpoint, the reference gateway binds the grant to the
reported server name and epoch, available principal and scopes, event support,
device IDs and control contracts. This applies at a fixed address as well as
when following an address change. If the caller inspected the candidate in
this session, admission checks the complete inspected inventory and available
replacement history. When events are available, the gateway checks continuity
through subscription setup. A reported replacement or a gap in that history
suspends the grant. A device with no events offers weaker continuity evidence.
An unchanged peer that silently exchanges physical instruments cannot be
distinguished by these checks.

After explicit removal and reapproval of a fixed endpoint, a gateway may
read a previous terminal receipt when the identity, inventory, trust tier,
principal, event continuity and operation match. This confers no authority
to resubmit or cancel the earlier command or reuse its leases or streams.

### Optional Compact serial discovery

A gateway advertising `compactSerial` in this extension can associate a local
serial candidate with an operator-installed Compact sidecar. Scanning and
inspection are passive. The candidate's `compact` object contains the proposed
`deviceId`, `baud`, full `descriptionDigest` and `bindingFingerprint`. The last
value identifies the combination of stable local line, speed and description.
It replaces the network `spkiFingerprint` for `expectedFingerprint` and the
approval form. Candidates with no matching profile remain unbound.

The operator controls the line and the sidecar. The client supplies neither a
port nor executable driver code. On initial admission the gateway checks the
observed line still matches the approval. The gateway verifies the Compact
HELLO against the sidecar before publishing a device on each connection.
A remembered grant can follow a renumbered terminal via the same stable link.
A changed binding requires fresh approval.

This mode relies on exclusive local ownership under BHMS-SEC-050. The HELLO
digest prefix checks layout compatibility. Neither this value nor the link
name proves physical identity. A host that cannot establish continuity should
require supervised re-identification before reconnecting.


### Optional SCPI instrument discovery

An extension listing `scpi` in `sources` can expose operator-configured
instruments. Listing or scanning these candidates is passive. Explicit
inspection sends `*IDN?` to the configured endpoint. A valid four-field identity
can select a locally installed profile by exact manufacturer and model. The
inspection report carries `untrustedIdentity` and `profileMatched`. Only a match
has a `candidate.scpi` containing `deviceId`, `profileDigest` and
`bindingFingerprint`. Neither instrument replies nor client requests supply
executable code or arbitrary commands.

The operator confirms the binding fingerprint. It covers the configured endpoint,
line settings, selected profile, full reported identity and any pinned TLS
identity. An installation can require TLS server verification (`scpi-tls`) or
mutual TLS (`scpi-mtls`). A plain dedicated link (`local-scpi`) requires operator
control of the entire path. A self-reported identifier cannot prove physical
identity. A TLS key authenticates its holder, which may be an intervening adapter.

The serving adapter checks identity on connection and before reads and commands.
Command admission requires the normal authority, resource lease and operation key
handling. The profile determines whether a query is passive. The default is a
transactional read with a lease. The adapter serializes a command with its optional
state check and acknowledgements. Confirmation by `*OPC?` and `SYST:ERR?` provides
reported completion only. A lost or ambiguous acknowledgement after dispatch
leaves the effect unknown. A driver for equipment needing physical stop, interlocks,
another framing protocol or independent verification requires a separate implementation.
