---
bhmsManual: device.md/1.0
deviceId: pump-1
title: "Reagent Syringe Pump (pump-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
capabilities: [io.bhms.fluidics.pump.v1, bhms.liquid.dispense]
resources: [pump-1/plunger]
ttlMs: 60000
cacheScope: private
---

# Reagent Syringe Pump (`pump-1`)

## overview
`pump-1` is a native single-plunger microfluidic syringe pump (`deviceKind: native`) exposed in two deployment profiles across BHMS bench and lab-cell configurations. Always inspect `bhms_describe` and `enforced_constraints` before acting to confirm which profile and gateway namespace (`lab/pump-1` or `pump/pump-1`) is active.

- **Lab Cell Profile (`examples/bhms/lab_cell/lab_server.py`, mounted as `lab/pump-1`):**
  - **Name / Description:** Reagent Syringe Pump — *Precision microfluidic reagent dispenser with hazardous high-pressure purge.*
  - **Capabilities / Tags:** `io.bhms.fluidics.pump.v1`; tags `fluidics`, `lab`, `simulator`.
  - **Exclusive Resource:** `pump-1/plunger`.
  - **Actions:**
    <!-- bhms:block actions=[dispense] -->
    - `dispense`: irreversible, relative, cancelable, `maxDurationMs: 5000`.
    <!-- /bhms:block -->
    <!-- bhms:block actions=[purge] -->
    - `purge`: hazardous, relative, non-cancelable, `maxDurationMs: 5000`.
    <!-- /bhms:block -->
  - **Stop:** Commissioned stop procedure (`stop: supported`, `stopEvidence: reported`, `stopMaxDurationMs: 2000`).
- **Standalone Bench Profile (`examples/bhms/pump_server.py`, mounted as `pump/pump-1`):**
  - **Name / Description:** Syringe pump — *Simulated syringe pump with one plunger.*
  - **Capabilities:** `bhms.liquid.dispense`.
  - **Exclusive Resource:** `pump-1/plunger`.
  - **Actions:** `dispense` only (irreversible, relative, non-cancelable, `maxDurationMs: 10000`).
  - **Stop:** No commissioned stop procedure (`stop: unsupported`, `stopEvidence: none`).
- **Streams & Topology:** No binary streams are declared. `pump-1/plunger` has no direct `exclusiveWith` topology edges in `examples/bhms/lab_cell/gateway.toml` or `examples/bhms/gateway.toml`.

### Properties
| Property | Profile | Unit / Type | Evidence | Read Effect | Observable | Notes |
|---|---|---|---|---|---|---|
| `level_ul` | Lab Cell (`lab_server.py`) | `uL` (`number`) | `simulated` | `none` | `true` | Remaining syringe reagent level (starts at `1000.0 uL`, decrements on `dispense`, clamped at `0.0 uL`). Supports challenge-response reads. |
| `dispensed_ul` | Lab Cell (`lab_server.py`) | `uL` (`number`) | `simulated` | `none` | `true` | Cumulative reagent volume dispensed since server start (starts at `0.0 uL`). |
| `dispensed_total` | Bench (`pump_server.py`) | `uL` (`number`) | `simulated` | `none` | `true` | Total volume dispensed since server start (starts at `0.0 uL`). |

## startup
1. Inspect `enforced_constraints` via `bhms_manual(device_id="pump-1", sections=["enforced_constraints"])` (or gateway-namespaced ID `lab/pump-1` / `pump/pump-1`) and call `bhms_describe` to verify:
   - Active profile schema (`volume_ul` in Lab Cell vs `volume` in Bench).
   - Principal narrowed bounds (e.g., `lab_cell/gateway.toml` narrows `lab/pump-1/dispense` `volume_ul` to `maximum: 250 uL`; `examples/bhms/gateway.toml` narrows `pump/pump-1/dispense` `volume` to `maximum: 100 uL`).
   - Remaining cumulative budgets (e.g., `lab_cell/gateway.toml` enforces budget `reagent` of `400 uL` per `3600000 ms` on `lab/pump-1/dispense` `/volume_ul`).
   - Whether your principal holds explicit literal scope for hazardous actions (`BHMS-AUTH-003`).
