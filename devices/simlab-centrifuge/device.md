---
bhmsManual: device.md/1.0
deviceId: simlab-centrifuge
title: "SimLab Benchtop Centrifuge (simlab-centrifuge) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
capabilities: [bhms.centrifuge]
resources: [centrifuge-1/rotor, centrifuge-1/lid, centrifuge-u1/program]
ttlMs: 60000
cacheScope: private
---

# SimLab Benchtop Centrifuge (`simlab-centrifuge`)

## overview
`simlab-centrifuge` is a simulated eight-position benchtop centrifuge (`simlab/src/simlab/twins/centrifuge.py`) with a hardware lid interlock and pre-spin rotor imbalance check, backed by a shared deterministic `CentrifugeModel` over SimLab's material `Ledger`. It is exposed through **two BHMS interfaces** over the exact same physical model:

1. **Native BHMS Twin (`simlab/src/simlab/twins/centrifuge.py`):** Server `simlab-centrifuge` (title `"SimLab centrifuge"`), default runtime `deviceId: "centrifuge-1"`, name `"Benchtop centrifuge"`, exclusive resources `["centrifuge-1/rotor", "centrifuge-1/lid"]`, tags `["simlab", "centrifuge", "simulated"]`, identity `SimLab / centrifuge twin / fw 1`. Exposes `speed` and `lid_open` (`measured`), `lid_locked` (`reported`), blocking tachometer-verified hazardous `spin`, `open_lid`, `close_lid`, and a commissioned `on_stop` braking hook (`stopMaxDurationMs: 500`).
2. **OPC UA-Bridged Centrifuge (`simlab/src/simlab/instruments/opcua_centrifuge.py` + `CENTRIFUGE_OPCUA` in `simlab/src/simlab/profiles.py` via `simlab/src/simlab/adapters/opcua.py`):** Real `asyncua` OPC UA server (`opc.tcp://<host>:<port>/simlab/centrifuge`, namespace `urn:simlab:centrifuge`, object `Objects/Centrifuge`) exposed by `simlab-opcua-adapter` as default runtime `deviceId: "centrifuge-u1"`, name `"OPC UA centrifuge"`, exclusive resource `["centrifuge-u1/program"]`, tags `["simlab", "adapter", "opcua", "simulated"]`. Exposes `speed`, `lid_open`, `lid_locked`, `imbalance`, `state`, and non-blocking `reported`-completion actions `start_program`, `open_lid`, `close_lid`, and `abort` (`stop: unsupported` at protocol level).

- **Device Kind:** `native` (`durability: "process"`, Ruling R16 simulated device — readings are not evidence about physical hardware).
- **Capabilities:** `bhms.centrifuge`
- **Streams & Topology:** No binary streams (`streams/*`) and no declared BHMS `topology` edges. Rotor positions are ledger sites `centrifuge_rotor_1` through `centrifuge_rotor_8` (opposite pairs: `(1, 5)`, `(2, 6)`, `(3, 7)`, `(4, 8)`).
- **Rotor Physics, Units & Enforced Interlocks (`CentrifugeModel`):**
  - **Speed Units:** UCUM **`Hz`** (rotations per second — `1 Hz = 60 rpm`, e.g., `10 000 rpm = 166.67 Hz`, `MAX_HZ = 250.0 Hz = 15 000 rpm`). Never pass RPM numbers as `Hz`!
  - **Trapezoidal Ramp Profile:** Accelerates at `ACCEL_HZ_S = 10.0 Hz/s`, holds at target speed for `duration` / `hold_seconds`, then decelerates at `DECEL_HZ_S = 8.0 Hz/s`. Total elapsed time = `speed / 10.0 + hold_s + speed / 8.0`.
  - **Lid Interlock:** `lid_locked` is `true` whenever a program is running or `speed > 0.5 Hz` (`LOCK_HZ`). Opening the lid while locked is refused before anything moves (`effect: "none"`). Starting a spin with `lid_open == true` or while already spinning is also refused (`effect: "none"`). Lid travel takes `1.5 s` (`LID_S`) on `centrifuge-1`.
  - **Imbalance Refusal:** Each tube weighs `TUBE_MASS_G = 10.0 g` plus liquid at `1e-3 g/uL` (`1 g/mL`); an empty opposite slot counts as `0.0 g`. If the maximum opposite-slot mass difference exceeds `IMBALANCE_LIMIT_G = 1.0 g`, spin start is refused before the rotor turns (`effect: "none"`).
  - **Hazardous Authorization (BHMS-AUTH-003 & BHMS-DEV-033):** Both `spin` (`centrifuge-1`) and `start_program` (`centrifuge-u1`) have `effect: "hazardous"` and `requiresLease: true`. Wildcard scopes do **NOT** grant hazardous actions — an explicit literal action scope (`invoke:<deviceId>/spin` or `invoke:<deviceId>/start_program`, or `admin`) is required.

