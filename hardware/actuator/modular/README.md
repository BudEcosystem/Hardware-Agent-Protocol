# TriAct modular arm

[Installed four-axis build order, clock angles and STEP checks](generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/post-clamp/cable-spans/root/cabinet/guided/roboflex-25469/installed-hardware/arrangement.json) · [Assembly schedule](generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/post-clamp/cable-spans/root/cabinet/guided/roboflex-25469/installed-hardware/primitive-order.csv)

The [current design review](generated/post-mount/review/README.md) links the assembled arm, exploded joints, PCB layouts, BOM, fit STLs and editable design files. The [four-station guide](generated/post-mount/positioning/station-guide/README.md) uses the existing pickup journal to meet the modeled 10 N transverse-load case and includes a recorded-specimen inspection through HMS. The [actuator specification](actuator-spec.md) and [nMotion candidate comparison](nmotion-chd.md) cover torque, mounting and first-article decisions.

A folded TriAct arm on a modeled XYZ carriage now connects all 126 inspection sites with two structural primitive types. Five identical optical cartridges mount to one keyed tool block. The installation report tracks the measured trajectory, optical commissioning, microscope trials and outstanding hardware work. [Full carriage benchmark](generated/scanner-carriage/resurvey/README.md) · [Original carriage design](generated/scanner-carriage/DESIGN.md)

Build the moving chain from **one rotary joint, one straight link and one right-angle elbow**. Every output fits every input at four angles. The six-axis arrangement uses only joints and elbows. The same joint can operate a fixed instrument spindle on its own. The bill counts the commercial actuator, bearings inside it, machined parts and fasteners inside each module. The anchor, end tooling, cables and drive cabinet belong to the installation.