2. Read baseline properties via `bhms_read`:
   - Lab Cell profile: read `["level_ul", "dispensed_ul"]` and confirm `quality == "valid"` and sufficient `level_ul` for the planned dispense.
   - Bench profile: read `["dispensed_total"]` and confirm `quality == "valid"`.
   - In the Lab Cell, also check `safety-sensor-1` (`enclosure_closed == true` and `interlock_ok == true`) before fluidic actuation.
3. Acquire an exclusive lease on `["pump-1/plunger"]` via `bhms_lease(operation="acquire", resources=["pump-1/plunger"], ttl_ms=15000)` if using session leases (or rely on automatic per-operation leasing when supported by the bridge).
4. Preflight irreversible or hazardous actions using `bhms_invoke(..., dry_run=true)` to confirm argument bounds, lease validity, and remaining budget with zero physical effect (`mayHaveActed=false`).

## workflows
<!-- bhms:block actions=[dispense] -->
### Standard Reagent Dispense
1. Confirm the active argument name from `bhms_describe` (`volume_ul` on Lab Cell `lab_server.py`, or `volume` on standalone `pump_server.py`), and verify the requested dose is within `[1..500] uL` (`step=0.1 uL`, UCUM `uL`) AND within any tighter Gateway narrowed bound (`<= 250 uL` in Lab Cell agent policy; `<= 100 uL` in Bench agent policy) and remaining hourly budget.
2. Run a `dry_run: true` preflight before the real invocation, because `dispense` has `effect: irreversible` and `idempotency: relative`.
3. Invoke `dispense` with a unique deterministic `operation_key` while holding a valid lease on `pump-1/plunger`:
   - Lab Cell (`lab_server.py`): `dispense(volume_ul=...)` (`maxDurationMs: 5000`, `cancel: supported`, `completionEvidence: reported`, `onLeaseLoss: finish`) -> returns `{"dispensed_ul": <uL>, "remaining_ul": <uL>}`.
   - Bench (`pump_server.py`): `dispense(volume=...)` (`maxDurationMs: 10000`, `cancel: unsupported`, `completionEvidence: reported`, `onLeaseLoss: finish`) -> returns `{"dispensed": <uL>}`.
4. After completion, confirm cumulative state via `bhms_read` (`dispensed_ul` and `level_ul`, or `dispensed_total`) before scheduling a subsequent dose. Because `idempotency` is `relative`, never issue a second call with a new `operation_key` unless you intentionally want an additional dose.
<!-- /bhms:block -->

<!-- bhms:block actions=[purge] -->
### High-Pressure Line Purge (Hazardous — Lab Cell Only)
`purge` is available only on the Lab Cell profile (`lab_server.py`) and is classified `effect: hazardous`, `idempotency: relative`, `cancel: unsupported`, `requiresLease: true`, `maxDurationMs: 5000`, `completionEvidence: reported`. Wildcard scopes such as `invoke:lab/*/*` do NOT grant `purge` (`BHMS-AUTH-003`); a literal `invoke:<deviceId>/purge` or `admin` scope is required.

1. Confirm waste routing, line containment, and enclosure interlock status (`enclosure_closed == true`, `interlock_ok == true` on `safety-sensor-1`).
2. Hold an exclusive lease on `pump-1/plunger` and run `dry_run: true` preflight with `volume_ul` in `[10..500] uL` (`step=0.1 uL`, default `100.0 uL`).
3. Invoke `purge(volume_ul=...)` with a deterministic `operation_key`. `purge` cannot be canceled once admitted (`cancel: unsupported`).
4. Verify return payload `{"purged_ul": <uL>}` and inspect `level_ul` / `dispensed_ul` via `bhms_read` before resuming normal dispensing.
<!-- /bhms:block -->

