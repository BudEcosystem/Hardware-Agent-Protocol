# TA90-A C-mount camera head

A camera head for the six-axis arm carries a Basler acA1300-60gm housing on a removable bracket. The same head fits the compact arm and the extended camera arrangement. The normal HMS device exposes the sensor position and accepts leased Cartesian moves to the sensor center. Live Claude used this interface, focus and light knobs, and received GigE Vision images to center a recorded bead. Hardware qualification remains open.

| Deliverable | Files |
|---|---|
| Machining and inspection | [Bracket STEP](generated/camera-head/bracket.step) · [Head assembly STEP](generated/camera-head/camera-head.step) · [Two inspection sheets](generated/camera-head/installation.pdf) · [BOM](camera-head-bom.csv) |
| Compact, loaded configuration | [Manifest](layouts/guided-camera/six-axis-360-ace.json) · [156-solid STEP](generated/camera-head/loaded/six-axis.step) · [Editable Blender](generated/camera-head/loaded/six-axis.blend) |
| Two-link optical configuration | [Manifest](layouts/guided-camera/six-axis-180-2link-ace.json) · [162-solid STEP](generated/camera-head/optical/six-axis.step) · [Editable Blender](generated/camera-head/optical/six-axis.blend) |
| Live results | [Cartesian centering](workcell/results/camera-head/center-live/replay.json) · [Elastic camera roll](workcell/results/camera-head/elastic-live/replay.json) · [Loaded sensor placement](generated/camera-head/sensor-scan.json) |

## Geometry and service

