---
bhmsManual: device.md/1.0
deviceId: simlab-liquid-handler
title: "SimLab Liquid Handler (simlab-liquid-handler) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: irreversible
capabilities: [bhms.liquid.handler]
resources: [lh-1/channel, lh-1/tips]
ttlMs: 60000
cacheScope: private
---

# SimLab Liquid Handler (`simlab-liquid-handler`)

## overview
`simlab-liquid-handler` is a simulated single-channel pipetting robot twin (`simlab/src/simlab/twins/liquid_handler.py`) backed by SimLab's shared material `Ledger` and world clock. It picks up disposable tips from a 96-tip rack and aspirates from or dispenses into 96-well labware on its `deck` (`lh_deck`) or `reservoir` (`lh_reservoir`) positions.

- **Server Name & Default Runtime `deviceId`:** Server `simlab-liquid-handler` exposes default runtime `deviceId: "lh-1"` (configurable via `build_server(..., device_id=...)`). All resource names use `<device_id>/channel` and `<device_id>/tips` (default `lh-1/channel`, `lh-1/tips`).
- **Device Kind:** `native` (`tags: [simlab, liquid, simulated]`, `durability: process`, `identity: SimLab / liquid handler twin / fw 1`). All readings and actions are **simulated** on a shared virtual bench and are never physical evidence.
- **Capabilities:** `bhms.liquid.handler`.
- **Resources:** `lh-1/channel` (pipetting channel — `aspirate`, `dispense`), `lh-1/tips` (tip rack / tip ejector — `pick_up_tip`, `eject_tip`).
- **Physical & Sensing Model:**
  - Pipette tip capacity: `200.0 uL` (`lh_channel/tip`); rack starts with `96` tips (`tip_attached: false`).
  - Default reservoir trough (`reservoir`, well `A1` at `lh_reservoir`) starts with `20000.0 uL` (`max_volume_ul: 50000.0 uL`) of `2.0 mM` `dye`.
  - Motion duration in world time: `1.0 s + volume_ul / 100.0 uL/s` (`MOVE_S = 1.0 s`, `RATE_UL_S = 100.0 uL/s`).
  - **Honest sensing:** `aspirate` and `dispense` verify *only* via the modelled pressure/capacitance tip sensor (`channel_volume`, Gaussian noise `sigma = 0.2 uL`, clamped `>= 0`, verification tolerance `1.0 uL`). Short wells cause air aspiration (`DeviceFault`); **spills into an overfull destination well are invisible to the handler** because the tip still empties normally — track destination well volumes (default microplate well capacity `360.0 uL`).
- **Streams & Topology:** No binary streams and no explicit BHMS `topology` edges declared on the device; physically shares `lh_deck` and `lh_reservoir` ledger sites with the bench arm.

### Properties
| Property | Unit / Schema | Evidence | Read Effect | Max Rate | Description |
|---|---|---|---|---|---|
| `channel_volume` | `uL` (`number`) | `measured` | `none` | `10 Hz` | Liquid volume currently in the tip from the pressure/capacitance sensor (`sigma = 0.2 uL`, `>= 0`). |
| `tip_attached` | `boolean` | `reported` | `none` | — | Whether a pipette tip is currently mounted on the channel. |
| `tips_remaining` | `1` (`number`) | `reported` | `none` | — | Number of unused tips remaining in the rack (initially `96`). |

## startup
1. Discover the live runtime `deviceId` (default `lh-1`) via `devices/list` / `bhms_find` and inspect `devices/describe` to pin the current `digest`.
2. Read `enforced_constraints` via `manuals/read` (`sections: ["enforced_constraints"]`) to verify caller scopes, narrowed volume bounds, remaining cumulative budgets, and whether `requiresLease` has been enabled (default `false`; `Lab.start(..., require_leases=True)` enforces `requiresLease: true` with `onLeaseLoss: "cancel"` on all 4 actions).
3. Perform a baseline batch `properties/read` (`bhms_read`) for `["channel_volume", "tip_attached", "tips_remaining"]`:
   - Confirm `channel_volume` has `quality == "valid"`.
   - Confirm `tips_remaining >= 1` before planning tip pickups, and check whether a tip is already mounted (`tip_attached`) or holds residual liquid (`channel_volume > 0.5 uL`).
4. If the bench enforces leases (`requiresLease: true` or multi-agent contention), acquire a lease covering `["lh-1/channel", "lh-1/tips"]` (using the live `deviceId` prefix).
5. Run `dryRun: true` preflight before invoking irreversible actions (`dispense`, `eject_tip`) to verify bounds, lease ownership, and budgets with zero physical effect (`mayHaveActed: false`).

## workflows
### Tip Mounting & Disposal
<!-- bhms:block actions=[pick_up_tip,eject_tip] -->
1. Check `tip_attached == false` and `tips_remaining >= 1`.
2. Call `pick_up_tip()` (`effect: reversible`, `idempotency: relative`, `completionEvidence: reported`, `cancel: supported`, `maxDurationMs: 10000`, `typicalDurationMs: 1000`, `resources: ["lh-1/tips"]`). Returns `{"tips_remaining": <number>}`.
3. When switching reagents or finishing a transfer sequence, call `eject_tip()` (`effect: irreversible`, `idempotency: absolute`, `completionEvidence: reported`, `cancel: supported`, `maxDurationMs: 10000`, `typicalDurationMs: 1000`, `resources: ["lh-1/tips"]`). Any liquid remaining in the tip is permanently discarded into waste.
<!-- /bhms:block -->

