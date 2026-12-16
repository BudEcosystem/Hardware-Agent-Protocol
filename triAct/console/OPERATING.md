# Operate the simulated micrometer bench

A replacement client can discover accepted command keys and recover saved receipts or image previews, including after a console restart. [Reconnect or recover a command](SESSION-RECOVERY.md)

The job measures center-to-center spacing between two etched rings on a simulated materials reference. The camera sees both the rings and a 10 µm stage-micrometer ruling. The job starts with a wide view at 10×, selects focus from a stack of camera exposures, moves the stage to center the rings, and measures three exposures at 20×. The seed changes the location, feature spacing, focus offset and sensor noise. No cloud model or API key is required.

## Run a job

From the repository root on Linux, set up Python 3.12 once.

```sh
uv venv --python 3.12 .venv-triact
uv pip install --python .venv-triact/bin/python -e ./sdk/python 'mujoco==4.0.1' numpy pillow
source .venv-triact/bin/activate
```

Run the agent and inspect its results.

```sh
python -m triAct.console.micrometer run /tmp/triact-sessions/first --seed 7
```

Use a fresh run directory for each acquisition. The command prints the measured distance, standard uncertainty, scale, observed ruler divisions, ring coordinates and replicate measurements. At seed 7 the reference features measure 49.0 ± 0.22 µm. The uncertainty combines two-pixel-endpoint quantization, the finite span and residual of the ruling fit, and the standard error of the three observations. The assigned simulated ruling pitch is exact. A physical slide would add reference and optical calibration uncertainty.

`events.jsonl` records observations, choices and BHMS operation IDs in order. `raw/` holds the original 256 × 256 12-bit exposures in uint16 NumPy files. `frames/` holds corresponding linearly scaled 8-bit PNG previews. Each frame event includes a SHA-256 of the raw pixel array and its acquisition filenames. `measurement.json` holds the result. When a job attaches to a separately running bench, the run still retains its own raw frames and previews.

## Drive all nine pods in simulation

Select **Gemko · dry objectives** in the console to survey the 4×, 10× and 40× dry stand through nine Linux pseudo-terminals. The rack needs a C11 compiler and Make in addition to the Python packages above. To run it directly, use a fresh output directory.

```sh
python -m triAct.console.rack_survey /tmp/triact-sessions/nine-pods --stand gemko --seed 7
```

The host talks to one native Pico carrier over USB serial. The carrier selects eight point-to-point stand branches and the separate EXT loader controller, which forwards requests to AX09. The optical survey powers one branch at a time and checks downstream voltage at release. Each serial channel runs the common pod control firmware with a simulated motor, output encoder and supply. Applied STEP pulses feed the geometric stage and optical model. The agent opens the camera path, sets condenser height and iris, and uses the camera histogram to choose lamp brightness. It then uses coarse and fine focus, X, Y and the objective changer to measure the slide. The trace records pod identity, requested pulses, returned spindle counts and motor permit for each completed move. A small trim can fall within one encoder interval. The camera receives its image from the simulated stand. Physical current, torque, slip and stopping distances require separate measurements on the instrument.

An external MCP client can call `open_session` with `stand="gemko"` to operate this rack one action at a time. The local HTTP equivalent is `POST /api/runs` with `{"source":"agent","stand":"gemko","goal":"Inspect the ruled slide"}`. The synthetic 10×/20× rack remains available by selecting `backend="firmware"` with the default reference stand. Lens detent pulses are synthetic commissioning values. A fitted instrument needs its own witnessed detents. The Gemko mount drawing also shows a 100× oil objective, which requires its own immersion handling and clearance qualification.

## Operate the devices independently

Start a persistent simulated instrument and keep the process running.

```sh
python -m triAct.console.micrometer serve /tmp/triact-device --seed 7
```

In a second terminal in the same checkout and Python environment, use the bridge to read the actual server descriptions, inspect the encoders, turn a knob and capture an image.

```sh
manifest=/tmp/triact-device/bench.json
memory=/tmp/triact-sessions/calibrations
python -m triAct.console.micrometer control "$manifest" describe
python -m triAct.console.micrometer control "$manifest" read
python -m triAct.console.micrometer control "$manifest" jog stage_x_knob 0.025 --calibration-dir "$memory"
python -m triAct.console.micrometer control "$manifest" objective 20
python -m triAct.console.micrometer control "$manifest" snap
python -m triAct.console.micrometer run /tmp/triact-sessions/external --bench-manifest "$manifest" --calibration-dir "$memory"
```

`snap` returns an operation ID, frame ID and local `.npy` path. `jog` accepts `stage_x_knob`, `stage_y_knob`, `focus_fine` and `focus_coarse`. The bridge bounds estimated encoder coordinates to the target’s local working area. `Ctrl+C` ends a served session. Its artifact files survive and its sockets close.

Another BHMS client can read `scope_id`, `knob_id` and the two `unix:` endpoints from the manifest and connect while the session runs. The following code uses the repository SDK and a regular BHMS relative action. A stable operation key identifies one physical intention across transport retries. Generate a fresh key for each newly intended motion.

