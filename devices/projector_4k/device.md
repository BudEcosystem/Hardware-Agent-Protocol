---
bhmsManual: device.md/1.0
deviceId: projector_4k
title: "4K Lab Display Projector (projector_4k) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.media.display]
resources: [projector_4k/display]
ttlMs: 60000
cacheScope: private
---

# 4K Lab Display Projector (`projector_4k`)

## overview
`projector_4k` is a native BHMS v0.4 overhead lab wall display projector (mounted on the Universal Workcell Gateway as `optics/projector_4k`). It has no native `actions/invoke` commands; instead, it operates through two BHMS media/streaming planes with mandatory immediate blanking on `stop`:

1. **Byte-Agnostic Binary Stream Sink (`io.bhms/streams.v1`):** Exposes sink `display_in` (`image/png`, `direction="sink"`), accepting frames pushed via `streams/open(direction="sink")` + `streams/push` or piped directly from `optics/overhead_cam:live_video` via `streams/pipe`.
2. **Out-of-Band Media Plane (`io.bhms/media.v1`):** Registered via `MediaExtension` (`MediaSinkProfile`) for unbounded, lease-bound display sessions:
   - **EDID Modes:** `3840x2160@60Hz` (default) and `1920x1080@60Hz`.
   - **Video Codecs:** `H264`, `VP8`, `image/png`.
   - **Audio Codecs:** `opus`.
   - **HDCP Version:** `2.2`; **Inputs:** `hdmi-1`, `webrtc`, `hls`.
   - **Supported Transports:** `webrtc`, `rtsp`, `srt`, `hls`, `dash`, `hdmi-cec`, `cast`.
   - **Default Lease-Loss Policy:** `onLeaseLoss="blank"`.

- **Device Kind:** `native`
- **Capabilities:** `bhms.media.display`
- **Exclusive Resources:** `projector_4k/display`

### Properties
| Property | Unit / Type | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `frames_rendered` | `1` (`integer`) | `reported` | `none` | Cumulative count of PNG frames rendered via the `display_in` sink. |

## startup
1. Inspect `enforced_constraints` via `manuals/read` to verify your scopes and resource ownership rules for `projector_4k/display`.
2. Read `frames_rendered` via `bhms_read(device_id="projector_4k", properties=["frames_rendered"])` to establish a baseline frame counter.
3. Query live media sink capabilities via `io.bhms.media.v1/sinks/describe` (`{"deviceId": "projector_4k"}` or `"optics/projector_4k"` on Gateway) to verify EDID modes and supported codecs.
4. Acquire a lease on `["projector_4k/display"]` before opening a long-lived `io.bhms/media.v1` session if you want exclusive display ownership (`sessions/open` validates `leaseId` against `projector_4k/display` whenever supplied).

## workflows
### Piping Live Camera Frames to the `display_in` Sink (`io.bhms/streams.v1`)
1. Connect a compatible `image/png` source stream (such as `optics/overhead_cam:live_video`) to `projector_4k:display_in` using `streams/pipe` (or open a sink handle via `streams/open(direction="sink")` and push frames via `streams/push`).
2. Verify frame delivery by reading `frames_rendered` via `bhms_read` after upstream frames are emitted.
3. Close the pipe/sink stream cleanly when finished.

### Out-of-Band Media Sessions (`io.bhms/media.v1`)
1. Call `io.bhms.media.v1/sinks/describe` to inspect `edidModes`, `videoCodecs`, `audioCodecs`, `hdcpVersion`, and `inputs`.
2. Call `io.bhms.media.v1/sessions/open` with `deviceId`, `transport` (e.g. `"webrtc"`), optional `offerSdp`, `edidMode` (e.g. `{"width": 3840, "height": 2160, "refreshHz": 60}`), optional `leaseId`, and `onLeaseLoss: "blank"`. Keep the returned `sessionId` and (for WebRTC) `answerSdp`.
3. Control active playback via `io.bhms.media.v1/sessions/control` using `sessionId` and `command` (`"play"`, `"pause"`, `"blank"`, `"mute"` with `muted`, or `"volume"` with `volumeDb`).
4. Inspect live session health (`state`, `blanked`, `muted`, `avSkewMs`, `bitrateKbps`, `underrunCount`) via `io.bhms.media.v1/sessions/stats`.
5. Close cleanly via `io.bhms.media.v1/sessions/close` (`{"sessionId": "..."}`), which blanks, mutes, and terminates the session.

## troubleshooting
- **`UNKNOWN_DEVICE` on `io.bhms.media.v1/*`:** Confirm whether you are talking directly to `optics-media-srv` (`deviceId="projector_4k"`) or through the Gateway (`deviceId="optics/projector_4k"`).
- **`INVALID_ARGUMENT` on `sessions/open` or `sessions/control`:** Check `transport` is one of `webrtc | rtsp | srt | hls | dash | hdmi-cec | cast`, and verify `sessionId` is still open.
- **`LEASE_CONFLICT` / `LEASE_EXPIRED`:** Another principal holds `projector_4k/display` or your lease lapsed (`onLeaseLoss="blank"` blanks the display). Re-acquire `projector_4k/display` before opening a new session.
- **`frames_rendered` not incrementing:** Confirm the `streams/pipe` link is active and the upstream source (`overhead_cam:live_video`) is emitting `image/png` frames.
- **`STALE` / `DEVICE_UNAVAILABLE`:** Re-describe (`bhms_describe`), inspect `io.bhms.media.v1/sessions/stats`, and verify `optics-media-srv` reachability.
- **Unknown operation/session outcome:** Check `io.bhms.media.v1/sessions/stats` and `bhms_read(["frames_rendered"])`, or issue `bhms_stop` to guarantee the projector is blanked before reopening a session.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence="reported"`, `stopMaxDurationMs`: unspecified, `onDisconnect="unknown"`, `stopLockout=false`).
- **What `bhms_stop` does immediately:**
  1. Invokes the projector's commissioned `on_stop` handler and the `display_in` sink blank callback (`_proj_blank`), immediately blanking the wall display.
  2. Synchronously invokes `MediaExtension.stop_device`, blanking, muting, and closing all active `io.bhms/media.v1` sessions on `projector_4k`.
  3. Cancels any in-flight operations and revokes active leases.
- **Normal Shutdown Sequence:** Close any active `io.bhms/media.v1` sessions (`sessions/close`), close `streams/pipe` handles to `display_in`, optionally issue `bhms_stop` if explicit blanking confirmation is desired, and release `projector_4k/display` leases.
