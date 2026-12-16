---
bhmsManual: device.md/1.0
deviceId: simlab-balance
title: "SimLab Analytical Balance (simlab-balance) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.balance]
resources: [balance-1/pan, balance-s1/instrument]
ttlMs: 60000
cacheScope: private
---

# SimLab Analytical Balance (`simlab-balance`)

## overview
`simlab-balance` is a simulated analytical balance (`simlab/src/simlab/twins/balance.py`) backed by a shared load-cell physics model (`BalanceModel`) over SimLab's material `Ledger` at bench site `balance`. It is exposed through **two BHMS interfaces** over the exact same physical model:

1. **Native BHMS Twin (`simlab/src/simlab/twins/balance.py`):** Server `simlab-balance` (title `"SimLab balance"`), default runtime `deviceId: "balance-1"`, name `"Analytical balance"`, exclusive resource `balance-1/pan`, tags `["simlab", "balance", "simulated"]`, identity `SimLab / balance twin / fw 1`. Exposes `mass` and `stable` (`measured`), plus closed-loop settling `tare` (verified by `mass`) and multi-sample averaging `weigh`, and a commissioned `on_stop` hook (`stopMaxDurationMs: 100`).
2. **SCPI-Bridged Balance (`simlab/src/simlab/instruments/scpi_balance.py` + `BALANCE_SCPI` in `simlab/src/simlab/profiles.py` via `simlab/src/simlab/adapters/scpi.py`):** Real line-oriented ASCII SCPI-over-TCP server (`*IDN?` -> `SIMLAB,BALANCE-220,SN0001,1.0`, verified against prefix `SIMLAB,BALANCE`) exposed by `simlab-scpi-adapter` as default runtime `deviceId: "balance-s1"`, name `"SCPI balance"`, exclusive resource `balance-s1/instrument`, tags `["simlab", "adapter", "scpi", "simulated"]`. Exposes `mass` (`measured`), `stable` and `capacity` (`reported`), and a raw `tare` action (`completionEvidence: reported`) that **does NOT wait for settling** and has `stop: unsupported`.

- **Device Kind:** `native` (`durability: "process"`, Ruling R16 simulated device — readings are not evidence about physical hardware).
- **Capabilities:** `bhms.balance`
- **Streams & Topology:** No binary streams (`streams/*`) and no declared BHMS `topology` edges. Physically coupled through the `balance` site in the shared `Ledger` (e.g., containers placed/removed by `arm-1`).
- **Load-Cell Physics (`BalanceModel`):**
  - Gross mass = sum over containers at site `balance` of container tare mass (`microplate_96`: `40.0 g`, `slide`: `1.5 g`, `tube`: `10.0 g`, `trough`: `25.0 g`) + well liquid mass at `1e-3 g/uL` (`1 g/mL`).
  - Capacity: `220.0 g` (`CAPACITY_G`). Above `220.0 g`, the load cell overloads (`SensorFault("overload")` on `balance-1`; `+9.9E37` sentinel on SCPI `MEAS:MASS?`, which `balance-s1` turns into an invalid observation).
  - Readability & Noise: quantised to `0.001 g` (`1 mg`) with Gaussian load-cell noise `sigma = 0.002 g` (`2 mg`).
  - First-order settling: time constant `SETTLE_TAU_S = 0.8 s`. Settled (`stable == true`) once the settling residual drops to `<= 0.0005 g` (half a readability step — roughly `9 s` after placing a `40 g` microplate).
- **SCPI Command Set (`ScpiBalanceInstrument`):** `*IDN?`, `*OPC?`, `*CLS`, `*ESR?`, `SYSTem:ERRor?` (`0,"No error"` | `-113,"Undefined header"` | `-330,"Self-test failed"`), `MEASure:MASS?`, `MEASure:STABle?`, `UNIT?` (`G`), `CAPacity?` (`+2.200000E+02`), `SYSTem:TAG n`, and `TARE` (no reply; immediate zero without waiting for settling).