```python
import asyncio
import json
from pathlib import Path
from uuid import uuid4
from bhms.client.client import Client

async def one_jog(manifest):
    d = json.loads(Path(manifest).read_text())
    knob = d['knob_id']
    async with await Client.connect(d['endpoints'][knob], strict=True) as client:
        contract = (await client.devices_describe(knob)).description
        print(contract.identity)
        result = await client.actions_invoke(knob, 'turn',
            {'knob': 'stage_x_knob', 'revolutions': 0.025},
            operation_key=uuid4().hex, wait_ms=5000)
        op = result.operation
        if not op.settled:
            op = (await client.operations_wait(op.operation_id, 10000)).operation
        print(op.state, op.effect, op.operation_id)

asyncio.run(one_jog('/tmp/triact-device/bench.json'))
```

The camera server supplies `snap`, `set_objective` and fresh properties `xy_position`, `z_position` and `objective_magnification`. Direct SDK clients should use the advertised action bounds and apply the appropriate workspace limits. Knob turns are reported by the actuator. The position readings come from SimLab encoders downstream of the knobs. The ring center, sharpness and spatial scale come from the camera pixels.

## Calibration and manual changes

By default each job uses the `calibrations/` directory beside its run directory. Set `--calibration-dir` to share a particular profile across tools. The fingerprint covers the scope and actuator identities, their BHMS action and property contracts, camera and mount revisions, and reference identity. A fresh stage registration probes X and Y independently. A stored registration must predict a new two-knob image displacement before it can guide centering. The job focuses anew and checks the current scale against the ruling each time. It compares saved encoder pose only within the same bench boot.

A bridge `jog` or `mark-manual` invalidates the pose and drive mapping for this configuration, preserving the previous optical scale for comparison. To record an uninstrumented adjustment, run the following command with the active calibration directory.

```sh
python -m triAct.console.micrometer control "$manifest" mark-manual --calibration-dir "$memory"
```

An explicit manual invalidation interrupts an active job at its next boundary. Fresh encoder checks also detect an uncommanded position change greater than 1.25 µm or an unexpected objective change. Motion that occurs and reverses completely between reads can escape that check. Cancellation stops new commands at the next boundary. Exposures and events already acquired remain available.

## Embed and verify

`triAct.console.micrometer.run_job(run_dir, emit, *, seed=7, cancel=None, calibration_dir=None, bench_manifest=None)` returns the measurement dictionary. The synchronous `emit(event)` callback receives ordered `status`, `decision`, `move`, `frame` and `measurement` records. Each includes `seq`, `message` and `state`. The caller owns event persistence. A desktop or web host can run the job in a worker thread and provide a cancellation predicate. The acquisition core runs entirely locally.

```sh
python -m unittest -v triAct.console.test_micrometer
```

The tests reproduce the reported measurements from raw camera pixels and exercise seeded repeatability, focus ranking, calibration reuse, manual invalidation, cancellation and independent BHMS clients. The prepared survey holds illumination at its nominal settings while driving two stage knobs, fine focus and the virtual 10×/20× turret. Other controls are available for independent use in the stand profile below.

## Reviewed nine-pod stand profile

Each move identifies its installed controller in `operation.pod_axis`. These limits describe the geometric reference simulation. The assumed lamp response, aperture travel, condenser datum, beam selection and camera exposure require characterization on a physical installation.

| Pod | Stand control and BHMS action | Simulated travel and effect |
| --- | --- | --- |
| AX01 | Fine focus on `knob-1/turn` with `focus_fine` | 100 µm per revolution. Shared axial working interval 5–85 µm. |
| AX02 | Coarse focus on `knob-1/turn` with `focus_coarse` | 1,000 µm per revolution. Same axial interval and camera focus plane as AX01. |
| AX03 | Stage X on `knob-1/turn` with `stage_x_knob` | 500 µm per revolution. X 800–1,250 µm in the simulated slide coordinate system. |
| AX04 | Stage Y on `knob-1/turn` with `stage_y_knob` | 500 µm per revolution. Y 800–1,250 µm. One knob command is bounded to 0.75 revolution on AX01–04. |
| AX05 | Nosepiece mapped to the existing `microscope-1/set_objective` action | Two usable reference detents, index 1 = 10× and index 2 = 20×. Changes true optics sampling and focal sensitivity. |
| AX06 | Lamp dimmer on `stand-optics-1/set_brightness_pct` | 0–100%, nominal 60%. Scales the incident signal linearly. Zero gives the sensor pedestal and noise. |
| AX07 | Condenser iris on `stand-optics-1/set_iris_pct` | 20–100% lever travel, nominal 70%. Smaller settings reduce throughput and soften edges. Above nominal the model increases stray light. |
| AX08 | Photo-port selector on `stand-optics-1/set_beam_path` | Two detents, `camera` (nominal) and `ocular`. In the ocular position the camera still delivers fresh dark frames. |
| AX09 | Condenser-height control on the loader auxiliary channel, `stand-optics-1/set_condenser_mm` | −2 to +2 mm about nominal 0 mm. Departing nominal reduces transmitted signal and softens spatial contrast. |

