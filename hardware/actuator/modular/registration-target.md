# Measuring loaded microscope registration

Three live Claude trials compared the original and compensated 10 N microscope poses through the HMS gateway. On the nominal arm, the images bounded lateral registration error at **0–0.72 µm** over the service field. With a softer arm and a slide that moved with the camera, the primary image alone suggested **0.09 µm** of motion. Adding the stationary camera gave **68.51–69.97 µm**, well outside the 2.65 µm allowance. When the witness also moved, the agent reported the measurement as indeterminate. All three runs used the same six-joint, five-elbow arrangement. The load, slides, sensors, optics and exposure clocks were simulated. [Nominal replay](workcell/results/registration/loaded-nominal/replay.json) · [Slide-following replay](workcell/results/registration/loaded-slide-follows/replay.json) · [Arm arrangement and load](loaded-dock.md)

## First-article design

| Item | Definition | Deliverable |
|---|---|---|
| Glass and chrome | Proposed 75 × 25 × 1 mm glass slide. The patterned top face defines Z = 0. The active array occupies 177.05 × 173.6 µm around the slide center. | [Inspection drawing](generated/registration-target/inspection.pdf) · [Fabrication GDS](generated/registration-target/registration.gds) |
| Mark cell | A 5.6 µm square carries a unique 5 × 5 ArUco code plus border. Module width is 0.8 µm. A separate Ø2.10 µm disc lies 5.2 µm along +X from the code center. The 15 × 15 array repeats this geometry on a 12 µm pitch. Use the measured disc centers as the slide coordinates. | [Nominal coordinates](generated/registration-target/nominal-marks.csv) · [GDS readback](generated/registration-target/mask-check.json) |
| Editable geometry | The Blender file contains the substrate, 8,443 opaque polygons imported from the written GDS, and the three field outlines. Mask geometry is planar. The displayed outline height only aids viewing. Whole-slide dimensions and chrome width were checked after reopening. | [Blender assembly](generated/registration-target/registration.blend) · [Readback](generated/registration-target/blender-readback.json) |
| Optical installation | Split the microscope image before the moving camera sensor. A fixed relay and camera on the independent bench datum observe the same slide. The simulator uses 0.145 and 0.157 µm per pixel for the two branches, with a 4.34 µm separation between their field centers. | [Inspection and installation BOM](registration-target-bom.csv) · [Camera head and relay assumptions](camera-head.md) |
| Trigger and readout | A common trigger feeds both cameras. Timestamp each camera's exposure-active edges on the same clock. Match a source frame ID, trigger ID, camera serial, exposure midpoint, duration and pixel digest to every capture. | [Example paired acquisition and native receipts](workcell/results/registration/loaded-nominal/acquisition.json) |

The moving chain uses the existing joint, elbow and optional link. The slide, image splitter, fixed camera and trigger acquisition are bench instrumentation. Their model numbers, optical prescription, mount dimensions and electrical levels depend on the installed microscope port and camera interfaces. The native test uses two private GigE Vision loopbacks. Their device timestamps establish frame ordering separately on each stream. The simulated paired-exposure clock supplies the synchronization data for this experiment.

## Measurement and uncertainty

1. Keep the force, illumination, objective, focus and camera settings fixed for the comparison. Visit A, B, A, B, A and return home after the last capture. The live runs routed each branch change through home. HMS required a lease and confirmed the settled joint positions. The reducer consumes the survey, exposure records and raw Mono16 images. Joint readbacks enter the simulated optical plant and the independent replay.
2. Capture 384 × 384 native samples at each camera. The analysis reports equivalent primary sensor-plane displacement at the center and four pixel-center corners of the 48 × 48 service region. A 256 × 256 prototype frequently had too few decoded marks surrounding its center. The larger acquisition retains the original pixel pitch.
3. Decode mark identities, then fit each adjacent disc to its local intensity profile. The reducer checks local contrast, shape, blur, coverage, optical scale and handedness. Apply the calibrated radial correction and bound each view's affine transform against the surveyed centers. When both cameras see sufficient common discs, fit the simultaneous primary-to-witness transform directly. This cancels the shared disc-position uncertainty. For separated fields, compose the two independently surveyed transforms through the fixed camera.
4. Propagate permitted affine coefficients at each evaluation point. Include contour-localization error, residual distortion, sensor-pitch error, and target motion permitted during the exposure windows and midpoint uncertainty. The reported interval spans the worst of the five evaluated points in each bracketed comparison. Every one of the four A-to-B comparisons must resolve on the same side of **2.65 µm** to classify registration. A separate **1.30 µm** return allowance is an engineering choice for this test. A failed or unresolved return takes precedence in the overall decision. The report retains both decisions. [Measurement code](workcell/registration_measure.py)

