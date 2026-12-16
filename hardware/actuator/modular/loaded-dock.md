# Loaded microscope dock

The compact TA90 assembly can reach the same registered Zeiss field using a second joint configuration. At the original dock J2 needed 13.888 N·m under the registered 10 N tool force. After matching the **loaded** optical pose on the second branch, J4 was the most heavily loaded joint at 7.870 N·m. Both values include cable reactions and installed hardware. The existing holding allowance is 14 N·m. The joint order, module clocks, six serials, rack, terminal equipment and purchased quantities are identical for the two poses. [Assembly manifest](layouts/guided-camera/six-axis-360-ace-rack-f-inertia-sim.json) · [Installation BOM](generated/motor-harness/rack-f/configured-bom.csv)

![The two dock poses and their six holding torques](generated/loaded-dock/arrangement.png)

## Installation and commissioning

Use the compact F rack installation, the registered cable cuts and the TA90 index marks. Joint numbers run from the anchored base toward the sensor. A positive angle uses the joint's local positive Z axis. Positions below are model commissioning setpoints. The physical index, optical datum and force must be measured on the article. [Dimensioned rack installation](generated/motor-harness/rack-f/installation.pdf) · [Arrangement sheet](generated/loaded-dock/arrangement.pdf) · [Editable Blender assembly](generated/loaded-dock/motor-harness.blend)

| Joint | Original registration | Compensated command |
|---|---:|---:|
| J1 | 6° | 22.984193° |
| J2 | −7° | 8.411102° |
| J3 | 10° | −7.007636° |
| J4 | 8° | 21.774267° |
| J5 | −9° | −9.122692° |
| J6 | 15° | 13.449176° |

The world force vector is (9.19574, 3.77446, −1.09173) N at the registered load point. The absolute loaded sensor registration is (387.63291, 115.63909, 860.81006) mm in the bench frame. The calibration contains the full orientation matrix, joint order via the assembly digest, local derivatives and force. Each acquired run archives the calibration used for replay. The Blender scene contains the rigid assembly, twelve installed lead curves, six carriers, 39 frame members and a separate frame for the registered loaded sensor. [Calibration](generated/loaded-dock/calibration.json) · [Blender readback](generated/loaded-dock/blender-readback.json)

HMS checked the assembly identity, acquired a lease, executed a synchronized move from home, read back the six positions and returned to home on a second operation. The harness solver sampled 90 stations in each direction. Both directions passed, with 7.870 N·m maximum modeled holding torque. On the recorded host the two operations took 17.8 and 17.9 seconds. A separate commissioning attempt exceeded the existing 30-second deadline during concurrent numerical studies. Host scheduling and dry-run time are relevant to deployment. [Approach and return operations and trajectory](generated/loaded-dock/commissioning-path.json) · [Deadline result](workcell/results/loaded-dock/tracked-live/failure.json)

## Why the pose changed

A bounded six-axis inverse-kinematics search converged from 159 of 161 initial configurations and found three distinct rigid solutions. The high-torque alternative failed the 14 N·m check at J2. The low-torque alternative passed nominal cable and collision checks, but its loaded sensor was displaced **639 µm** from the old registered field. Resetting the optical origin after the move would conceal this error. The workcell preserves the original world registration. [Search, wrenches and iteration history](generated/loaded-dock/branches.json)

The quasi-static forward calculation balances subtree gravity, the applied tool force and all twelve measured-by-simulation cable clamp forces and couples at each cut. It combines the catalog piecewise gearbox torsion law, output-bearing tilt at the modeled bearing center, the guided elbow's six-component compliance matrix, and the camera support's gravity sag. Shaft-axis moment is independently compared with the installed holding torque on each joint. Iterating the joint commands matched the old loaded pose to within 0.001 µm in this model. That number is a solver residual. The model omits joint mounting compliance, distributed self-load deflection of the passive bodies, backlash, dynamic structural vibration and temperature effects. [Load model](workcell/dock_compliance.py) · [Elasticity inputs](generated/guided-elbow/stiffness.json)

The force study varied cable cut by ±2 mm and the fitted bending stiffness and sleeve modulus across their stored bounds. Opposing bounds were assigned independently to the leads when estimating clearance and torque. At the original dock the torque-limited reserve for an additional force from any direction at the same point was 0.122 N. At the compensated dock it was 16.104 N. The smallest of the five sampled new approach stations was 12.382 N, at home. These numbers measure static joint holding reserve at fixed poses. Bearing capacity, attachment strength, drive dynamics and cable motion under extra force require separate assessment. [Per-axis sensitivity, material cases and limiting directions](generated/loaded-dock/load-envelope.json)

## Optical and agent validation