The four stand-optics actions use the argument `value`. Their `optical_state` property reports simulated settled positions and a change counter. Brightness is independent of exposure time. The stand model modifies the transmitted field before optical sampling, camera noise, saturation and storage. For this synthetic model, iris throughput varies with normalized opening raised to 1.25, and condenser transmission varies with `exp(−0.20 × height²)` for height in millimetres. A Gaussian source-plane blur and a uniform stray-light term model loss of spatial contrast. The nominal optical field passes unchanged to the existing 12-bit camera model. The exact transfer functions and software travel limits are assumptions for this reviewed installation. [Reviewed control geometries](../design/controls.md)

Use the existing served-bench manifest for direct control. Each camera snapshot has its own ID and raw intensity array.

```sh
python -m triAct.console.micrometer control "$manifest" optic brightness_pct 40
python -m triAct.console.micrometer control "$manifest" optic iris_pct 65
python -m triAct.console.micrometer control "$manifest" optic condenser_mm -0.25
python -m triAct.console.micrometer control "$manifest" optic beam_path camera
python -m triAct.console.micrometer control "$manifest" read
python -m triAct.console.micrometer control "$manifest" snap
```

The exposure trial starts a separate gauge bench, establishes a focused reference from pixels, and sets up a dim field and an ocular-only detent. It checks the blocked camera’s intensity, opens the camera path, and uses the observed median to choose subsequent lamp settings. It verifies the final ruling pitch, ring spacing and retained mark contrast. Each PNG and raw frame is saved alongside `events.jsonl` and `exposure.json`.

```sh
python -m triAct.console.exposure /tmp/triact-sessions/exposure --seed 7
python -m unittest -v triAct.console.test_stand_optics
```

At seed 7, the blocked frame had a 200-count median. The recovered field measured 804, 1,409 and 2,450 counts against a 2,450 ± 75 count target. Etched-feature Michelson contrast changed from 0.4689 to 0.4677, while ring spacing remained 49 pixels. Each normal capture reports `median_counts` and `saturated_fraction`. The acquisition binds calibration to the current optical settings. Unexpected revisions interrupt an active survey even if the controls return to their starting settings before the next observation.

## Load, survey and return a dry gauge

The cassette task starts with six 75 × 25 × 1 mm simulated slides at a 7.5 mm pitch. In the geometric replay described below, the registered gauge occupies slot 04. In the console’s Gemko cassette mode, select any slot from 01 through 06. The fixture puts the known gauge at that location before starting and retains five uniquely identified neighbouring slides. The native loader checks a hash-bound fully loaded index and transfer study before motion. During the run it senses lift position, brake, jaw and stage states. [Six-slot geometry and parked index sweep](../design/magazine-travel/review/six-slot-travel.json)

```sh
python -m triAct.console.cassette run /tmp/triact-sessions/cassette --seed 7
```

The task acquires a camera exposure of the empty stage, loads the gauge, runs the full 10×/20× image-guided survey, parks the microscope, returns the gauge, and checks the empty stage again. Both empty-stage checks use raw pixel counts. The final measurement retains the focused image and links both empty-stage exposures. An incomplete round trip keeps its available images and transfer checkpoint. The result is published after the original inventory and empty field are restored.

The third BHMS device, `loader-1`, exposes a simulated `transfer_state` property and an `advance` action. Each action advances toward one keyed checkpoint and requires the expected cursor, slide identity, slot and direction. A duplicate request with the same BHMS operation key retrieves its existing outcome. A stale cursor, mismatched source, occupied destination, moving optics or unparked microscope inhibits motion. Stage, focus, turret and exposure commands are interlocked while the carriage occupies the transfer route.

```sh
python -m triAct.console.cassette serve /tmp/triact-cassette --seed 7
# In another terminal, run the job against this bench.
python -m triAct.console.cassette state /tmp/triact-cassette/bench.json
python -m triAct.console.cassette run /tmp/triact-sessions/attached-cassette --bench-manifest /tmp/triact-cassette/bench.json
```

For independent operation, `python -m triAct.console.cassette advance MANIFEST load TICK` performs one checkpoint using the integer returned by `state`. At the stage park use `return` for the return trip. The simulated optical transfer datum is (1024, 1024) µm at 20 µm focus and 10×. Absolute hardware registration of this datum to the CAD stage remains a bench task.

The saved path uses the stage datum (0, −32, 156) mm, the retracted X carriage at −174 mm, and the slot datum (−80, −144, 156) mm. Y moves only with X retracted. At slot pickup the comb lifts 3.75 mm and the jaws close. At the stage the retainer seats before the jaws open by 2 mm per side. The gauge changes simulated owner at each handoff. The camera renders the slide on the shared world ledger. The fixed cassette index, passive slide labels, successful grip, synchronized motion, framewise holds and ideal retention are assumptions. The rigid CAD review and simulation do not establish grip force, glass flexure, real sensor identification or retention during a physical power loss.

A BHMS cancellation holds the last committed animation frame. The loader writes each frame and its single-owner inventory atomically to `loader-state.json`. On a live bench, read its actual cursor and use a new operation key to continue from that state. After stopping a bench, a separate simulated session can restore the snapshot with the same seed.

