# Installed AX07 and AX08 optical feedback

An installed console can use a separately served reader to observe the **factory iris lever in degrees** and the **beam selector in millimetres**. The ordinary agent tools remain `set_optic`, `read_pose` and `capture`. Each pulse releases the motor and obtains a new downstream measurement. The ToupTek specimen camera separately acquires the requested exposure. [Installed control implementation](installed_distal.py) · [Sensor service](../distal_reader/endpoint.py)

## Register a fitted instrument

Add a `distal_reader` block to the installed instrument JSON. Supply the reader’s local BHMS endpoint, a writable persistent sample directory used by its acquisition service, the path to the operator's immutable registration, and the SHA-256 of that exact file. Paths can be relative to the instrument JSON. The default service device ID is `distal-reader`.

```json
{
  "distal_reader": {
    "endpoint": "unix:/run/triact/distal-reader.sock",
    "device_id": "distal-reader",
    "sample_directory": "distal-samples",
    "registration": "fitted-control-registration.json",
    "sha256": "<64 lowercase hex digits>"
  }
}
```

The registration binds the actual stand fit revision, reader identity and calibration, per-control mount, pod UID and boot, motor datum, encoder polarity, commissioned upstream free play and initial flank, STEP period and starting electrical phase. Set an expiry and a maximum acceptable observation age. A physical instrument requires the acquisition service to report `hardware`. Its registration must cover the complete as-mounted energize–pulse–release displacement, including phase recapture, rebound and load in both directions. It also needs measured hard clearance, acceptable optical bands, per-detent motor landing intervals, the largest permissible run of pulses without resolved progress, and a measured relation between iris angle and the operator’s percent marks. No fixed pulse window, STEP angle, iris curve or reader uncertainty is supplied for a physical stand. The sample registration accompanies a synthetic bench with deliberately different travel and polarity. [Bench registration example](review/installed-distal/registration-example.json)

Keep the host, reader and gateway on the same trusted acquisition host. Each reader request carries a newly generated challenge. Acceptance checks the reader, mount, calibration, source, service epoch, increasing sample sequence, Linux boot ID, and monotonic acquisition interval. The console hashes the original ZIP and checks its measurement record against the response. A service restart requires fresh connection and identity checks. Motor poses carry separate gateway epochs, released spindle readings and measured VM-off state. During a compound operation the console reserves the installed motion devices and renews ownership while the reader acquires images.

## Choose the landing qualification

The default `universal` mode requires every target band width to exceed

```text
maximum one-pulse displacement + release overshoot
  + 2 × optical band-edge uncertainty + 4 × maximum reader uncertainty.
```

The factor of four allows for real position error at both edges when the entire reported uncertainty interval must fit inside the contracted target band. Before every pulse the controller also projects the current observed interval in the requested direction, including overshoot. It refuses a pulse that could cross the destination’s far edge or either hard boundary. An ambiguous destination, a lost spindle reference, an unexpected direction or displacement, an expired observation, and a traversal without resolved progress all stop the sequence. A motor-coordinate arrival alone cannot confirm a port.

A fitted mechanism can instead qualify **particular repeatable motor phases** using `landing_mode: "measured_landings"`. A successful registration in this mode requires at least two complete independent traversals for every supported source, direction and starting motor coordinate, including the return route from each destination. Every traversed pulse needs the two independent downstream measurements before and after it, its original source archives, the released gateway operation and encoder, and a separate final landing measurement. Register a physically justified nonnegative `phase_repeatability` in distal units. Two identical simulated repeats alone cannot establish a hardware tolerance. [Survey compiler and evidence checks](distal_landings.py)

1. Conduct the trials on an independently safe commissioning bench or from a previously qualified broader registration. For each allowed journey retain `set_optic`’s complete operation. A supervised metrology rig may supply the same fields under `action="supervised_distal_metrology"`, including its genuine single-pulse operation IDs, separately challenged pre/post readings with source archives, pod and gateway datum, and final stationary reading. The survey compiler only reads these records. It sends no commissioning motion.
2. Write the survey beside the registration. With the receipt dictionaries in chronological order, use `write_landing_survey(path, "beam_path", journeys)` from `triAct.console.distal_landings`. Put its returned `{path, sha256}` in that control’s `landing_survey`. Keep the original sensor archives in the configured sample directory.
3. Set the measured mode and repeatability, supply the qualified target bands, rehash the registration, and restart the console with that instrument profile. Each source/motor coordinate needs a proven route to the selected destination. Each released spindle count and physical uncertainty interval must fit the envelope measured for that phase.
4. Retain the same independently surveyed hard limits, maximum displacement, motor bounds and pre-pulse guard. The compiler checks the source, intermediate phases and fully seated endpoints under the measured uncertainties. A phase that might already be at the destination cannot be used as an intermediate. If a live phase changes or the final landing misses, the operation ends with the motor released. There is no extra search pulse.