### Properties
| Property | Interface | Unit / Type | Evidence | Read Effect | Notes |
|---|---|---|---|---|---|
| `mass` | `balance-1` (native) | `g` (`number`, max `10 Hz`) | `measured` | `none` | Net mass on pan (`g`). Invalid (`value: null`) on overload (`> 220 g`), `sensor_disconnect`, or `power_loss`. |
| `stable` | `balance-1` (native) | `boolean` | `measured` | `none` | `true` when display has settled within `0.0005 g` of true mass. Checks `loadcell` sensor. |
| `mass` | `balance-s1` (SCPI) | `g` (`number`, `[-250..250]`) | `measured` | `none` | SCPI `MEAS:MASS?`. Sentinel `+9.9E37` (overload or `sensor_disconnect`) yields an invalid observation, never a number. |
| `stable` | `balance-s1` (SCPI) | `boolean` | `reported` | `none` | SCPI `MEAS:STAB?` (`1` = settled, `0` = settling). |
| `capacity` | `balance-s1` (SCPI) | `g` (`number`, `[0..1000]`) | `reported` | `none` | SCPI `CAP?` (`220.0 g`). |

## startup
1. Discover the active deployment via `bhms_find` and call `bhms_describe` on `balance-1` (native) or `balance-s1` (SCPI adapter), plus `bhms_manual(..., sections=["enforced_constraints"])` to confirm active scopes, narrowed bounds, and whether `requiresLease` is enabled (`false` by default; `true` when `Lab.start(..., require_leases=True)` applies `demand_leases`).
2. Read baseline properties via `bhms_read`:
   - Native `balance-1`: read `["mass", "stable"]` and verify `quality == "valid"`.
   - SCPI `balance-s1`: read `["mass", "stable", "capacity"]` and verify `quality == "valid"` (an invalid `mass` with valid `stable` indicates overload or `sensor_disconnect`).
3. If `enforced_constraints` requires leases or another principal shares the balance, acquire a lease on `["balance-1/pan"]` (native) or `["balance-s1/instrument"]` (SCPI).
4. Optional preflight: run `bhms_invoke(..., dry_run=true)` before `tare` to confirm bounds and lease status with `mayHaveActed=false`.

## workflows
### Zero / Tare the Balance
<!-- bhms:block actions=[tare] -->
- **Native `balance-1`:** `tare()` has `effect: reversible`, `idempotency: absolute`, `completionEvidence: measured`, `verifiedBy: ["mass"]` (verifies `abs(mass) <= 0.01 g`), `cancel: supported`, `maxDurationMs: 30000`, `typicalDurationMs: 4000`, `resources: ["balance-1/pan"]`. It automatically waits for `settle_time_s()` (in `0.5 s` chunks) before zeroing, then returns `{"tare_g": <g>}`.
- **SCPI `balance-s1`:** `tare()` has `effect: reversible`, `idempotency: absolute`, `completionEvidence: reported`, `cancel: unsupported`, `maxDurationMs: 10000`, `resources: ["balance-s1/instrument"]`, `preconditions: "read stable first: taring a settling display leaves a wrong zero"`.
  1. **CRITICAL on `balance-s1`:** Poll `bhms_read(device_id="balance-s1", properties=["stable"])` until `stable == true` **before** calling `tare()`. The SCPI `TARE` command zeros immediately against the moving display and does not wait for settling!
  2. Invoke `tare()` with a deterministic `operation_key` -> returns `{"acknowledged": true}` (`*OPC?` answered, effect unverified).
  3. Immediately follow with `bhms_read(device_id="balance-s1", properties=["mass"])` to verify `abs(mass) <= 0.01 g`.
<!-- /bhms:block -->

