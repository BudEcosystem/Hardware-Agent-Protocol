---
bhmsManual: device.md/1.0
deviceId: gpu_watcher
title: "Edge Vision & Trigger Server (gpu_watcher) — Agent Operator Manual"
provenance: operator-commissioned
safetyTier: actuated
capabilities: [bhms.vision.trigger-engine]
resources: [gpu_watcher/rules, gpu_watcher/gpu]
ttlMs: 60000
cacheScope: private
---

# Edge Vision & Trigger Server (`gpu_watcher`)

## overview
`gpu_watcher` is a native BHMS v0.4 local edge-vision and rule-trigger server (mounted on the Guardian Gateway as `vision/gpu_watcher`). It consumes a live BHMS camera JPEG stream (default `qubo/cam360` stream `video_jpeg`, `drop-oldest` backpressure) and `qubo.mqtt_event` notifications continuously at **zero LLM token cost**, waking an LLM agent only when a configured trigger fires (`action_mode="alert_agent"`) or executing deterministic BHMS Programs (`action_mode="bhms_program"`, e.g. `qubo_autonomous_night_vision` calling `set_night_vision`).

- **Device Kind:** `native`
- **Capabilities:** `bhms.vision.trigger-engine`
- **Exclusive Resources:** `gpu_watcher/rules`, `gpu_watcher/gpu`
- **Supported Backends:**
  - `grounding_dino_cuda` / `auto`: Revision-pinned, SHA-256-verified models from the reviewed catalog (`IDEA-Research/grounding-dino-tiny` for `detect`; plus `facebook/sam2.1-hiera-tiny` for `pickup` or `facebook/sam2.1-hiera-small` for `pickup_small`) running on CUDA or CPU. On CPU in `pickup_profile="auto"`, probes `full` (`640/640/1024`) then `reduced` (`448/384/288`) against the `2700 ms` (`PROBE_LIMIT_MS`) setup budget (`FRAME_LIMIT_S = 3.0 s`).
  - `fast_cv`: Zero-download heuristic detector for simulated scenes (`simulated_input=True`).
- **Events (4 total):**
  - `vision.trigger_fired` (`{triggerId, ruleId, ruleType, actionMode, summary, snapshotPath, ruleDigest?, manualTest?, pipelineDigest?, snapshotDigest?}`): Fired when a rule triggers; `snapshotPath` is blank on wire—fetch annotated JPEG via `get_trigger_snapshot` and verify `snapshotDigest`.
  - `vision.rule_changed` (`{ruleId, change: "removed"|"replaced"|"disabled"|"enabled", previousDigest, ruleDigest?}`).
  - `vision.observation_gap` (`{reason, observationGaps [1], streamDrops [1]}`): Emitted once per interruption (`timeout`, `stream_interrupted`, `stream_drops`, `privacy`, `invalid_timestamp`, `invalid_frame`, `watcher_restarted`, `camera_view_changed`, `door_calibration_changed`, `door_calibration_cleared`).
  - `vision.evaluation_expired` (`{expiredEvaluations [1], frameAgeMs [ms], frameLimitMs [ms]}`): Rate-limited to at most one warning per 60 s when inference exceeds the `3000 ms` frame deadline.
- **Reconciliation:** Declares a `reconcile` handler for `prepare_vision` backed by durable `vision:activation` receipts in the SQLite store; interrupted activations never assume completion from cached files alone.

### Properties (12 total)
| Property | Unit / Type | Evidence | Read Effect | Description |
|---|---|---|---|---|
| `vision_readiness` | `string` (JSON) | `reported` | `none` | Full runtime state: `backend`, `device`, `detectorLoaded`, `setupError`, `pendingRules`, `segmentationLoaded`, `activePickupTask`, `pipelineDigest`, `activeModels`, `pickupProfile`, `profileTrials`, `cameraDeviceId`, `cameraStream`, `viewId`, `cameraFresh`, `references`, `lastDoorState`, `pickupConfigured`, `observationGaps`, `streamDrops`, `framesReceived`, `framesCoalesced`, `motionSelections`, `doorInterruptions`, `quietRefreshes`, `yieldedRefreshes`, `expiredReferences`, `expiredEvaluations`. |
| `engine_running` | `boolean` | `measured` | `none` | `true` when the stream consumer loop is actively watching frames. |
| `model_name` | `string` | `reported` | `none` | Active detector model ID (`IDEA-Research/grounding-dino-tiny` or `fast-cv-heuristic`). |
| `device_type` | `string` | `reported` | `none` | Compute device executing inference (`cuda`, `cpu`, or `unloaded`). |
| `gpu_inference_ms` | `ms` (`number`) | `measured` | `none` | Most recent detector inference latency. |
| `gpu_vram_mb` | `1` (`number`) | `measured` | `none` | Allocated GPU VRAM in MiB. |
| `frames_processed` | `1` (`integer`) | `measured` | `none` | Total live camera frames evaluated. |
| `active_rules_count` | `1` (`integer`) | `reported` | `none` | Number of currently enabled observation rules. |
| `triggers_fired` | `1` (`integer`) | `measured` | `none` | Cumulative trigger events fired across all rules. |
| `autonomous_program_runs` | `1` (`integer`) | `measured` | `none` | Zero-LLM-cost autonomous BHMS Program executions. |
| `last_luma` | `1` (`number`) | `estimated` (`simulated` if `simulated_input`) | `none` | EMA-smoothed luminance (`0..255`, `validity_ms=3000`; `quality="unknown"` after an observation gap). |
| `baseline_captured` | `boolean` | `reported` | `none` | `true` once a clean room baseline image has been captured for displacement rules. |