Each claimed hardware route needs a qualified initial electrical phase and independent confirmation of the actual optical effect at both ends. The reader observes the lever and selector. Fitted transmission, vignetting and illumination quality also require specimen-camera measurements. The live reader brackets an exposure in time. A departure and return entirely between its two samples is outside this evidence; prevent manual disturbance during capture or provide a continuously latched witness if that history matters.

## Motion and capture records

Every fresh command checks the current motor and distal landings. The controller only dispatches single-pulse relative operations and checks the released result against both sensors. The optical witness appears explicitly alongside the controller’s motion effect. A pending marker is committed to `camera_output/distal-state/<registration-sha>/<axis>.json` before the first pulse and cleared after a verified landing. An interrupted execution leaves that axis quarantined across restarts. Inspect the attached stand and re-establish the registration after a physical intervention. The normal installed agent cannot clear the marker or supply arbitrary calibration bounds.

Capture records include both distal observations on both sides of the specimen exposure, the independent objective-barrel association, camera operation ID and native pixel SHA-256. If the observed settings disagree, the console retains the camera acquisition identity in quarantine and withholds the image from the run gallery. Profiles without a `distal_reader` continue using the previously registered installed workflow.

The integration fixture drove the iris 20 single pulses and traversed the selector 16 pulses in each direction. Two independent raw specimen frames bracket the return. A detached selector failed to make resolved progress and ended with 0 mV motor supply. A separate test moved the selector during exposure and quarantined that frame. The packaged evidence contains each referenced source-sample ZIP and the camera's raw buffers and metadata. [Public installed receipts](review/installed-distal/receipt.json) · [Portable source archive](review/installed-distal/evidence.zip) · [Rejected exposure](review/installed-distal/quarantine.json)

In the measured-phase trial the 0.260 mm bands failed the default 0.308 mm minimum. Four independently recorded traversals qualified the particular phases. A shifted start was rejected before its first pulse. A simulated final reading of 0.140 mm missed the ocular band ending at 0.130 mm. It stopped at the registered 16 pulses with the motor supply at 0 mV. [Measured-phase receipt](review/installed-distal/measured-phase.json) · [Survey, original samples and registration](review/installed-distal/measured-phase.zip)

Reproduce the checks in the console environment from the repository root.

```sh
TRIACT_INSTALLED_DISTAL_CHECKOUT=/tmp/installed-distal python -m unittest triAct.console.test_installed_distal
```

## Fitted Gemko simulation with independent camera pixels

An external MCP client used the installed console to move the iris from 42% to a requested 68%, switch to the eyepieces and return to the camera. The console released the motor after each of 28, 42 and 42 pulses respectively and read two newly generated native-size JPEGs for each measurement of the factory controls. The specimen camera's original 160 × 160 reference-field buffers had medians of 857, 1338, 118 and 1338 counts in that order. Disconnecting the simulated selector allowed its spindle to turn while its rod stayed still. The reader stopped the command and the console refused the following capture with motor supply at 0 mV. This run uses compiled controllers, synthetic optics and nominal fitted geometry with zero cartridge play. [Four exposures and released motion records](../design/distal-reader/review/installed/Installed-run.json) · [Original images](../design/distal-reader/review/installed/Camera-originals.zip) · [Agent console](../design/distal-reader/review/installed/Agent-console.png)

Independent replay reproduced 305 measurements from 610 distinct JPEGs and checked 246 links in the completed motions and exposures. The live activity stream recorded 112 pulses on the three completed moves and four pulses on the disconnected selector. Each entry identifies both source measurements, the released motor operation and measured position. A new read after the fault still located the physical rod while its drive remained inhibited. [Live movement](../design/distal-reader/review/installed/Live-movement.png) · [Readback after the fault](../design/distal-reader/review/installed/Inhibited-selector.png) · [Activity and diagnostic records](../design/distal-reader/review/installed/Control-activity.json) [Replay receipt](../design/distal-reader/review/installed/Replay.json)

Replay the archived measurements with the same OpenCV environment used for the reader. The command checks each original JPEG pair against the qualified image model, the measurement links in the installed run and the original specimen buffers.

