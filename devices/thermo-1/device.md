---
bhmsManual: device.md/1.0
deviceId: thermo-1
title: "Bench thermometer (thermo-1) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: sensor
capabilities: [bhms.sensor.temperature]
resources: []
ttlMs: 60000
cacheScope: private
---

# Bench thermometer (`thermo-1`)

## overview
`thermo-1` is a read-only simulated bench temperature sensor (`deviceKind: native`, defined in `examples/bhms/thermo_server.py` and mounted as `thermo/thermo-1` in `examples/bhms/gateway.toml`). It declares no actions and no exclusive resources: agents can read or subscribe to bench temperature telemetry but can never actuate it.

- **Device Kind:** `native`
- **Capabilities:** `bhms.sensor.temperature`
- **Exclusive Resources:** none (`[]`)
- **Actions:** none (read-only sensor)
- **Streams & Topology:** no binary streams and no topology coupling edges declared.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Observable | Max Rate | Description |
|---|---|---|---|---|---|---|
| `temperature` | `Cel` (`number`) | `simulated` | `none` | `true` | `10 Hz` | Bench temperature (a slow sine around `21 Cel`: `21.0 + 0.5 * sin(t / 30)`, spanning `[20.5..21.5] Cel`). |

## startup
1. Inspect `enforced_constraints` via `bhms_manual(device_id="thermo-1", sections=["enforced_constraints"])` (or `thermo/thermo-1` when behind `examples/bhms/gateway.toml`) and verify your principal holds `read` scope.
2. Call `bhms_describe(device_id="thermo-1")` to verify `status == "online"`, `actions == {}`, and the live `digest`.
3. Perform a baseline observation via `bhms_read(device_id="thermo-1", properties=["temperature"])` and confirm `quality == "valid"`, `ageMs` is within your task freshness tolerance, and units are `Cel`.
4. No lease acquisition or `dry_run` actuation preflight is required because `thermo-1` declares no actions and no resources.

## workflows
### Point-in-Time Temperature Check
1. Call `bhms_read(device_id="thermo-1", properties=["temperature"])` whenever an ambient bench temperature check is required prior to or during workcell operations.
2. Inspect `value` (`Cel`), `quality` (`"valid"`), `evidence` (`"simulated"`), and `ageMs` before using the reading in downstream control decisions.

### Continuous Temperature Monitoring (`subscriptions/listen`)
1. Because `temperature` is declared `observable: true` with `maxRateHz: 10`, subscribe via `subscriptions/listen` at a rate `<= 10 Hz` (for typical bench monitoring, `0.5–2 Hz` is ample because the signal period is `~188.5 s`).
2. Do not attempt to call `bhms_invoke` on `thermo-1` — it has no actions and any invocation will be refused (`UNKNOWN_ACTION` or `UNAUTHORIZED`).

## troubleshooting
- **`STALE` (`retry: after-reconcile`) or aged `ageMs`:** Call `bhms_describe` to refresh the device digest, then re-read `temperature` via `bhms_read` to acquire a fresh observation. Never act on other bench devices using stale thermal telemetry.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT` (`retry: never`):** Check subscription rate (`<= 10 Hz`) or property name spelling (`temperature`, exact lowercase).
- **`UNKNOWN_ACTION` / `UNAUTHORIZED` (`retry: never`):** `thermo-1` is strictly read-only (`actions: {}`); verify your principal has `read` scope and never invoke actions on this device.
- **`LEASE_CONFLICT`:** Not expected on `thermo-1` because it declares no resources (`resources: []`) and `readEffect: none`; if seen on a Gateway call, verify you targeted `thermo-1` rather than a leased sibling device (`bench/stage-z` or `pump/pump-1`).
- **`DEVICE_UNAVAILABLE` (`retry: backoff`):** The upstream `thermo_server.py` stdio process is offline or restarting. Wait with backoff and verify reachability via `bhms_describe` before retrying `bhms_read`.
- **Hardware Faults / `unknown` Outcomes:** `thermo-1` executes no actions, so action-induced `unknown` outcomes do not occur here. If `quality != "valid"` or readings jump outside the expected bench range (`~20.5..21.5 Cel` in simulation), treat the telemetry as untrusted and halt dependent bench actuators via `bhms_stop`.

## shutdown_and_stop
- **Stop Support:** `stop: unsupported` (`stopEvidence: none`, `stopMaxDurationMs: n/a`). Calling `bhms_stop(device_ids=["thermo-1"], reason="...")` executes no hardware stop hook (and there are no actions or leases to revoke on `thermo-1`).
- **On Disconnect:** `onDisconnect: unknown`. On link loss, assume bench temperature is unmonitored until `status == "online"` and fresh `quality == "valid"` reads resume.
- **Stop Lockout:** `stopLockout: false`.
- **Safe Shutdown Sequence:**
  1. Close any active `subscriptions/listen` streams on `thermo-1`.
  2. No lease release or hardware homing is needed.
