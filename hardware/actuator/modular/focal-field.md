# Loaded microscope focus and camera tilt

The compact six-axis TriAct arm held a simulated microscope camera at two configurations under a 10 N load. A separate TriAct spindle turned the focus knob. A live Claude agent used HMS to move the arm, acquire through-focus measurements, and report whether focus stayed within 0.10 µm across a 15.95 × 11.60 µm rectangle on the specimen. The nominal run passed. A loose mount exceeded the budget. When the reference camera followed the loose mount, the result became indeterminate. The 0.10 µm budget is a benchmark choice equal to half a native Zeiss section. The application owner still needs to set the installed cell's acceptance limits. [Task plan](workcell/PLAN.md) · [Agent transcript](workcell/results/focal-field/final-nominal-claude/agent.json) · [Arm design, assembly files and BOM](README.md)

![Locations of the eight recorded bead windows, bounds on field focus change, and the first A–B tilt from a simulated housing inspection](workcell/results/focal-field/focal-qualification.png)

## What ran through HMS

The agent issued a visit or measurement through an MCP client, the stdio bridge and the local HMS gateway. A visit required a six-axis motion lease and a separate focus-spindle lease. Each trial visited A–B–A–B–A. Eleven load-side dial settings per visit drove two serial-identified Aravis GigE software cameras. Each pair has an AVR trigger and two exposure returns from simulated pins, native GVSP frame counters, pixel hashes and two retained 16-bit images. The operations record also includes the return moves. The focus estimate uses those frames and the quantized dial readings. Replay recomputes loaded poses using the actual encoder positions, intersects the rays with the sensor, checks image values against the source volume, and compares the agent's answer to the reconstructed measurement. [HMS acquisition](workcell/focal_trial.py) · [Independent replay](workcell/focal_verify.py) · [AVR and camera timing station](workcell/exposure_clock/README.md)

| Run | Largest absolute focus change across the rectangle | Conclusion |
|---|---:|---|
| [Nominal, live Claude](workcell/results/focal-field/final-nominal-claude/focal-replay.json) | 0–0.03734 µm | Within budget |
| [90% arm stiffness, scripted operator](workcell/results/focal-field/tracked-soft-reference/focal-replay.json) | 0–0.04329 µm | Within budget |
| [Mount slip, live Claude](workcell/results/focal-field/tracked-slip-claude/focal-replay.json) | 0.16185–0.23353 µm | Outside budget |
| [Same slip with moving witness, live Claude](workcell/results/focal-field/tracked-common-claude/focal-replay.json) | 0–0.28571 µm | Indeterminate with a 0.25 µm reference allowance |
| [Late trigger, scripted operator](workcell/results/focal-field/final-late-reference/focus-result.json) | Measurement invalid | Trigger 13 had a 227.43 µs midpoint-skew bound against a 150 µs limit |
| [Three initial scans](workcell/results/focal-field/soft-reference/focus-result.json) | Measurement invalid in all three | Load-side travel fell below the required 0.15 µm after reversal |

Eight end-to-end runs produced 880 frames, 80 leased arm moves and 40 leased focus scans. Five used live Claude Sonnet 5.5, including two of the three initial runs. Three used the deterministic operator. Replay checked 225,280 bead pixels per run. These runs exercise the registered workcell over software transports. The arm, drive mechanics, camera exposure, reference motion and timing pins are simulated. [Per-run records](workcell/results/focal-field/) · [Regression results](workcell/results/focal-field/regression.txt)

## Measurement and failure modes

