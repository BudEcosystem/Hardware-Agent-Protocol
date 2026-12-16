---
bhmsManual: device.md/1.0
deviceId: overhead_cam
title: "Overhead Vision Camera (overhead_cam) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: sensor
capabilities: [bhms.vision.camera]
resources: [overhead_cam/sensor]
ttlMs: 60000
cacheScope: private
---

# Overhead Vision Camera (`overhead_cam`)

## overview
`overhead_cam` is a native BHMS v0.4 optical microscope and bench overhead camera (mounted on the Universal Workcell Gateway as `optics/overhead_cam`). It provides measured optical focus sharpness telemetry, on-demand multimodal RGB PNG frame capture (`capture_snapshot`), and a live `image/png` stream (`live_video`) used both for visual focus verification of the arm-mediated Zeiss microscope (`zeiss_manual`) and for piping live video to `projector_4k`.

- **Device Kind:** `native`
- **Capabilities:** `bhms.vision.camera`
- **Exclusive Resources:** `overhead_cam/sensor`
- **Topology:** `observes: {"overhead_cam": ["zeiss_manual"]}` (on Gateway: `optics/overhead_cam` observes `optics/zeiss_manual`, and `zeiss_manual`'s `focus_knob` control declares `verifiedBy: ["optics/overhead_cam.sharpness_score"]`).
- **3D Spatial Frame (`io.bhms/frames.v1` on Gateway):** Rigid transform `arm_base -> camera_optical` with translation `(0.25, 0.10, 0.40) m` and orientation quaternion `(0.0, 0.0, 0.0, 1.0)`.
- **Streams (`io.bhms/streams.v1`):**
  - Source `live_video` (`image/png`, `direction="source"`): 160x120 RGB PNG frames of the microscope field of view; pushed on every `capture_snapshot` invocation and pipeable directly to `projector_4k:display_in`.

### Properties
| Property | Unit / Type | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `sharpness_score` | `1` (`number`) | `measured` | `none` | Current optical focus sharpness score (`0..100`; `>= 95` indicates crisp focus within `5 um` of the `120.0 um` target). |

## startup
1. Inspect `enforced_constraints` via `manuals/read` to confirm scopes and topology coupling (`observes: zeiss_manual`).
2. Read baseline optical sharpness via `bhms_read(device_id="overhead_cam", properties=["sharpness_score"])`.
3. No session lease is required (`requiresLease=false` on `capture_snapshot` and `sharpness_score`).
4. If piping frames to the lab display (`projector_4k`), configure `streams/pipe` from `overhead_cam:live_video` to `projector_4k:display_in` before triggering `capture_snapshot`.

## workflows
### Visual Focus Inspection & Multimodal Capture
<!-- bhms:block actions=[capture_snapshot] -->
1. Call `capture_snapshot()` (`effect="none"`, `idempotency="idempotent"`, `maxDurationMs=2000`, `requiresLease=false`) to render a fresh 160x120 RGB PNG frame, store it in BHMS BlobStore (auto-projected as an image to multimodal agents), and push it onto `live_video`.
2. Inspect both the returned metrics (`sharpness`, `inFocus`, `blobId`, `mediaType`) and the visual frame:
   - **In focus (`inFocus == true`, `sharpness >= 95`):** Sharp green ring with a bright crosshair near `120 um` focus.
   - **Defocused (`inFocus == false`, `sharpness < 95`):** Orange blurry halo indicating the arm-mediated `zeiss_manual` focus knob needs adjustment.
<!-- /bhms:block -->

### Coordinating with 3D Frames (`io.bhms/frames.v1`) & Mediated Microscope Focus
- Optical feature coordinates observed in `camera_optical` MUST be transformed into `arm_base` via `io.bhms.frames.v1/transform` (`sourceFrame="camera_optical"`, `targetFrame="arm_base"`, `unit="m"`) before invoking `optics/zeiss_manual.turn_focus_knob` (passing a `camera_optical` frame directly causes `FRAME_MISMATCH`).
- After `turn_focus_knob` completes, re-read `sharpness_score` and invoke `capture_snapshot()` to confirm `inFocus == true` visually and quantitatively.

### Live Display Piping (`streams/pipe`)
- Pipe `overhead_cam` source `live_video` (`image/png`) directly into `projector_4k` sink `display_in` via `streams/pipe` so every subsequent `capture_snapshot()` frame appears automatically on the lab wall display.

## troubleshooting
- **`inFocus == false` / low `sharpness_score`:** The observed `zeiss_manual` microscope is defocused (starts at `60.0 um` vs `120.0 um` optimal). Transform coordinates into `arm_base` and adjust `zeiss_manual.turn_focus_knob`, then verify with `capture_snapshot()`.
- **`STALE`:** Re-describe the device (`bhms_describe`) or call `bhms_read` with `fresh=true` on `sharpness_score`.
- **`DEVICE_UNAVAILABLE` / missing stream frames on `live_video`:** `live_video` publishes frames when `capture_snapshot()` runs; verify upstream `optics` server health and invoke `capture_snapshot()` to emit a fresh frame.
- **`LEASE_CONFLICT` / `OUT_OF_RANGE`:** `overhead_cam` requires no leases and takes no input arguments on `capture_snapshot()`; if encountered in a multi-device workflow, check coupled devices (`arm/bhms-arm` or `optics/zeiss_manual`).
- **Unknown operation outcome:** Because `capture_snapshot` is `effect="none"` and `idempotency="idempotent"`, check `bhms_operation(operation_key=...)` and safely inspect `sharpness_score` before retrying.

## shutdown_and_stop
- **Stop Support:** `unsupported` (`stopEvidence="none"`, `onDisconnect="unknown"`, `stopLockout=false`).
- **Behavior on `bhms_stop`:** No hardware actuator exists on `overhead_cam`; calling `bhms_stop` cancels any active RPC operations and revokes any held leases. Note that stopping the coupled 6-DOF arm (`arm/bhms-arm`) cascades to `zeiss_manual` (`stopCoupledWith`), while `overhead_cam` remains safely passive and observable.
- **Safe Shutdown:** Close any open `live_video` stream pipes/subscriptions cleanly.
