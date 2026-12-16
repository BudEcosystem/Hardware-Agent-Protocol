---
bhmsManual: device.md/1.0
deviceId: cam360
title: "Qubo Smart Cam 360 3MP (cam360) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: hazardous
capabilities: [bhms.vision.camera, bhms.motion.ptz, bhms.audio.alert, bhms.security.deterrent]
resources: [cam360/ptz, cam360/vision, cam360/audio, cam360/stream]
ttlMs: 60000
cacheScope: private
---

# Qubo Smart Cam 360 3MP (`cam360`)

## overview
`cam360` exposes the **Qubo Smart Cam 360 3MP** (`Hero Electronix / Qubo`, model `Cam360 3MP (HCP01)`, firmware `cam3602K3MP14`) as a native BHMS v0.4 device (typically mounted on the Guardian Gateway as `qubo/cam360`). It runs in two modes behind an identical BHMS contract:

- **`mode="live"`:** Connects to real hardware via Qubo Cloud REST, TLS MQTT (`mqtt.platform.quboworld.com:8883`), and custom HEVC-in-H.264-RTP RTSPS ingest (`wowza.platform.quboworld.com:443`) using credentials from `~/.qubopy_session.json`. Ephemeral Wowza sessions rotate every 2–5 minutes and auto-remint cleanly without dropping BHMS stream consumers.
- **`mode="sim"`:** Deterministic offline room and camera simulator; every property reports `evidence="simulated"` instead of `reported`/`measured`.

- **Device Kind:** `native`
- **Capabilities:** `bhms.vision.camera`, `bhms.motion.ptz`, `bhms.audio.alert`, `bhms.security.deterrent`
- **Exclusive Resources:** `cam360/ptz`, `cam360/vision`, `cam360/audio`, `cam360/stream`
- **Streams (`io.bhms/streams.v1`):** Source `video_jpeg` (`image/jpeg`) pushing continuous decoded frames (drop-oldest backpressure) with metadata `{decodedAt, viewId, panDeg, tiltDeg, ptzMoving, nightVisionMode, privacyEnabled}`.
- **Events:**
  - `qubo.mqtt_event` (`{service, eventName, parameters}`): Real-time telemetry from Qubo Cloud MQTT (motion, person, baby-cry, PTZ position updates).
  - `qubo.stream_reconnected` (`{reconnectCount [1], reason}`): Emitted whenever Wowza RTSPS auto-remints.

### Properties (20 total; live-mode evidence shown — all `simulated` in `mode="sim"`)
| Property | Unit / Type | Evidence (live) | Read Effect | Notes |
|---|---|---|---|---|
| `pan_deg` | `deg` (`number`) | `reported` | `none` | Motorized pan coordinate (`-1000..+1000` spans full 360°; `±1000` = directly 180° behind). |
| `tilt_deg` | `deg` (`number`) | `reported` | `none` | Motorized tilt coordinate (`-500` floor .. `-200` eye/desk .. `0` upper wall/ceiling). |
| `view_id` | `string` | `reported` | `none` | Opaque per-boot 32-hex camera view ID; rotates on every PTZ move, external move report, or `stop`. |
| `ptz_moving` | `boolean` | `reported` | `none` | `true` while motorized PTZ is moving or settling (pauses downstream displacement checks). |
| `camera_online` | `boolean` | `measured` | `none` | `true` when camera session is connected and responsive. |
| `stream_active` | `boolean` | `measured` | `none` | `true` when the live `video_jpeg` decoder is running. |
| `stream_fps` | `Hz` (`number`) | `measured` | `none` | Measured live decoded JPEG frame rate. |
| `stream_reconnects` | `1` (`integer`) | `measured` | `none` | Cumulative Wowza RTSPS auto-remint reconnect count. |
| `frame_age_s` | `s` (`number`) | `measured` | `none` | Seconds since last local decode (`quality="unknown"` when no frame or privacy shutter closed; request `fresh=true`). |
| `ambient_luma` | `1` (`number`) | `measured` | `none` | Mean luminance of last decoded frame (`validity_ms=3000`; `quality="unknown"` when stale/private). |
| `night_vision_mode` | `enum("auto","on","off")` | `reported` | `none` | IR night vision mode. |
| `privacy_enabled` | `boolean` | `reported` | `none` | `true` when privacy shutter is closed and live frame capture is disabled. |
| `motion_tracking` | `boolean` | `reported` | `none` | `true` when on-camera hardware auto-motion-tracking is enabled. |
| `led_enabled` | `boolean` | `reported` | `none` | Camera front status LED state. |
| `wdr_enabled` | `boolean` | `reported` | `none` | Wide Dynamic Range (WDR) exposure balancing state. |
| `osd_enabled` | `boolean` | `reported` | `none` | On-Screen Display (OSD) timestamp watermark state. |
| `siren_active` | `boolean` | `reported` | `none` | `true` while the deterrent intruder siren is actively sounding. |
| `baby_audio_alert` | `boolean` | `reported` | `none` | `true` when Qubo baby-cry audio monitoring alert is enabled. |
| `wifi_rssi_dbm` | `dBm` (`number`) | `reported` | `none` | Last camera Wi-Fi RSSI; live cloud acquisition timestamp is unknown (`quality="unknown"` if unavailable). |
| `last_mqtt_event` | `string` | `reported` | `none` | Most recent `service:event` string from Qubo Cloud MQTT. |

