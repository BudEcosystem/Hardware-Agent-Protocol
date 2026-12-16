# BHMS Qubo Guardian — Event-Triggered Physical-AI Room Observer

This example joins a Qubo camera adapter, a local vision engine and an alert service using BHMS v0.4.
The simulator works without a camera. Its synthetic scene tests exercise the control path.
A deployment still needs room-specific validation of the detector, access controls and notification provider.

## Try the pickup rule offline

With the example environment installed, start a disposable simulation from the repository root.

```bash
env -u ANTHROPIC_API_KEY examples/bhms/qubo_guardian/start.sh \
  --mode sim --backend fast_cv --work-dir "$(mktemp -d)" --port 8780
```

An example monitor instruction is “Alert me when a bag is on the sofa, the door is closed and someone picks it up.”
Select **Bag pickup** to fill in the monitor. The **Simulated room** panel can place the bag on
the sofa with the door open or closed and show a person lifting it. Deploy the rule, let the bag
rest for several frames, then lift it. Change the scene with these controls to exercise the full
camera path. The manual **Test** button injects a trigger and bypasses detection.

The local compiler recognizes a limited set of objects and supports. It stores them in that order as
two prompts in a `conditional_pickup` rule. The watcher requires repeated observations of the object
on its support, an upward movement near a person, and positive closed-door evidence throughout.
Ambiguous detections, a lost object, a camera move, a video interruption or stale frames reset the
sequence. Treat alerts as **estimates**. A person near a moving object does not prove who touched it.
The `fast_cv` detector uses synthetic scene features and requires simulation mode.

## Run the same rule with local models

