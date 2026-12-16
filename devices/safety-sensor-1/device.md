---
bhmsManual: device.md/1.0
deviceId: safety-sensor-1
title: "Enclosure Safety Interlock (safety-sensor-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: sensor
capabilities: [io.bhms.safety.sensor.v1]
resources: [safety-sensor-1/interlock]
ttlMs: 60000
cacheScope: private
---

# Enclosure Safety Interlock (`safety-sensor-1`)

## overview
`safety-sensor-1` is a read-only enclosure hatch and safety interlock monitor (`deviceKind: native`, defined in `examples/bhms/lab_cell/lab_server.py` and mounted as `lab/safety-sensor-1` in `examples/bhms/lab_cell/gateway.toml`). It reports live boolean safety state for the Lab Cell enclosure so agents and safety supervisors can gate actuation on co-located lab devices (`lab/pump-1`, `lab/microscope-1`, `arm/bhms-arm`, `mcu/bench-rig`, `carousel/carousel-1`).

- **Device Kind:** `native`
- **Capabilities:** `io.bhms.safety.sensor.v1`
- **Tags:** `safety`, `lab`, `simulator`
- **Exclusive Resource:** `safety-sensor-1/interlock` (declared on the device; reading properties does NOT require a lease because `readEffect: none`).
- **Actions:** none (`{}` — strictly read-only; agents cannot override, bypass, or clear the interlock).
- **Streams & Topology:** no binary streams and no direct `exclusiveWith` topology edges declared in `examples/bhms/lab_cell/gateway.toml`.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Observable | Notes |
|---|---|---|---|---|---|
| `enclosure_closed` | `boolean` | `simulated` | `none` | `true` | `true` when the lab-cell enclosure hatch is closed; `false` when open. Supports challenge-response reads (`challenge` nonce). |
| `interlock_ok` | `boolean` | `simulated` | `none` | `true` | `true` when the safety interlock chain is healthy; `false` when tripped/unsafe. Supports challenge-response reads (`challenge` nonce). |

## startup
1. Inspect `enforced_constraints` via `bhms_manual(device_id="safety-sensor-1", sections=["enforced_constraints"])` (or `lab/safety-sensor-1` behind `lab-cell-gateway`) to verify your principal has `read` scope.
2. Call `bhms_describe(device_id="safety-sensor-1")` to verify `status == "online"`, `actions == {}`, and the live `digest`.
3. Perform a fresh batch read via `bhms_read(device_id="safety-sensor-1", properties=["enclosure_closed", "interlock_ok"])` and confirm:
   - `quality == "valid"` on both observations,
   - `ageMs` is fresh (challenge-response reads are supported on both getters to prove live acquisition), and
   - BOTH `enclosure_closed == true` AND `interlock_ok == true`.
4. If either boolean is `false`, `quality != "valid"`, or `safety-sensor-1` is unreachable, **DO NOT** proceed with actuation on any lab-cell device; alert the operator.
5. No lease acquisition or `dry_run` action preflight is needed on `safety-sensor-1` itself.

## workflows
### Pre-Actuation Safety Gate Check
1. Immediately before invoking any motion, optical, or fluidics action in the Lab Cell (such as `lab/pump-1/dispense`, `lab/pump-1/purge`, `lab/microscope-1/focus`, or `arm/bhms-arm/*`), read `["enclosure_closed", "interlock_ok"]` via `bhms_read`.
2. Proceed ONLY when both properties return `true` with `quality == "valid"` and fresh `ageMs`.

### Continuous Interlock Supervision (`subscriptions/listen`)
1. Subscribe to `["enclosure_closed", "interlock_ok"]` via `subscriptions/listen` (`observable: true`) during multi-step lab-cell runs.
2. On ANY transition where `enclosure_closed == false` OR `interlock_ok == false`, immediately call `bhms_stop` on all active Lab Cell actuators (or `bhms_stop(all=true, reason="enclosure interlock opened")` when authorized) and pause the workflow until an operator physically restores the enclosure and both properties read `true` again.

## troubleshooting
- **`STALE` (`retry: after-reconcile`) or aged `ageMs`:** Call `bhms_describe` and re-read `["enclosure_closed", "interlock_ok"]` via `bhms_read`. Fail closed: never treat a stale `true` interlock reading as proof that the enclosure is still closed.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT` (`retry: never`):** Verify exact property names (`enclosure_closed`, `interlock_ok`).
- **`UNKNOWN_ACTION` / `UNAUTHORIZED` (`retry: never`):** `safety-sensor-1` is strictly read-only (`actions: {}`); there is no action to bypass or reset it. Verify your principal has `read` scope.
- **`LEASE_CONFLICT`:** Reading `enclosure_closed` and `interlock_ok` has `readEffect: none` and `requiresLease: false`, so leases are not needed to monitor `safety-sensor-1`. Do not acquire a lease on `safety-sensor-1/interlock` unnecessarily.
- **`DEVICE_UNAVAILABLE` (`retry: backoff`):** The upstream `lab_server.py` process is offline or unreachable. Fail closed — stop any active Lab Cell actuators immediately and wait with backoff until `safety-sensor-1` returns `online` and confirms `enclosure_closed == true` and `interlock_ok == true`.
- **Interlock Tripped (`enclosure_closed == false` or `interlock_ok == false`) / `unknown` State:** Never attempt software overrides. Stop all active lab-cell actuators via `bhms_stop`, inform the operator of which flag is `false`, and wait for physical verification before resuming.

## shutdown_and_stop
- **Stop Support:** `stop: unsupported` (`stopEvidence: none`, `stopMaxDurationMs: n/a`). Calling `bhms_stop(device_ids=["safety-sensor-1"], reason="...")` performs no hardware stop hook (and cancels/revokes any operations/leases if present, though `safety-sensor-1` has no actions).
- **On Disconnect:** `onDisconnect: unknown`. Treat loss of connectivity to `safety-sensor-1` as fail-closed unsafe for all Lab Cell actuators until reachability and valid `true` readings are restored.
- **Stop Lockout:** `stopLockout: false`.
- **Safe Shutdown Sequence:**
  1. Ensure all actuated Lab Cell devices have completed safely or been stopped before shutting down interlock monitoring.
  2. Close any active `subscriptions/listen` streams on `safety-sensor-1`.