### Liquid Aspiration & Dispensing
<!-- bhms:block actions=[aspirate,dispense] -->
1. Ensure a tip is mounted (`tip_attached == true`), labware is present at the target position (`"deck"` or `"reservoir"`), and `channel_volume + volume <= 200.0 uL` before aspirating.
2. Call `aspirate(position, well, volume)` with `position` in `["deck", "reservoir"]`, `well` matching `^[A-H](1[0-2]|[1-9])$`, and `volume` in `[0.5..200.0] uL` (`effect: reversible`, `idempotency: relative`, `completionEvidence: measured`, `verifiedBy: ["channel_volume"]`, `cancel: supported`, `maxDurationMs: 30000`, `typicalDurationMs: 2000`, `resources: ["lh-1/channel"]`).
   - Pass `require: {effect: "verified"}` and an explicit `operationKey`.
   - Output `{"aspirated": uL | null, "air": uL | null}` (bounds `[0..205.0] uL`).
3. Verify destination well headspace before dispensing (microplate wells default to `360.0 uL` capacity; overflows spill silently).
4. Call `dispense(position, well, volume)` with `position` in `["deck", "reservoir"]`, `well` matching `^[A-H](1[0-2]|[1-9])$`, and `volume` in `[0.5..200.0] uL` (`effect: irreversible`, `idempotency: relative`, `completionEvidence: measured`, `verifiedBy: ["channel_volume"]`, `cancel: supported`, `maxDurationMs: 30000`, `typicalDurationMs: 2000`, `resources: ["lh-1/channel"]`).
   - Pass `require: {effect: "verified"}` and an explicit `operationKey`.
   - Output `{"dispensed": uL | null}` (bounds `[0..205.0] uL`).
<!-- /bhms:block -->

## troubleshooting
- **`STALE`:** Description digest changed or required freshness expired. Re-run `bhms_describe` to refresh the digest and re-read `["channel_volume", "tip_attached", "tips_remaining"]` before retrying.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Check `position` (`"deck"` or `"reservoir"`), `well` regex (`^[A-H](1[0-2]|[1-9])$` — rows `A`–`H`, columns `1`–`12`, no leading zero like `A01`), and `volume` (`[0.5..200.0] uL`).
- **`LEASE_CONFLICT` / `LEASE_REQUIRED` / `FENCE_STALE`:** Another holder owns `lh-1/channel` or `lh-1/tips` (or the lease expired). Wait or release stale leases, re-read all properties, then acquire a fresh lease before retrying.
- **`DEVICE_UNAVAILABLE` / `power_loss`:** Under a `power_loss` fault, `TwinHost` marks the device `offline` and refuses new commands with `DeviceFault(..., effect="none")` (`"power rail is off; the command was not delivered"`). Wait for power restoration (status returns to `online` and triggers automatic reconciliation) before retrying.
- **Mechanical Refusal (`DeviceFault`, `effect="none"`):** `"a tip is already attached"`, `"the tip rack is empty"`, `"no tip is attached"`, or `"no labware on the <position> position"`. Proof guarantees no liquid moved; verify `tip_attached`, `tips_remaining`, or move labware onto `lh_deck` with the bench arm before retrying.
- **Short Well / Air Aspiration (`DeviceFault` with `partial`):** Tip sensor measured `|got - volume| > 1.0 uL` during `aspirate` (or insufficient liquid in tip during `dispense`). Do NOT blindly repeat relative transfers — read `channel_volume` to inspect actual liquid in the tip, check source well volume, and eject/replace the tip if contaminated or air-slugged.
- **Sensor Disconnect (`sensor_disconnect` fault):** `channel_volume` reports `quality: "invalid"`, `value: null`. `aspirate` returns `{"aspirated": null, "air": null}` and `dispense` returns `{"dispensed": null}` with effect unverified. Stop liquid transfers until `channel_volume` returns `quality: "valid"`.
- **`unknown` Operation Outcome (e.g., mid-action `power_loss` or transport drop):** Because `pick_up_tip`, `aspirate`, and `dispense` have `idempotency: "relative"`, NEVER re-invoke with a new `operationKey`. Query `operations/get` (`bhms_operation`) with the original `operationKey` — `TwinHost._reconcile` resolves from the device command log (`completed` with result if finished, `failed` with `mayHaveActed: true` if interrupted mid-flight, `failed` with `effect: "none"` if never started) — and cross-check `channel_volume`, `tip_attached`, and `tips_remaining` via `bhms_read`.

## shutdown_and_stop
- **Stop Support:** `stop: "supported"`, `stopEvidence: "reported"`, `stopMaxDurationMs: 100`.
- **Stop Behavior:** All four actions honor cooperative cancellation (`cancel: "supported"`). Calling `stop` cancels any in-flight motion (`Canceled(effect="unverified", detail="stopped mid-operation (...)")`) and revokes active leases.
- **On Disconnect:** `onDisconnect: "unknown"` (no automatic disconnect stop procedure is declared).
- **Stop Lockout:** `stopLockout: false` (no post-stop lockout latch; still inspect `channel_volume` and `tip_attached` via `bhms_read` before resuming).
- **Safe Shutdown Sequence:**
  1. Wait for any in-flight transfer to finish (or call `bhms_stop` if abnormal).
  2. Read `channel_volume` and `tip_attached`. Dispense residual sample cleanly if desired, then call `eject_tip()` so the channel parks dry and tipless.
  3. Confirm `tip_attached == false` and `channel_volume <= 0.5 uL`, then release any active leases on `lh-1/channel` and `lh-1/tips`.