The synthetic survey supplies a per-axis disc survey bound of 0.003 µm, a disc-localization bound of 0.016 pixel, and a residual distortion allowance of 0.00015 µm. The nominal pitch is 5.3 ± 0.01 µm. Source exposure is 500 µs. The simulated midpoints are 40 µs apart and carry a 25 µs relative clock allowance. The maximum permitted midpoint difference including that allowance is 150 µs. The local target-speed assumption is 0.4 µm/s during acquisition. Target repositioning can be much larger between settled visits. These values describe the synthetic instrument. An installed system needs its own calibrated values and may produce wider bounds. [Synthetic calibration](generated/registration-target/synthetic-survey.json)

### Allowance for witness motion

Supply an independent bound on the largest change in witness registration between any two visits, evaluated over the service field and expressed in primary sensor-plane µm. Include motion of the witness camera, relay, splitter and their mounts relative to the bench. The reducer expands both coordinate and radial bounds by the permitted motion. The hypothetical rigid witness in the nominal simulator has a zero bound.

The nominal recording had a 0.706 µm worst return upper bound. The 1.30 µm return requirement therefore leaves **0.594 µm** of additional witness motion, about **16 nm at the specimen** at this magnification. This is the stricter requirement for these recordings. Measure the installed reference stability under the same load cycle, visit times, warm-up and remount conditions. A calibrated fixed bench reference or independent displacement metrology must cover translations and rotations at the edge of the qualified field. For an in-plane rigid disturbance, a conservative specimen-plane bound is the maximum translation plus 2r sin(|θ|/2), where r is the distance to the furthest evaluated point and θ is the measured change in roll. Add the independent metrology and relay-drift uncertainty, then multiply by the maximum calibrated primary magnification. A larger measured uncertainty can yield a valid indeterminate result. [Nominal margin calculation](workcell/results/registration/loaded-nominal/replay.json)

A control moved the slide and both camera paths together while the arm changed by 4.24 µm. Assuming a fixed witness gave an apparent upper bound of 0.73 µm. Supplying a 4.5 µm independent witness-motion allowance widened the result to 0–5.23 µm and withheld acceptance. [Paired exposures](generated/registration-target/benchmark/moving-witness/) · [Witness calibration used in the control](generated/registration-target/benchmark/moving-witness/witness-survey.json)

## Benchmark and live evidence

![Paired target exposures and displacement bounds](generated/registration-target/registration-benchmark.png)

The 15 retained benchmark cases include a near-limit translation, rotation about the sensor center, changed magnification, incorrect code, defocus, blank exposure, stale image, clock error and an unstable return. With a stationary arm, moving only the slide produced an apparent 81.7 µm single-camera displacement. The paired result bounded arm error at 0.73 µm. In the displaced, nonoverlapping field, registration exceeded 1.56 mm on every comparison, while the return uncertainty exceeded the 1.30 µm budget. The overall result remained indeterminate. [Case results](generated/registration-target/benchmark-summary.json) · [Raw benchmark](generated/registration-target/benchmark/)

Twelve additional acquisition sequences used withheld pose directions, slide motions and photon draws. All 420 planted point displacements fell inside the measured coordinate and radial bounds. The four small offsets resolved within, the four large offsets resolved outside and the four near-limit cases remained indeterminate. Against the simulated as-built glass, maximum localization error across 1,965 individual measured discs was 0.0086 pixel. This tests a finite set of observations drawn from one forward optical model and one simulated plate. [Holdout results](generated/registration-target/holdout.json) · [Independent geometry check](workcell/registration_holdout.py)