### Settled Multi-Sample Weighing (Native `balance-1`)
<!-- bhms:block actions=[weigh] -->
- **Native `balance-1` only:** `weigh(samples=5)` has `effect: none`, `idempotency: relative`, `completionEvidence: reported`, `cancel: supported`, `maxDurationMs: 30000`, `typicalDurationMs: 5000`, `resources: []`.
- `samples` is an optional integer in `[1..50]` (`x-bhms-unit: "1"`, default `5`). Because load-cell noise is `0.002 g` sigma, averaging `N` samples lowers standard error by `1 / sqrt(N)` (e.g., `samples=16` gives `~0.0005 g` standard error).
- `weigh` waits until the pan settles, checks the load cell, records the achieved truth, and returns `{"mass_g": <g>, "samples": <count>}`.
- **On SCPI `balance-s1` (no `weigh` action):** Wait until `stable == true` via `bhms_read`, then read `mass` multiple times and average the valid observations client-side.
<!-- /bhms:block -->

## troubleshooting
- **Overload (`SensorFault("overload")`, `DeviceFault("balance overload")`, or `mass` `quality: "invalid"` while `stable` is valid):** Gross mass on the `balance` site exceeds `220.0 g` (or `sensor_disconnect` is active on `balance-s1` where `MEAS:MASS?` also returns `+9.9E37` and queues `-330,"Self-test failed"`). Remove excess containers from site `balance` before retrying. On `balance-1`, `weigh` proves `effect: "none"` on overload.
- **`sensor_disconnect` (`quality: "invalid"`, `value: null`):** On `balance-1`, both `mass` and `stable` fail with `SensorFault` and `weigh` raises `DeviceFault(..., effect="none")`. On `balance-s1`, `mass` returns invalid (`+9.9E37`). Do not fabricate or substitute zero; wait for sensor restoration.
- **Wrong zero after `tare` on `balance-s1`:** `TARE` was sent while `stable == false` (pan still settling after a load change). Wait until `stable == true` (~9 s after placing a plate), then call `tare()` again (`idempotency: absolute`) and confirm `abs(mass) <= 0.01 g`.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** On `balance-1`, `weigh` requires integer `samples` in `[1..50]` (`unit: "1"`). On `balance-s1`, SCPI command errors `-100..-299` or `ESR & 0x30` fail cleanly with `DeviceFault(effect="none")`.
- **`STALE` / `LEASE_CONFLICT` / `LEASE_REQUIRED`:** Refresh via `bhms_describe` on `STALE`. On lease errors, back off and acquire `balance-1/pan` (or `balance-s1/instrument`).
- **`DEVICE_UNAVAILABLE` / `power_loss` / `unknown` Outcome:**
  - On `balance-1`: `power_loss` sets status `offline` and cuts in-flight `tare`/`weigh` (`PowerLost` -> `unknown`). On power restore, `TwinHost` automatically reconciles from the command log (`done` -> `completed`, `started` -> `failed` with `mayHaveActed=true`, `none` -> `failed` with `effect="none"`).
  - On `balance-s1`: `power_loss` drops the TCP socket without reply. If the connection failed before sending (`Unreachable`), the adapter proves `effect: "none"`; if it dropped after `TARE` left the socket (or on an instrument error outside `-100..-299`), the operation ends `unknown`! Check `bhms_operation(operation_key=...)` and read `mass` / `stable` once liveness (`*OPC?`) returns online before retrying `tare`.

## shutdown_and_stop
- **Native `balance-1` Stop Support:** `stop: supported`, `stopEvidence: reported`, `stopMaxDurationMs: 100`, `onDisconnect: unknown`, `stopLockout: false`. Calling `bhms_stop(device_ids=["balance-1"], reason="...")` executes `halt`, cancels any in-flight settling `tare` or `weigh` (`Canceled(effect="unverified")`), and revokes leases on `balance-1/pan`.
- **SCPI `balance-s1` Stop Support:** `stop: unsupported`, `stopEvidence: none`, `stopMaxDurationMs: n/a`, `onDisconnect: unknown`, `stopLockout: false`. Calling `bhms_stop` revokes leases on `balance-s1/instrument` with no hardware stop hook (`tare` is `cancel: unsupported`).
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight `tare` or `weigh` to finish (or call `bhms_stop` on `balance-1`).
  2. Read final `mass` and `stable` to verify pan state (and unload containers from site `balance` via `arm-1` if ending a run).
  3. Release any held leases on `balance-1/pan` or `balance-s1/instrument`.