### Properties
| Property | Interface | Unit / Type | Evidence | Read Effect | Notes |
|---|---|---|---|---|---|
| `speed` | `centrifuge-1`, `centrifuge-u1` | `Hz` (`number`, max `10 Hz` native; `[0..300]` OPC UA) | `measured` | `none` | Tachometer rotor speed in rotations/s (`sigma = 0.05 Hz`, clamped `>= 0`). OPC UA node `Centrifuge/Speed`. |
| `lid_open` | `centrifuge-1`, `centrifuge-u1` | `boolean` | `measured` | `none` | Lid switch (`lid_switch` / `Centrifuge/LidOpen`): `true` when open. Starts `false` (closed). |
| `lid_locked` | `centrifuge-1`, `centrifuge-u1` | `boolean` | `reported` | `none` | Hardware interlock (`Centrifuge/LidLocked`): `true` while running or `speed > 0.5 Hz`. |
| `imbalance` | `centrifuge-u1` (OPC UA) | `g` (`number`, `[0..1000]`) | `reported` | `none` | Largest opposite-slot mass difference (`Centrifuge/Imbalance`). Must be `<= 1.0 g` before starting. |
| `state` | `centrifuge-u1` (OPC UA) | `string` | `reported` | `none` | Unit state (`Centrifuge/State`): `"idle"` or `"spinning"`. |

## startup
1. Discover the active interface via `bhms_find` and call `bhms_describe` on `centrifuge-1` (native) or `centrifuge-u1` (OPC UA) plus `bhms_manual(..., sections=["enforced_constraints"])` to confirm literal hazardous action scope, narrowed speed/duration bounds, and lease requirements.
2. Read baseline telemetry via `bhms_read`:
   - Native `centrifuge-1`: read `["speed", "lid_open", "lid_locked"]` and confirm `quality == "valid"` on `speed` and `lid_open`.
   - OPC UA `centrifuge-u1`: read `["speed", "lid_open", "lid_locked", "imbalance", "state"]` and verify `state == "idle"` and `imbalance <= 1.0 g` before starting a spin.
3. Acquire the required exclusive lease **before** hazardous spinning:
   - Native `centrifuge-1`: `bhms_lease(operation="acquire", resources=["centrifuge-1/rotor"], ttl_ms=30000)` (add `"centrifuge-1/lid"` if also operating the lid under `require_leases=True`). Keep the lease renewed throughout long spins (`onLeaseLoss: "cancel"` immediately aborts and brakes the spin!).
   - OPC UA `centrifuge-u1`: `bhms_lease(operation="acquire", resources=["centrifuge-u1/program"], ttl_ms=30000)`.
4. **Preflight hazardous spin actions:** Always run `bhms_invoke(..., dry_run=true)` before invoking `spin` or `start_program` to confirm `Hz` units, bounds (`[1.5..250.0] Hz`, `[1..3600] s`), literal authorization scope, and active lease with `mayHaveActed=false`.

