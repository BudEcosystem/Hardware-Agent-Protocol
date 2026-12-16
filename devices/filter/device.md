---
bhmsManual: device.md/1.0
deviceId: filter
title: "Simulated wavelength selector (filter) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.test.filter]
resources: [filter/band]
ttlMs: 60000
cacheScope: private
---

# Simulated wavelength selector (`filter`)

## overview
`filter` is a native BHMS-Compact simulated optical wavelength selector for the transmission lab (`Bud Labs`, `sim_filter`, firmware `1.0.0`) with monotonic fencing (`BHMS_DEV_FENCING`) and independent post-action verification checks (`verifiedBy: ["observed", "locked"]`).

- **Device Kind:** `native`
- **Capabilities:** `bhms.test.filter`
- **Exclusive Resources:** `filter/band`
- **Tags:** `simulated`

### Properties (All `observable=false`, `readEffect=none`, `evidence=measured`)
- `observed` (`nm`, `number`, `[350..750]`, step `0.1`, `evidence=measured`): Independently measured output spectral peak in nanometers. Requires a fresh read and at least one `tune` command since boot (otherwise returns `quality="invalid"`).
- `locked` (`boolean`, `evidence=measured`): Independent filter lock detector. Requires a fresh read and at least one `tune` command since boot (otherwise returns `quality="invalid"`).

## startup
1. Inspect live `enforced_constraints` via `bhms_manual(device_id="filter", sections=["enforced_constraints"])` and `bhms_describe(device_id="filter")` to confirm active scopes, wavelength range (`[400..700] nm`), and verification rules.
2. Perform a fresh baseline `bhms_read(device_id="filter", properties=["observed", "locked"])`. Note: on a freshly booted `sim_filter` before the first `tune`, both `observed` and `locked` report `quality="invalid"` — this is expected until `tune` selects an initial wavelength.
3. Acquire an exclusive lease on `["filter/band"]` (if using session leases; otherwise the BHMS bridge acquires per-operation leases automatically).
4. Optionally run `bhms_invoke(device_id="filter", action="tune", arguments={"target": 532.0}, dry_run=true)` to confirm bounds and lease eligibility with zero effect.

## workflows
### Verified Wavelength Selection (`filter/band`)
<!-- bhms:block actions=[tune] -->
1. Acquire a lease on `["filter/band"]` (`requiresLease=true`, `onLeaseLoss=finish`).
2. Call `tune(target=...)` with `target` in `[400..700] nm` (step `0.1 nm`), `require_verified=true`, and a deterministic `operation_key` (`effect=reversible`, `idempotency=absolute`, `cancel=unsupported`, `completionEvidence=measured`, `maxDurationMs=1000`).
3. Confirm post-condition verification passed on **both** `observed` and `locked` (`compact.checks`):
   - `observed` must have `quality == "valid"`, `evidence == "measured"`, acceptable freshness (`ageMs`), and `|observed - target| <= 0.5 nm`.
   - `locked` must have `quality == "valid"`, `evidence == "measured"`, and `locked == true`.
4. Never trust a `tune` claim if independent verification fails, reports stale/unknown age, or degrades `evidence` from `measured` to `reported` — inspect `observed` and `locked` freshly and report verification failure rather than assuming lock.
<!-- /bhms:block -->

## troubleshooting
- **Verification mismatch (`|observed - target| > 0.5 nm` or `locked == false`):** Optical filter drifted out of tolerance or failed to lock (simulated drift/unlock faults). Do not proceed with downstream optical measurements; re-read `observed` and `locked` freshly, re-tune once if appropriate, or halt and escalate.
- **`observed` or `locked` returns `quality="invalid"`:** Either `tune` has not been invoked yet since boot, a cached/non-fresh read was requested, or the spectrometer sensor failed. Issue a fresh read (`max_age_ms` / fresh poll) after `tune`.
- **Stale age or degraded evidence (`ageMs` high/unknown or `evidence == "reported"` instead of `"measured"`):** Treat verification as **unconfirmed**; do not rely on stale or reported-only readings when `require_verified=true` is required.
- **`OUT_OF_RANGE`:** `target` must be within `[400..700] nm` in `0.1 nm` increments (`multipleOf=0.1`).
- **`STALE` / `LEASE_CONFLICT` / `FENCE_STALE` / `DEVICE_UNAVAILABLE`:** Re-describe (`bhms_describe(device_id="filter")`) on `STALE`; inspect leases on `filter/band` via `bhms_lease(operation="list")` on `LEASE_CONFLICT` / `FENCE_STALE`; verify host endpoint connectivity on `DEVICE_UNAVAILABLE`.
- **`unknown` operation outcome:** Call `bhms_operation(operation_key=...)` and perform a fresh `bhms_read` of `observed` and `locked` to determine actual filter wavelength and lock state before re-invoking `tune`.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence=reported`, `stopMaxDurationMs=500`). Because the filter is synchronous, calling `stop` confirms immediately and **leaves the last selected wavelength in place**.
- **On Disconnect:** `continue` — the filter retains its current optical selection when the transport disconnects.
- **Stop Lockout:** `false`.
- **Safe Shutdown Sequence:**
  1. Ensure no transmission measurements are active; optionally tune to a safe park wavelength if required by lab procedure.
  2. Release any session lease held on `filter/band`.