```sh
d=triAct/design/distal-reader/review
python -m triAct.distal_reader.replay_installed "$d/installed" "$d/vision/qualified/registration.json"
```

## Manual wheel use and read-only inspection

For a direct view, call the MCP tool `read_control_image` with the active `run_id`, a new command `key`, a short public `reason`, and `control` set to `iris_pct` or `beam_path`. Select frame `index` 1 or 2 from the fresh two-image observation. The tool returns the original 3264 × 2448 JPEG and its digest after validating the reader identity, current challenge, measured position and acquisition archive. The console thumbnail opens that same original. Reusing the command key returns its saved result. A new key acquires a fresh pair. Motor inhibition permits inspection where the reader can still measure the control.

The public two-session trial inspected a manually displaced selector at 0.6498 ± 0.0034 mm with zero observed spindle edges and released motor power. The agent saved two independent image digests with `remember_observation` and retrieved them in a later session. A retained observation supplies a historical reference. Releasing a motion hold requires the checks below. [Console snapshot](../design/distal-reader/review/manual-inspection/Camera-inspection.png) · [Original simulated camera JPEG](../design/distal-reader/review/manual-inspection/Selector.jpg) · [Measurement and recall receipt](../design/distal-reader/review/manual-inspection/receipt.json)

The handwheel is keyed to the output spindle. Lifting the fork separates the motor-side dogs so the operator can turn the wheel independently of the motor. The encoder observes the spindle, and the downstream cameras observe the actual factory iris lever and selector rod. Neither instrument observes the axial seating of the dogs. A cuff or cable can move while the spindle count stays unchanged. A manual spindle turn large enough to change the observed idle count invalidates the commissioned gateway reference. [Released clutch and encoder geometry](../design/service-fit/README.md) · [Gateway reference checks](../firmware/gateway.py)

Use the ordinary **read pose** command after manual work. It takes fresh observations without energizing either drive. Each fitted control reports its status, eligibility, and original optical operation and sample digest whenever the optical reading succeeds. The gateway state separately reports commanded pulses, spindle edges, reference validity and motor voltage when available. The measured iris angle or port position can remain visible even when the drive is inhibited. Only eligible placements enter the console’s referenced settings.

| Read-pose status | Interpretation and next action |
| --- | --- |
| `ready` | The current released shaft and fitted target agree with the registered landing and stored stationary evidence. |
| `observation_unavailable`, `gateway_unavailable`, `recheck_required` | A source failed or the optical interval overlaps a band edge. Restore visibility or communication and read again. At an established rest, two new, distinctly challenged observations must agree with the original archive, confirmed landing, motor coordinate, encoder count and commissioning datum. The controller checks release and the gateway epoch before and after each observation. Reconciliation issues zero pulses. |
| `reconciled` | Both independent readings restored the eligible setting. `recovery_samples` contains the two sensor operations and original archive hashes. A subsequent requested move still runs all ordinary per-pulse guards. |
| `physical_shift`, `reference_invalid` | A trusted distal reading resolved displacement at an unchanged released shaft, or the gateway lost its spindle reference. Inspect the collar, cuff and control linkage, establish the actual datum and verify the fitted registration using independent commissioning evidence. A manually returned knob or later camera image cannot prove the collar seated correctly. |
| `motion_quarantine` | A movement was started and its complete released arrival was not accepted. Inspection continues to show available fresh optics and gateway state. The interrupted-motion record persists across inspections and service sessions. Recommission the affected path and establish its complete safe motion history before operating it again. |
| `outside_hard_range`, `unregistered_landing`, `operation_in_progress`, `state_unavailable` | A hard-range or registered landing check failed, another command owns the axis, or persisted evidence could not be read. Keep the motor released, inspect the detailed reason and resolve the corresponding measurement, transaction or registration issue. |

The controller checks continuity against the last established rest and saves the new anchor only after a fully witnessed movement or initial registered rest. It takes an exclusive per-axis transaction lock. If the target shifts during the second recovery observation, that observation can itself establish a displacement hold. A known departure remains recorded after manual return. An unobserved manual movement between samples, movement below the joint sensor resolution, and dog engagement cannot be inferred from a stationary image. Isolate the drive during physical service and independently check coupling and fit before returning a serviced assembly to automatic use. [Controller implementation](installed_distal.py) · [Public HTTP and native-gateway regression](test_distal_manual.py) · [Four checked fixture sessions and their original downstream observations](review/installed-distal/manual-use.zip)

```sh
python3 -m unittest triAct.console.test_distal_manual triAct.console.test_installed_distal
```
