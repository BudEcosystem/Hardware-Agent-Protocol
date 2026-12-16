---
bhmsManual: device.md/1.0
deviceId: simlab-plate-reader
title: "SimLab Absorbance Plate Reader (simlab-plate-reader) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: sensor
capabilities: [bhms.reader.absorbance]
resources: [reader-1/optics]
ttlMs: 60000
cacheScope: private
---

# SimLab Absorbance Plate Reader (`simlab-plate-reader`)

## overview
`simlab-plate-reader` is a simulated 96-well optical absorbance plate reader twin (`simlab/src/simlab/twins/plate_reader.py`) backed by SimLab's shared material `Ledger` and world clock. It detects whether a microplate is on its stage (`reader` site) and measures Beer-Lambert optical density (OD) across requested wells at a chosen visible/near-UV wavelength.

- **Server Name & Default Runtime `deviceId`:** Server `simlab-plate-reader` exposes default runtime `deviceId: "reader-1"` (configurable via `build_server(..., device_id=...)`). Resource name uses `<device_id>/optics` (default `reader-1/optics`).
- **Device Kind:** `native` (`tags: [simlab, reader, simulated]`, `durability: process`, `identity: SimLab / plate reader twin / fw 1`). All readings are **simulated** from the shared virtual ledger and are not physical measurements.
- **Capabilities:** `bhms.reader.absorbance`.
- **Resources:** `reader-1/optics` is declared on the device. Because `read_absorbance` has `effect: "none"` and `requiresLease: false`, its action `resources` list is empty (`[]`) — even when `Lab.start(..., require_leases=True)` demands leases on effectful actions.
- **Optical & Physical Model:**
  - Reads whichever container whose ledger kind starts with `"microplate"` is located at ledger site `"reader"`.
  - Beer-Lambert absorbance for well volume $V$ (`uL`) and solute concentrations $c_s$ (`mM`) in a flat-bottom 96-well plate (`WELL_AREA_CM2 = 0.32 cm^2`, path length $l = V \cdot 10^{-3} / 0.32\text{ cm}$):
    $$A(\lambda) = 0.04 + l \sum_s \varepsilon_s(\lambda) c_s + \mathcal{N}(0, 0.003^2)$$
    where `BLANK_A = 0.04` OD, detector Gaussian noise `NOISE_A = 0.003` OD (values rounded to 4 decimals), and empty wells read ~`0.04` OD.
  - Modeled Gaussian solute absorption bands (`peak nm`, `1-sigma width nm`, `peak extinction 1/(mM cm)`):
    - `dye`: `560.0 nm`, width `40.0 nm`, peak `1.2`
    - `blue_dye`: `620.0 nm`, width `35.0 nm`, peak `2.0`
    - `yellow_dye`: `450.0 nm`, width `30.0 nm`, peak `0.9`
    - `protein`: `280.0 nm`, width `25.0 nm`, peak `0.6` (peak is below the `340..750 nm` measurement band)
  - Scan duration in world time: `1.5 s + 0.05 s * len(wells)` (`FIRST_S = 1.5 s`, `PER_WELL_S = 0.05 s/well`; a full 96-well scan takes `6.3 s`).
- **Streams & Topology:** No binary streams and no explicit BHMS `topology` edges declared on the device; physically shares the `"reader"` stage site with the bench arm.

### Properties
| Property | Unit / Schema | Evidence | Read Effect | Max Rate | Description |
|---|---|---|---|---|---|
| `plate_present` | `boolean` | `measured` | `none` | — | Whether a microplate is currently detected on the `reader` stage (optical/mechanical plate-detect switch). |

## startup
1. Discover the live runtime `deviceId` (default `reader-1`) via `devices/list` / `bhms_find` and call `devices/describe` to pin the current `digest`.
2. Read `enforced_constraints` via `manuals/read` (`sections: ["enforced_constraints"]`) to confirm caller scopes and any narrowed wavelength or well-count policy bounds.
3. Call `properties/read` (`bhms_read`) for `["plate_present"]`:
   - Confirm `quality == "valid"` (invalid indicates `sensor_disconnect` or `power_loss`).
   - Confirm `plate_present == true` before invoking `read_absorbance` (if `false`, have the bench arm transfer a microplate to site `"reader"` first).
4. No lease is required for `read_absorbance` (`effect: "none"`, `requiresLease: false`, `resources: []`).

