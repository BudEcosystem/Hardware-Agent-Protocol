# TriAct instrument console

An agent can request fields in millimetres, compare duplicate exposures and revisit the strongest dark mark. A compiled dry-glass fixture completed this sequence from shelf to shelf after a simulated handwheel release. Each row in the console opens its original specimen exposures. [Operate or replay the field survey](FIELD-SURVEY.md)

An external agent can survey the occupied cassette, read each glass label and use reversible stage motion to distinguish moving glass marks from image-fixed spots. The console retains the original sensor counts, source frames and labeled findings. [Operate the inspection](SPOT-INSPECTION.md) · [Measured field shift](review/spot-inspection/field-motion.png)

The console runs a prepared stage-micrometer survey on the BHMS microscope and knob-actuator twins. It shows each requested move, the agent's stated reason, the camera exposure and the measured pose. The built-in survey uses a deterministic reference agent. An external agent can choose its own sequence, receive camera images over MCP and stream its actions into the same console. Other programs can also operate a separately served bench through the command-line client or BHMS. [Independent operation and controls](OPERATING.md)

![Completed stage micrometer survey with its source frame and activity](preview.png)

On the installed-control fixture, the timeline updates during each move and a thumbnail opens the original camera view of a fitted iris or selector. The agent can retain images and positions across sessions and independently relocate a marked slide after a manual shift. [Live iris movement](../design/distal-reader/review/installed/Live-movement.png) · [Inspect a control after manual use](INSTALLED-DISTAL.md#manual-wheel-use-and-read-only-inspection) · [Recover a marked stage field](STAGE-RECOVERY.md)

An external MCP client compares two physically identified gauge slides, changes dry objectives when the field is too narrow, and saves the ring measurements before returning both slides. [Run the two-slide experiment](GAUGE-EXPERIMENT.md)

Agents can also tune the installed iris and condenser together from repeated native exposures of a registered ruled field. Select a row in the comparison to view either source exposure. The native-controller fixture confirmed its best setting on a second approach and stopped when the target shifted. [Run the optical comparison](FIELD-OPTICS.md) · [Before and after](review/field-optics/optical-response.png) · [Console comparison](review/field-optics/console-comparison.png)

The fitted iris and camera selector can report the positions of the microscope's own moving controls. In a simulated run, the agent opened the iris, directed the beam to the eyepieces and restored the camera view. A disconnected selector subsequently inhibited capture. [Commissioning and hardware requirements](INSTALLED-DISTAL.md) · [Agent console during the run](../design/distal-reader/review/installed/Agent-console.png) · [Released motions and four specimen exposures](../design/distal-reader/review/installed/Installed-run.json)

If a slide has moved while the motor counts stayed fixed, the agent can locate a qualified unique mark in a fresh stationary exposure. On the marked-slide fixture it reused the stored calibration after separately checking X and Y, then verified the final position in a new image. [Operating bounds, original images and trace](STAGE-RECOVERY.md)

With a fitted clutch reader, an agent can follow a handwheel through release and return. After a stage move is interrupted it can recover the command record and locate the marked field from two fresh images while the motor stays inhibited. [Handwheel operation, agent client and replay](HANDWHEEL.md)

## Launch

Use Python 3.11 or newer on Linux. Start from the root of the HMS checkout.

```sh
python3 -m venv triAct/console/.venv
triAct/console/.venv/bin/python -m pip install -e ./sdk/python 'mujoco==4.0.1' numpy pillow
triAct/console/.venv/bin/python -m triAct.console
```

The Gemko turret fixture uses the drawn 32.4 mm and 10.6 mm pitch radii to convert a quarter-turn to 324 motor pulses. A native checkout drove 10× → 4× → 40× → 10×, blocked exposures during all three moves, and withheld a lens-change confirmation after a modeled cuff slip. The separate overload case tripped the spindle following error and cut power. The drawing-based reversal allowance places 13 motor-equivalent pulses of play between rotor and spindle encoder and six between spindle and knob. Starting with centered flanks, 324 commanded pulses moved the spindle by 317 pulse equivalents (72 measured encoder edges) and the knob by 314. The gateway rejected the spindle endpoint and cut the motor rail. With cup play alone the spindle reached 324 pulse equivalents (73 edges) and the knob reached 321, so the independent detent check withheld lens confirmation. These fixed-pulse tests preserve a comparison for optical indexing. The fixture includes the spring torque from the revised cam geometry and explicit assumptions for stand drag, grip and motor running torque. Reproduce it with `python -m triAct.console.drive_checkout /tmp/turret-check.json`. [Load and optical readbacks](review/drive-load/checkout.json) · [Spring torque by position](../design/drive-load/review/cam-torque.csv)

With a surveyed dry travel band, the regular Gemko objective command now watches the independent reader after each released movement and saves where a lens seated from each direction. In the original 13/6-pulse backlash fixture the first tour took 44 released movements. Repeating it took eight. A slipping cup kept the original lens under the reader and the command failed before capture. The installed fixture also powered up on an unverified barrel, registered all three dry lenses autonomously and bracketed an accepted frame with two optical readings. The **Objective indexing** entries expose the moves and sensor observations while the agent is working. [Native comparison](review/drive-load/turret-seek.json) · [Installed commissioning and capture](OBJECTIVE-READER.md)

Open [the local instrument console](http://127.0.0.1:8765). An empty data directory starts one reference survey with seed 7. **New survey** generates a new target position, separation and focal depth using the seed recorded in Run history. The browser assets, simulation and measurement run locally.

Choose **Gemko · dry objectives** for the nine-pod survey on the documented dry lens set. The agent records a 4× overview, registers X/Y at 10× and tries to measure the rings at 40×. If both rings and the ruling cannot fit the narrow field, the agent returns to 10× and records the reason. Choosing a **Gemko cassette** slot (01–06) adds retrieval and return through the compiled loader controller on the hub's EXT port. Empty-stage exposures must retain illumination and show a uniform field. The gripper and stage contacts independently confirm custody. **Stage** runs the existing 10×/20× preloaded reference. All three modes use the same page layout.

The firmware surveys need Make and a C11 compiler. One USB pseudo-terminal connects the gateway to the compiled carrier. Its eight stand links and separate loader link drive nine native pod instances. Open any move in the activity list to inspect the requested pulse count, spindle readback and measured motor voltage after release. [Drive the rack directly](OPERATING.md#drive-all-nine-pods-in-simulation)

An external agent can compare multiple registered slides in one cassette session, retain an observation with links to its source exposures and retrieve it in a later session. The installed interface connects the same console to commissioned BHMS spindles, the registered slide loader, an independent focus reader and a ToupTek camera. The agent can locate the optical home flag, run a five-position image-focus scan and inspect the source frame behind each point of the live focus plot. [Cassette tools and evidence memory](OPERATING.md#operate-a-loaded-cassette-from-an-agent) · [Installed setup](OPERATING.md#connect-an-installed-instrument)

The native Gemko fixture couples the iris, selector and condenser movement to the simulated camera. Eight stored raw exposures follow the same motion as the fitted Blender workstation. The console's instrument photograph uses that assembled model. [Optical exercise and physical fittings](../design/remote-linkage/README.md) · [Public MCP run in the console](../design/remote-linkage/review/Agent-console.png)

Agents can select the separately commissioned Gemko AX08 fixture with `beam_reference=true` in a native firmware session. Its six-pulse reversal requires a fresh, independent distal port observation after every released single-pulse move. Four raw exposures verify the camera/ocular/camera return. [Profile, operating bounds and public receipts](BEAM-REFERENCE.md)

## Inspect a run

- Select a thumbnail to see that frame and its recorded encoder pose. **Jump to latest** resumes following the acquisition. The final measurement frame has a scale bar and a switchable dimension overlay. **Sensor data** downloads the selected original NumPy array. The browser displays an 8-bit preview of the 12-bit sensor data.
- Open **Evidence** in the activity list for the BHMS operation ID, arguments or observations. **View frame** opens the associated exposure. **Download trace** exports the full event stream as JSON Lines.
- **Stop run** requests a stop at the next command boundary. A completed measurement remains available in Run history. A process interruption marks unfinished runs as interrupted when the same data directory next opens. Camera frames and events already saved remain available.
- For cassette surveys the activity panel shows the current slide location. **View measured frame** opens the calibrated 20× observation after the slide returns and the camera shows the empty stage.
- State lives in `$XDG_STATE_HOME/triact`, defaulting to `~/.local/state/triact`. Each run has a directory and shares a revisioned calibration store with later runs. Use `--data DIR` for another bench, `--empty` to start without the example, `--pace 0` to remove the display delay or `--port PORT` to choose the local port. One console owns a data directory at a time.

## Local API

| Request | Response or effect |
|---|---|
| `POST /api/runs` with `{"seed":7}` | Starts a reproducible survey. The active run is returned with HTTP 409 if a survey is already running. |
| `POST /api/runs` with `{"source":"cassette","seed":7}` | Runs the slot-04 load, measure and return job. |
| `POST /api/runs` with `{"source":"gemko","seed":7}` | Runs the 4×/10×/40× dry-stand firmware survey. |
| `POST /api/runs` with `{"source":"rack-cassette","slot_number":6,"seed":7}` | Loads the selected slot, surveys the gauge, returns it to that slot and verifies an illuminated clear stage. The default slot is 04. |
| `POST /api/runs` with `{"source":"rack","seed":7}` | Runs the nine-pod firmware survey on a preloaded simulated reference. |
| `POST /api/runs` with `{"source":"agent","goal":"Inspect the ruling","seed":7}` | Opens a session in which an external agent supplies each action. View it at `/#run/{id}`. |
| `POST /api/runs/{id}/command` | Send a stable `key`, an `action`, its arguments, and a short observable `reason`. Commands include read, capture, jog, objective, optic, inventory, transfer, remember, recall and finish. Installed sessions also accept signed pod pulses through drive. A repeated identical key returns the recorded reply during the same controller session. |
| `GET /api/runs/{id}/agent-result` | Returns the external agent's submitted summary, last frame and final pose after it finishes. |
| `GET /api/runs` | Lists run IDs, seeds, start and end times, and statuses. |
| `GET /api/runs/{id}/events?after=12&wait=10` | Returns events after sequence 12, the current run record and event count. Wait time is in seconds. |
| `GET /api/runs/{id}/image/{frame}` | Returns a preview PNG. Use the event's relative `frame` path, including `frames/`. |
| `GET /api/runs/{id}/{raw_frame}` | Returns the saved 12-bit sensor array in its NumPy container. Use the event's `raw_frame` path, including `raw/`. The event's SHA-256 covers the array's pixel bytes. |
| `GET /api/runs/{id}/measurement` | Returns the saved result, including ring centres, reference pitch, replicates, uncertainty model and calibration fingerprint. |
| `GET /api/runs/{id}/trace` | Downloads the event log in acquisition order. |
| `POST /api/runs/{id}/stop` with `{}` | Requests cooperative stop. Poll events for the final status. |

Send POST bodies as `application/json`. The console binds to the loopback interface. The optional stdio MCP adapter forwards agent-selected actions to this API and returns the same PNG exposed to the browser. A separate BHMS bench exposes device-level controls directly. [BHMS microbench operating guide](OPERATING.md)

## Recheck

From the repository root, the following command exercises acquisition through the HTTP entry point, sequential events, saved measurements, native frame downloads, cancellation, interruption and replay.

```sh
triAct/console/.venv/bin/python -m unittest -v triAct.console.test_console triAct.console.test_rack_survey triAct.console.test_rack_cassette
```