```sh
python -m triAct.console.cassette serve /tmp/triact-cassette-resumed --seed 7 --resume-state /tmp/triact-cassette/loader-state.json
```

Restoration checks the saved design digest, geometry, slide identities and occupancy. It reconstructs the loader and places the optical instruments at their standard transfer datum. Camera counters, optical pose, acquisition progress and physical power-loss behaviour are outside this loader checkpoint. Ordinary tests cover end-to-end operation and interruption. To also compare the carriage, jaws, cam, comb and glass against the saved Blender animation at every traversed frame, specify a Blender 4.5 executable.

```sh
TRIACT_BLENDER=/path/to/blender python -m unittest -v triAct.console.test_cassette
```

## Connect a generic MCP agent to the console

The optional stdio adapter lets an image-capable MCP client choose its own moves and inspect the resulting camera exposures. Start the local console with the same Python environment as the simulation. Install the official MCP Python SDK into the environment that runs the adapter.

```sh
python -m pip install 'mcp==1.26.0'
python -m triAct.console --empty
```

If the environment was created with `uv venv`, install the optional package with `uv pip install --python .venv-triact/bin/python 'mcp==1.26.0'`. Register the following stdio command in your MCP client. Replace the interpreter and script paths with their absolute paths on the console machine. The adapter can start in any working directory.

```json
{
  "mcpServers": {
    "triact": {
      "command": "/absolute/path/to/.venv-triact/bin/python",
      "args": [
        "/absolute/path/to/hms/triAct/console/agent_stdio.py",
        "--url", "http://127.0.0.1:8765"
      ]
    }
  }
}
```

Use `open_session` with a short public goal and an optional seed. Open the returned viewer link to follow the same actions and camera frames. `read_pose` returns the current instrument state. `jog` turns one knob. `set_objective` selects among the installed dry lenses. The reference profile has 10× and 20×. The simulated Gemko has 4×, 10× and 40×. `set_optic` positions the lamp, iris, condenser height or beam selector. `capture` returns a native MCP PNG image and structured metadata with the frame path, pixel hash and BHMS operation. `finish_session` saves the agent’s summary. `stop_session` requests cancellation at the next command boundary.

Supply a stable `key` and a short observation or purpose for each instrument command. After a lost reply, repeat the identical key and arguments. The console can return the same exposure or move result. A second stdio process can call `list_sessions` and continue using the same run ID while the console remains active. If the operator stops the run in the browser, the agent can read its terminal state in the list. This adapter sends one HTTP request per command and the local console owns the session. An external model’s reasoning and choice of actions depend on that client.

An example task for an attached agent is *At 10×, acquire three focus planes around the starting position. Compare their sharpness, return to the best sampled encoder position, capture it, and summarize the observations.* The agent chooses its own bounded commands. Prepared surveys and direct BHMS operation remain available without installing MCP.

```sh
python -m unittest -v triAct.console.test_agent_stdio
```

## Operate a loaded cassette from an agent

Set `stand="gemko", cassette=True` on `open_session` to start with six registered slides and a clear stage. Read the returned run ID and use it for each command. `read_inventory` gives the current `loader.tick`, six one-based shelf positions, stage and gripper occupancy, and each slide’s registered home. The simulated default inventory puts the etched gauge in slot 04 and individually identified blank controls in the other slots.

Call `transfer_slide` with `direction="load"`, the observed slide ID, its `slot_number`, and the fresh `expected_tick`. The console parks the optics, runs the loader firmware and compares the result with a fresh inventory read. Each controller phase and material handoff appears in the browser. After imaging, call the same tool with `direction="return"`, its original slot and the latest tick. A new run starts a new simulated inventory. A reconnected client can continue the same run with its current inventory. [Native loader and custody model](rack_cassette.py)

Use `remember_observation` to keep an observation for the next agent session. Supply a topic, a note and one to eight completed command keys from this run. Each stored entry includes its source run and event numbers, plus frame hashes or instrument operation IDs when available. `recall_observations` returns up to 20 entries in descending time order. Simulation records are scoped to their instrument fingerprint and calibration generation. Installed records are scoped to the camera ID, serial, fitted axis registrations and optional fit revision. These notes record the agent’s interpretation. Motor travel limits come from the local commissioning records.

## Connect an installed instrument

A fitted downstream reader can independently gate AX07 iris and AX08 beam selection as well as specimen exposures. The installed registration binds each physical mount, drive and acquisition source. [Distal reader setup, phase enrolment and evidence](INSTALLED-DISTAL.md)

Start the hub service with a measured commissioning profile for every fitted pod, then start the ToupTek camera service pinned to its serial number. Run the console on the same host as the camera output directory. [Carrier service and commissioning](../firmware/hub/README.md) · [Physical camera service](../camera/README.md)

The console reads a local JSON instrument profile. The example below shows the fields for a single fitted focus pod. Use values from the actual instrument for the placeholders. Add the other installed axes under their AX numbers. The profile can use relative paths for the hub’s ports file and the camera output directory. `camera_endpoint` is the BHMS address of the camera service.