## startup
1. Inspect `enforced_constraints` via `manuals/read` to verify your scopes and limits.
2. Read `vision_readiness`, `engine_running`, `device_type`, and `active_rules_count` via `bhms_read`.
3. Inspect `vision_readiness` JSON carefully:
   - Confirm `cameraDeviceId` and `cameraStream` match the expected camera JPEG source.
   - Check `cameraFresh`, `detectorLoaded`, `segmentationLoaded`, `pendingRules`, `setupError`, `observationGaps`, `streamDrops`, and `expiredEvaluations`.
4. Call `list_vision_models()` to inspect pinned models, `pipelineDigests`, `downloadBytes`, `downloadsAllowed`, `maxBytes`, and CPU pickup profiles (`full` vs `reduced`, `frameLimitMs=3000`, `cpuProbeLimitMs=2700`).
5. No session lease is required (`requiresLease=false` on all actions), though actions declare resources `gpu_watcher/rules` and `gpu_watcher/gpu`.

## workflows
### Model Catalog Inspection & Activation (`detect`, `pickup`, `pickup_small`)
<!-- bhms:block actions=[list_vision_models,prepare_vision] -->
1. Call `list_vision_models()` to read `pipelineDigests`, `downloadBytes`, and `downloadsAllowed`.
2. In `auto` mode, call `prepare_vision(task="detect"|"pickup"|"pickup_small", expected_pipeline="<digest>", max_download_bytes=<budget>)` (`maxDurationMs=240000`, `cancel="supported"`).
   - Always pin `expected_pipeline` and cap `max_download_bytes` (default `900000000` bytes).
   - Once a pickup pipeline is active, switching to a different pickup pipeline on the same watcher is refused (`ModelUnavailable`).
3. Poll the operation until completion, then re-read `vision_readiness`. On CPU, inspect `profileTrials`: if `twoFrameOverBudget == true` for the selected profile, brief lifts may expire even when `fits == true`.
<!-- /bhms:block -->

### View Survey & Operator-Labeled Door Calibration (Required for `conditional_pickup`)
<!-- bhms:block actions=[scan_latest_frame,record_door_reference] -->
1. After moving `qubo/cam360` via `pan_tilt_move`, wait until `vision_readiness.cameraFresh == true` and `vision_readiness.viewId` matches the `viewId` returned by `pan_tilt_move`.
2. Call `scan_latest_frame(prompts=[...], min_confidence=0.25, expected_view_id="<viewId>", comparison_prompts=[...])` (`maxDurationMs=15000`). Verify returned `frameDigest`, `panDeg`, `tiltDeg`, `viewId`, and `frameAgeMs`. A candidate view still requires operator confirmation.
3. For `conditional_pickup`, record two operator-confirmed door views at the **same stationary camera pose** (`expected_view_id` matching the surveyed view):
   - Confirm the door is visibly open, then call `record_door_reference(state="open", expected_view_id="<viewId>")`.
   - Confirm the door is visibly closed, then call `record_door_reference(state="closed", expected_view_id="<viewId>")`.
   - **Never guess or infer door labels from generic detections.** References require a single unambiguous door detection within the `3 s` frame deadline and expire on server restart.
   - Call `record_door_reference(state="clear")` (with empty `expected_view_id`) to clear both labels before calibrating a new camera view.
<!-- /bhms:block -->