## startup
1. Inspect `enforced_constraints` via `manuals/read` to verify your scopes, narrowed bounds, and resource lease rules.
2. Read baseline telemetry via `bhms_read`: `["camera_online", "stream_active", "privacy_enabled", "pan_deg", "tilt_deg", "view_id", "night_vision_mode", "ambient_luma"]`. Verify `camera_online == true` and `privacy_enabled == false` before capturing frames.
3. If `stream_active == false`, invoke `start_stream(quality="high", target_fps=3.0)` (or rely on server `auto_start_stream`).
4. Acquire only the narrow resource lease needed for leased actions:
   - `cam360/ptz` for `pan_tilt_move`, `pan_tilt_step`, `scan_room_360`, `ptz_preset_goto`, `ptz_patrol_sweep`.
   - `cam360/vision` for `set_privacy_mode` and `set_shadow_attribute`.
   - `cam360/audio` for `trigger_siren`.
5. Run `dry_run=true` preflight before invoking hazardous actions (`trigger_siren`, `set_privacy_mode`).

## workflows
### Calibrated PTZ Geometry
- **Horizontal Pan (`x`):** `-1000..+1000 deg` covers the **full 360° physical circle** (~5.56 units per degree): `0` is front, `±500` are left/right 90°, and `-1000` and `+1000` meet **directly 180° behind** the camera.
- **Vertical Tilt (`y`):** `-500..+150 deg` hardware range (`-500` looks steeply down at the floor/rug, `-200` is eye/desk/furniture level, `0` looks at upper walls/AC/ceiling; stay within `-500..+50 deg` to avoid the top housing shroud).

### Full 360° Room Inspection (Preferred for Entire-Room or Object-Search Tasks)
<!-- bhms:block actions=[scan_room_360] -->
1. Invoke `scan_room_360(include_upper=true, include_floor=true, pan_stops=6, tilt_lower=-200.0, tilt_upper=0.0, settle_ms=2400, restore_home=true)` with `wait_ms=58000` (action `maxDurationMs=120000`, `cancel="supported"`, requires `cam360/ptz` lease).
2. In one cancelable operation it sweeps 6 eye-level stops across `-1000..+1000`, 3 upper-wall/ceiling stops (`+800, 0, -800` at `tilt_upper`), and 1 floor/rug stop (`0, -450`), waits for distance-proportional motor settle + fresh post-rotation frames, stores every JPEG in BHMS BlobStore, and restores the original PTZ pose.
<!-- /bhms:block -->

### Single-Angle Pan/Tilt, Presets & Patrol Sweeps
<!-- bhms:block actions=[pan_tilt_move,pan_tilt_step,ptz_preset_save,ptz_preset_goto,ptz_patrol_sweep] -->
1. Before moving for view-bound vision tasks (e.g., `gpu_watcher` pickup surveys), read `view_id`, `pan_deg`, `tilt_deg`, `ptz_moving`, `privacy_enabled`, and `motion_tracking`.
2. Call `pan_tilt_move(x=..., y=..., settle_ms=3000, expected_view_id="<current view_id>")` (requires `cam360/ptz` lease). Passing `expected_view_id` rejects the move with `PRECONDITION_FAILED` (`effect="none"`) if the camera moved, is still moving, has privacy enabled, or has hardware `motion_tracking` enabled.
3. Retain the returned `viewId`. A movement receipt alone does not guarantee what downstream vision saw—wait for a stationary `video_jpeg` frame matching that `viewId` before evaluating the scene.
4. For small adjustments use `pan_tilt_step(dx=..., dy=..., settle_ms=2200)` (`idempotency="relative"`, requires `cam360/ptz` lease).
5. Use `ptz_preset_save(name=...)` (no lease required) and `ptz_preset_goto(name=...)` (requires `cam360/ptz` lease; `"home"` defaults to `(0, 0)`), or `ptz_patrol_sweep(waypoints=[...], dwell_ms=1500)` (`1..12` waypoints, `cancel="supported"`, requires `cam360/ptz` lease).
<!-- /bhms:block -->

### Live Frame Capture, Streaming & Diagnostics
<!-- bhms:block actions=[start_stream,stop_stream,reconnect_stream,capture_frame,get_diagnostics] -->
1. For zero-LLM 24x7 monitoring, keep `video_jpeg` running via `start_stream(quality="high"|"low", target_fps=0.5..15.0)` and let `vision/gpu_watcher` consume frames continuously.
2. To inspect the current view immediately, call `capture_frame()` (`effect="none"`, `maxDurationMs=22000`). If the latest frame is older than `3.5 s`, the server automatically starts or reconnects the RTSPS decoder before storing the JPEG blob and returning `{blobId, mediaType, width, height, ambientLuma, panDeg, tiltDeg, frameAgeSeconds}`.
3. Use `reconnect_stream()` to force an immediate Wowza RTSPS re-mint, `stop_stream()` to stop decoding, and `get_diagnostics()` to refresh cloud shadow telemetry (`wifiRssiDbm`, stream metrics, presets).
<!-- /bhms:block -->