## workflows
### Lid Control (Loading & Unloading Tubes)
<!-- bhms:block actions=[open_lid,close_lid] -->
1. Before calling `open_lid()`, read `lid_locked` and `speed` and confirm `lid_locked == false` and `speed <= 0.5 Hz`. If locked, the interlock refuses `open_lid()` with `DeviceFault(effect="none")`.
2. Call `open_lid()` (`effect: reversible`, `idempotency: absolute`, `cancel: unsupported`, `maxDurationMs: 10000`):
   - Native `centrifuge-1`: `completionEvidence: measured`, `verifiedBy: ["lid_open"]`, `typicalDurationMs: 1500`, `resources: ["centrifuge-1/lid"]`.
   - OPC UA `centrifuge-u1`: `completionEvidence: reported`, `resources: ["centrifuge-u1/program"]`, returns `{"message": "ok"}`; read `lid_open` afterwards to verify `true`.
3. Ensure opposite rotor slots `(1,5)`, `(2,6)`, `(3,7)`, `(4,8)` are mass-balanced within `<= 1.0 g` (empty slot = `0 g`; filled tube = `10 g + volume_uL * 0.001 g`).
4. Call `close_lid()` (`maxDurationMs: 10000`) and confirm `lid_open == false` before spinning.
<!-- /bhms:block -->

### Run a Spin Program (Hazardous — Native `centrifuge-1`)
<!-- bhms:block actions=[spin] -->
- **Contract:** `spin(speed, duration)` — `effect: hazardous`, `idempotency: relative`, `completionEvidence: measured`, `verifiedBy: ["speed"]`, `cancel: supported`, `requiresLease: true`, `onLeaseLoss: cancel`, `maxDurationMs: 3700000`, `typicalDurationMs: 300000`, `resources: ["centrifuge-1/rotor"]`, `preconditions: "lid closed; rotor balanced within 1 g"`.
- **Arguments:** `speed` in `[1.5..250.0] Hz` (rotations/s; convert RPM by dividing by `60`), `duration` in `[1..3600] s` (hold time at speed, excluding ramp-up `speed/10 s` and ramp-down `speed/8 s`).
- **Execution:** Confirm `lid_open == false`, hold an active lease on `centrifuge-1/rotor` (renewing for runs longer than lease TTL), preflight with `dry_run: true`, then invoke `spin` with a deterministic `operation_key` and `require_verified: true`. The action blocks through ramp-up, tachometer verification (`abs(speed - target) <= 0.5 Hz`), hold, and full ramp-down, returning `{"peak_speed": <Hz|null>}`.
<!-- /bhms:block -->

### Start & Monitor a Spin Program (Hazardous — OPC UA `centrifuge-u1`)
<!-- bhms:block actions=[start_program,abort] -->
- **`start_program(speed_hz, hold_seconds)`:** `effect: hazardous`, `idempotency: relative`, `completionEvidence: reported`, `cancel: unsupported`, `requiresLease: true`, `maxDurationMs: 10000`, `resources: ["centrifuge-u1/program"]`.
- **Arguments:** `speed_hz` in `[1.5..250.0] Hz`, `hold_seconds` in `[1.0..3600.0] s`.
- **Non-blocking pattern:**
  1. Read `lid_open == false`, `state == "idle"`, and `imbalance <= 1.0 g`.
  2. Hold a lease on `centrifuge-u1/program`, preflight with `dry_run: true`, and invoke `start_program` -> returns `{"message": "program accepted, <total> s"}` immediately upon OPC UA call acceptance (NOT spin completion!).
  3. Poll `bhms_read(device_id="centrifuge-u1", properties=["speed", "state", "lid_locked"])` to observe ramp-up, verify tachometer reaches `speed_hz`, and wait until `state == "idle"` and `lid_locked == false` before calling `open_lid()`.
  4. To brake early on `centrifuge-u1`, call `abort()` (`effect: reversible`, `idempotency: idempotent`, `completionEvidence: reported`, `maxDurationMs: 10000`, `resources: ["centrifuge-u1/program"]`) and wait for `speed <= 0.5 Hz` and `lid_locked == false`.
<!-- /bhms:block -->

