---
bhmsManual: device.md/1.0
deviceId: uv_spec
title: "OceanFX UV-Vis Spectrometer (uv_spec) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: sensor
capabilities: [bhms.spectroscopy.uvvis]
resources: [uv_spec/lamp]
ttlMs: 60000
cacheScope: private
---

# OceanFX UV-Vis Spectrometer (`uv_spec`)

## overview
`uv_spec` is a native, read-only BHMS v0.4 UV-Vis absorbance spectrometer (`OceanFX UV-Vis Spectrometer`, server `lan-spectrometer`). In the Universal Workcell, it is advertised over the LAN discovery bus as candidate `spec-lan-1` (`deviceClass="spectrometer"`, TXT metadata `vendor=OceanOptics`, `model=FX-UV`, `room=Bench-A`) and starts in zero-trust quarantine (`trustTier="discovered"`) until inspected and commissioned through `io.bhms/discovery.v1` (typically mounted as `lan_spec/uv_spec`).

- **Device Kind:** `native`
- **Capabilities:** `bhms.spectroscopy.uvvis`
- **Exclusive Resources:** `uv_spec/lamp`
- **Native Actions:** None (read-only spectroscopy sensor).

### Properties
| Property | Unit / Type | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `peak_wavelength_nm` | `nm` (`number`) | `measured` | `none` | Measured peak absorbance wavelength in nanometres (returns `532.4 nm` in the workcell fixture). |

## startup
1. **Zero-Trust Discovery & Commissioning (when discovered on LAN):**
   - Call `io.bhms.discovery.v1/candidates/list` to locate candidate `spec-lan-1`.
   - Call `io.bhms.discovery.v1/candidates/inspect` (`{"candidateId": "spec-lan-1"}`) and verify `suspiciousProseDetected == false`, expected `spkiFingerprint`, and expected device inventory (`uv_spec` with `peak_wavelength_nm`).
   - Commission via `io.bhms.discovery.v1/candidates/commission` (requires `discovery:commission` or `admin` scope) with `upstreamName` (e.g. `"lan_spec"`) and complete the Form Mode Elicitation TOFU confirmation (`approved: true` and exact `confirm_fingerprint == spkiFingerprint`).
2. Inspect `enforced_constraints` via `manuals/read` on the mounted device (`uv_spec` or `lan_spec/uv_spec`) to confirm active scopes and trust tier (`guest-read`, `commissioned-bounded`, or `operator-trusted`).
3. Perform a baseline fresh read of `peak_wavelength_nm` via `bhms_read` (`fresh=true`). No lease is required (`requiresLease=false`).

## workflows
### Commissioning a Discovered Spectrometer (`io.bhms/discovery.v1`)
1. List quarantined candidates (`io.bhms.discovery.v1/candidates/list`) and run read-only `io.bhms.discovery.v1/candidates/inspect` first.
2. Confirm `suspiciousProseDetected == false` and verify the SHA-256 `spkiFingerprint` with the operator out-of-band.
3. Call `io.bhms.discovery.v1/candidates/commission` (`candidateId="spec-lan-1"`, `upstreamName="lan_spec"`, `expectedFingerprint="<spki>"`, `trustTier="commissioned-bounded"` or `"guest-read"` for read-only access), then submit the Form Mode Elicitation reply with `approved=true` and `confirm_fingerprint="<spki>"`.

### Measuring Peak Absorbance Wavelength
1. Read `peak_wavelength_nm` via `bhms_read(device_id="uv_spec", properties=["peak_wavelength_nm"], fresh=true)` (use `"lan_spec/uv_spec"` when routed through the Gateway).
2. Confirm `quality == "valid"`, `evidence == "measured"`, unit `nm`, and acceptable `ageMs` before using the wavelength reading in downstream experiment decisions.
3. To monitor continuously, subscribe via `subscriptions/listen` on `peak_wavelength_nm` (`observable=true`).

## troubleshooting
- **`UNKNOWN_DEVICE` for `lan_spec/uv_spec`:** The spectrometer is still quarantined under `io.bhms/discovery.v1` or has been detached. Call `io.bhms.discovery.v1/candidates/list` to check candidate `status` (`quarantined`, `commissioned`, `suspended`, or `rejected`).
- **`PRECONDITION_FAILED` during commissioning (`fingerprint mismatch` or `server or inventory changed since inspection`):** Refuse commissioning until the operator verifies the physical spectrometer's SPKI fingerprint and re-runs `candidates/inspect`.
- **`UNAUTHORIZED` on `candidates/commission`:** Commissioning requires `discovery:commission` or `admin` scope; request an operator with commissioning privileges.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe (`bhms_describe`), verify the upstream `lan_spec` connection is online, and re-read `peak_wavelength_nm` with `fresh=true`.
- **`LEASE_CONFLICT` / `OUT_OF_RANGE`:** `uv_spec` has no native actions and requires no leases for reading `peak_wavelength_nm`.
- **Unknown operation outcome:** Because `uv_spec` is read-only, re-read `peak_wavelength_nm` safely; for commissioning RPC uncertainty, inspect `io.bhms.discovery.v1/candidates/list` before re-submitting.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence="none"`, `onDisconnect="unknown"`, `stopLockout=false`).
- **Behavior on `bhms_stop`:** No commissioned stop procedure is registered; `bhms_stop` cancels any active read/subscription operations and revokes any leases.
- **Safe Decommissioning:** To detach the dynamically mounted spectrometer from the Gateway, call `io.bhms.discovery.v1/upstreams/remove` with `{"upstreamName": "lan_spec"}` (requires `discovery:commission` or `admin` scope).