The camera controller first used rigid sensor commands from the compensated starting pose. Those commands passed the recorded centering task, but only 260 of 520 field cases met both the transverse and endpoint requirements. Worst transverse error reached 4.412 µm. The controller now solves for the desired **loaded sensor position and orientation** before issuing the ordinary rigid sensor command through HMS. It evaluates local elastic corrections only within 0.25° per joint of the commissioned dock. The commanded direction stays attached to the original sensor frame. [Rigid-command baseline](generated/loaded-dock/field.json) · [Controller and calibration](workcell/elastic_camera.py)

With loaded sensor tracking, **520 of 520 cases passed**. The sweep exercised eight directions at an 80 µm radius, the 64 corners of the six measured synthetic inertia intervals, and one withheld plant per direction. Worst transverse error was 1.026 µm and worst endpoint error was 0.685 µm against the 2.65 µm limits. The final verifier also solves the full static model at 21 trajectory samples on each limiting path. [Compensated field sweep](generated/loaded-dock/field-tracked.json) · [Independent validation](generated/loaded-dock/validation.json)

| Live Claude task | Independent result |
|---|---|
| Center a bead with the loaded arm | Adjusted focus and light, streamed the Zeiss field, moved the arm and cited a fresh final frame. Final signed error was (−0.091, −0.091) pixels. [Replay](workcell/results/loaded-dock/tracked-center/replay.json) |
| Inspect an interrupted correction | Measured the residual from fresh pixels after the supervised stop. Independent image registration and rigid encoder displacement agreed within 0.592 µm. [Replay](workcell/results/loaded-dock/tracked-stop/replay.json) |
| Recover coarse registration on a softer simulated specimen | The plant used 90% of nominal gearbox, bearing and passive-part stiffness at both the original and new dock. The agent and arm controller retained nominal calibration. The in-focus bead required 99.36 µm of correction, beyond the arm's 80 µm field. Claude turned the microscope stage Y dial to 40°, acquired a fresh pair, requested a (−23.2, 40.9) µm arm correction and reached (−0.070, −0.085) pixels. [Tool calls and saved frame identities](workcell/results/loaded-dock/soft-live/center.json) · [Replay](workcell/results/loaded-dock/soft-live/replay.json) |

The stiffness perturbation is an assumed test condition. Eight combinations of independent ±10% gear, bearing and passive-part stiffness shifts produce up to 13.19 pixels of lateral registration error before optical recovery. Live trials use the Anthropic API, pinned recorded microscopy data, real HMS gateway operations, native drive-domain exchange and GigE loopback. The arm, microscope, optical projection and sensors are simulated. A physical transfer must compare both poses on the same surveyed target under the same measured load. [Stiffness cases and frame-by-frame image reconstruction](generated/loaded-dock/validation.json)

## Reproduce

Use the existing [workcell environment](workcell/README.md#reproduce). From the modular directory, generate the calibration first. The calibrated loaded compact workcell selects it during commissioning. Use the acquisition commands with a fresh destination and a configured native Aravis executable. The stiffness challenge enables the stage X and Y dials for coarse correction. The normal acquisition retains focus, light and fine camera motion.

```sh
python workcell/dock_branch.py
python workcell/dock_load_trial.py
python workcell/dock_field_trial.py
python workcell/dock_field_trial.py --track-loaded
python workcell/dock_route_trial.py
python workcell/dock_drawing.py
blender -b --python-exit-code 1 --python harness_scene.py -- rack-f loaded-dock
blender -b generated/loaded-dock/motor-harness.blend --python-exit-code 1 --python harness_scene.py -- rack-f loaded-dock verify
unshare -Ur -i python workcell/camera_center.py --layout guided-camera/six-axis-360-ace-rack-f-inertia-sim --coupon-load --soft-specimen --field zeiss-lls7 --agent claude --gige-loopback "$GIGE_FIXTURE" --out /tmp/ta90-new-specimen
python workcell/dock_verify.py
```

First-article commissioning still needs actual serial inertia, measured cable and sleeve properties, loaded compliance, target-camera registration, exposure timing and controlled stop correlation. The assembly's thermal, endurance and industrial release work remains open. [Spindle metrology and pending tests](inertia-bench.md#first-article-work-remaining)

## Operation with uncertain process force

HMS now checks an enrolled force radius throughout the simulated trajectory and retains per-axis path maxima in the operation receipt. At the original A, a 1 N radius rejected joint, flange and sensor moves. Redirecting the nominal 10 N force by 6.255° and re-solving both configurations preserved the fixed gauge datum and admitted the full microscope sequence at 1 N. The physical loading fixture has a two-line arrangement, an optical clearance study and a preliminary yoke mass ceiling. [Calibration, experiments, native layout and open qualification](workcell/inspection_carrier/load-admission.md)