```json
{
  "format": 1,
  "name": "Gemko Labwell",
  "fit_revision": "stand-and-adapter-registration",
  "ports": "hub-sockets/ports.json",
  "camera_endpoint": "unix:/absolute/path/to/camera.sock",
  "camera_output": "camera-data",
  "camera_id": "ID_FROM_CAMERA_LIST",
  "camera_serial": "SERIAL_FROM_CAMERA",
  "axes": {
    "AX01": {"uid": "UID_FROM_HUB_INSPECT", "boot": 1}
  }
}
```

Add a signed `pulses_per_turn` to an axis when its fitted direction and ratio have been measured. On the turret, lamp, iris, beam selector and condenser, optional `settings` maps witnessed setting labels to integer pulse coordinates. Record magnification as a string such as `"10"`, and a beam position as `"camera"` or `"ocular"`. The service accepts travel within the commissioned pulse range. A pulse coordinate describes spindle travel. XY stage position, focal height, light output and optical engagement require independent calibration or observations on the fitted stand.

```sh
python -m triAct.console --instrument /absolute/path/to/instrument.json
```

Call `open_session` with `backend="installed"` and a goal. `read_pose` reports commissioned axes, raw output encoder edges, motor voltage and known pulse settings. `drive_pod` accepts a signed microstep count. `jog` uses the fitted turn ratio. `set_objective` and `set_optic` accept registered settings. Each movement takes a BHMS lease and checks a fresh spindle reading and the released motor voltage. An interrupted relative move has an uncertain result until the instrument supplies evidence.

When the carrier service exposes `triact-loader`, add a `loader` object to the console instrument profile. Supply the same `cassette_id` and `registration_id` as the hub service’s loader profile. Optionally supply `park` as an ordered list of objects with an `axis` and an integer absolute pulse `position`, measured on the installed stand. The optical park is accepted only when the independent stage-clearance input agrees. A configured loader also guards spindle motion through its observed carriage, jaw and retainer states.

Open the installed agent session with `cassette=True` to use `read_inventory` and `transfer_slide`. On this backend, the tool’s `expected_tick` is the journal revision returned by the last inventory. Sensors observe occupied or empty stations, grip and position. Slide identity comes from the commissioned cassette registration and its custody journal. After initial registration and physical arming, healthy consecutive transfers can withdraw motor power and resume without a new key edge. A changed custody witness, broken chain, stop or restart invalidates that continuity. The browser records the firmware’s live phase, output and sensors and the terminal landing receipt. [Installed loader endpoint](../loader/endpoint.py) · [Loader wiring and registration](../loader/README.md)

`capture` reads the camera service’s new frame and checks the serial, operation, geometry, byte order and payload hash. The run retains the sensor array and original acquisition metadata. The browser displays a linearly scaled monochrome preview, including the raw mosaic for Bayer sensors. The console labels a profile with `test_fixture=true` as an interface test and requires its gateway to report simulated encoder evidence. The integration test exercises this path with nine serial pods and the camera SDK test double. [Installed adapter](installed.py) · [Integration test](test_installed.py)


### Register focus on the installed stand

The optical flag, mechanical park switch and two hard-limit contacts observe different things. During setup the reader records light and dark optical levels on the fitted mount. A two-direction sweep with an independent position gauge measures the interval in which the park switch remains closed. Normal runs check the switch electrically each time they seek home. Both hard-limit contacts remain in the motor-power circuit. [Reader connection](../firmware/focus-sensor/README.md) · [Park cam and switch adjustment](../design/focus-park/README.md)

Add a `focus_reference` object to the installed profile with `endpoint`, `uid`, `boot`, `scope_id`, `mount_id` and `calibration_id`. Use the reader's actual BHMS socket, 16-hex-digit USB board ID, 16-hex-digit witnessed boot, scope and mount from its fitted calibration, and that calibration's SHA-256. On the same Linux host, `read_focus_reference` returns the measured sequence, electrical health, optical state, normalized shadow and the three ADC exposures. When a park survey is registered, the same read also returns both park contacts and the measured station bounds. A new command key acquires a new sample. Reusing a key returns the original observation.