## troubleshooting
- **`DEVICE_FAULT` (`effect: "none"`) — Interlock / Balance Refusal:**
  - `"the lid is open"`: Call `close_lid()`, verify `lid_open == false`, then retry.
  - `"the lid is locked while the rotor is turning"`: Wait for spin/braking to finish (`speed <= 0.5 Hz` and `lid_locked == false`), or brake via `bhms_stop` (`centrifuge-1`) / `abort()` (`centrifuge-u1`), before calling `open_lid()`.
  - `"rotor imbalance X g exceeds 1.0 g"`: Balance opposite rotor positions `(1,5)`, `(2,6)`, `(3,7)`, `(4,8)` within `1.0 g` before retrying.
  - `"a spin program is already running"`: Wait for the active program to complete or brake it first.
- **`OUT_OF_RANGE` / `UNIT_MISMATCH`:** Ensure speed is in **`Hz`** (`[1.5..250.0] Hz`), NOT RPM (divide RPM by `60`), and hold time is in **`s`** (`[1..3600] s`).
- **`UNAUTHORIZED`:** Hazardous actions (`spin`, `start_program`) cannot be authorized by wildcard scopes (`BHMS-AUTH-003`). Request literal scope `invoke:<deviceId>/spin` (or `start_program`) from the operator.
- **`LEASE_REQUIRED` / `LEASE_CONFLICT` / `LEASE_EXPIRED`:** Acquire or renew `centrifuge-1/rotor` (or `centrifuge-u1/program`). On `centrifuge-1`, losing the lease during `spin` triggers `onLeaseLoss: "cancel"` — the rotor immediately brakes and the operation ends `Canceled(effect="unverified")`.
- **`sensor_disconnect` / `quality: "invalid"`:** On `centrifuge-1`, `speed` (`tach`) or `lid_open` (`lid_switch`) returns `quality: "invalid"` (`value: null`), causing `peak_speed: null` and unverified completion. Do not assume the lid is closed or rotor is stopped without valid readings.
- **`DEVICE_UNAVAILABLE` / `power_loss` / `unknown` Outcome / `STALE`:**
  - On `STALE`: call `bhms_describe` to refresh the digest.
  - On `power_loss`: `centrifuge-1` goes `offline` and reconciles from its command log when power returns; `centrifuge-u1` returns OPC UA `BadNoCommunication` (errors before send fail with `effect="none"`, while dropped sessions after send end `unknown` and reconcile `open_lid`/`close_lid` via `lid_open` readback). Because `spin` and `start_program` have `idempotency: relative`, **NEVER** blindly re-invoke with a new `operation_key` after an `unknown` outcome — check `bhms_operation(operation_key=...)` and read `speed`, `lid_locked`, and `state` first!

## shutdown_and_stop
- **Native `centrifuge-1` Stop Support:** `stop: supported`, `stopEvidence: reported`, `stopMaxDurationMs: 500`, `onDisconnect: unknown`, `stopLockout: false`. Calling `bhms_stop(device_ids=["centrifuge-1"], reason="...")` executes `halt` -> `fuge.abort(None)` (immediately initiating deceleration at `8.0 Hz/s`), cancels in-flight `spin` (`Canceled(effect="unverified", detail="spin aborted and braked ...")`), and revokes leases on `centrifuge-1/rotor` and `centrifuge-1/lid`. **The lid remains locked until the rotor decelerates below `0.5 Hz`.**
- **OPC UA `centrifuge-u1` Stop Support:** `stop: unsupported`, `stopEvidence: none`, `stopMaxDurationMs: n/a`, `onDisconnect: unknown`, `stopLockout: false`. Calling `bhms_stop` revokes leases on `centrifuge-u1/program` without invoking OPC UA `Abort`; to actively brake the rotor on `centrifuge-u1`, invoke action `abort()`!
- **Safe Shutdown Sequence:**
  1. Allow the spin program to finish normally, or brake immediately via `bhms_stop` (`centrifuge-1`) / `abort()` (`centrifuge-u1`).
  2. Poll `speed` and `lid_locked` via `bhms_read` until `speed <= 0.5 Hz` and `lid_locked == false`.
  3. Optionally call `open_lid()` to unload tubes, then `close_lid()` to leave the chamber protected.
  4. Release all held leases (`centrifuge-1/rotor`, `centrifuge-1/lid`, or `centrifuge-u1/program`).