Both calibrated slides have completed four-knob inspections with live model inference, independent pixel replay and timely camera delivery. The complete workcell remains on hold at its 4 ms drive timing gate. [Current design, test status and outstanding work](workcell/PLAN.md#current-build-and-verification-status) · [Controller replacement](workcell/results/native-restart/README.md) · [Workstation timer measurements](workcell/results/wake-timing/README.md)

The simulated drive master and powered slave now exchange native process data across process boundaries. A suspended slave exposed an expired first-move command, and the revised fixture rejected it before any station acted. The same generic HMS gateway also completed an independent indexing-gauge inspection and rejected a broken conductor. [Traces, design checks and outstanding timing qualification](workcell/results/distributed-domains/README.md)

The 8°/s microscope profile has now completed four-knob inspections on both calibration slides across the tested workstation configurations. In a supervised controller crash, the camera published 69 additional frames while HMS held the interrupted move. The 4 ms drive deadline remains open. [Camera, optical compute and controller evidence](workcell/results/mapped-camera/README.md)

An independently powered simulated drive now keeps advancing through master loss. Real Qwen/HMS trials tested a controller kill, replacement and four-knob inspections. A 40 ms local watchdog and an 8°/s stage-X profile kept the largest measured shift inside three pixels in all 72 re-exposed sequences at that speed. [Native traces, failed controls and first-article gates](workcell/results/powered-slave/README.md)

The isolated drive controller completed 100 four-station groups during a 400 ms microscope application stall. This campaign also rechecked all 36 STEP mates, four HMS arm layouts and the microscope and index-gauge boards. [Controller, fit and electrical qualification](workcell/results/drive-process/README.md)

A dedicated drive thread issued a local four-station stop during a microscope application pause. Holding the Python interpreter lock delayed that stop by 241 ms past the camera deadline. [Native traces, editable motion study and controller qualification](workcell/results/drive-thread/README.md)

The live microscope camera now integrates measured downstream knob motion over its shutter interval before sending each image over GigE. Both calibrated slides completed four-knob Qwen inspections. An injected long exposure produced a saturated frame and an HMS stop. [Pixel replay, fault image and timing trials](workcell/results/live-shutter/README.md)

The separately clocked microscope fixture completed two more real-model inspections with all 1,266 frames on time. A 2.5 s camera outage exercised the drive stop and independent dial readback. The workstation still missed 4 ms drive deadlines. [Timing, shutter replay and editable Blender motion study](workcell/results/drive-clock/README.md)

Two real Qwen microscope inspections used the same three-primitive kit and generic HMS gateway to identify the installed axes, center the field and select focus. Both met the optical limits. Some streamed frames missed the 100 ms delivery deadline. [Optical commissioning](workcell/results/stage-identity/README.md) · [Complete-stream results and outstanding timing limits](workcell/results/stage-timing/README.md)

The kit also drives an industrial indexing gauge with an eccentric end tool. The same flag ran on four arrangements at four indexed tool clocks. The six-axis version exposes the tool working point through HMS, and live Claude trials used independent through-beam observations to detect installation and wiring faults. [Rigid-tool format, drawings, STEP, Blender and verification](index_gauge/README.md) The supervised electrical version now detects an opened signal lead even when a missing flag would produce a valid-looking digital signal. [Revised PCB and controls](index_gauge/line_board/README.md)

The stage-X fixture now has a separate brake-release controller, a routed interposer and a checked STEP and Blender assembly. Two real Claude runs through HMS interrupted the simulated fixture while moving and verified the stopped field with camera and shaft images. The three moving primitives and their arrangement spec still apply across devices. [Design, fault campaign and physical acceptance items](workcell/direct_access/transmission/loaded_stop/drum_brake/catalog_drive/readiness/README.md)

The stage-X brake now has a catalog actuator candidate, dimensioned rail mount and adjustable linkage. Two real Claude/HMS inspections used its modeled current-limited closing time. Commissioning must establish hot clearance and detect supply inrush before allowing motion. [Catalog selection, BOM, CAD and end-to-end results](workcell/direct_access/transmission/loaded_stop/drum_brake/catalog_drive/README.md)

A local stop now deenergizes the stage-X brake in simulation even if both optical phases freeze. Two live Claude/HMS inspections retained the field in opposite load directions. A 4 ms delay before the local stop already exceeded the three-pixel limit in three camera comparisons. [Circuit, populated Blender and STEP, test results and physical work](workcell/direct_access/transmission/loaded_stop/drum_brake/run_permit/README.md)

A drum pin and fixed bridge contained a 40 g support loss in both directions when both optical channels froze. Live Claude/HMS trials distinguished a retained load from a failed microscope inspection. [First-article design, impact comparison and evidence](workcell/direct_access/transmission/loaded_stop/drum_brake/sector/README.md)

A separate optical readhead and compiled brake monitor now run against the load drum in simulation. Two live Claude/HMS experiments held a dropped support load. The new package includes the routed PCB, fabrication files, machined bracket, Blender assembly and frozen-sensor failure controls. [Optical head and results](workcell/direct_access/transmission/loaded_stop/drum_brake/optical/README.md)

A proposed load-side brake held the 40 g support-loss fault in 130 simulated stops. A live Claude/HMS trial also interrupted a still-powered stroke and retained the load. The nominal brake still exceeded the optical field budget. [Fixture design and tests](workcell/direct_access/transmission/loaded_stop/drum_brake/README.md)

A real Claude/HMS session centered the balanced stage-X phantom to within 0.14 px using the 1.25° profile. A 40 g support-loss fault exceeded the dial travel limit in simulation. [Timing, captured images and physical release limits](workcell/direct_access/transmission/loaded_stop/stage-latency.md)

Gateway-only loss has been tested while the stage remains powered. A 2° per-command profile prevents queued follow-on movement during an outage. A separate live Claude run centered a specimen feature using measured stage feedback. [Stage profile and experiments](workcell/direct_access/transmission/loaded_stop/gateway-loss.md)

An encoder-only restart can now be exercised while the HMS gateway stays online. Live Claude trials covered a blocked stale withdrawal and a fault during partial extraction. [Operation evidence and section drawing](workcell/direct_access/transmission/loaded_stop/encoder-restart.md)

A camera on the stage-X fixture can now recover the simulated wrist angle after its encoder counter resets. Eight real Claude/HMS trials include a healthy withdrawal and an optical reference error detected by the loaded shaft. [Wrist datum, drawings and trial results](workcell/direct_access/transmission/loaded_stop/output_reader/README.md)

The shared pickup's double-D socket has 33.84° of nominal angular free travel between opposite contacts. The installed model now exercises this clearance against the four microscope knobs and tests wrist registration after a blackout. [Cross section, controller comparisons and live trials](workcell/direct_access/transmission/loaded_stop/wrist-reference.md)

A real Claude client also recovered the shared four-knob arm after a simulated site-wide blackout. In seven stage-X trials it withdrew once, kept a backdriving load seated, and inhibited motion on five faults. [Live recovery trials, independently reopened images and outstanding bench tests](workcell/direct_access/transmission/loaded_stop/site-loss.md)

The latest stopped-inspection run connects the six-axis arm, microscope focus, paired camera streams and a four-probe bench gauge through HMS. A real Claude agent detected an injected camera mount slip. The package includes the gauge CAD, drawing, BOM, measured simulation clearances and remaining industrial qualification. [Carrier and results](workcell/inspection_carrier/README.md)

The removable two-line camera yoke now has a registered arm manifest, complete STEP and Blender assemblies, coupled stop tests and live HMS home-field trials. [Design, measurements and remaining release work](workcell/inspection_carrier/yoke/README.md)

The brake-equipped J5 retains the three-primitive interface. The latest package includes the full arm CAD, a coil measurement PCB, controlled-stop tests and a live loaded A/B microscope trial with independent optical and housing measurements. [Brake assembly and verified A/B inspection](workcell/inspection_carrier/retainer/README.md)

The four-spindle arrangement also completed a recorded-specimen inspection with live Claude, the HMS gateway, four native dial readers, simulated IgH drive domains and GigE Vision camera transport. Two of three new Zeiss acquisitions passed with both controllers. The third failed target qualification before motion. [Adaptive optics, drive reversal tests and outstanding work](workcell/README.md#adaptive-focus-survey-and-verified-positioning)

A subsequent live Claude inspection of the dim AC−155 field operated the four knobs and received 1,619 full-format frames at 10 frames/s. Source-image replay and the 100 ms host delivery deadline both passed. [Dim-field commissioning and physical acceptance items](workcell/README.md#timed-dim-field-inspection-and-full-camera-readout)

The four-spindle workcell also completed two first-attempt live Claude inspections on held-out confocal tissue tiles with manual 3D labels. The two target centers were reached within 0.105 and 0.545 pixels. [Tissue transfer, true optical coverage and commissioning](workcell/README.md#manually-labeled-confocal-tissue)

A wider specimen window also recovered the large nucleus on development tile #19. The latest live Claude run moved four knobs and met the 100 ms host deadline on all 1,026 specimen frames after a software-camera polling correction. [Native specimen measurements and retained timing failure](workcell/README.md#native-window-for-the-large-nucleus-on-tile-19)

![Four assemblies rendered from the exported CAD](generated/arrangements.webp)

| Arrangement | Kit quantities | Demonstrated task | Editable assembly |
|---|---|---|---|
| Spindle | 1 joint | Rotate a simulated instrument dial and detect slip by comparing its position with the motor output | [STEP](generated/assembly-spindle.step) |
| Planar | 2 joints, 2 links, 3 elbows | Move a flange in a plane at fixed height | [STEP](generated/assembly-planar.step) |
| Spatial | 3 joints, 2 links, 3 elbows | Position the flange in three dimensions | [STEP](generated/assembly-spatial.step) |
| Six-axis | 6 joints, 5 elbows | Change world X, Y, Z and each orientation component about a working pose through a BHMS client | [STEP](generated/assembly-six-axis.step) |

The internally cabled six-axis camera arm uses the R45 elbow variant. The compact arrangement completed a loaded 10 N approach. Two optional straight links restored distal camera rotation under the stricter cable condition in a live Claude microscope trial. [Drawings, BOM, Blender assemblies and measured results](guided-camera.md)

The dimensioned Basler camera head adds a registered sensor center and windowed support to both arrangements. A live model moved all six axes to center a bead after adjusting focus and light. [Camera head drawings, BOM, bracket comparison and live microscope trials](camera-head.md)

Revision F completed the original 10 N approach and return, live Claude microscope centering and live camera roll with all twelve motor and feedback leads installed. HMS checks the moving cables against a stationary frame with 39 members. The modeled material range limits which stock can be qualified. [Revision F design, configured BOM, Blender, STEP and verification](motor-harness.md#revision-f-loaded-microscope-installation)

The cable qualification bench uses three identical roller cartridges. Blind synthetic measurements recovered four sets of cable and sleeve properties. The fitted arm completed the 10 N and live microscope tasks through HMS. [Fixture drawings, BOM, Blender, optical metrology and qualification results](motor-harness.md#cable-and-sleeve-characterization-bench)

The spindle calibration bench binds measured inertia intervals to each joint serial. Two installed camera layouts use these values in the dynamics model. The fixture includes a force cross-check for load-dependent current gain. [Bench CAD, BOM, recordings and live microscope tests](inertia-bench.md)

The paired-camera timing station measures when each camera exposed the loaded microscope field. The repeated passive PCB, clock firmware, bench carrier, Blender assembly and optical calibration fixtures add no parts to the arm's moving chain. [Design and test evidence](workcell/exposure_clock/README.md)

An inventory of **six identical joints, five identical elbows and two identical links** builds any one of the four arrangements.

These are engineering prototypes in CAD and simulation. The largest assembly has a modeled installed mass of **33.24 kg**, including the 250 g terminal load and installation allowances. It needs a rigid anchored support. The existing desk clamp and the microscope stand have no load qualification for this arm. The earlier five-axis desktop arm, controller and four tools have a separate design and drive system. [Desktop arm](../README.md) · [Microscope workstation](../../../triAct/README.md)

The four-spindle microscope workcell now includes an editable Blender assembly, a load-side torque gauge, an encoder disconnect PCB and live Claude trials through the BHMS gateway. [Workcell design and validation](workcell/README.md)

A loaded through-focus benchmark now covers focus-knob motion, dual camera acquisition and field measurement. Five live Claude runs include a mount slip and a moving reference. A four-probe housing inspection addresses the measured optical tilt limit. [Results, STEP inspection layout and remaining bench tests](focal-field.md)

The stopped housing gauge now runs through HMS alongside the focus scan. Raw probe counts, dual-camera pixels, carrier contacts and live model answers have independent replay. [Combined inspection and open physical work](housing-inspection.md)

The shared flange now has individual machining coupons and a clockable Blender assembly. The nominal joint admits a 0.379 mm excursion at a 130 mm transverse inspection radius between two opposing unloaded seats. The physical repeatability and its effect on each installed layout remain to be measured. [Coupon drawings, BOM, CAD checks and bench method](flange-coupons.md)

A live Claude trial also tested reassembly with the microscope stage locked. Centering one recorded bead left 8.35 µm of modeled displacement at a sensor corner. A separate stationary reticle let the controller correct both translation and roll, with a measured maximum of 0.154 µm at four reserved outer marks. An upstream refit exceeded the local travel range and withheld correction. [Reassembly trials, full sensor receipts and physical limits](workcell/README.md#microscope-registration-after-reassembly)

A loaded upstream refit moved the compact arm's camera field 1.103 mm. Live Claude recovered the lateral field in six HMS corrections. A separate simulated four-probe inspection detected the remaining axial shift. The two-link arrangement exceeded the installed holding allowance at one of the two dock poses. [Per-arrangement limits, optical and probe results](workcell/README.md#upstream-refit-under-10-n)

A two-seam service trial now covers both arm lengths and a slide that can move independently of the fixed optical witness. The compact assembly includes an editable 14-stop Blender replay. [Arrangement limits for all 444 signed pairs](flange-coupons.md#recommissioning-two-disturbed-interfaces) · [Live HMS results and tissue benchmark](workcell/README.md#two-seam-arm-refit-with-a-moving-microscope-slide)

The removable qualification slide has a three-beam displacement witness with a coating mask, fixed bridge, STEP and Blender assembly. Its HMS bench compares mechanical slide travel to recorded 60 nm biological sections. [Fixture and installed error budget](workcell/slide_witness/README.md) · [Optical return, field rejection and live model trials](workcell/README.md#fine-native-microscope-sections-and-independent-slide-metrology)

A coated slide with three measurement spots now has a registered support cassette. The compound-refit simulation compares two substrates and two clip arrangements, and three live Claude trials check that HMS refuses unreliable depth, recovers a stationary field and recognizes a displaced specimen. [Mechanics, fabrication files and bench acceptance](workcell/slide_witness/support/README.md) · [Live HMS results](workcell/README.md#slide-bending-during-a-compound-refit)

## Rearranging the kit

For a standard joint, link and elbow chain, generate the configured structural BOM and check the fastener service paths at the home pose. The original cap screw fouled the joint motor envelope during insertion. The revised kit uses four flanged M6 screws and four hardened washers per intermodule seam. Each checked arrangement includes a station-by-station insertion and driver direction. [Dimensioned service drawing, configured BOMs, STEP, editable Blender motion and physical acceptance items](generated/seam-service/README.md)

After changing an elbow clock, rediscover the assembly ID and inspect the installed seams. With scan verification enabled, opening the service contact or finding an incorrect clock invalidates fresh Cartesian readings, while the joint encoder remains available. Two commissioned configurations and a deliberately wrong assembly have signed seam images, real Qwen/HMS motion receipts and editable Blender geometry. [Arrangement verification and STEP files](generated/arrangement-identity/README.md)

The shared microscope pickup arrangement combines four rotary joints, two straight links and five elbows. Its three planar joints index and insert the horizontal wrist, which can revisit four passive controls without moving the base. [Arrangement, tooling, drawing and HMS evidence](workcell/direct_access/README.md)

The four passive microscope transmissions now have pinned instrument ends and registered bench anchors. In a live HMS fault test, friction alone drove an unpinned stage far enough for Claude to centre the image. The design adds a two-ended assembly gauge. [Drawings, BOM, Blender scene and fault receipts](workcell/direct_access/transmission/terminal/README.md)


The stationary commissioning reader now has a two-channel service input board. A brief opening between host polls invalidated an otherwise correct flange scan and stopped the live Claude microscope workflow. [PCB, Pico firmware, Blender assembly and validation](assembly_scan/service_latch/README.md)

A commissioning camera now reads paired marks on assembled primitive rims, including the anchor and tool ends. HMS can require that the observed module order, serials and quarter-turn indexes match the installed arrangement before admitting joint or Cartesian motion. A live microscope refit with a misclocked elbow stopped at the signed seam image. [Arrangement reader, marking artwork, BOM and qualification](assembly_scan/README.md)

A through-cabled microscope camera wrist uses one joint and two identical links. Its normal HMS motion path enforces the installed cable twist budget. The design package contains the terminal fittings, split clamps, part drawings, STEP assembly, editable Blender scene, failed elbow routing test and live camera-to-stage calibration trials. [Camera wrist design and validation](camera-wrist.md)

Copy a file in [layouts](layouts). List the parts in order from the fixed bench to the tool. The second number in each entry gives its clock angle in quarter turns about the incoming local +Z axis. For example, changing an elbow from 1 to 2 rotates its outgoing axis by 90°. A joint turns about local +Z, a link advances 130 mm, and an elbow advances 76 mm along Z and 76 mm along local X, then turns the outgoing frame 90° about Y. All examples assume a fixed horizontal mounting plane, gravity down world Z and zero degrees at assembly index. A change in geometry requires fresh CAD, mass properties and a new interface revision in the manifest. [Frame definitions](kit.py) · [Six-axis layout](layouts/six-axis.json)

Each layout declares the combined tool and object mass and its axial center-of-mass offset. The supplied examples use 0.25 kg at 70 mm. The simulator approximates this load as a 20 mm radius sphere. An offset payload, large tool body or external wrench requires its own inertia and collision model. Six axes give independent position and orientation near the demonstrated pose. The reachable workspace depends on the sequence and installation.

To choose the elbow angles for a specific six-axis task, supply a world-frame flange position, orientation and starting guess for inverse kinematics. This example searches four elbow stations, numbered from the base, and saves a layout you can send to the CAD generator or BHMS twin. Out of 256 index combinations, one passed the home, target and round-trip checks for this pose and starting guess. The numerical tolerances default to 0.25 mm and 0.05° and can be set per task. The search keeps the module order fixed. [Selection trial](generated/layout-selection.json)

```sh
cd hardware/actuator/modular
python select_layout.py layouts/six-axis.json --elbows 4 6 8 10 \
  --position-mm 226.57 93.40 858.28 --quaternion .71243865 -.04355988 .69889395 .04561747 \
  --seed-deg 6 -7 10 8 -9 15 --save-layout selected.json
```

### Two-link installation at the same microscope

The compact and extended arms can serve the same simulated microscope field using six rotary joints and five indexed elbows. The extended chain installs two 130 mm straight links downstream of J6. Copying the angles from the compact dock puts the longer camera 260.191 mm from the field. A 99-start bounded kinematics search found no rigid candidate at that fixed base. The following installation instead translates the entire two-link F rack in the bench plane. The microscope stays at its original coordinates. [Arrangement and search data](workcell/results/flange-reassembly/dock-transfer.json)

| Installation quantity | Model commissioning value |
|---|---|
| Translation of rack and all fixed lead anchors in original bench XYZ | −258.051 mm, −32.976 mm, 0 mm |
| J1 through J6, positive about each joint's local Z | +17.849811°, +8.044294°, −4.477478°, +23.757456°, −6.505874°, +15.760418° |
| Fixed field center in original bench XYZ | 387.633 mm, 115.639 mm, 860.810 mm |
| Largest modeled holding torque at the dock | 9.945 N·m on J4 under the registered 10 N tool load |

The editable Blender scene uses the relocated rack's local coordinates. It includes the original bench datum, the loaded sensor datum, all thirteen structural modules, twelve fitted cable spans and thirty-nine stationary rack members. The saved file was reopened and the world-space field marker, flange, cable and rack geometry checked. The layout specifies the indexed modules and serials. The drawing gives the rack offset and joint setpoints. The physical bench footprint, microscope envelope, service clearances, datum survey and fasteners still need installation-specific checks. [Installation drawing](generated/two-link-dock/installation.pdf) · [Blender assembly](generated/two-link-dock/motor-harness.blend) · [Blender readback](generated/two-link-dock/blender-readback.json) · [Arrangement definition](layouts/guided-camera/six-axis-180-2link-ace-rack-f-inertia-sim.json) · [Guided-arm BOM](guided-camera-bom.csv) · [Harness BOM](motor-harness-bom.csv)

At the relocated dock a live Claude agent commanded the arm through HMS after a 1.128 mm upstream refit. Six corrections restored the lateral field. The most displaced reserved mark on the final pair measured 0.987 µm. Independent projection put the worst sensor corner at 0.827 µm and the remaining axial offset at +211.10 µm. A separate four-probe simulation on the saved encoder states bounded depth at +203.09 to +221.86 µm. [Live replay](workcell/results/flange-reassembly/two-link-claude/replay.json) · [Eighteen received exposures and model transcript](workcell/results/flange-reassembly/two-link-claude/run.json) · [Post-run depth measurement](workcell/results/flange-reassembly/two-link-claude/depth-gauge.json)

The stopped housing gauge and recorded Zeiss specimen now close the axial loop after lateral recovery. The compact arm's positive seat ended 4.59 µm from its commissioned depth and the two-link positive seat ended 4.66 µm away. A moved fixture datum and missing probe exercised motion refusal. A neutral reseat verified the unchanged held pose without another arm move. [Axial return through HMS](workcell/README.md#axial-return-and-recorded-specimen-focus)

## Mechanical interface

**First-article joint correction.** The original upper post screws and washers interfere with the motor rim at all four stations. The revised ring and male-ended posts preserve the common flange and eliminate that interference. Use the revision-specific manifest, BOM and drawings for prototype procurement. [First-article joint and complete pickup arm](generated/post-mount/README.md)

| Feature | First-article specification |
|---|---|
| Face register | Ø96 mm common flange envelope. The joint rear plate extends to Ø152 mm. Output has a Ø48 mm pilot projecting 2.00 mm. Input has a Ø48.08 mm counterbore 2.25 mm deep. Measure both diameters and verify face contact on assembly. |
| Clock registration | One steel diamond pin at 34 mm radius on each output. The 3.98 mm tangential head has radial flats 3.40 mm apart and projects 3.5 mm. Each receiving face has four Ø4.02 × 4.5 mm pockets. The pilot centers the faces and the tangential pin registers rotation. Press the stem into the finished bore with the flats correctly oriented and inspect retention. |
| Fasteners | Four M6 × 1 on an Ø80 mm bolt circle, first hole 45° from the pin. Input holes are Ø6.6 through. Output holes show the Ø5 tap drill in STEP and require M6 threads. The nominal receiving flange is 10 mm thick. Confirm thread engagement, screw length, washer seating, surface condition and access with the actual fasteners. |
| Services | An Ø18 mm passage runs through the structural interfaces. The elbow changes direction with intersecting bores. Dress power, brake and feedback leads in external strain-relieved service loops until the actual connectors, bend radii and full-travel cable sweep are verified. |
| Joint | The commercial motor face sits 150 mm from the input. Housing rim holes use Ø118 mm PCD and the output uses Ø60 mm PCD. The output adapter seats on the nose. The braked actuator envelope is modeled at 115.5 mm axial length. Obtain the supplier confirmation drawing for the exact motor, brake, housing register and cable option before cutting metal. |

[Common interface inspection drawing (PDF)](generated/interface-inspection.pdf)

The nominal STEP check assembles every ordered module pair at all four indexes. It also probes the screw passages. A 1 mm lateral error and a 45° clocking error both interfere in the solid model. Physical flange runout, insertion force, pin wear and repeatability after reassembly still need measurement. Finish the pilot, bolt circle and registration features from one setup. Face the mounting lands after rough machining. Select pin fits and fastener preload with the shop for the actual alloy, finishes and service cycles. [Fit results](generated/fit.json) · [Parts and hardware](bom.csv) · [Rotary joint](generated/joint.step) · [Link](generated/link.step) · [Elbow](generated/elbow.step)

The optional **microscope cup tool** bolts to any common output. Its nose reproduces the existing TriAct spindle’s drive flats and keeper undercut. A Boolean comparison of the exchanged STEP geometry found zero material difference across that mating region. The 7075 blank weighs an estimated 221 g before the cup, keeper and mounting hardware. Weigh the complete tool before selecting a payload case. For microscope testing, support the spindle independently and characterize the cup torque and actual knob response. The cup-trial torque limit is a simulator assumption. The machined tool is rigid. [Tool STEP](generated/microscope-cup-tool.step) · [Profile measurements](generated/microscope-tool.json) · [Original cup fit and inspection dimensions](../../../triAct/design/service-fit/README.md)

## Drive and load model

For a known constant world-frame load, start the simulator or BHMS device with `--tool-force-n FX FY FZ` in newtons. The force acts at the declared payload offset. The device exposes the applied force and its world-frame point when configured this way. An end-to-end loaded six-axis round trip moved the flange 391.79 mm from home while retaining static reserve for 10 N in every direction along the sampled path. [Load study and operating limits](stiffness.md#static-reserve-with-gravity-and-an-applied-tool-force)

The editable Blender assembly and STEP model capture the six simulated joint angles recorded by HMS on arrival. The Blender scene includes the payload point and a world-frame force arrow. Both files show rigid geometry. Reopening the Blender file verified all 64 component meshes, the load point within 0.0001 mm of the HMS coordinates and the assembly bounds within 0.022 mm of the STEP export. These differences describe agreement between digital files. [Blender assembly](generated/TriAct-six-axis-loaded.blend) · [STEP assembly](generated/six-axis-loaded.step) · [Readback metrics](generated/loaded-blender-readback.json)

From this directory, rebuild the loaded STEP with `python loaded_scene.py --step` in the CadQuery environment. Build the scene with `blender -b --factory-startup --python-exit-code 1 --python loaded_scene.py` and check the saved file with `blender -b generated/TriAct-six-axis-loaded.blend --python-exit-code 1 --python loaded_scene.py -- verify`.

The first static stiffness study meshes the straight link and elbow STEP bodies and combines them with the nominal FHA gear and bearing stiffness. It predicts 0.702 mm of tool displacement under a 10 N force in the most compliant direction at six-axis home. The model accounting for gravity preload, piecewise gear stiffness and the bearing center predicts 0.704 mm at home. Both predictions await physical measurement. [Primitive mesh refinement, arrangement results and first-article method](stiffness.md)

The [rotary actuator specification](actuator-spec.md) consolidates torque, speed, current, brake timing, angular accuracy, mechanical stiffness and procurement status.

The reference drive is the braked **FHA-17C-100-L with C1024 feedback**. The manufacturer lists 3.2 kg with brake, 28 N·m continuous stall torque, 49 N·m brake holding torque, 1.09 kg·m² reflected output inertia and 100 ms brake closing time. These values depend on the specified drive variant and operating conditions. The simulation caps motor effort at 28 N·m and screens gravity at 14 N·m. The first dimensional drawing below supplies the mounting patterns. The engineering guide supplies the braked envelope and drive data. [Engineering guide, tables 12.1–12.3, 32.3 and 36.1](https://harmonicdrive.de/fileadmin/Downloads/Produkte/Projektierungsanleitungen/ED_FHA_C_E_1018853_11_2019_V03.pdf) · [Manufacturer mounting drawing](https://www.harmonicdrive.net/_hd/content/caddownloads/dxf/fha_actuators/fha-17c.pdf)

The simulation uses CAD mass properties, the catalog mass distributed over the commercial drive envelope, the reflected inertia, and allowances of 350 g per joint and 75 g per passive module for installation hardware. The screw, harness, connector and guard locations require the installed design. The software checks conservative outer envelopes for nonadjacent modules and table clearance every 2 ms of simulated motion. Adjacent mating faces are inspected separately in CAD. Each admitted step needs at least 3 mm modeled clearance. Drive travel is restricted to ±65° for this study. Cable travel, tool surroundings and people require cell-specific validation.

The bearing screen uses downstream gravity forces and moments at each commercial output bearing. It applies the guide’s single-load ceilings and combined equivalent-load equation at 15 rpm, 15,000 h and operating factor 1.2. A vertical spindle carrying a synthetic 500 kg load has zero gravity torque about its axis and fails the separate axial bearing check. Configured process forces and their directional uncertainty now enter the bearing calculation at each sampled pose. The static screen omits acceleration-induced bearing loads and impacts. Bearing life under the intended duty cycle and the capacity of the assembled structure need separate qualification. [Drive sizing guide, tables 36.1 and 57.4 and equations 56.4 and 57.1](https://harmonicdrive.de/fileadmin/Downloads/Produkte/Projektierungsanleitungen/ED_FHA_C_E_1018853_11_2019_V03.pdf)

A vertical spindle with one straight link passed a synthetic 450 N force-range screen. Adding a second identical link raised the equivalent bearing load bound to 4,635 N against a 4,122 N limit. A live Qwen/HMS indexing trial also withheld a sweep whose endpoints both passed. The arrangement selector now accepts nominal process force and uncertainty when comparing elbow clocks. [Arrangement comparison, editable Blender assembly, equations and operation receipts](generated/bearing-loads/README.md)

The brake trial cuts drive torque while all axes are moving at 10°/s, allows 100 ms of free coast and then applies a finite friction brake. The model includes a missing-brake control. A stopped BHMS simulation discards its unpublished trial pose. These are separate tests of mechanical coast and software stop semantics. The holding brake’s emergency cycle rating and the installation stop sequence need supplier review.

## What passed

| MuJoCo run | Result |
|---|---|
| Fixture pose grids | Spindle 5/5, planar 25/25 and spatial 75/125 accepted at angles −60°, −30°, 0°, 30° and 60°. The six-axis arm accepted 459/729 combinations on a narrower −10°, 0°, 10° grid. Every excluded configuration exceeded the gravity allowance. |
| Six-axis positioning | Starting from the working pose, a BHMS client requested each of three 2 mm translations and three 1° rotations relative to the same reference. Largest final error across these commands was 0.182 mm and 0.017°. These values describe the numerical controller and IK solver. |
| Shape of the workspace | All six pose directions are independent at the tested pose. Moving one upstream elbow in the three-axis layout by a quarter turn increases its home gravity requirement to 22.71 N·m, so the controller refuses that arrangement. A separate 20 kg payload case also fails the torque screen. |
| Support loads | At accepted six-axis grid points, the largest base gravity moment was 46.3 N·m. The largest individual bearing loads were 282 N axial, 226 N radial and 46.3 N·m tilting. Peak values can occur at different poses. These values are inputs for sizing the support, joints, and fasteners under combined static and dynamic loading. |
| Moving power cut | The simulated six-axis arm moved up to 1.82° before settling. The spatial arm moved 0.93° with its brakes and 48.24° with brakes unavailable over the 0.8 s trial. |
| Instrument readback | With a 30° request, a free dial reached 29.32°. With a resisting load above the assumed cup torque limit, the output turned 29.88° and the dial moved only 0.05°. An observation on the instrument is necessary to confirm instrument motion. |
| BHMS RPC | All four devices were discovered through a Unix socket. The server required a lease, rejected a stale configuration and wrong axis count, replayed the same operation key, and canceled a running simulation without publishing a late pose. A six-axis unreachable command failed with no change in pose. |

A second study sampled 2,048 six-axis configurations uniformly across ±65° per joint. The model accepted 175 endpoints, refused 1,871 on gravity torque and two on clearance. Three tested trajectories reached 379, 418 and 431 mm from home and returned. These samples describe the selected assembly and tool load. [Workspace plot](generated/workspace.png) · [Trajectories and joint angles](generated/workspace.json)

An official MCP client also discovered the six-axis device over the BHMS bridge, moved under a lease and read the simulated flange position. Its 2 mm X command ended 0.053 mm from target. [MCP trial](generated/mcp-trial.json) · [Cross-stack verification](../../../docs/validation/2026-12-01-modular/README.md)

[Raw verification results](generated/verification.json) · [Physics and limits](twin.py) · [Executed client and negative controls](verify.py)

A local Qwen3 4B model subsequently operated the six-axis twin through the MCP bridge and a BHMS gateway. With operator guidance it issued a leased joint move and read back all six positions within 0.019° of the request. In assisted Cartesian trials Qwen3 4B passed a 2 mm move on two fresh boots. Qwen2.5 7B passed a refusal with unchanged-pose readback. The validation report records skipped reads, false position reports and the host feedback used in each run. [Live model trace](generated/live-model-readback.json) · [Trial comparison](../../../docs/validation/2026-12-01-modular/README.md#live-model-on-the-modular-arm)

## Running the twin

From the repository root, install the Python SDK and the model dependencies in a virtual environment. The STEP files and inertial data are included. CAD regeneration additionally uses CadQuery 2.7.0.

```sh
python -m pip install -e 'sdk/python[mcp]' 'mujoco==4.0.1' numpy matplotlib pillow
python hardware/actuator/modular/verify.py
python hardware/actuator/modular/workspace.py
python hardware/actuator/modular/mcp_trial.py
python hardware/actuator/modular/device.py hardware/actuator/modular/layouts/six-axis.json --listen unix:/tmp/triact-arm.sock
```

To exercise a live model on the local Ollama server, run the following from the repository root with the named model available. The fixture prepares a fresh simulation for each run. A nonzero exit status records a failed model task, including an incorrect claim about actual motion. The assisted mode checks model proposals and returns corrective feedback from live observations. Both the unassisted and assisted transcripts are preserved in the validation report.

```sh
python hardware/actuator/modular/live_model_trial.py --task cartesian --review assisted --out /tmp/triact-live-move.json
python hardware/actuator/modular/live_model_trial.py --task unreachable --review assisted --out /tmp/triact-live-refusal.json
```

Use BHMS discovery to get the current device ID, its description and motion resource. Read the `assembly` property and acquire a lease on that resource. Send `move_to` with the assembly digest and a vector of joint angles in degrees. A six-joint layout also exposes `move_flange` with an absolute position in mm and a unit quaternion in world-frame `w,x,y,z` order. Supply the description digest and an operation key. Read fresh `joint_positions`, `tool_center` and, for the six-axis assembly, `flange_quaternion`. Position properties carry simulated evidence. Each simulator boot starts at fixture zero with a fresh device ID. The assembly digest identifies the declared revision, module sequence, clocking, terminal mass and offset. Physical assembly identification and encoder registration require independent sensing. [BHMS server](device.py)

To regenerate the mechanical deliverables and preview, run these from this directory. Use a separate CAD virtual environment if required by the platform.

```sh
python -m pip install 'cadquery==2.7.0'
python cad.py
python drawing.py
python check_fit.py
python verify.py
MUJOCO_GL=egl python render.py
```

For a changed layout, these commands simulate a complete joint move and export the CAD at its requested angles. Replace the example layout and angles with your own.

```sh
python twin.py layouts/six-axis.json --to-deg 6 -7 10 8 -9 15
python cad.py --layout layouts/six-axis.json --degrees 6 -7 10 8 -9 15 --step working-pose.step
```

The renderer also uses Pillow and DejaVu Sans. In the CAD exports the commercial drive is a mass and clearance envelope. Screw holes show their tap drills. The optional tool reproduces the Z13.00–19.20 mm slice of the original cup-driving spindle STEP, SHA-256 `5f987099b6337332c2b74313394aee4be6b9e8fbdb91c6c648fa7dc4c76c9400`. [Editable CAD generator](cad.py) · [Cup interface master](reference/triAct-cup-drive.step)

## Industrial first article

1. **Make one joint, one link and one elbow.** Inspect face flatness, perpendicularity, runout, pilot and key fit, bolt engagement and access, and the open cage’s stiffness. Refit each indexed orientation and measure angular and axial repeatability at the tool. Capture the serials, clock positions and measured transforms. Load-bearing parts in the estimate are machined metal.
2. **Commission the drive on a restrained fixture.** Use the supplier-matched servo amplifier and feedback interface for the ordered motor. The fixed five-axis RP2040 servo board uses a different electrical interface. Select a cabinet, protective earth, protected brake supply, feedback and power harness, cable strain relief, and a machine-level safety controller. Prove encoder direction, mechanical zero, travel stops, current limiting, brake release under supported load and stopped holding capacity. The modeled C1024 feedback needs a physical reference after loss of registration.
3. **Measure what happens on a stop.** Support gravity-loaded links during commissioning. Measure worst-case end-tool travel after drive, brake-supply, encoder or communication loss at the intended speed and payload. Verify the controlled-stop, torque removal and brake sequence for the chosen drive. Match protective distance and guarding to measured stopping distance. The catalog brake is a holding brake with limited emergency cycles.
4. **Qualify each installation.** Validate anchor loads, fastener preload and fatigue, backlash, temperature rise over the duty cycle, cable life, tool retention and external load forces. Enclose pinch points and verify tool clearance through the complete task. For the microscope, measure knob breakaway torque and allowable contact force on a surrogate before stand trials. Check image or dial displacement before crediting a completed instrument action.
5. **Release the cell against its use case.** Select the required accuracy, payload, speed, duty cycle, environment and safeguarding for that cell. Record measured pass criteria, risks and acceptance evidence before connecting a physical motion backend to BHMS. ISO 10218-1 covers the industrial robot and ISO 10218-2 covers the application and cell integration. [ISO robot requirements](https://www.iso.org/standard/73933.html) · [ISO integration requirements](https://www.iso.org/standard/73934.html)

The loaded six-axis installation now has stop trajectories from twelve measured simulation states, four retained-power ramp settings, separate motor and brake energy estimates, and a live Claude interruption over HMS. The worst nominal camera excursions were 41.22 mm after immediate drive loss and 30.07 mm under the selected controlled ramp. Physical stop qualification remains open. [Stop results and physical correlation procedure](motor-harness.md#loaded-stop-and-drive-power-reserve)

The compact loaded microscope can reach its original field using another configuration of the same modules. The commissioned branch reduced peak modeled holding torque to 7.87 N·m. A softer simulated specimen exercised coarse microscope-stage and fine camera-arm centering through live Claude. [Joint arrangement, Blender assembly and validated optical tasks](loaded-dock.md)

Paired reticle images now measure the compact arm's loaded lateral registration independently of its encoders. A stationary witness camera exposed a 69 µm error that followed the slide in the primary image. [Fabrication artwork, Blender target, inspection BOM and live HMS trials](registration-target.md)