To enable `home_focus`, add `park_survey` with the survey file's `path` and `sha256`, and `focus_home` with the fields below. The survey records a settled gauge position and contact state over both full-travel traversals, the gauge uncertainty, UID, scope, mount, station, qualification, acquisition date and expiry. Its measured bounds must fit inside the stage's qualified start band. Commission actual stopping, motion and sensor bounds before enabling motion on an instrument. [Commission and export the two sweeps](../design/focus-park/README.md#commissioning-a-measured-park-survey) · [Survey validation](focus_park.py) · [Search logic](focus_home.py)

| Homing fields | Source |
|---|---|
| `axis`, `qualification_id`, `calibration_id`, `park_station_id` | The fitted drive, measured travel qualification, optical calibration and registered park station |
| `stage_sign`, `encoder_sign`, `coarse_pulses`, `fine_pulses` | Measured travel and spindle directions, and approved finite search increments |
| `min_mm_per_pulse`, `max_mm_per_pulse`, `directional_slack_mm`, `stop_allowance_mm` | Independent gauge measurements in both directions, including reversal and release |
| `objective_axis_position` | The registered dry turret detent qualified for clearance throughout the search. Exact-position profiles require this spindle coordinate. An optical-seek profile uses this barrel's nominal coordinate and checks its independently witnessed, committed actual landing. |

With optical seeking commissioned, qualify both directional seating positions and the admitted optical seating band for the full focus stroke. Focus homing and camera autofocus pin the actual spindle pulse and encoder readback throughout the operation. A second position inside the same seek band needs its own independently witnessed landing before either focus procedure will use it. [Focus and turret integration tests](test_focus_turret.py)

The search reserves the installed stand and loader, interrogates the park switch and observes both end loops. Each jog ends with the rail released. The final approach returns an optical observation bound to the two spindle readings and retains the existing gateway pulse coordinates. The console saves the result under `focus.home`. The journal records individual requests and receipts. A power or transport loss with uncertain displacement requires independent recovery.

### Focus a loaded slide from its camera image

Register `camera_focus` as a profile or a list of profiles. Each profile binds a `qualification_id`, `dry_objective`, and a `slide_ids` list to the measured permissible range. Each slide and objective pair must select a single profile. Supply its `coarse_axis_position`, two `xy_window_pulses` intervals, `focus_window_pulses` with five evenly spaced positions, `step_pulses`, `encoder_sign`, `max_mm_per_pulse`, `stop_allowance_mm`, `max_path_mm` and `settle_ms`. The last four values are the qualified stage travel per pulse, allowance after switching off, total search travel and settling delay. The initial fine coordinate must be inside the approved window. [Profile validation and focus metric](camera_focus.py)

With the registered dry slide loaded, objective selected and light directed to the camera, call `autofocus`. The agent receives the five original raw sample frames, a repeat from the opposite direction, a stationary repeat and the bracket around the highest-scoring sampled position. The initial image checks contrast and exposure before the scan. The result is saved under `focus.image`. The browser's focus plot opens the frame behind each sample. A flat field, clipping, exposure change or unconfirmed peak produces an inconclusive result. [Complete installed-interface test](test_installed.py)

### Move between a measured stage waypoint and image focus

For a mounted X/Y reader pair, a dry autofocus profile can use `field_travel` in place of `xy_window_pulses`. Record the following values for the specific slide, objective and focus mounting. The standard five-position focus window, signed encoder, coarse setting, step, stopping and cumulative travel bounds also apply. The profile is included in the installed instrument fingerprint. [Profile and carriage checks](field_focus.py)

| Profile entry under `field_travel` | Commissioning measurement |
|---|---|
| `stage_travel_sha256`, `park_survey_sha256` | Digests of this gateway's XY travel receipt and this stand's two-direction focus-switch survey |
| `park_axis_position` | Commissioned AX01 pulse position outside the five image samples, reached with the independent park switch made and the separate loader clearance input asserted. At every accepted image sample both inputs must be released. |
| `xy_window_mm` | Two physical intervals in mm, one for X and one for Y. Verify dry barrel, cover glass, clip, loader and stage clearance for the **entire** Z path across this rectangle, from both approach directions. |
| `axial_projection_error_mm` | Independently gauge the maximum additional XY error of the carriage camera through the complete Z stroke, including relative mark heights, tilt and flex. This adds to the image uncertainty and registered drift. |
| `stationary_tolerance_mm` | Largest admissible physical XY displacement during the focus operation. The measured displacement plus both reading radii must fit within it. |

Call `park_field_focus` before the first `position_stage` to verify travel clearance. After each waypoint call `autofocus`, then `capture` with that waypoint's command key in `at_stage_key`. Call `park_field_focus` again before moving to the next field. A repeated park at the registered position checks the switch and loader without moving the motor. During focus, both XY drives remain off and engaged. The independent camera photographs the carriage around every focus train and specimen-camera sample. Its measured millimetres remain usable after a manual X/Y handover has invalidated the spindle's commanded absolute coordinate. The released AX01 encoder and its independent optical reader still must be valid. [Bounded autofocus and park operations](camera_focus.py) · [Installed control and fault tests](test_field_focus.py)

The native dry-10× fixture uses a 4 µm per pulse Z drive, a nominal 0.16 mm park-to-image move and a best sampled focus at +40 pulses. Its moving glass changes the emitted focus texture and the projection of the six carriage marks. The park switch and loader clearance trip at distinct axial positions. Each real stand needs its own measured clearance, working distance, travel/settling bounds, optical park crossing, photographic error and reachable focus window. [Physical park assembly](../design/focus-park/README.md) · [Carriage optics and projection limits](../design/stage-datum/README.md)

## Learn how the stage knobs move the image

See [field illumination](#adjust-the-lamp-from-the-camera-image) to bring a dark or clipped image into range before choosing a stage reference.

The nine-drive fixture keeps AX09 logic powered while its motor rail is off. The revised loader-side card implements separate motor and logic inputs. Check both supplies on the installed hardware. The original single-input tile resets the controller when motion power is removed. [Revised KiCad trace](../electronics/sim/installed-split-power.json) · [Original KiCad trace](../electronics/sim/installed-power.json)

On the configured instrument, an external agent can measure a local X/Y map for a loaded dry slide. Select the objective and camera path, bring a recognizable two-dimensional pattern into focus and keep the exposure fixed. Choose small probes inside the fitted XY travel limits. The camera should see the pattern shift by at least five native pixels for each individual knob. A plain field or a repeating ruling alone can give several equally good matches.

1. Call `capture_stage_reference` at the starting pose. Drive AX03, capture the X probe, return AX03 and capture the first return. Drive AX04, capture the Y probe, return AX04 and capture the second return. For the sixth exposure, move both knobs to a different pose inside the sampled rectangle. Each exposure reserves the fitted stand, loader and camera and checks the spindle readings and slide custody on both sides of acquisition.
2. Call `calibrate_stage` with the six exposure keys in that order. It compares hash-verified raw pixels in both directions, checks both returns and predicts the sixth exposure from the two individual probes. The receipt saves the two-by-two matrix in native image pixels per signed spindle pulse, the observed rectangle, the residuals and links to the source exposures. The console shows the X, Y and combined check images. The agent can recall the result under `stage.registration`.
3. To use that calibration, take two new reference exposures spanning a measurable move of both knobs inside its rectangle. Call `plan_stage_shift` with their keys, the calibration's run and command key, and the desired shift of a feature in the last exposure. Positive X moves the feature to the right and positive Y toward later stored image rows. The tool compares the fresh image displacement with the saved map and returns signed AX03 and AX04 pulse counts. The agent chooses whether to issue those moves.
4. Take a final reference exposure and call `verify_stage_shift` with its key and the plan key. The result compares the actually observed feature displacement with the request, reports the pixel error and links both original exposures. The current acceptance bound is 1.5 native pixels. A new session can use the saved map if its instrument, camera stream, slide and optical settings match and its own two-axis check passes.

The rectangle and pixel error describe this local image registration. Measuring a distance in micrometres also requires a traceable optical scale. Reloading a slide can move its features to different pixel coordinates, so choose the target from the new camera image. [Stage registration and matching](stage_registration.py) · [Installed controller and camera exercise](test_installed.py)

For stage destinations in millimetres, `read_stage_workspace` returns the installed instrument's registered travel limits. An external client can use `position_stage`, `autofocus`, `capture`, `park_field_focus` and `inspect_metric_field` to compare several positions and verify a return from the original images. The cassette path additionally checks the dock, loads a named shelf and returns the glass. [Run the field survey](FIELD-SURVEY.md)

## Tune the iris and condenser on a registered field

Use the MCP tool `tune_field_optics` with an installed cassette session. It compares the qualified pairs of iris and condenser settings, checks whether both controls affect the image, and returns to the selected pair for two fresh exposures. The operator view gives access to the camera frames for each setting. The camera score describes the loaded target and field at the selected dry objective. Pupil fill and field-stop alignment require observations of their own conjugate planes. [Instrument profile and fixture evidence](FIELD-OPTICS.md) · [Leica illumination alignment guide](https://downloads.leica-microsystems.com/DM2000/Brochure%20or%20Flyer/Leica_DM1000-3000_Koehler-Flyer_en.pdf)

## Choose a specimen camera exposure

Use `read_pose` in an installed session to read `camera_exposure_limits` in microseconds. Then call `capture_at_exposure(run_id, key, reason, exposure_us)`. The result includes the actual integration time on the retained frame, the selected camera and barrel identity, the original sensor array, and observations before changing the exposure and after restoring the fixed setting. The sensor may quantize a requested time. The browser shows the actual time on the selected frame. Keep the command key when reconnecting.

For a loaded slide, pass the same optional `exposure_us` to `capture_stage_reference` to retain its cassette custody, optical setting and all nine spindle readings with the image. The console checks the stationary stage before and after the full exposure change and restoration.

In the native SDK fixture, requesting 3,011 and 7,021 µs produced exposures of 3,008 and 7,016 µs. One acquired frame was published per request. A subsequent ordinary capture reported the original 10,000 µs. Camera-side per-frame exposure reporting is required to verify a temporary setting. [Camera acquisition and failure handling](../camera/README.md) · [Sample timings and image statistics](review/camera-exposure.json)

## Measure a marked calibration slide

Use `measure_gauge` after an optical UID read in the same custody revision. It returns the ring spacing in the direction of the ruling, its modeled standard uncertainty and three linked native frames. An external client can search two slides, try different dry lenses, compare their spacings and return both glasses. [Commissioning, CLI and evidence](GAUGE-EXPERIMENT.md)

## Inspect the fitted Gemko optical mechanisms

For the native Gemko fixture, a requested iris or beam path uses calibrated spindle steps and an independent downstream reading. The activity feed shows the requested and achieved iris setting, observed port, or condenser target and observed height. Each height reading carries its own device, epoch and sequence. An unseated path prevents an exposure. A failed setting invalidates that axis reference and removes motion power. A run can compare the recorded field at 0 mm, −2 mm and +2 mm condenser height with the iris and lamp fixed. The installed instrument uses its own measured conversion and optical witnesses. [Worked native run, raw images and a matching Blender timeline](../design/remote-linkage/README.md)

## Verify the camera and ocular settings

For the Gemko simulation with mechanical play, open a firmware agent session with `"stand": "gemko"` and `"beam_reference": true`. Call `set_optic` to choose the port. Each pulse finishes with a fresh observation of the selector rod. The registered fixture retains directional arrivals across sessions. [Optical registration, motor bounds and public run](BEAM-REFERENCE.md)

Use `verify_beam_path` on a registered target. It measures the remaining camera signal at the ocular detent and checks the recovered field after returning to the camera detent. [Beam selector registration](BEAM-PATH.md)

## Adjust the lamp from the camera image

Use `adjust_illumination` in an installed cassette session after selecting a dry objective, directing the beam to the camera and loading the slide. Supply `target_fraction` and `tolerance_fraction` in units of native sensor range. For example, 0.68 and 0.025 request a median from 65.5% through 70.5%. The camera retains its fixed exposure and gain. The tool chooses how far to turn AX06 from the images it receives.

The installed profile needs an `illumination` object with `qualification_id`, `min_pct`, `max_pct` and `settle_ms`. Qualify the usable dial interval and lamp settling time on the fitted stand. Register both endpoints, plus any measured intermediate marks, as numerical percentage labels in AX06 `settings`. Their spindle coordinates may increase or decrease with brightness. The tool can command the intervening motor pulses. A displayed percentage between marks is an interpolation of the physical dial markings.

The result includes the original exposure at every step, the spindle and released-rail receipts, the median of a centered raw region, the 10th and 90th percentiles, and the highest near-saturation fraction in any Bayer phase. Two fresh frames at the final position must meet the target and agree within tolerance. A result with more than 1% near-saturated photosites in any phase cannot confirm the setting. A target outside the qualified optical range yields an inconclusive result and the final dial reading. The most recent confirmed field remains available under `illumination.field`. These readings describe the light recorded by the camera on that slide and field. [Native optical feedback](illumination.py) · [Installed MCP exercise](test_installed.py)

## Read a loaded slide's physical identity

On a stand fitted with a label station, add `"slide_identity": {"endpoint": "unix:/run/triact/slide-identity.sock", "profile": "label-station.json"}` to the installed instrument profile. Put the label station on the same host as the console and give its camera a separate SDK ID, serial, endpoint and frame store. The instrument and label profiles must agree on the cassette, registration and pose of AX01 through AX05. [Camera, label and park qualification](../loader/identity/README.md)

Open an installed cassette session, transfer the glass using its positional shelf alias and leave it in the qualified stage pose. Call `read_slide_identity` with the run ID, reason and a new key. Its `slide_uid` is the optical mark, and `slot_alias` names the shelf's registered contents. The trace links both label exposures. The MCP response includes a PNG, and `slide.identity` memory retains the UID, registration, custody revision and original exposure references. A new read after a subsequent transfer provides current evidence; a replay of an earlier key returns its historical observation. An unreadable label leaves the loader in place. [Installed observer exercise](test_slide_identity.py) · [Captured six-slot camera evidence](../loader/identity/review/native-check.json)

### Find and load by optical mark

Open an installed cassette session on a stand with the independent label reader. Begin at its qualified parked pose with the stage empty and all enrolled slides returned. Specify the eight-character UID printed on the requested glass. For example, an external agent can call the following MCP tool.

```json
{"name":"find_and_load_slide","arguments":{"run_id":"<open-run-id>","key":"find-reference-01","reason":"Load the etched reference for imaging.","slide_uid":"V3A7K21Q"}}
```

A previous reading may determine the first shelf. The station loads each candidate and decodes two fresh exposures. If the mark differs, it returns that slide to the same indexed shelf before trying another. A match stays seated. The result includes the matching source shelf, positional alias, observed UID, camera sources and terminal custody revision. A complete unsuccessful search returns `not_found` after inspecting every occupied enrolled shelf once, with the stage empty. The maximum for six occupied shelves is twelve transfers and twelve accepted exposures. The search stops at the first uniquely decoded match and cannot establish uniqueness among unvisited shelves. Issue unique marks when enrolling glass.

Use the same key and arguments after a connection interruption. A replay describes the original terminal revision, even if the glass has since been returned. To check the glass currently seated, call `read_slide_identity` with a fresh key. A refused image, changed custody, duplicated observed mark or uncertain transfer ends the search without an automatic return. Inspect the stage, shelf ownership and pending journal before independent reconciliation. Named shelf transfers and direct label reads remain available. [Physical reader and custody guide](../loader/identity/README.md) · [External MCP exercise](test_slide_selection.py)

## Installed objective identity

Register the fitted dry barrels with the independent objective reader before an installed AX05 move or microscope-camera exposure. On a physically surveyed stand, configure `axes.AX05.seek_radius_pulses` and run the objective registration command with `--autonomous --activate`. An agent can then call `set_objective` to search the bounded approach, verify the seated lens and retain its measured rotor position for future approaches from that direction. The 20-pulse band in the linked fixture belongs only to that modeled stand. The same MCP controls return the physical seat observations, and each accepted frame retains both raw optical challenges. [Commissioning, recovery and capture records](OBJECTIVE-READER.md)