## troubleshooting
- **`STALE` (`retry: after-reconcile`):** The device description digest changed or a precondition is stale. Call `bhms_describe` to refresh the digest and bounds, then re-read `level_ul` / `dispensed_ul` (or `dispensed_total`) via `bhms_read` before retrying.
- **`OUT_OF_RANGE` (`retry: never`):** Requested volume violated the device envelope (`[1..500] uL` for dispensing, `[10..500] uL` for high-pressure purging, `multipleOf: 0.1`), a narrowed Gateway policy maximum (`250 uL` or `100 uL`), or a cumulative budget limit (e.g., `reagent` `400 uL/h`). Check `enforced_constraints`, split or reduce the volume within policy, and preflight with `dry_run: true`.
- **`UNIT_MISMATCH` / `INVALID_ARGUMENT` (`retry: never`):** Confirm you are using the exact parameter name for the active profile (`volume_ul` on Lab Cell vs `volume` on Bench) and numeric values in `uL` with `0.1 uL` step.
- **`UNAUTHORIZED` (`retry: never`):** Your principal lacks scope (for example, hazardous actions require a literal scope name rather than a wildcard). Do not retry or attempt workarounds; report the scope refusal to the operator.
- **`LEASE_REQUIRED` / `LEASE_CONFLICT` / `LEASE_EXPIRED` / `FENCED`:** Another principal holds `pump-1/plunger`, or your lease expired/was preempted. Back off on `LEASE_CONFLICT`, check lease status via `bhms_lease`, re-read properties to verify no unexpected dispense occurred, then acquire a fresh lease.
- **`DEVICE_UNAVAILABLE` (`retry: backoff`):** The upstream `lab_server.py` or `pump_server.py` process is offline or restarting. Wait with backoff, verify status via `bhms_describe`, and reconcile any in-flight operation before issuing new commands.
- **Canceled Dispense (`Canceled(effect="unverified")`) or `unknown` Outcome / `DEADLINE_EXCEEDED`:** Because fluidic actuation on `pump-1` is `relative` and irreversible/hazardous, **NEVER** blindly re-invoke with a new `operation_key`. Query `bhms_operation(operation_key=...)` first, compare `dispensed_ul` / `level_ul` (or `dispensed_total`) against your pre-call baseline via `bhms_read`, and request operator reconciliation (`bhms_resolve`) if the operation remains `unknown` (which inhibits further actuation on `pump-1/plunger` under BHMS-OPS-042).

## shutdown_and_stop
- **Stop Support (Lab Cell `lab_server.py`):** `stop: supported`, `stopEvidence: reported`, `stopMaxDurationMs: 2000`. Calling `bhms_stop(device_ids=["pump-1"], reason="...")` executes the commissioned `stop_pump` procedure, cancels cancelable operations (`dispense`), and revokes all leases on `pump-1/plunger`.
- **Stop Support (Standalone Bench `pump_server.py`):** `stop: unsupported`, `stopEvidence: none`, `stopMaxDurationMs: n/a`. Calling `bhms_stop` still cancels any cancelable operations and revokes all leases on `pump-1/plunger`, but executes no hardware stop hook.
- **On Disconnect:** `onDisconnect: unknown` (in both profiles). Do not assume the plunger halts automatically on link drop; verify `dispensed_ul` / `level_ul` (or `dispensed_total`) upon reconnection.
- **Stop Lockout:** `stopLockout: false` (no protocol-level lockout latch; still verify baseline telemetry via `bhms_read` before re-acquiring a lease and resuming).
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight plunger action to reach a terminal state, or call `bhms_stop` immediately if an abnormal dispense occurs.
  2. Read final `level_ul` and `dispensed_ul` (or `dispensed_total`) via `bhms_read` to record reagent consumption.
  3. Release the session lease on `pump-1/plunger` via `bhms_lease(operation="release", ...)`.