The camera model uses eight distributed 16 × 16 bead windows from 31 native optical sections. A ninth, synthetic lateral fiducial occupies the spare window of the packed 48 × 48 frame. The enrollment assumes the integer window for each bead is known. The fiducial bounds the remaining fractional-pixel shift. Limits on gain, noise, encoder quantization and the measured lateral shift give a focus interval at up to 40 positions per head and visit. A plane constrained by those intervals bounds focus at the four corners and the center. Corners suffice for an affine field. The acceptance calculation covers seven comparisons across the five visits. [Estimator](workcell/focal_field.py) · [Source and derivative](workcell/dataset/recorded-bead/README.md#eight-window-through-focus-derivative)

Three pilot acquisitions found that a commanded 10° focus step could deliver only about 3° after reversal. The first sweep advanced only 0.095625 µm at its smallest step. Starting at −60°, taking up the load, and then scanning −50° through +50° raised the smallest measured step to 0.3178125 µm. Every sweep verifies the measured travel. A separate fault test cancels acquisition as the last frame arrives and verifies that the partial scan is kept out of the measurements. [Corrected scan and dial readings](workcell/results/focal-field/final-nominal-claude/focal-acquisition.json) · [Fault regressions](workcell/test_focal_field.py)

Twelve held-out simulated trajectories produced 1,320 frames. The interval calculation covered all 420 checked field values and 168 tilt components under the stipulated image model. Six runs were within the focus budget, three exceeded it and three were indeterminate. Controls rejected a blank or clipped fiducial, one misregistered window, a one-sided field and a nonplanar perturbation. Independent source data also exposed a sampling limit. Using every second native section to predict the intervening measurements missed actual bead intensities by up to 13,105.5 DN. The estimator rejected the coarse enrollment. Even the original 0.20 µm sampling needs finer measured scans to qualify its between-section interpolation. Raw bead centroids moved 6.52–10.53 pixels vertically across the tested section sequence. The lateral fiducial needs a separately characterized optical reference. [Holdouts and native-section comparison](workcell/results/focal-field/qualification.json) · [Retained measured sections](workcell/results/focal-field/native-section-control.npz)

The image-side to specimen-side axial conversion assumes an equal-index, 36.55× paraxial relay with longitudinal magnification equal to the square of lateral magnification. Reducing arm stiffness by 10% moved the sensor about −7.80 µm along its axis, corresponding to −0.00584 µm at the specimen center. The images bound field focus, while their first A–B tilt intervals in this case extend approximately ±91 and ±113 mrad. The injected mount slip changed the center by +0.18994 µm and the two true tilt components by +25.01 and +17.91 mrad. Even there the optical intervals include zero on both axes. A 1 mrad mechanical registration requirement needs an additional measurement. Axial units in the source are native light-sheet scan units. Installed calibration must determine the mapping to the physical objective axis. [Soft-arm replay](workcell/results/focal-field/tracked-soft-reference/focal-replay.json) · [Mount-slip replay](workcell/results/focal-field/tracked-slip-claude/focal-replay.json)

## Four-probe first-article inspection layout

Four axial probes look back at the square front face of the existing 29 mm camera housing. Their tip centers in terminal-flange coordinates are (±12.4, ±12.4, 173.65) mm. Nominal gap is 3.65 mm. The 24.8 mm baseline on each axis measures the differences between the mean distances on its opposite sides. The two diagonal sums test consistency with a plane. The STEP file contains the registered housing and four enclosing probe cylinders. Its coordinate frame matches the camera-head assembly. The fixture is a removable bench accessory and adds zero arm primitives. [Five-solid STEP envelope](workcell/results/focal-field/housing-gauge-envelope.step) · [Editable Blender assembly](workcell/results/focal-field/housing-gauge-envelope.blend) · [Camera geometry and stackup](camera_head_cad.py) · [Calculated gaps, margins and tolerances](workcell/results/focal-field/housing-gauge.json)

| Inspection station item | Qty | Design input or qualification requirement |
|---|---:|---|
| Micro-Epsilon IFS2402-4 axial sensor with integral fiber | 4 | Ø4 mm, nominal 1.9–5.4 mm working gap, 20 µm spot, maximum ±3° measuring angle. Datasheet linearity is specified on glass. Verify usable return and error on all four actual housing spots. |
| Matched controller inputs, reference flat and calibrated step | 4 inputs, 1 reference set | Read channel identity, validity and distance. Transfer the calibration over the installed distance and temperature range. Bound movement over a four-channel reading if acquired sequentially. |
| Radial clamps, independently based retractable carrier and fiber relief | 4 clamps, 1 carrier | Inspect effective baseline to ±0.020 mm, absolute spot placement to ±0.15 mm, and keep fibers above 30 mm static and 40 mm moving bend radius. Individual mounts, controller SKU and retraction mechanism await as-built optical-relay clearance. |
| Independent datum and sensor-to-housing transfer | 1 calibration | Budget ≤3 µm installed error per distance reading and ≤0.20 mrad combined differential angular error per axis between visits from fixture reseating, datum drift and housing-to-sensor change. Measure each contribution under load. |

The selected sensor has restrictions on metal targets. Qualify the actual finish or a surveyed target overlay, including overlay thickness and thermal transfer, before releasing a probe BOM. The numerical budgets above are installation requirements. [Manufacturer's dimensions and measuring conditions](https://www.micro-epsilon.com/fileadmin/download/excerpts/dax--confocalDT-IFS2402--en-us.pdf)

A separate gauge simulation used the five retained settled encoder poses in each of three runs. The smallest modeled barrel-to-C-mount clearance after the lateral placement allowance was 0.861 mm. The smallest spot-to-housing-edge margin was 1.770 mm. The largest estimated incidence was 1.763°. With independent simulated channel errors, the first nominal visit pair gave tilt bounds of −0.829 to +0.540 mrad and −0.579 to +0.791 mrad. The slipped pair gave +24.319 to +25.728 and +17.187 to +18.585 mrad. All 768 extremal per-channel error combinations enclosed the applicable mechanical truth. A support allowed to rotate 25.5 mrad cannot establish a 1 mrad result. This initial study used offline settled poses. The subsequent HMS inspection acquired probe values with each optical stack and exercised carrier jams, loss of reference and invalid readouts. [HMS inspection](housing-inspection.md) [Gauge model and checks](workcell/focal_gauge.py) · [Results](workcell/results/focal-field/housing-gauge.json)

## Bench acceptance still open

1. Survey the real front face, four illuminated patches, objective/relay, adjustment and retraction envelopes. Complete the clamp and base drawings against that survey. Establish independently witnessed withdrawal before moving the arm. The smallest modeled clearance is far below the simulated drive-loss excursion. [Stop tests](motor-harness.md#loaded-stop-and-drive-power-reserve)
2. Measure actual knob hysteresis, load-side encoder scale, camera gain, per-channel noise and split-path lateral drift. Measure the installed objective's through-focus response more finely than 0.20 µm, including displacements held out of enrollment. Establish any deskew or refractive-index correction.
3. Calibrate the independent reference support, measure exposure timing against a pulsed light source, and measure sensor-to-housing angular drift under load. Commission the physical gauge controller and qualify its readout against the simulated stopped-inspection interface on HMS.
4. Repeat the five-visit experiment with assembled primitives, real drives, cameras and microscope. Archive raw pixels, probe traces, scope traces, leases and the real agent transcript. Repeat over the required payload, thermal and duty-cycle envelope before making an industrial performance claim. [Primitive and cell release work](README.md#industrial-first-article)

## Reproduce

Activate the workcell Python environment and use the compiled Aravis fixture and AVR exposure clock from the timing station. Use a fresh acquisition directory for each trial. Live sessions use the existing Anthropic credential configuration. [Build and environment](workcell/exposure_clock/README.md)

```sh
cd hardware/actuator/modular/workcell
python focal_verify.py results/focal-field/final-nominal-claude
python focal_qualification.py
python focal_gauge.py
python focal_figure.py
unshare -Ur -i python focal_trial.py --agent claude --factor 1.0 --gige "$GIGE_FIXTURE" --out /tmp/hms-new-focal-nominal
python focal_verify.py /tmp/hms-new-focal-nominal
```

Use `--mount-slip` for the mount fault, add `--moving-witness` for the coupled reference, or use `--late-exposure` to exercise skew rejection. The separate `focal_gauge_cad.py` export needs the camera-head CadQuery environment. In Blender, run `focal_gauge_blender.py` in background mode to build the inspection assembly. Run it again with `-- verify` to reopen the saved model and check each probe’s dimensions, location and scene units.