Each live Claude run requested five visits and a final measurement through the official MCP bridge and HMS gateway. Ten arm moves per run exercised the simulated six-axis chain under load, including each return to home. Each pair traversed two Aravis GVCP/GVSP software cameras. Replay checked leases and operation IDs, encoder readbacks, fresh static load solves, exposure receipts, PNG bytes against native frame digests, all 35 planted comparison points, and Claude's final decision and numerical report. The three trials use matched radiometry seeds to isolate the changed plant condition. The model received measured bounds from an HMS tool. Pixel localization ran on the host. The nominal test used independent slide disturbances. The second trial used 90% nominal mechanical stiffness and coupled slide motion to the induced image displacement. A timing-bound refinement widened each endpoint of the latter archived result by less than 0.001 µm on replay. [Nominal agent transcript](workcell/results/registration/loaded-nominal/agent.json) · [Adverse agent transcript](workcell/results/registration/loaded-slide-follows/agent.json)

The third live run moved both cameras and the slide together by a planted 69.25 µm in primary sensor units. An independent 75 µm witness-motion allowance gave a measured range of **0–75.72 µm**. Claude correctly withheld acceptance. Replaying the same pixels with an assumed stationary witness would give a false upper bound of 0.72 µm. [Agent transcript](workcell/results/registration/moving-witness/agent.json) · [Replay and fixed-witness counterexample](workcell/results/registration/moving-witness/replay.json)

The complete microscope workcell suite passed 112 tests. Another 168 checks passed across the HMS MCP bridge, gateway, leases, operations, transports and SimLab microscope. [Commands and test output](workcell/results/registration/regression.txt)

## Physical acceptance still open

- Fabricate the slide, inspect the mask polarity and feature dimensions, and survey each disc with a serial-linked uncertainty record. Verify flatness, holder clearance, actual objective resolving power and photon budget after splitting the optical path.
- Establish the stationary reference against the bench independently of the moving arm. Measure relay distortion, parity, thermal drift, working range, source timing, local slide velocity and vibration. Check the whole procedure against calibrated translations, known rotations, induced slide slip and repeated remounting under measured load. Common motion of both image paths is invisible to this measurement.
- This test measures planar field registration. Axial focus, out-of-plane tilt, absolute six-axis pose, dynamic stopping and structural endurance have separate acceptance requirements. The existing installation plan also tracks drive and PCB bring-up, cable behavior, guarding and thermal and EMC qualification. [Pending industrial validation](workcell/README.md#pending-industrial-validation)

## Reproduce

Use the workcell Python environment, SciPy and OpenCV with the ArUco detector. GDS generation additionally requires gdstk (tested with 1.0.2). Compile the Aravis fixture once. Set the usual HMS Python paths from the repository root, then run the commands below from the modular directory. Live acquisition requires a fresh output folder. The Claude client uses the existing environment or a private credential prompt. [Workcell environment](workcell/README.md#reproduce) · [Native fixture build](workcell/gige/README.md)

```sh
python workcell/registration_target.py
python workcell/registration_target.py --blender-polygons /tmp/registration-polygons.json
blender -b --python-exit-code 1 --python workcell/registration_blender.py -- /tmp/registration-polygons.json
blender -b generated/registration-target/registration.blend --python-exit-code 1 --python workcell/registration_blender.py -- verify
python workcell/registration_images.py
python workcell/registration_verify.py
python workcell/registration_holdout.py
python workcell/registration_figure.py
unshare -Ur -i python workcell/registration_trial.py --agent claude --factor .9 --gige "$GIGE_FIXTURE" --out /tmp/registration-soft
python workcell/registration_verify.py --live /tmp/registration-soft
python workcell/registration_verify.py --live workcell/results/registration/loaded-nominal
```

The subsequent [paired exposure-clock design](workcell/exposure_clock/README.md) replaces assigned timestamps in new HMS trials with measurements from compiled firmware on simulated input pins. It includes the repeatable interface PCB, optical strobe calibration, timing fault cases and updated live-model evidence.