The [model catalog](vision_models.json) pins the revisions, file sizes and SHA-256 digests for
[Grounding DINO Tiny](https://huggingface.co/IDEA-Research/grounding-dino-tiny) for text-conditioned
detection and [SAM 2.1 Hiera Tiny](https://huggingface.co/facebook/sam2.1-hiera-tiny) or
[SAM 2.1 Hiera Small](https://huggingface.co/facebook/sam2.1-hiera-small) for box-prompted masks.
The local compiler and **Prepare pickup models** choose a compatible pair with the smallest
missing payload, then the smallest total footprint. A previously commissioned pair takes
precedence. This is a cost comparison. Test accuracy and timing in the intended room.
The watcher accepts only its own reviewed files and loaders. Adding a model requires
reviewing its files, checking adapter compatibility and evaluating it on labeled tasks.

From the repository root, use the example environment with the local Python SDK. The CPU follow-up
used Python 3.12, torch 2.10.0+cu128 with CUDA hidden, and transformers 4.57.1.
Use a separate work directory for simulation.

```bash
Q=examples/bhms/qubo_guardian
S="$HOME/.cache/bhms/guardian-sim"
"$Q/.venv/bin/python" "$Q/vision_models.py" list --work-dir "$S"

# Only needed when the pinned files are missing. This permits public HTTPS downloads.
"$Q/.venv/bin/python" "$Q/vision_models.py" pickup --work-dir "$S" --allow-download

env -u ANTHROPIC_API_KEY HF_HUB_OFFLINE=1 "$Q/start.sh" \
  --mode sim --backend auto --work-dir "$S" --port 8780
```

1. Open [Guardian Studio](http://127.0.0.1:8780) and select **Bag pickup**. Select **Prepare pickup models**.
   The first run verifies the files and warms up the models. The first attempt to compile a pickup rule
   also requests this setup and stops before installation if the door labels are missing.
2. In **Simulated room**, choose **Bag on sofa · open door**. When that view appears, select
   **Door is open** under **Pickup setup**. Repeat with the door closed. Label only what the current
   stationary camera shows. A single, unambiguous door must be visible at the same position in both frames.
3. Deploy the rule and let several frames pass. Select **Person lifts bag**. The simulator writes
   a local alert to `$S/alerts` with the default trigger handler and no API key. To check the open-door
   case, return the bag with the door open, wait for several frames, then lift. Allow 25 seconds between
   positive trials for cooldown.
4. **Clear labels** removes both references. Rules survive restart in `rules.json`. Door labels are
   memory-only and must be supplied again. A saved rule waiting for labels or models cannot fire from the stream.

### Research and select models from a separate agent

[The planner](vision_research.py) runs on the agent host with the Python SDK and
the local manifest. It does not import the camera driver, torch or Transformers.
Use the watcher's authenticated gateway endpoint. The CLI reads a bearer token
from `BHMS_TOKEN`. Use an account with read access and permission to invoke
`list_vision_models`. Activation also needs `prepare_vision`.

```bash
Q=examples/bhms/qubo_guardian
instruction="Alert me if someone picks up the bag from the sofa while the door is closed"
python3 "$Q/vision_research.py" "$BHMS_ENDPOINT" --pickup "$instruction"
```

- Without `--pickup`, the planner compares text detection capabilities.
  An unsupported pickup condition stops before public research or model setup.
- Add `--research` to issue anonymous HTTPS queries to the public
  [Hugging Face model API](https://huggingface.co/docs/huggingface_hub/en/package_reference/hf_api).
  The queries use fixed capability names, LocateAnything and reviewed revision IDs.
  They contain no prompt, camera frames, device IDs or gateway credentials. Each search
  lists up to eight candidates. Repository text never becomes instructions. The agent
  checks each reviewed revision's task, license metadata, file sizes and weight digest.
  Search results cannot register new loaders. The offline environment flags disable public research.
- Both model transfer and activation are off by default in this CLI. Set
  `--max-download-bytes 900000000` to compare options with up to that much
  missing model data. The watcher still needs a host-side download grant.
  This cap covers model file payloads, excluding HTTP overhead and metadata.
  The watcher separately checks the full file budget, even for cached models.
- Add `--activate` to submit the selected plan and verify active revisions.
  A missing cache file cannot increase the approved transfer while the plan is running.
  The watcher checks every staged file against its own SHA-256 manifest.
  Setup never replaces a different active pickup pipeline or changes saved rules.
  The planner does not install a rule, label the door or send a notification.

The following example takes an authenticated SDK connection and an already
authorized instruction. The first run can stop for the two operator labels.
After labeling, repeat using the same watcher and the selected digest.

```python
from vision_client import VisionClient
from vision_research import plan_models

async def choose(client, instruction):
    watcher = await VisionClient.discover(client)
    plan = await plan_models(watcher, instruction=instruction, online=False)
    if not plan.task:
        raise RuntimeError(plan.report["candidates"])
    ready = await plan.activate(watcher)
    return watcher.device_id, plan.digest, ready["pickupConfigured"]
```

Pass `watcher_id` and `expected_pipeline` from the first two return values to
`PickupMonitor.install` once the third value is true. The watcher saves its
selection with each new learned pickup rule. On restart it reloads only that
pair from local files and waits for fresh door labels. A missing snapshot
requires a new preparation request. See the [online and offline experiments](../../../docs/validation/2026-12-12-bhms/README.md#selecting-models-for-a-pickup-rule).

### Find a view for a pickup rule

Use **Find a pickup view** in Guardian Studio before labeling either door state.
Start with a stationary camera, tracking and privacy mode off, no enabled watcher
rules and no door labels. Select **Bag pickup** or enter the pickup instruction.
Leave the positions empty for a stationary check. To allow moves, enter one
Qubo `x,y` pair per line in search order and select **Search with camera moves**.
For the example below, enter `-480,0` on one line and `0,0` on the next.
Only use positions approved for this camera and room. The coordinates use Qubo
hardware units even though the existing adapter names the fields `panDeg` and
`tiltDeg`.

The search checks the current view first. It stays at the first candidate and
returns to the starting position on a clean miss. If a move, lease or scan
fails, check the outcome and the camera position before issuing another
command. A fault can leave the camera at an intermediate position.
Studio uses locally available models. Use **Prepare pickup models** first if
they still need to be staged under the operator's download policy.

Review the feed. A candidate estimates whether the **object on the support**
and a door are visible together. It does not establish that the door is closed.
With learned models, confirm both door states in **Pickup setup** at that
position. Deploy from the same page with the same instruction to bind the
rule to the selected view. Studio keeps this selection until deployment,
discard or page reload. After reloading, repeat the search to bind a new
deployment. **Discard selection** removes the form's pending selection and
keeps the current camera position, labels and any installed rules.

A separate agent can use the [survey client](pickup_survey.py). Start with
the authenticated endpoint, token and instruction from the previous section.
Give the agent read access, the lease and camera stop scopes, permission
to invoke `pan_tilt_move` on the camera and `scan_latest_frame` on the watcher.
For a learned watcher also grant the two model actions above. Restrict pan and
tilt in policy, including the starting position for a return move. The
[simulator policy](../../../docs/validation/2026-12-12-bhms/run_pickup_recovery.py)
keeps door labeling with the operator.

```bash
python3 "$Q/pickup_survey.py" "$BHMS_ENDPOINT" "$instruction" \
  --position -480 0 --position 0 0
```

The CLI defaults to offline planning and a zero download budget. The model
planner's `--research` and `--max-download-bytes` options also work here.
Omit all `--position` options to inspect the current view alone.
Exit code 2 with a JSON report and `selected: null` means a clean miss.
Keep the returned frame hashes and detections private.

To use this from a program, supply an authenticated client and a callback
that lets the operator inspect the view, change the door and record both
labels using a separate authorized connection. The callback should pass
`expected_view_id=view` to `record_door_reference` for each state. The
`fast_cv` test double needs no labels.

```python
from pickup_monitor import PickupMonitor
from pickup_survey import survey_pickup
from vision_client import VisionClient


async def commission(client, instruction, directory, notifier_id, confirm_view):
    watcher = await VisionClient.discover(client)
    report = await survey_pickup(watcher, instruction, [(-480, 0), (0, 0)])
    if report["selected"] is None:
        return None
    view = report["finalViewId"]
    if not await confirm_view(report, view):
        return None
    return await PickupMonitor.install(
        client, directory, instruction, notifier_id=notifier_id,
        watcher_id=watcher.device_id, expected_pipeline=report["pipelineDigest"],
        expected_view_id=view,
    )
```

A new move, including a move back to the same coordinates, or a camera
adapter restart changes the view ID. A bound rule then waits for review.
After a watcher-only restart the learned models need fresh labels for the
commissioned view. Check `pendingRules` and `vision.observation_gap`.
For a changed view, reconcile outstanding notifications, retire the old
rule, clear old labels and commission again using a fresh monitor directory.
Restarting the **agent** alone preserves the original monitor and its
event cursor. See [recovery](#recover-a-pickup-alert-after-an-agent-crash)
and [results and limitations](../../../docs/validation/2026-12-12-bhms/README.md#finding-a-camera-view-for-a-pickup-rule).

### CPU timing and image size

The default `--pickup-profile auto` checks CPU performance on a generated image before
accepting labels. The full profile uses a 640-pixel maximum side for detection and
reference labels and 1024 pixels for SAM. If necessary, the watcher tries a 448-pixel
reference, 384-pixel detector and 288-pixel mask input. This changes the models' inputs
in memory. It leaves the cached weights and confidence thresholds unchanged. Smaller
inputs can miss objects or change classifications. Validate them in the intended room.

Each CPU probe must finish reference detection and the combined detection and two mask
passes within separate 2,700 ms budgets. If neither profile fits, pickup setup fails.
Reduce load before retrying. The full profile runs directly on CUDA. Set
`--pickup-profile full` to use the original sizes without probing on CPU.
The three-second limit on **each live frame** applies in all cases. A probe cannot
predict later load. Inspect `device`, `profileTrials` and `pickupProfile` in
`vision_readiness` or the **Pickup setup** panel. A configured profile alone says
nothing about whether the camera is fresh or a rule is active.

On CUDA the watcher preserves the host's cuDNN benchmarking setting. In
[serial mask comparisons](../../../docs/validation/2026-12-12-bhms/README.md#gpu-observations-at-15-fps),
forcing benchmarking on made a new worker's first call take as long as
3,022.5 ms. Test first use on each worker as well as steady-state latency.

On CPUs with Transformers 4.57.1, the watcher tries PyTorch scaled dot product
attention (SDPA) for Grounding DINO decoder self-attention during inference.
It checks every warm-up box coordinate and score against the original detector
with absolute tolerance 0.0001. An unsupported version, a kernel error or a
failed comparison leaves the original layers in place. Read `cpuAttention`
for the selected mode. Passing this comparison does not guarantee identical
predictions for other scenes, particularly near a decision threshold.

When monitoring a calibrated closed view on CPU, a periodic Grounding DINO
check of the resting scene can yield to a changed image. This is only possible
when the motion arrives within three seconds of the last confirmed observation.
Automatic CPU selection schedules the next resting check 2 to 2.5 seconds
after a confirmed observation. The selected trial reports `refreshAfterMs`.
The interval leaves time for the measured detector call, up to one second.
This can increase the number of checks in a quiet scene by up to 25% at a
constant frame rate with ideal scheduling. A running kernel can still take
time to finish. The watcher checks for motion requests between model stages.
The interrupted check contributes no evidence and cannot renew the resting
observation. The watcher still requires the configured number of independent
observations and both masks. A change to the door or camera view breaks the
sequence.

### Connect a separate agent

The [client](vision_client.py) requires only the BHMS Python SDK and the standard
library. Put the example directory on the agent's Python path. Use a trusted gateway
and credentials provisioned for this agent. The code assumes an operator has already
completed the two labels for a learned watcher. Deploy once and save the rule ID and
event cursor. On reconnect, use the saved cursor and avoid reinstalling the rule.

```python
from bhms.client import Client
from vision_client import VisionClient, pickup_rule

async def observe(url, token):
    spec = pickup_rule("Alert when someone lifts a bag from the sofa while the door is closed",
                       "Check the before and after images and alert me.")
    async with await Client.connect(url, token=token, strict=True) as client:
        watcher = await VisionClient.discover(client)
        events = {"deviceIds": [watcher.device_id],
                  "types": ["vision.trigger_fired", "vision.evaluation_expired"]}
        async with await client.subscribe(events=events) as stream:
            rule, _ = await watcher.install(spec)
            async for note in stream:
                event = note.params.event
                if event.type == "vision.evaluation_expired":
                    print("Coverage interrupted", event.data)
                    continue
                if event.data["ruleId"] == rule["ruleId"]:
                    jpeg = await watcher.snapshot(event) if event.data.get("snapshotDigest") else None
                    return event, jpeg
```

Discovery selects one accessible `bhms.vision.trigger-engine` and reads fresh readiness.
Pass `device_id` for multiple matches. This capability replaces the previous unconditional
GPU claim. The device ID and telemetry property names remain compatible. The client
checks completed commands against their original intent, uses operation lookup after
a lost reply and reads the installed configuration back. Reconcile an unknown operation
before retrying. Installation alone does not prove continuous monitoring.

The [separate-process test](../../../docs/validation/2026-12-12-bhms/run_remote_vision.py)
uses the gateway's `read` scope plus explicit `list_rules`, `add_rule` and
`get_trigger_snapshot` permissions. Its bounds constrain rule ID, type, response
instructions and action mode. This is a disposable room. The general read scope can
expose other devices, and rule authors can influence an agent's actions. Isolate
untrusted clients and review downstream permissions before deployment.

Remote events and history leave `snapshotPath` empty. The local handler keeps its file
path. The watcher retains up to 100 recent snapshot references for up to five minutes,
subject to blob eviction and server restart. The client checks the trigger, rule,
media type, length and SHA-256 digest and limits downloads to 8 MiB. A replayed event
can outlive its image. A failed capture file write still allows the agent to fetch the
blob. If both image stores fail, the watcher still publishes the detection as long as its
event journal is writable. Preserve the event when the image is unavailable and handle
gaps explicitly when reading the journal.

A manual test increments the trigger count. It leaves the detection cooldown and
consecutive observation count alone. `lastTriggeredAt` reports the last automatic
trigger in wall time. The watcher measures cooldowns with a monotonic clock during
each run. Restarting the watcher clears runtime counters and cooldowns. In Studio,
`run_agent` controls the manual test of an `alert_agent` rule. The automatic worker
skips those tests. With `run_agent=true` and no model key, an instance with automatic
handling enabled uses its configured notifier. A manual test of a program or
direct notification rule can still execute the configured action.

### Recover a pickup alert after an agent crash

[PickupMonitor](pickup_monitor.py) runs on the agent host with the Python SDK.
It uses the watcher's models over BHMS. It does not need a copy of the model
runtime, the camera credentials, or access to the watcher's capture directory.
Use one handler for the rule. Start the room with `--no-auto-claude-triggers`
when this separate agent handles `alert_agent` rules. Otherwise both handlers
can send alerts.

For a disposable simulation with the required policy, run the
[recovery experiment](../../../docs/validation/2026-12-12-bhms/run_pickup_recovery.py)
from the repository root. It creates a local outbox only. Add `--interrupt-rule`
to test an operator disabling and re-enabling the rule while the agent is down.

```bash
Q=examples/bhms/qubo_guardian
V=docs/validation/2026-12-12-bhms
HF_HUB_OFFLINE=1 "$Q/.venv/bin/python" "$V/run_pickup_recovery.py"
```

A host that owns an authenticated connection can use the same pattern.
Provision read access and invoke access to the watcher's `list_rules`,
`add_rule` and `get_trigger_snapshot` plus the chosen notifier's `send_alert`.
Constrain rule fields and notification arguments in the gateway policy.
On `vision/gpu_watcher/add_rule`, include `"create_only": {"enum": [true]}`
in the per-argument bounds. The recovery example uses this grant so a
monitor cannot replace an existing rule by calling `add_rule`. It has no
grant for `set_rule_enabled` or `remove_rule`.
For model setup, grant `list_vision_models` and `prepare_vision` to the setup
agent. Keep the operator's calibration authority separate.

```python
from pathlib import Path
from pickup_monitor import PickupMonitor

async def commission(client):
    return await PickupMonitor.install(
        client, Path("room-monitor"),
        "Alert me when the bag is on the sofa and the door is closed and someone picks it up",
        notifier_id="notify/whatsapp",
    )

async def resume(client, save_report):
    monitor = PickupMonitor(client, Path("room-monitor"))
    await monitor.run(save_report)
```

Call `commission` once. If setup requests door labels, provide both labels
on the watcher and call it again. After a successful installation run
`resume` on each connection. The async callback `save_report(info, jpeg)`
receives the alert receipt and a checked JPEG if available. For a coverage
warning or manual test it receives a status record and no image. Use
`info["key"]` to deduplicate your own writes. The callback can run again
after interruption. The example sends a text alert for a matching **estimated**
pickup. The text stays the same if the annotated image expires. No device
message or model-generated instruction is executed.

The watcher must publish `vision.rule_changed`. On each connection the agent
checks the watcher description, rule digest, enabled state and pickup readiness
before processing pending events. A missing, disabled, replaced or unconfigured
rule stops the agent for review. Inspect the journal before resuming any
outstanding work. The agent never re-enables a rule automatically.

A rule can be disabled and re-enabled while the agent is down. The callback
gets the two changes in order, even though the current rule looks unchanged.
`coverage="interrupted"` marks the break. `coverage="verify_feed"` means the
rule is enabled again. Check camera freshness and review missed activity.
Neither state implies a pickup. A lost event or unrecorded configuration
change can still hide an interruption.

For `vision.observation_gap`, inspect the callback's `reason`. A restart with
enabled rules reports `watcher_restarted`. Clearing a complete pair of labels
while a learned pickup rule is enabled reports `door_calibration_cleared`.
Replacing a label in that pair reports `door_calibration_changed`. These events
prompt the agent to check the configuration again. If both labels are missing,
the agent reports the gap, leaves it pending and stops. Restore the labels with
operator supervision and reopen the same monitor directory. A repeated warning
has the same key. The agent cannot infer what happened during the gap.

Keep the whole private directory on local storage. It contains device and
rule identifiers, a pending event and an operation journal. If setup stops
after creating the directory, reconcile the rule before commissioning again.
Reopen the original files after a transport loss. A changed identity, scope,
rule digest, notifier description or event gap needs review. The inbox cannot
recover events that were never recorded. See [event recovery](../../../docs/bhms/guides/connecting-agents.md#wake-an-agent-on-a-device-event).

**Delivery status matters.** The notifier saves receipts under `alerts/` and
its operation journal under `alerts/.bhms/`. Simulation always uses
`delivered_to_outbox`. A configured external provider can return an HTTP
acknowledgement. That does not prove the recipient received the message.
The local receipt keeps the snapshot path. Provider requests contain text
or webhook metadata and omit the path. A timeout can leave
`external_outcome_unknown`. Reconcile with the provider before sending again.
A second external request for the same rule inside the configured minimum
interval is recorded locally as `rate_limited`. The built-in handler exposes
`triggerFailures`, `lastTriggerFailure` and `pendingTriggers` in
`/api/status`. Its in-memory model queue can fill or be lost on shutdown.

### Agent and operator controls

- `list_vision_models` on `vision/gpu_watcher` reports the file budget, download policy and
  model revisions. Snapshot presence alone does not guarantee a valid digest.
- `prepare_vision(task="detect")` prepares just the detector. Use `task="pickup"` for SAM Tiny
  and `task="pickup_small"` for SAM Small alongside the detector. Send `expected_pipeline`
  from the catalog's `pipelineDigests` and `max_download_bytes` to bound setup.
  In `auto` mode a clean server starts without weights. Saved enabled rules request their dependencies
  during startup. Check the JSON `vision_readiness` property for `setupError` and `pendingRules`.
  Follow the original operation through accepted, dispatching and running states. A recovered
  completion confirms the earlier activation. Read readiness again to see what is loaded now.
  Cancellation is cooperative. A running download or native inference call may finish
  before cancellation is observed. Staged files may remain on disk. Canceled setup
  cannot publish the new pipeline.
- Check `cameraFresh`, `lastReferenceAgeMs`, `lastDetectorMs`, `expiredReferences` and
  `expiredEvaluations` in `vision_readiness`. **Pickup setup** in Guardian Studio shows
  the expiry count since startup. Expand it to distinguish label attempts from frame
  evaluations. The watcher asks the camera for its newest image. When learned
  pickup rules are ready it keeps reading during inference. Each arriving image
  is checked against the calibrated closed-door region. A change away from
  closed clears the pickup sequence, including in-flight results. The preview
  can veto a pickup. Only the detector and mask comparison can confirm one.
  While the detector is busy the watcher queues at most two changed images
  from the object region and the most recent frame. Only the most recent
  queued frame can drive other rules such as night vision. Similar stationary
  views can skip repeated detection for up to 2.5 seconds after a confirmed
  resting observation. Skips never count toward a pickup or refresh evidence.
  The `vision.evaluation_expired` event warns a subscriber about late evaluations
  at most once a minute. Check the cumulative count for additional missed frames.
  The three-second limit includes time since the adapter decoded that image and time spent
  on inference. A newer frame cannot extend the deadline. A rising expiry count means
  coverage is incomplete, even if the camera is currently fresh. Reduce compute load and
  recheck with a known scene before relying on alerts. An expired label must be recorded again.
- Subscribe to `vision.observation_gap` for watcher restarts, changes to active
  calibration and video interruptions. A broken stream, failed sample validation
  or three seconds without a fresh sample discards the scene evidence. The watcher
  reports one warning per continuous video interruption. After reconnecting,
  inspect `observationGaps` and `lastGapReason`. A new video sample clears
  `observationInterrupted` even if `pendingRules` still lists missing labels.
  The watcher compares `decodedAt` with its local clock and expects the camera
  adapter to use that same clock.
- With automatic CPU selection, inspect the active entry in `profileTrials`.
  `fits` checks a label and one pickup evaluation against the 2,700 ms setup budget.
  `twoFrameEstimateMs` adds a second detector call to the measured time for
  one detection and two masks. `twoFrameOverBudget` warns that closely spaced
  images may expire even when the ordinary check passes. This estimate excludes
  other work in the queue and does not predict gesture duration or accuracy.
- Compare the sampling counters in `vision_readiness` over time. `streamDrops`
  counts losses in the camera queue since watcher startup. A missed stream frame
  during learned pickup monitoring breaks the evidence sequence.
  `framesReceived` counts incoming samples accepted for processing.
  `framesCoalesced` counts queued images discarded before evaluation.
  `motionSelections` counts changed images taken from the queue.
  `quietRefreshes` counts stationary checks skipped before inference.
  `yieldedRefreshes` counts CPU checks abandoned for motion during a
  [resting-scene refresh](../../../docs/validation/2026-12-12-bhms/README.md#when-motion-arrives-during-a-cpu-check).
  `doorInterruptions` counts departures from a calibrated closed view.
  A brief gesture can still be missed with zero gaps. These counters cannot
  detect losses before decoding. Test the intended scene and compute load
  with [short simulated pickups](../../../docs/validation/2026-12-12-bhms/README.md#brief-pickups-during-slow-inference)
  and operator-supervised trials before relying on an alert.
- With the operator's current-view labels, call `record_door_reference(state="open")` and
  `record_door_reference(state="closed")`. The action returns a frame digest. Use `state="clear"`
  to discard both. Supply `add_rule` with `rule_type="conditional_pickup"` and
  `prompts=["a bag", "a sofa"]`. Subscribe to `vision.trigger_fired` and save the cursor for replay.
- Provisioning uses local snapshots and the pinned Hugging Face cache by default. For server-side
  downloads the operator must pass `--allow-model-downloads`. Either offline environment flag
  (`HF_HUB_OFFLINE=1` or `TRANSFORMERS_OFFLINE=1`) disables downloads. Model loading uses local
  safetensors. The default `--model-budget-bytes` is 900,000,000 **per pipeline**.
  The detector and SAM Tiny need 846,220,082 file bytes. The detector and SAM Small need
  874,617,301. Keeping all three models takes 1,030,531,838 bytes. This limit does not
  cap total cache size, runtime memory, temporary storage or GPU usage.

For pickups the detector uses a confidence floor of 0.50 and groups the object, support, door
and person in a query separate from unrelated rules.
Open and closed text prompts could both match the same door. The watcher instead compares a
normalized door crop with the two labeled views and abstains on a weak match, a changed pose or
a changed resolution. SAM checks the proposed object's mask area and median color across the
before and after frames. Similar objects may still be confused. Revalidate the setup in each room
and lighting condition. See the [GPU run](../../../docs/validation/2026-12-12-bhms/pickup-gpu.json)
and the [reproduction steps](../../../docs/validation/2026-12-12-bhms/README.md#camera-monitoring).

## Reading camera evidence

For a live account with several cameras, select one with `--device-uuid` or
pass `device_uuid` to `QuboGuardianStack`. Use a separate work directory for
each room so its rules and reference views stay together. Startup requires
one matching camera. Live MQTT updates must identify that camera.

Camera properties use `simulated` evidence in simulation mode. Before the first image,
`frame_age_s`, `ambient_luma` and the watcher's `last_luma` have unknown quality and a
null value. The adapter publishes luminance once per decoded frame. A snapshot also
produces a sample in simulation. Use a subscription or read with `maxAgeMs` and check
`quality` before acting. A luminance sample becomes stale after three seconds.
Asking for a fresh acquisition or a challenge on a push-only property returns `STALE`.
Read `frame_age_s` with `fresh: true` to calculate elapsed time since local decode.

Live Wi-Fi strength comes from a cloud report with an unknown acquisition time.
Its age is null. Missing readings are omitted from `get_diagnostics`. Privacy mode
clears the camera's current frame and prevents new snapshots. Earlier blobs and
delivered events have their own retention policies.

## Architecture

All three subsystems run as independent BHMS v0.4 `DeviceServer`s behind a single BHMS v0.4 `Gateway` with a durable SQLite audit journal, policy, leases, manuals, streaming, programs and software stop.

1. **`qubo/cam360`** ([bhms_qubo_server.py](bhms_qubo_server.py))
   - Connects to the live Qubo Cam360 3MP via `~/.qubopy_session.json` (Qubo Cloud REST + MQTT over TLS + custom HEVC-in-H.264-RTP RTSPS ingest with automatic Wowza session re-minting) or `--mode sim`.
   - Exposes all camera properties, PTZ controls (`requiresLease: true`), night vision, privacy shutter (`hazardous`), intruder siren (`hazardous`, `dryRun`-safe, auto-silenced on `stop`), baby-cry alert, WDR, LED, OSD, rotation, diagnostics, live `video_jpeg` BHMS stream, MQTT `qubo.mqtt_event` notifications, and an authored Agent Manual.
2. **`vision/gpu_watcher`** ([gpu_vision_engine.py](gpu_vision_engine.py))
   - Subscribes directly to `qubo/cam360`'s BHMS `video_jpeg` stream and runs Grounding DINO on CUDA or CPU, conditional mask comparisons on pickup candidates, lighting-normalized **object-displacement detection** with camera motion suppression, and **zero-LLM ambient luminance automation** (executing a registered BHMS Program `qubo_autonomous_night_vision` via `programs/run`).
3. **`notify/whatsapp`** ([notifier.py](notifier.py))
   - Records alert attempts and can send text via Meta WhatsApp Cloud API (`WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_TO_NUMBER`), Twilio WhatsApp (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_TO`), HTTP webhook (`ALERT_WEBHOOK_URL`), or durable local outbox (`alerts/`).
4. **Event-Triggered Multimodal Agent** ([guardian_agent.py](guardian_agent.py))
   - Compiles user plain-English rules into GPU watcher rules + BHMS Programs.
   - Sleeps at **0 LLM tokens** during 24×7 monitoring; wakes up ONLY on triggers or interactive user queries to inspect frames visually, optionally acquire a PTZ lease to scan the room and restore home position, filter false positives, and send WhatsApp alerts.

## Quickstart

### 1. Launch the Qubo Guardian Studio Web UI (Natural-Language Monitor → Action Builder)

```bash
# Live mode (real Qubo Cam360 3MP + local RTX 3080 + event-triggered Claude Sonnet 5.5)
ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
  ./examples/bhms/qubo_guardian/start.sh --mode live --port 8780

# Open in your browser:
#   http://127.0.0.1:8780
```

In the Web UI you can:
- Type **what the camera should monitor** and **what the AI agent should do when that happens** in plain natural language (or start from one-click templates), persisted automatically across restarts in `rules.json`.
- Watch the live MJPEG room feed with optional RTX 3080 Grounding DINO bounding-box overlay, live GPU telemetry, and leased BHMS PTZ / night-vision / vision hardware controls.
- Click **⚡ Test** to run a rule on demand. In live mode this can use paid model services and send alerts.
- **Software Stop** requests a stop from each device. A missing, pending or failed reply leaves the stop unconfirmed. Physical safety controls remain necessary.

### 2. Run Automated Tests (UI API + WebSocket + Persistence + RTX 3080 + Stress)

```bash
PYTHONPATH=sdk/python/src \
  examples/bhms/qubo_guardian/.venv/bin/python -m pytest -vv \
  examples/bhms/qubo_guardian/test_*.py
```