### Vision, Orientation, Audio & Shadow Settings
<!-- bhms:block actions=[set_night_vision,set_motion_tracking,set_led,set_wdr,set_osd,set_rotation,set_baby_audio_alert,set_shadow_attribute] -->
- **Routine reversible settings (no lease required):**
  - `set_night_vision(mode="auto"|"on"|"off")` (also executed autonomously at zero LLM cost by `gpu_watcher`'s registered BHMS Program).
  - `set_motion_tracking(enabled=...)`, `set_led(enabled=...)`, `set_wdr(enabled=...)`, `set_osd(enabled=..., prefix=...)`, `set_rotation(degrees=0|180, mirror=false|true)`, `set_baby_audio_alert(enabled=...)`.
- **Raw shadow overrides (requires `cam360/vision` lease):**
  - `set_shadow_attribute(service=..., attribute=..., value=...)` writes raw Qubo Cloud shadow attributes (e.g., `pdThdControl`, `antiFlickerControl`, `volumeControl`). Verify exact attribute names before calling.
<!-- /bhms:block -->

### Hazardous Controls (`trigger_siren`, `set_privacy_mode`)
<!-- bhms:block actions=[trigger_siren,set_privacy_mode] -->
- **Intruder Siren (`trigger_siren`):** `effect="hazardous"`, requires `cam360/audio` lease. Sounds a loud physical siren with `duration_s` in `[1.0..30.0] s` (default `5.0 s`, auto-silenced after timer or on BHMS `stop`). NEVER invoke with `enabled=true` casually during routine monitoring or testing—always run `dry_run=true` preflight first unless responding to a confirmed emergency or explicit human command.
- **Privacy Shutter (`set_privacy_mode`):** `effect="hazardous"`, requires `cam360/vision` lease. Enabling privacy (`enabled=true`) physically blocks the sensor, forgets the cached frame (`ambient_luma` and `frame_age_s` become `quality="unknown"`), and causes `capture_frame` and `scan_room_360` to fault while blinding downstream safety monitoring. Run `dry_run=true` first and confirm operator intent.
<!-- /bhms:block -->

## troubleshooting
- **`STALE` / stale `ambient_luma` or `frame_age_s > 3.5 s`:** Call `capture_frame()` (auto-remints RTSPS) or `reconnect_stream()`, then re-read `stream_active`, `stream_fps`, and `frame_age_s` with `fresh=true`.
- **`DEVICE_UNAVAILABLE` on `capture_frame`:** Wait and back off—another consumer may hold Qubo's single-consumer Wowza RTSPS session. Check `get_diagnostics()` and retry after a few seconds.
- **`PRECONDITION_FAILED` on `pan_tilt_move` (`expected_view_id` mismatch):** The camera moved, is still settling (`ptz_moving == true`), has `privacy_enabled == true`, or has `motion_tracking == true`. Re-read those properties before issuing a new move.
- **`OUT_OF_RANGE` / `INVALID_ARGUMENT`:** Verify `x ∈ [-1000..1000] deg`, `y ∈ [-500..150] deg`, `pan_stops ∈ [4..8]`, `duration_s ∈ [1.0..30.0] s`, `degrees ∈ {0, 180}`, and valid preset names via `get_diagnostics()`.
- **`LEASE_CONFLICT`:** Another agent or sweep holds `cam360/ptz`, `cam360/vision`, or `cam360/audio`. Wait for release or coordinate leases.
- **Hardware faults (`DeviceFault`):** If `privacy_enabled == true`, `capture_frame` and `scan_room_360` refuse capture. Disable privacy only if explicitly authorized.
- **Unknown operation outcome:** Never re-invoke `pan_tilt_step` (`idempotency="relative"`) or hazardous actions with a new `operation_key`. Check `bhms_operation(operation_key=...)` and read `pan_deg`, `tilt_deg`, `view_id`, `siren_active`, and `privacy_enabled` via `bhms_read` first.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence="reported"`, `stopMaxDurationMs=3000`, `onDisconnect="unknown"`, `stopLockout=false`).
- **What `bhms_stop` does immediately:**
  1. Cancels any in-flight `scan_room_360` or `ptz_patrol_sweep` operation.
  2. Rotates `view_id` and clears `ptz_moving`.
  3. Cancels the siren auto-off timer and silences the intruder siren (`siren_active = false`, sending `set_siren(False)` in live mode).
  4. Revokes all active leases while leaving the camera online and observable.
- **Normal Shutdown Sequence:** Ensure `siren_active == false`, park PTZ at `"home"` if appropriate via `ptz_preset_goto(name="home")`, optionally call `stop_stream()` if no downstream watcher requires `video_jpeg`, and release all leases.
