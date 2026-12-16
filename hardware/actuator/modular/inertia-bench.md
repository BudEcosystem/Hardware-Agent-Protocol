# TA90 joint inertia and microscope qualification

A joint's effective output-side inertia affects how closely the camera follows its requested path. The registered optical study used 1.09 kg·m² with a ±10% envelope. This bench asks whether a particular joint falls inside 0.981–1.199 kg·m². Its answers apply at the measured amplitudes, frequencies and installation conditions. All spindle observations in this package come from a synthetic plant. The live microscope trials use the real Anthropic API, a recorded Zeiss fluorescence volume, simulated mechanics and native camera and drive protocol fixtures.

## Fixture and installation

Use the same TA90 joint and its standard four-position interface, on a rigid bench with the output axis vertical. A 6061-T6 bar carries two interchangeable steel blocks at equal opposing radii. The two new machined part designs are bench tooling. The arm still uses three module families. The adjustable Blender file reopens with twenty mesh objects. The two blocks and four retaining screws follow the selected station. The STEP reimport has twenty solids. [Assembly STEP](generated/inertia-bench/installed.step) · [Blender assembly](generated/inertia-bench/inertia-bench.blend) · [Three-page inspection drawing](generated/inertia-bench/inspection.pdf) · [BOM](generated/inertia-bench/bom.csv) · [Mass properties](generated/inertia-bench/geometry.json)

| Pair radius | Added output-side inertia from CAD |
|---|---:|
| 90 mm | 0.134359 kg·m² |
| 205 mm | 0.262786 kg·m² |
| 305 mm | 0.455853 kg·m² |

The rotating tare weighs 6.4644 kg in CAD. The same travelling blocks and screws weigh 3.78563 kg together. Translating this pair from 90 to 305 mm adds 0.321494 kg·m². The near tare includes the output adapter, clock key, bar, blocks and their fasteners. The independent angle target and any other rotating additions must enter the measured near tare. A wrong tare shifts all recovered joint estimates together.

For a physical acquisition, record spindle serial, reference masses, centers and mounting orientation. Qualify retention, anchorage, enclosure and drive stop before powered use. Measure the independent output angle, signed measured torque-producing current and relative timing on the assembled instruments. The supplied calibration uses ±3 g for the travelling pair, ±0.08 mm for each station, ±0.0025 kg·m² for near tare, 0.12 ms residual relative clock error, and 0.05% relative current gain drift. These are modeled error allocations. Source-recorded instrument calibration and actual uncertainty must replace them for a first article. [Calibration inputs](generated/inertia-bench/calibration.json)

## Angular acquisition and torque reference

1. With the force line and its fitting removed, record steady periodic motion for every combination of three stations, two amplitudes (1.0° and 1.4°) and four periods. Sample both channels at 200 Hz for five full cycles per condition after settling. Use 500, 250 and 120 samples per period to fit, with 180 withheld. The fastest commanded peak is 14.66°/s. Log time from the acquisition clock and preserve signed angle and current. [Acquisition columns and reducer](inertia_fit.py)
2. Fit a constant and two quadratures for current and angle in each cycle. The slope of the real current/angle response against negative squared frequency at station r is approximately (J + Jᵣ)/K. Its intercept absorbs a frequency-independent elastic term. The mass translation supplies K from the difference between outer and inner slopes. Subtract the near tare to obtain J. Check the withheld frequency, middle station, repeatability, agreement between amplitudes and uncertainty before assigning a result.
3. Independently estimate the effective torque per reported ampere at **each** station. Attach the pivot and one compliant line as shown on drawing page 3. Measure tension, angle and current through five periodic cycles per load direction. The signed external torque is measured tension times the perpendicular distance from the rotation axis to the instantaneous line of action. The opposite-load mean torque difference divided by the opposite current difference gives a second conversion. Use matching trajectories and independently characterize polarity-dependent friction and the loaded attachment. The model allows ±0.015 N of force error, ±0.5 mm of moment-arm error and 0.018 N·m of differential parasitic torque. [Force inputs](generated/inertia-bench/force-calibration.json) · [Force reduction](inertia_gain.py)
4. Compare the external and added-inertia intervals. A missing force record leaves the result unconfirmed. Inconsistent records fail. A boundary-straddling result is indeterminate. Only concordant in-range observations qualify a serial for this installation. Keep raw observations, calibrations, qualification evidence and ordered serials together. The estimator reads measured channels independently of the synthetic plant's planted values. [Raw acquisitions](generated/inertia-bench/samples) · [Serial and layout receipts](generated/inertia-bench/installed.json)