### Managing Local Observation Rules
<!-- bhms:block actions=[add_rule,remove_rule,set_rule_enabled,list_rules,reset_baseline] -->
Compile natural-language monitoring instructions into persistent rules via `add_rule` (pass `create_only=true` to avoid overwriting an occupied `rule_id`):
1. **`open_vocab_detect`:** Requires loaded detector (`prepare_vision(task="detect")`). Provide concise noun-phrase `prompts` (`maxItems=16`), `min_confidence` (`[0.05..0.99]`, default `0.30`; `0.42` recommended indoors), `min_consecutive_frames` (`[1..20]`, default `2`), `cooldown_s` (`[0.5..3600.0] s`, default `25.0 s`), `action_mode` (`"alert_agent"` | `"direct_notify"`), and `agent_action`.
2. **`conditional_pickup`:** Requires `pickupConfigured == true` (prepared `pickup`/`pickup_small` + both `open` and `closed` door references). Supply **exactly two distinct prompts `[object, support]`** (neither containing `"door"` or `"person"`; non-`fast_cv` enforces `min_confidence >= 0.50`). Pass `expected_pipeline` and `expected_view_id` to bind the rule to the commissioned pipeline and stationary camera view.
3. **`object_moved`:** Lighting-normalized, PTZ-safe foreground displacement against the clean room baseline (`min_change_pct ∈ [0.2..40.0] %`, default `1.2 %`; upper washout cap `45%`). Call `reset_baseline()` after intentionally rearranging furniture.
4. **`luminance_automation`:** Zero-LLM-cost autonomous night-vision automation (`dark_threshold ∈ [5.0..200.0]`, default `55.0`; `bright_threshold ∈ [10.0..240.0]`, default `85.0`; optional `use_clock=true`; `action_mode="bhms_program"`).
5. **`anomaly_watch`:** Combines `prompts` detection, `min_change_pct` displacement, and `qubo.mqtt_event` hardware alerts (`action_mode="alert_agent"`).
6. Use `list_rules()` on every connection to inspect `enabled` and `ruleDigest`; toggle with `set_rule_enabled(rule_id=..., enabled=...)` or delete with `remove_rule(rule_id=...)`.
<!-- /bhms:block -->

### Verifying Triggers & Fetching Annotated Snapshots
<!-- bhms:block actions=[get_trigger_history,get_trigger_snapshot] -->
1. Subscribe to `vision.trigger_fired`, `vision.observation_gap`, `vision.rule_changed`, and `vision.evaluation_expired` and persist your event cursor.
2. Before acting on any `vision.trigger_fired` event, require `manualTest == false` and verify `ruleDigest` matches the active rule in `list_rules()`.
3. If `snapshotDigest` is present, promptly call `get_trigger_snapshot(trigger_id="<triggerId>")` (blobs expire after `300000 ms` / 5 min), read the blob via `blobs/read`, and verify its SHA-256 digest matches `snapshotDigest`. Use `get_trigger_history()` to review the last 20 triggers.
<!-- /bhms:block -->

## troubleshooting
- **`PRECONDITION_FAILED` on `add_rule` or `record_door_reference`:** Verify `vision_readiness` (`detectorLoaded`, `pickupConfigured`, `cameraFresh`, matching `viewId`, matching `pipelineDigest`, and `create_only` uniqueness). If switching camera views, call `record_door_reference(state="clear")` first.
- **Expired door reference or `vision.evaluation_expired`:** Inference exceeded the `3.0 s` (`FRAME_LIMIT_S`) deadline. Check `gpu_inference_ms`, `vision_readiness.expiredEvaluations`, `vision_readiness.profileTrials`, and host CPU/GPU load before retrying.
- **`vision.observation_gap` (`camera_view_changed`, `stream_drops`, `timeout`, `watcher_restarted`, `door_calibration_*`):** A fresh feed cannot recover missed activity. Check `vision_readiness.pendingRules` and `pickupConfigured`; re-commission camera view and door references if a view-bound rule was suspended (`camera_view_changed`) or after restart.
- **`ModelUnavailable` on `prepare_vision`:** Check `list_vision_models()` (`downloadsAllowed`, `downloadBytes`, `maxBytes`) and disk/compute capacity; on CPU, verify whether `profileTrials` exceeded `2700 ms`.
- **`Snapshot unavailable or expired` on `get_trigger_snapshot`:** Trigger blobs expire after 5 minutes (`ttl_ms=300000`) or evict after 100 triggers. Fetch snapshots promptly upon receiving `vision.trigger_fired`.
- **`STALE` / `last_luma` has `quality="unknown"`:** Wait for fresh camera frames (`cameraFresh == true`) and check `qubo/cam360` stream health.
- **Unknown operation outcome (`prepare_vision` interrupted/restarted):** Never blindly retry with a new `operation_key`. Query `bhms_operation(operation_key=...)` (the server's `reconcile` hook resolves from durable `vision:activation` receipts) and inspect `vision_readiness` first.

## shutdown_and_stop
- **Stop Support:** `supported` (`stopEvidence="reported"`, `stopMaxDurationMs=2000`, `onDisconnect="unknown"`, `stopLockout=false`).
- **What `bhms_stop` does:** Resets all transient pickup/consecutive-hit tracking sequences (`_reset_sequences`), invalidates in-flight frame views, clears the bounded pickup window, sets `lastDoorState="unknown"`, cancels cancelable operations (such as `prepare_vision`), and revokes active leases. Persisted rules in `rules.json` remain stored unless disabled or removed.
- **Normal Shutdown:** Disable or remove temporary rules via `set_rule_enabled` / `remove_rule` if desired, verify `triggers_fired` / `get_trigger_history()`, and close stream subscriptions cleanly.