All dimensions are millimetres in the terminal flange frame. The input mating plane is Z = 0 and the camera looks along +Z. The asymmetric bracket lies on the −Y side of the camera. The Basler drawing specifies the 29 × 29 × 42 housing, C-mount front, sensor plane and underside hole pattern. The CAD substitutes uniform-density housing and plug envelopes for their proprietary internal assemblies. [Basler mechanical drawing](https://docs.baslerweb.com/images/drawing-ace-gige-dimensions.svg) · [Camera specifications and mating connectors](https://docs.baslerweb.com/aca1300-60gm)

| Feature | Design |
|---|---|
| Terminal grip | Reuse the guided-arm fitting, saddle, cap, split liners and four screws. The fixed cable tail extends from the tool grip to the camera connector. |
| Foot | One-piece 6061-T6 bracket. Three Ø4.4 through holes on the carrier's Ø54 bolt circle at (X,Y) = (−27,0), (+27,0), (0,−27). Three M4 × 12 screws seat on the 6 mm foot and engage 6 mm. |
| Camera land | Y = −14.5, plate thickness 5.5. Two Ø3.3 through holes at (X,Z) = (±10,167) and one at (0,143.3). Three M3 × 8 screws enter 2.5 mm into nominally 3 mm deep holes. Inspect actual thread runout, screw tip and seating on the received camera. |
| Support | Two 3 mm ribs run from Z = 16 to 124. The central window has 7 mm end radii and center stations Z = 37 and 111. The blind intake slot and sharp internal foot corners require shop-agreed corner relief or a form operation. Preserve uninterrupted camera and carrier seating lands. |
| Optical stations | Camera rear Z = 128. C-mount land Z = 182. Photosensitive plane center (0,0,164.474). The exposed optical mount needs an instrument-specific relay. |
| Cable | The lead leaves the previous model at Z = 36. Two tangent R45 arcs shift its center to (−1.27,+6.7) at the plug. Added tail centerline is 43.90 mm. Minimum nominal inner radius is 41.25 mm. Both ends of this portion move with the head. Verify the actual formed curve and strain relief. |
| Connector | Candidate Telegärtner 100023040 / J00026A2003, T568B. Reserve 49 mm behind the camera. The 14 mm wide exterior envelope extends 6.5 mm toward the spare I/O and 13.5 mm toward the latch. As-mated protrusion, latch clearance, compatible strand construction and core insulation OD require confirmation. The selected jacket OD is within the manufacturer's listed range. [Plug drawing and termination limits](https://www.telegaertner.com/fileadmin/pdms_files/J00026A2003DP.pdf) |

The 20-solid head had zero nominal positive-volume overlap in all 190 pairs. Six driver approaches cleared the modeled components. With the three camera screws removed, seven axial withdrawal positions from 0 through 25 mm cleared the bracket and stationary plug. These checks model screw engagement by its core diameter. [CAD checks](generated/camera-head/head.json) · [Tool access and tolerance sweep](generated/camera-head/access-and-tolerance.json)

**Connector acceptance is open.** With a Ø13 keepout around the unused I/O receptacle, the nominal corner gap is 0.258 mm. A 0.25 mm relative shift toward the socket in each lateral axis creates 0.035 mm³ of overlap. For that error allowance and 0.5 mm working clearance, a 14 mm wide plug can extend at most 5.918 mm from its center toward the I/O in the first 6.3 mm behind the camera. Inspect a mated sample against that profile, or qualify a slimmer industrial termination. Verify latch retention, electrical continuity, PoE and repeated movement on the assembled cable. [Tolerance calculations](camera_head_fit.py)

### Inspecting the mated connector

Import the unused-I/O keepout STEP in the terminal flange frame and overlay it with the mated Ethernet plug. It encloses the Ø13 socket assumption at all combinations of ±0.25 mm lateral assembly offset, plus 0.5 mm radial clearance. It extends 6.8 mm from the rear face, allowing 0.5 mm beyond the modeled socket tip. The STEP was reopened and tested against four plug profiles. A 14 mm-wide profile extending 5.90 mm toward the I/O cleared it. At 6.00 mm the interference with the clearance envelope was 0.0754 mm³. Interference with this inspection envelope includes the reserved working clearance. [Keepout STEP](generated/camera-head/unused-io-keepout.step) · [Dimensional checks](generated/camera-head/access-and-tolerance.json)

Basler identifies the unused receptacle as Hirose HR10A-7R-6PB. Using an 11 mm flange and the circumscribed diameter of a 10 mm across-flats hex gives an orientation-independent component radius of 5.774 mm. Under the same plug-envelope and ±0.25 mm position assumptions the component-only gap is 0.669 mm. To retain 0.5 mm clearance with the proposed plug, the **entire installed I/O feature** must fit within Ø11.885 mm concentric with the modeled socket. Measure the camera boss, washer and any cover. The plug drawing distinguishes its narrower mating end from its housing but does not locate their transition relative to the Basler rear face once mated. The conservative Ø13 installation case remains open. [Basler camera interface](https://docs.baslerweb.com/aca1300-60gm) · [Hirose receptacle drawing and catalog](https://www.hirose.com/en/product/p/CL0110-0317-2-73) · [Telegärtner plug drawing](https://www.telegaertner.com/fileadmin/pdms_files/J00026A2003DP.pdf)

## Mass and structural response

The resulting modeled tool weighs **437.46 g**. Its center of mass relative to the flange is (−0.042, −4.077, 57.676) mm. That includes the carrier, bracket, fasteners, exposed jackets, 90 g camera allocation and a provisional 25 g field plug. The optical relay is outside this mass calculation. The twin loads the full spatial inertia, creates collision bounds for the installed geometry and applies the trial force at the C-mount land. The tool identity includes the inertia, bounds and optical datums. [Mass and inertia](generated/camera-head/head.json)

| Bracket under a 10 N C-mount load | Mass | Peak elastic displacement |
|---|---:|---:|
| Plain rail | 96.23 g | 0.544 mm |
| Full rail with two ribs | 117.22 g | 0.0718 mm |
| Windowed rail with two ribs | 99.55 g | 0.0817 mm |

The selected window saves 17.67 g relative to the solid ribbed rail. Its displacement is 85% lower than the plain rail for 3.32 g additional material. The calculation uses quadratic tetrahedra, nominal isotropic 6061-T6, the full underside clamped and a bonded camera land. The last mesh refinement changed the windowed bracket result by 0.40%. No credit is taken for measured friction or bolt preload. At the compact arm's reached pose the zero-preload linear arm, bearing, gear and bracket reference model gives 0.899 mm under the specified 10 N world force and 0.940 mm in the worst direction at 10 N. These compliance estimates and rigid-body controller readback measure different effects. [Three-mesh study](generated/camera-head/stiffness.json) · [Whole-arm compliance](generated/camera-head/assembly-stiffness.json)

The independent gravity load case includes bracket body weight and camera, field plug and exposed-tail weights acting through the camera land. It calculates translation and rotation at the photosensitive plane. The optical benchmark registers the deflected head at the starting pose and projects each subsequent simulated exposure using the change in head position and orientation. The assumed paraxial relay maps one recorded 0.2454 µm voxel laterally to one 5.3 µm sensor pixel, with equal refractive indices and axial magnification equal to lateral magnification squared. Installed relay magnification, field curvature and drivetrain sag need measurement. [Gravity response](generated/camera-head/gravity.json) · [Imaging model](workcell/elastic_camera.py) · [Recorded volume and spacing](workcell/dataset/recorded-bead/README.md) · [Camera pixel pitch](https://docs.baslerweb.com/aca1300-60gm)

## HMS and microscope verification

- **Loaded approach.** The compact arm moved all six axes under a 10 N world force at Z = 182 and returned. The twin checked 7,848 states. Minimum arm/table collision-envelope separation was 4.00 mm. This trajectory metric excludes internal connector fit, which has its own tolerance study. [Operation and readback](generated/camera-head/compact-motion.json)
- **Sensor positioning.** A leased 1 mm camera-plane translation moved all six axes. Simulated readback missed by 0.390 µm. The unreachable request preserved the prior joint positions. An injected inaccurate IK candidate also tested the independent 5 µm translation and 0.005° orientation acceptance conditions before position publication. [HMS scan](generated/camera-head/sensor-scan.json) · [Regression tests](workcell/test_camera_head.py)
- **Camera roll.** Live Claude compared the bead at two X-stage stations, corrected a hidden −54° registration and verified a −1.00° optical residual on the extended arm. The native GigE client delivered 1,210 exposures, 14 were retained, and reconstructed images differed by at most 0.785 digital counts RMS. Calculated bracket movement shifted the image by 0.273 pixel relative to its starting registration. The preceding rigid-head live run is retained for comparison. [Elastic replay](workcell/results/camera-head/elastic-live/replay.json) · [Rigid replay](workcell/results/camera-head/live-ace/replay.json)
- **Image-guided Cartesian centering.** On the compact arm, live Claude set focus and light using the independent knob devices, measured a bead at (11.87, 28.70) in a 48 × 48 image, then moved the sensor by approximately (−61.03,+27.44) µm. All six joints moved. The final center missed (23.5,23.5) by (−0.214,−0.122) pixel. The GigE client received 474 exposures and the grader reopened all four saved frames. Replay with the moved sensor matched the images within 0.758 counts RMS. Holding the camera at its starting pose gave at least 158 counts RMS on the post-move frames. [Live tools and operations](workcell/results/camera-head/center-live/center.json) · [Independent grade](workcell/results/camera-head/center-live/replay.json) · [Scripted control](workcell/results/camera-head/center-reference/replay.json)

All optical runs use a recorded fluorescent-bead volume, a native GigE Vision software camera on loopback, native simulated drive communication, and simulated instrument-side dial readings. The dock is registered to the recorded optical field. Physical camera electronics, native pixel rate, contact with the microscope and optical relay performance have to be tested on hardware.

## Cross-field centering and loss of vision

The compact arm used the same three primitive types and the same camera head across these runs. Focus and illumination came from separate spindle devices. Each live run used the public Claude Messages API, the HMS gateway and an Aravis camera on private loopback. The grader checked the model's tool inputs and final citation, reopened the 16-bit PNGs, reconstructed them from the pinned bead volume and measured arm pose, and decoded the dial and drive records.

| Live case | Observed result | Evidence |
|---|---|---|
| Second Liu bead, focus −37.5° | Initial centroid (33.57, 18.88) px. After a six-axis correction the signed error was (−0.147, −0.137) px. Four retained frames from 567 exposures. | [Run](workcell/results/camera-head/reverse-healthy-live/center.json) · [Replay](workcell/results/camera-head/reverse-healthy-live/replay.json) |
| Same bead, replay after the correction | The frame IDs continued advancing. HMS returned a read-only camera fault for identical samples. Claude cited the last valid frame and stopped. A separate attempted correction issued no arm operation and all six joint readbacks stayed equal. | [Run](workcell/results/camera-head/reverse-fault-live/center.json) · [Replay](workcell/results/camera-head/reverse-fault-live/replay.json) |
| Independent Zeiss LLS7 stack | The mean spot signals at 0°, 30° and 60° were 1394, 3440 and 1579 digital counts. Claude selected 30°, then centered the bead within (−0.109, −0.078) px. Ten retained frames from 886 exposures. The independent renderer matched within 0.773 counts RMS. | [Source and voxel calibration](workcell/dataset/recorded-bead/zeiss-lls7/source.json) · [Live replay](workcell/results/camera-head/zeiss-focus-live/replay.json) · [Reference controller](workcell/results/camera-head/zeiss-focus-reference/replay.json) |
| Zeiss focus sweep, then loss of vision | Claude selected the same focus, moved once and reported a fault on the verification burst. Eight valid frames were retained. Three rejected native exposures are archived separately and checked against transport hashes, sequence IDs and device timestamps. | [Live calls](workcell/results/camera-head/zeiss-focus-fault-live/center.json) · [Grade](workcell/results/camera-head/zeiss-focus-fault-live/replay.json) · [Rejected pixels](workcell/results/camera-head/zeiss-focus-fault-live/rejected-burst.npz) |

The Zeiss benchmark uses a virtual relay with one lateral source voxel per 5.3 µm sensor pixel and equal refractive indices. The recorded 0.145 µm lateral spacing gives about 36.55× magnification. The 0.200 µm section spacing gives about 0.267 mm of modeled longitudinal image displacement per section. Knob motion is calibrated in sections per degree for this fixture. The independent peak is five sections from the starting plane. The focus sweep tests selection among three given settings.

A second live Zeiss run compared all three focus signals in the order 0°, 60°, 30°. The order was chosen using the first Zeiss run. The strongest setting came last, making its burst eligible for the correction. The agent used **9 tool calls instead of 11**, retained 8 frames instead of 10, and required 7 verified drive setpoints instead of 9. The final signed error was (−0.108, −0.079) px. The scripted controller also took nine calls. A regression with the strongest signal at 60° requires a return move and a new burst. These call counts apply to this registered field and sequence. [Optimized live replay](workcell/results/camera-head/zeiss-sweep-live/replay.json) · [Scripted comparison](workcell/results/camera-head/zeiss-sweep-reference/replay.json) · [Original live sequence](workcell/results/camera-head/zeiss-focus-live/center.json)

Each correction consumes one successful two-frame observation. Changes to a dial, an attempted camera correction, or a failed burst require a new observation. The capture service checks adjacent images in the requested burst even if a newer exposure has already cleared the repeat counter. The fault criterion assumes an acquisition with native read noise, as in this benchmark. [Workcell](workcell/camera_center.py) · [Capture regression](workcell/test_workcell.py)

## Remaining acceptance work

1. Measure the camera, plug, bracket mass properties, grip and cable curvature. Resolve the plug-to-I/O tolerance condition before releasing the connector.
2. Build the windowed bracket. Inspect hole locations, 2.5 mm camera thread engagement, surface flatness, loaded stiffness and vibration. Characterize heat transfer from housing to bracket with the actual power and ambient conditions.
3. Define the optical relay for the actual trinocular port and its mount. A rolling camera must have mechanical freedom relative to the fixed microscope. Measure pupil, magnification, sensor location, field walk, focus shift, backlash and repeatability through the intended rotations.
4. Repeat Cartesian and optical tests on the instrument with independent metrology. The optical-task harness now has an installed-arm trial, fixed anchor schedule and CAD. Full-load routing, the emergency brake transient, cyclic cable life and electronics bring-up remain workcell-level items. [Motor harness evidence](motor-harness.md) [Workcell plan](workcell/PLAN.md)

## Reproduction

Use the CAD, finite-element and simulation environments described in the arm and workcell readmes. From this directory run the following in the appropriate environment. Each live acquisition uses a fresh output directory, the native IgH fixture and the authorized model credential.

```sh
python camera_head_cad.py
python camera_head_fit.py
python camera_head_drawing.py
python camera_head_trial.py
python camera_sensor_trial.py
python camera_head_fea.py
python loaded_scene.py --camera-head --step
blender -b --factory-startup --python-exit-code 1 --python loaded_scene.py -- --camera-head
blender -b generated/camera-head/loaded/six-axis.blend --python-exit-code 1 --python loaded_scene.py -- --camera-head verify
unshare -Ur -i python workcell/camera_center.py --agent claude --gige-loopback /tmp/hms-gige-loopback --out /tmp/hms-center-live
python workcell/camera_center.py --out /tmp/hms-center-live --replay
```

Add `--optical` to the scene commands and open the file under `generated/camera-head/optical/` to reproduce the extended arm's saved rigid optical pose. Use the job below to repeat the separate gravity-sensitive roll experiment.

```sh
unshare -Ur -i python workcell/camera_roll.py --layout guided-camera/six-axis-180-2link-ace --offset-deg -54 --elastic-head --agent claude --gige-loopback /tmp/hms-gige-loopback --out /tmp/hms-head-roll
```

For the held-out microscope tasks use a fresh output directory for each acquisition. Set the native IgH fixture library as in the workcell plan. Add `--replay-after-move` to inject loss of fresh pixels after the first correction. Replace `--agent claude` with `--agent reference` to use the scripted controller.

```sh
unshare -Ur -i python workcell/camera_center.py --field reverse-focus --agent claude --gige-loopback /tmp/hms-gige-loopback --out /tmp/hms-reverse
unshare -Ur -i python workcell/camera_center.py --field zeiss-lls7 --agent claude --gige-loopback /tmp/hms-gige-loopback --out /tmp/hms-zeiss
python workcell/camera_center.py --out /tmp/hms-zeiss --replay
```

## Image evidence during interrupted motion

A focused microscope task exposed a path error that endpoint checks missed. Starting from the registered dock under the recorded 10 N world load, the simulated camera received a 55.27 µm correction. A supervisor stopped it during motion. With independent joint torque gains the settled sensor lay 33.35 µm to the side of the requested line. Its bead moved from (14.20, 28.23) to (20.42, 32.13) pixels. The Y error increased during a correction intended to reduce it. [Original arm, images and stop receipt](workcell/results/stop-vision/reference/center.json)

The `move_sensor` action now synchronizes all axes with a quintic joint reference, uses the model mass matrix to convert requested acceleration to effort, and compensates the modeled gravity, passive forces and external loads. Its lease, torque, cable, bearing and clearance checks run during preflight. A caller can also supply `path_tolerance_um` to bound the modeled sensor's distance to the segment joining its observed start and requested end. The microscope centering task requests 2.65 µm, half a sensor pixel on this fixture. The bound applies to the admitted trajectory. Brake travel after an interruption is measured separately. Commanded orientation still has an independent endpoint check. [HMS device](device.py) · [Dynamics and path check](twin.py)

Testing five short optical corrections per arrangement reduced the maximum nominal sideways error from 37.98 to 0.23 µm on the loaded compact arm and from 42.53 to 0.27 µm on the unloaded two-link arm with the initial 375 ms ramp floor. A separate 500 µm move failed its 1 µm path allowance before the device published any movement. The same target passed a 5 µm allowance and finished within 0.04 µm. This case distinguishes a path requirement from a terminal position check. [Paired full-path measurements](workcell/results/stop-vision/paired-paths.json) · [HMS path rejection and readback](workcell/results/stop-vision/corridor.json)

In the image-stop fixture, each exposure after docking acquires the simulated joint angles through the HMS gateway. Each retained frame links its native PNG, the GigE sequence and pixel digest, the fresh joint observation and the dial readings. The replay locates moving exposures in the admitted two-millisecond trajectory, integrates the stop from its captured joint state, projects the pinned Zeiss voxels, and compares the native image against stationary, partially executed and completed motion. An additional image-only translation estimate uses phase correlation and intensity registration between the pre-move and post-stop images. It takes the sensor pitch as its only dimensional input. [Replay implementation](workcell/camera_interrupt.py) · [Raw-frame displacement tool](workcell/image_displacement.py)

![Microscope bead before, during and after interruption, with the cross-track comparison for both arms](workcell/results/stop-vision/optical-stop.png)

The orange cross marks the desired center and the blue circle marks the bead measurement. Each camera pixel represents 5.3 µm in the sensor plane. The modeled Zeiss relay samples a recorded lateral section spacing of approximately 0.145 µm in specimen space. The stopped arm publishes its last moving pose while integrating braking and then publishes the settled pose. The image evidence covers the approach and settled field. Physical exposure timing and images throughout deceleration require correlation on the instrument.

### Sensor ramp and calibration range

The initial 375 ms ramp used the same reflected rotor inertia in its controller and simulated plant. With independent ±10% perturbations of the six plant inertias, 36 of 64 combinations remained within 2.65 µm on the recorded 55.27 µm correction. The worst reached 6.60 µm. The study varied the plant mass matrix while keeping the controller at its nominal calibration and keeping the remaining force model fixed. A 1.0 s ramp passed all 64 combinations on that correction, then exceeded the tolerance on the extended arm at the field boundary. [Perturbation model and results](workcell/results/stop-vision/inertia-sensitivity.json)

The selected minimum ramp for `move_sensor` is 1.25 s. Both arrangements were tested at 80 µm radius in eight directions 45° apart, with every sign combination of the six independent inertia errors at each direction. Across the 512 compact cases under 10 N, the largest sideways error was 2.039 µm. Across the 512 unloaded two-link cases it was 2.284 µm. The largest terminal position errors were 0.931 and 0.671 µm respectively. This adds 875 ms to the initial minimum ramp time. The results sample two installed arrangements, two load conditions and the corners of one assumed inertia range. They establish no continuous bound on the full workspace or on an as-built actuator. [Field study](workcell/results/stop-vision/field-boundary.json) · [Limiting cases and live operation IDs](workcell/results/stop-vision/validation.json)

Live Claude used the selected ramp for two tasks under the same 10 N load. In the uninterrupted trial it adjusted illumination and focus, corrected the camera and finished 0.136 px from the field center. In the interruption trial HMS canceled its 55.28 µm correction with a partial effect. The camera settled 21.13 µm from the start, including 3.39 µm after the supervisory stop request. Claude requested fresh images, identified the canceled operation and reported the remaining offset as (−5.78, 2.73) px. It issued no further motion. [Completed centering and replay](workcell/results/stop-vision/ramp-1250-centered/replay.json) · [Interrupted acquisition and model turns](workcell/results/stop-vision/ramp-1250-stopped/center.json)

The interruption trial retained nineteen native images, including eleven during the approach. Reprojection fitted each within 0.79 digital counts RMS. Modeling a stationary camera left at least 334.5 counts RMS error after the stop. Modeling a completed correction left at least 363.8 counts. Image-only registration measured a sensor shift of (−18.08, 10.66) µm, about 0.14 µm from the simulated encoder projection onto the dock plane. The rendered source and the Aravis camera timestamp were 5.55–43.46 ms apart. Applying the later device timestamp to the admitted trajectory could shift the pose assigned to the retained moving images by up to 1.29 µm. Each new diagnostic frame carries its optical source pose acquisition time. These measurements concern image-plane translation. Axial displacement and rotation require independent witnesses on the first article. [Frame and clock replay](workcell/results/stop-vision/ramp-1250-stopped/replay.json)

### Reproduction and first article

Run `camera_center.py` in the optical workcell environment with `--layout guided-camera/six-axis-360-ace-rack-f-coupon-sim --field zeiss-lls7` and the native GigE fixture. Use `--interrupt-correction` to supervise the first correction, `--coupon-load` for uninterrupted loaded centering, and `--agent claude` for the live inference path. Use a fresh output directory for acquisition. `camera_center.py --replay --out DIR` rechecks the stored images and receipts offline. Run `sensor_tracking_trial.py`, `tracking_inertia.py` and `tracking_field.py` for the path and inertia studies.

On the first physical article, immobilize a calibration bead or fixed fiducial, register the camera axes and calibrate sensor pitch independently. Record raw exposures at fixed focus, illumination and gain together with the encoder angles, drive command, supervisory stop trigger and exposure timestamps on a common timebase. Use `image_displacement.py BEFORE.png AFTER.png --pitch-um VALUE` on the same field. It reports image translation in pixels and sensor translation in micrometres. Confirm field identity, magnification, correlation and repeatability with known stage shifts before using the result as a release measurement. Fabricated-joint inertia, friction, gearbox compliance, servo latency, camera exposure and structural motion remain unmeasured.