## Benchmark findings

![Recovered spindle inertia intervals and the independent torque check](generated/inertia-bench/inertia-qualification.png)

| Serial | Hidden inertia | Recovered inertia | Added-inertia interval, kg·m² |
|---|---:|---:|---:|
| SIM-J1 | 1.070 | 1.0680 | 1.0178–1.1174 |
| SIM-J2 | 1.090 | 1.0963 | 1.0506–1.1477 |
| SIM-J3 | 1.110 | 1.1106 | 1.0622–1.1630 |
| SIM-J4 | 1.060 | 1.0581 | 1.0104–1.1073 |
| SIM-J5 | 1.100 | 1.1017 | 1.0537–1.1524 |
| SIM-J6 | 1.105 | 1.1052 | 1.0607–1.1536 |

The narrower sweep admitted two joints and left four indeterminate. The wider sweep resolved five on the first attempt. J6 failed a prediction check and needed a second acquisition with tighter tracking. Both acquisitions are archived. The same repeat settings preserved the clock and gain fault rejections. The low (0.91) and high (1.28) controls were out of range. The near-limit 1.192 control was indeterminate. [Narrow sweep](generated/inertia-bench/narrow-band.json) · [Wide sweep and repeats](generated/inertia-bench/benchmark.json)

The most consequential fault was a gain shift that varied smoothly with reference load. A 2.87% outer-station shift made the high control look like a 1.0902 kg·m² joint. It passed the middle-station, frequency and amplitude checks. The independent force reference exposed the discrepancy and blocked installation. This result depends on the independent force chain, surveyed geometry, stable parasitic torque and repeatable trajectories. [Fault data and independent decisions](generated/inertia-bench/force-witness.json)

The existing AS5200L instrument-dial reader has a 12-bit angle output. Requantizing both independent angle acquisitions at two encoder zero phases made all twelve 12-bit cases invalid. All twelve 16-bit cases were indeterminate. At 18, 20 and 22 bits, all twelve cases at each resolution passed under the other simulated error assumptions. An additional twelve 18-bit control acquisitions tested the two zero phases on six adverse or boundary cases. None qualified. Digitizer resolution alone establishes neither absolute accuracy nor timing. Specify and calibrate the independent bench encoder separately from the dial reader. [Resolution experiment](generated/inertia-bench/encoder-resolution.json) · [Existing reader PCB](../../../triAct/electronics/rotor-reader/README.md)

## Loaded camera and HMS

Both arrangements bind the same ordered six serial receipts to individual MuJoCo armatures. A changed serial or axis order changes the assembly identity. The compact camera uses the registered 10 N tool force. The extended two-link camera field study uses zero external force. The compact sweep starts at the readback from the live interrupted task. The extended sweep starts at its nominal dock. The field test exercises eight directions at an 80 µm radius, all 64 combinations of fitted interval endpoints and a separate withheld plant for each direction. Each trial keeps the controller at the fitted inertia while varying the plant. The transverse allowance is 2.65 µm, half a sensor pixel. These sampled poses and directions define the scope of the result. [Compact layout](layouts/guided-camera/six-axis-360-ace-rack-f-inertia-sim.json) · [Extended layout](layouts/guided-camera/six-axis-180-2link-ace-rack-f-inertia-sim.json) · [Field trials](generated/inertia-bench/optical-transfer.json)

Changing the six modeled inertias exposed a loading failure on the approach to the microscope. The independent-axis controller put 14.0050 N·m on J2 against a 14 N·m installed holding allowance. The coordinated path reached the same registered dock with a sampled peak of 13.8878 N·m. Its small modeled margin makes physical load and cable measurements important. HMS now supports an explicit synchronized joint move. The calibrated microscope selects it during docking. [Dock and loaded round-trip records](generated/inertia-bench/dock.json)