## workflows
### Absorbance Measurement
<!-- bhms:block actions=[read_absorbance] -->
1. Confirm `plate_present == true` via `bhms_read`.
2. Choose the optimal wavelength for your target solute within `[340..750] nm` (e.g., `560 nm` for `dye`, `620 nm` for `blue_dye`, `450 nm` for `yellow_dye`).
3. Call `read_absorbance(wavelength=..., wells=[...])` (`effect: none`, `idempotency: relative`, `completionEvidence: reported`, `cancel: supported`, `maxDurationMs: 60000`, `typicalDurationMs: 6000`, `resources: []`):
   - `wavelength`: `[340..750]`, unit=`nm`.
   - `wells`: non-empty list of `1..96` well coordinates matching `^[A-H](1[0-2]|[1-9])$` (e.g., `["A1", "A2", "B1"]`; no leading zeros like `"A01"`).
   - Output: `{"wells": [...], "absorbance": [...]}` where each absorbance value is in `[-1..5]` (unit=`1`, OD, rounded to 4 decimals).
4. Include blank/control wells in the same read so you can subtract the `~0.04` OD plate blank and detect under-dispensed or missing-plate anomalies (cross-device ledger consequences such as a dropped plate or short dispense appear directly in the readings).
<!-- /bhms:block -->

## troubleshooting
- **`STALE`:** Description digest changed; call `bhms_describe` to refresh the digest and re-read `plate_present`.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Verify `wavelength` is within `[340..750] nm`, `wells` has `1..96` items, and every well matches `^[A-H](1[0-2]|[1-9])$` (`A1`–`H12`, no zero-padded column numbers).
- **`LEASE_CONFLICT` / `LEASE_REQUIRED`:** `read_absorbance` declares `requiresLease: false` and `resources: []`, so lease conflicts do not occur on normal reads unless a custom Gateway policy adds constraints. Check `enforced_constraints` if a lease error is returned.
- **`DEVICE_UNAVAILABLE` / `power_loss`:** Under a `power_loss` fault, `TwinHost` forces status `"offline"`, refuses new `read_absorbance` calls with `DeviceFault(..., effect="none")` (`"power rail is off; the command was not delivered"`), and causes `plate_present` to return `quality: "invalid"`. Wait for power restoration and automatic reconciliation before retrying.
- **No Plate on Stage (`DeviceFault`, `effect="none"`):** `read_absorbance` raises `"no plate on the reader stage"` (`proof: "the stage plate-detect switch is open"`, `hint: "move a plate to the reader first"`). Verify whether the arm dropped or failed to move the plate before retrying.
- **Detector / Plate-Detect Sensor Fault (`sensor_disconnect`):** `plate_present` returns `quality: "invalid"`, `value: null`; `read_absorbance` raises `DeviceFault(..., proof="the detector produced no reading", effect="none")`. Do not fabricate OD values; wait until `plate_present` returns `quality: "valid"` and retry.
- **Unexpected Low / Blank Readings (`~0.04` OD):** Empty or under-dispensed wells read near the `0.04` OD plate blank (or wrong wavelength was chosen outside the solute's Gaussian band). Cross-check liquid handler dispense logs and wavelength selection.
- **`unknown` Operation Outcome:** Because `read_absorbance` has `effect: "none"`, check `operations/get` (`bhms_operation`) with the original `operationKey` first (`TwinHost._reconcile` returns the recorded reading if the scan completed before disconnect/power cut); if it failed or never finished, retrying after `plate_present` is valid is physically safe.

## shutdown_and_stop
- **Stop Support:** `stop: "supported"`, `stopEvidence: "reported"`, `stopMaxDurationMs: 100`.
- **Stop Behavior:** `read_absorbance` supports cooperative cancellation (`cancel: "supported"`). Calling `stop` cancels any active scan (`Canceled(effect="unverified", detail="reading stopped (...)")`) and revokes any leases.
- **On Disconnect:** `onDisconnect: "unknown"`.
- **Stop Lockout:** `stopLockout: false` (no post-stop lockout latch; re-read `plate_present` before starting another scan).
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight `read_absorbance` scan to complete (or invoke `bhms_stop` to abort a long 96-well scan cleanly).
  2. Coordinate plate removal from site `"reader"` with the bench arm if downstream steps require the plate, then verify `plate_present` reflects the expected stage state.
  3. Release any manually acquired leases on `reader-1/optics`.