The healthy real-Claude trial adjusted focus and illumination, streamed four two-frame bursts and made one camera correction. Independent replay measured a final error of (−0.109, −0.081) pixels. A second real-Claude trial encountered a supervised stop and acquired a fresh burst at rest. Image registration and encoder displacement agreed within 0.101 µm. Eleven exposures captured the arm moving. HMS retained the partial operation and Claude reported the residual without another correction. [Healthy replay](workcell/results/inertia-bench/center-isolated/replay.json) · [Interrupted replay](workcell/results/inertia-bench/stop-sync/replay.json)

The two-link arm used the same six serials to index the camera on a second recorded field. The first live attempt reached the 30-second operation deadline and Claude reported a fault. After the solver changes, the wrist move completed in 14.3 seconds. A separate live Claude session verified alignment from fresh frames at two stage positions. The image-derived residual was −1.009° against a 2° allowance. [Timed-out attempt](workcell/results/inertia-bench/roll-live/roll.json) · [Verified alignment](workcell/results/inertia-bench/roll-verified/replay.json)

The registered field sweep passed all 1,040 cases. Compact worst transverse error was 1.0061 µm and extended worst was 1.0952 µm. Maximum endpoint errors were 0.9309 µm and 0.6710 µm respectively. The initial registered sweep exposed a decomposition failure in the J4 feedback-lead stiffness check. The solver now computes its constraint basis using pivoted QR and verifies that the basis satisfies the constraints. The final reduction reruns the worst interval endpoint and withheld plant on each layout. [Replay summary and input hashes](generated/inertia-bench/qualification.json)

Profiling the separate 10 N approach found repeated sparse matrix construction and distance calculations on remote geometry. The solver now reuses the cable Jacobian's sparsity pattern. Conservative geometry bounds screen candidates before exact clearance calculations. Regression tests compare the sparse matrix with independently assembled dense coefficients, and the clearance results with exhaustive searches. The same default joint approach and return completed through HMS in 22.4 and 24.8 seconds on the test host. These are wall-clock observations for simulated operations, with a 30-second deadline. [Operation receipts](generated/inertia-bench/dock.json) · [Numerical regression tests](workcell/test_inertia_bench.py)

## Reproduce

Use the existing modular simulation environment with the repository, SDK, SimLab, module and workcell directories on PYTHONPATH. Use one BLAS thread per worker. Run from the modular directory. The optional live run requires the native IgH and Aravis fixtures described in the workcell guide, the recorded dataset, and Anthropic credentials provided through the environment. The offline verifier rereads the stored images and transcripts. [Workcell environment](workcell/README.md#reproduce)

```sh
python inertia_benchmark.py
python inertia_gain.py
python inertia_install.py
python inertia_resolution.py
python workcell/inertia_field_trial.py
python workcell/inertia_dock_trial.py
python inertia_verify.py
```

For a single specimen, use both acquisition files. The program writes the numerical fit and qualification verdict and returns success only for an in-range qualified result.

```sh
d=generated/inertia-bench
python inertia_fit.py "$d/calibration.json" "$d/samples/SIM-J1.csv.gz" \
  --force-calibration "$d/force-calibration.json" \
  --force-samples "$d/samples/SIM-J1-force.csv.gz" --out /tmp/ta90-fit.json
```

## First-article work remaining

Procure and inspect the bench parts and serial-numbered actuators. Finish and qualify the stationary support, line hardware, guarding, drive wiring, current and force acquisition, and independent encoder mounting. Measure tare, gain, timing, friction, temperature dependence and repeatability after remounting. Repeat the sweep and the force cross-check on each joint. Fit and enroll only qualified physical measurements, then measure loaded dock torque, path error, brake response, independent pose and trigger-aligned camera frames. Industrial release also requires the installation-specific stop, power, thermal, endurance, clearance and EMC work in the workcell plan. [Broader industrial validation](workcell/README.md#pending-industrial-validation)
