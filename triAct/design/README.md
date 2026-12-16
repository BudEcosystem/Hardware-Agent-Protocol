# TriAct_Micro_AF · Microscope retrofit design review

The current workstation retains the six-slide loader on the left and the hub on the right. Two toothed belts drive the original stage knobs. Eight removable forks secure the fitted motor cartridges. A common rear sleeve carries the iris and selector camera wiring past the loader plug, leaving the fine-focus clutch accessible. [Current complete Blender assembly](integrated-stage/review/Workstation.blend) · [Operator view](integrated-stage/review/Workstation.webp) · [Combined motion and service checks](integrated-stage/README.md) · [Cable routing and fit prints](distal-reader/cable-dress/README.md)

The optional manual-use sensor fits inside all nine cartridges. The installed assembly shows the paired optical sensors, the moving selector fork and its five short wires. [Nine-cartridge Blender assembly](clutch-reader/revision-b/review/Clutch-reader-B.blend) · [First-article section](clutch-reader/revision-b/review/First-article-B.png) · [Matched-fork drawing](clutch-reader/revision-b/cad/CR01B-finish-and-gauges.pdf)

The fitted review keeps all nine drives in their original locations, replaces the iris, photo-selector and condenser mounts, and reroutes two leads for manual access. The Blender timeline follows eight independent simulated camera exposures, with a 4 mm condenser sweep and a return to the original illumination plane. [Fitted workstation review](remote-linkage/README.md) · [Open the native file](remote-linkage/review/Linked-workstation.blend)

[Original six-page design review](review/TriAct-design-review.pdf) · [Original multi-scene assembly](review/TriAct.blend) · [Earlier objective harness study](objective-harness/review/operator-overview.png) · [Editable objective harness assembly](objective-harness/review/Harnessed-workstation.blend)

This concept fits multiple copies of one powered rotary cartridge to a manual trinocular microscope. Passive cups, offset belts and crank linkages adapt the drive to individual controls. The Gemko Labwell in the [prototype dossier](../TriAct_Micro_AF_Dossier.pdf) is the first reference instrument. The stand is a modeled approximation. Its new attachments have not been fitted to the physical instrument.

## Inspect the design

The six-slide loader stays left and the hub stays right. A removable vented cover sits over the loader electronics. The label reader detaches from its upright with one captive screw. A lift-out guide tucks the loader cable behind the microscope and saves 9.4% of desk area. The modeled workstation measures **990 × 487 × 343 mm** with both actuator plugs seated and the objective-reader USB lead parked on the hub. With both loader-cable plugs withdrawn it needs **1,006 × 487 mm** of desk space. Allow extra room for the host, camera and power leads. [Covered workstation and printable lid](loader-cover/README.md) · [Cable guide and plan comparison](loader-cable-guide/README.md) · [Open hub](hub-chassis/review/03-open-service.jpg)

The independent objective reader checks the identity and seating of the 4×, 10× and 40× barrels. Five keyed plugs sit under a removable lid on the hub. A single sleeve carries their twenty conductors from the stationary readhead. Insulated wires clear the full modeled nosepiece sweep by at least 1.17 mm. A detailed check puts the closest cam 0.304 mm from the modeled solder joint at J4 pin 3. Check that clearance through a complete rotation on the fitted stand before powering AX05. A simulated exposure during which the seat opened was withheld from the agent. Separate label-camera renders decoded the same slide at all three objectives. [Objective kit](objective-reader/README.md) · [Printable case](objective-carrier/README.md) · [Cable runs and cut list](objective-harness/README.md) · [Cam-to-solder clearance](objective-harness/review/cam-joint-clearance.json) · [Camera and objective evidence](../console/OBJECTIVE-READER.md)

The optional tighter cartridge keeps the same fitted cups, clutch travel and handwheel. Its modeled motor-to-cup reversal is 4.40° nominal, compared with 15.19° for the original drive. The remaining MCU clearance after the stated allowances is 0.39 mm. In a nine-drive batch, the closer fits and inspection add about ₹428–₹1,475 per cartridge. Torque, wear and fit at each microscope control need bench measurement. [Complete optional workstation in Blender](service-fit/workstation/review/Low-play-workstation.blend) · [Product views, CAD and manufacturing drawings](service-fit/README.md) · [Build alternatives](../electronics/TriAct-build-cost-INR.xlsx)

The scenes below belong to the original multi-scene concept file. Its **Library · Editable components** scene has a view layer per assembly. The powered modules share their core geometry. The file uses millimetres, packs its resources and opens in camera view. The [website asset bundle](review/TriAct-web-assets.zip) contains two MP4 studies and sixteen WebP images, including the fitted workstation, the inside of the hub and the objective wiring.

| Scene | Review material | What to inspect |
|---|---|---|
| 01 · Retrofit kit | [Product still](review/01-retrofit-kit.png) | Two matching cartridges, small and coarse adapters, local jog and physical stop. |
| 02 · Installed workstation | [Full installation](review/02-installed-workstation.png) | Loader at the left of the instrument, hub at the right, operator approach from the front. |
| 03 · Rotary actuator | [Transparent PNG](review/03-rotary-actuator.png) | Thumbwheel, side clutch selector, keyed cup and slotted reaction stay. |
| 04 · Rotary assembly | [Exploded view](review/04-rotary-assembly.png) | Grip, frame attachment, offset motor, gear train, output shaft and manual wheel. |
| 05 · Slide exchange | [Exchange detail](review/05-slide-exchange.png) · [Play the exchange](review/slide-exchange.mp4) | Play frames 1–312. The stage slide moves into cassette slot 04 and returns. At frame 164 the glass stays in the magazine while the gripper has withdrawn. |
| 06 · Hub connections | [Connector view](review/06-hub-connections.png) | One keyed drive-harness receptacle and the loader socket share the rear panel. Camera, host and power remain on the side. |
| 07 · Installed controls | [Control-side detail](review/07-installed-controls.png) | Independently driven stacked stage controls, focus drive and nosepiece collar. |
| 08 · Manual takeover | [Section view](review/08-manual-takeover.png) · [Play the clutch study](review/manual-takeover.mp4) | Play frames 1–120. A powered turn precedes release, a 120° hand turn and re-engagement at aligned dogs. |
| 09 · Rear transmissions | [Rear view](review/09-rear-transmissions.png) | Condenser, iris and optical-path linkages, torque reaction and cable routing. |
| 10 · Interchangeable cups | [Common drive and cups](review/10-interchangeable-cups.png) | Exposed drive output, small and fine drive faces, and the coarse cup with its soft cuff removed. |

## Physical design decisions

**One common power unit.** The nominal shell diameter is 52 mm. The hex output fits all three cups and the radial fork engages a groove in the shaft. Each rigid cup accepts one replaceable ribbed TPU cuff. Across nine drives this replaces 54 soft pads with nine cuffs. The three free rib-tip diameters are 15.5, 36.6 and 54.6 mm for the modeled 16.0, 37.1 and 55.1 mm controls. The nominal peak radial interference is 0.25 mm. The installed scene shows a seated shape, and scene 10 shows the relaxed coarse cuff. The snap bead and exterior splines retain the cuff. Actual preload and slip torque require a printed fit test. The coarse cup reaches past the coaxial fine knob. An offset belt keeps neighboring controls accessible where the pod would otherwise obstruct them. A slotted stay and captive M4 nut carry the reaction into a stationary mount.

**Nine mounted controls.** Coarse focus, fine focus, stage X, stage Y, nosepiece, brightness, aperture iris and beam-path selector connect to the eight-channel hub. Condenser height connects through a local auxiliary channel at the slide station. The eight pod leads and two focus-limit loops gather behind the stand into one jacket terminating in the keyed MICROSCOPE plug. Contacts 1–40 carry five circuits per axis. The two limit loops occupy contacts 41–44. The plug has two captive screws. The current connector and hood withdraw 22 mm straight back. [Measured mating geometry](stand-umbilical/README.md) The adjacent LOADER socket carries the separate extension link. Connector current, cable heating and loaded voltage drop remain electrical design inputs. Each pod retains its service connector. The ToupTek camera remains on the photo tube and both oculars are accessible. The concept includes upper and lower focus reference switches. Interchangeable cups and adjustable stays are the route to wider compatibility. Other microscopes will need dimensional intake, torque measurements and calibrated limits. The [control map](controls.md) distinguishes the Gemko dry brightfield setup from microscope-specific controls including field stops, filters and immersion service.

**Unattended slide exchange.** The six-slot station uses a screw lift with two guide sleeves, a spring-return comb at the magazine entrance, and an X/Y carriage with jaws that grip the label end. A separate stage-mounted servo opens the slide holder. On return, the holder closes on the seated glass before the jaws let go. It detaches for transport. The current cabled footprint is measured in the fitted workstation above. The study begins with a stocked cassette. Automated stock replenishment, optical cleaning and immersion-medium handling remain open parts of the full autonomy goal.

**Manual operation.** Each pod retains an external wheel. The vermilion selector separates the motor transmission from the hand-driven output. An 8 mm-radius fingertip probe has at least 5.4 mm clearance approaching the fine wheel from the right and tracing a 90° arc on its face. A straight reach from the front intersects the Stage X connector and other stage hardware. The modeled eyetubes are parallel at a nominal 63 mm spacing. The concept provides local jog and a separate stop at the hub. The switch circuit, retained calibration after manual interventions, unpowered behavior, actual hand clearance and required release force still need engineering and bench tests.

## Common service cartridge

The current gear set uses the same steel 17-tooth clamp pinion and bronze 45-tooth wheel across all nine axes. The exposed handwheel and clutch retain their positions. The manufacturing package includes native STEP solids, an M1.2 clamp screw, gear profiles and toleranced drawings. The revised objective-reader cam retains the workstation layout and reduces the modeled peak spring resistance from 12.07 to 6.67 mN·m. Motor and instrument torque still require bench measurements. [Gear drawings](service-gears/review/gear-drawings.pdf) · [Editable gear cartridge](service-gears/review/gear-cartridge.blend) · [Updated workstation](drive-load/review/Relieved-workstation.blend)

## Print the cup fit kit

The [full-length terminal cartridge](motor-cartridge/README.md) retains the outer shell and handwheel and includes nine sliced print files. Its rotating and lifting clutch has 0.839 mm nominal clearance at the closest terminal and 0.419 mm after the stated allowances. The earlier [motor fit study](motor-fit/README.md) required shortened terminals and left 0.134 mm nominal clearance. The motor shaft projection, soldered assembly, clutch loads and optical sensing still require physical qualification.

The [cup fit kit](review/TriAct-cup-fit-kit.zip) contains three matched body/cuff pairs and a dimensions report. For all nine drives, the assembly uses seven small pairs, one fine and one coarse. Each cuff is exported in its relaxed shape. Use a rigid material for the body and TPU for its matching cuff. The files use millimetres, sit flat at Z = 0, and contain a single closed solid apiece. These six files exercise fit on the knob. The keeper, motor and electronics belong to the full drive assembly.

Press the cuff into its matching body with its six external splines aligned, until the raised bead seats in the groove. Check axial retention, hand insertion force and slip torque on the actual knob in both directions. The CAD check measures interference with the modeled knurl. It cannot establish grip force or wear.

## Evidence and next engineering work

The [second-microscope fit study](controls.md#fitting-a-second-microscope) compares the Olympus CX23T, Nikon ECLIPSE Ei and Leica DM750. In the saved assembly, a 76 × 26 mm slide of the size recommended for the CX23T extends 0.38 mm beyond the available space between cassette end stops. That stand also accepts slides from the front. A detachable loader with a configurable approach and interchangeable magazine would preserve more of the design across these stands.

The first review checked lateral glass clearance during travel between lanes. A subsequent sweep found that the gripper arm entered the modeled stage by 4.25 mm at handoff. The early lift also lost guide engagement at its three upper positions. This revision raises the gripper arm, moves clip release to the stage, adds support lands under the glass, and extends and guides the cassette lift.

| Saved-assembly check | Result and scope |
|---|---|
| [Drive harness and loader cable](review/kinematics.json) | All 44 contact positions have unique mappings. The saved assembly checks 12 axis/limit routes plus the separate camera, DC, condenser and slide-clip servo leads. The camera and stage-servo cables meet only their plugs, and all nine service envelopes clear at the review pose. The early concept used a nominal 60 mm bend. The current fitted cable has a 109.43 mm minimum inside radius over its service travel. [Current cable study](stand-umbilical/README.md) The loader cable clears the camera lead by at least 4.23 mm. |
| [Knob grip](review/kinematics.json) | Each cuff has four internal ribs. Their free geometry overlaps the actual modeled knob crests by 0.251–0.254 mm radially across the nine controls. The seated shape is a geometric approximation. |
| [Cup interchange and locking](review/cup-interface.json) | All three cup sizes slide on and off along a 12 mm aligned path when unlocked. A 13.2 mm radial stroke opens the captive fork. With it closed, the first sampled contact with the axial stop occurs within 0.225 mm. The hex first contacts a drive face at ±2.4° from centre, so the controller must account for lost motion when reversing. |
| [Slide and coverslip path](review/slide-path.json) | The complete payload envelope cleared the modeled obstacles throughout the depicted stage-to-slot-04 round trip. The test allows 0.01 mm at contact boundaries and includes subframe motion between key poses. |
| [Gripper and carriage](review/transfer-clearance.json) | The rigid transfer structure cleared the screened surroundings over 1,244 quarter-frame intervals. The stage holder closed by frame 295 while both pads still held the slide. |
| [X/Y transmission](review/xy-motion.json) | Full nominal travel is 174 mm in X and 112 mm in Y. The saddle clears the end supports by at least 1.0 mm in X and 2.0 mm in Y. The screw/nut interference check detected a deliberately misphased thread. |
| [Reaction stays and release access](review/kinematics.json) | At each of the nine mounts, the M4 stud passes through the full 3.2 mm captive nut and projects 0.35 mm beyond it. A 4 mm diameter straight tool has a 25 mm approach to each cap. The 1 mm release pin and captive fork also clear adjacent hardware at the depicted service angle. The Stage Y and brightness stays are rotated on their axes to clear neighboring belts. Physical bracket retention and tightening loads remain unmeasured. |
| [Cassette, ports, manual clutch and operator access](review/kinematics.json) | All six indexed poses retained 14 mm of sleeve and nut engagement. The gripper-to-cassette clearance lower bound was 0.33 mm across the sampled exchange and extra docking poses. The gears and clutch dogs also cleared each other over the modeled 120-frame manual cycle. |

These are nominal rigid-geometry checks at the selected stage and objective pose. The 0.33 mm clearance still needs a tolerance and deflection budget. The checks leave slide identity, presence, gripping force, optical focus, wear, powered motion and fault recovery for later qualification.

The [instrument console](../console/README.md) now runs a geometric reference-slide survey on the BHMS twins. It records image-guided X/Y and focus moves, turret selection, camera frames, calibration reuse and a measured ring spacing. The [HMS integration notes](controls.md#calibration-memory-and-bhms-integration) describe how those observations map to an installed instrument. The [electrical design](../electronics/README.md) covers the rear harness interface and power and stop studies. The detachable left loader and separate desktop hub define the mechanical layout. The [native controller survey](../console/OPERATING.md) runs the hub, nine pods and loader against simulated contacts and live synthetic camera frames. Powered transfer on a physical stand, optical calibration and a full-system bench checkout still require hardware.

## Rebuild

Blender 4.5.16 LTS generated the assembly and Cycles stills. Run these commands from this directory. The render scripts select an available Cycles accelerator and support CPU rendering. Movie export uses FFmpeg. Rebuilding the review PDF uses Python, Pillow and ReportLab. The fit-kit export can run without the optional PrusaSlicer toolpath check. The published kit includes results from a 0.4 mm nozzle and 0.2 mm layer simulation.

```sh
blender -b --python-exit-code 1 -P studio.py
blender -b review/TriAct.blend --python-exit-code 1 -P render.py -- --all --samples 55
blender -b review/TriAct.blend --python-exit-code 1 -P film.py -- --scene 05
blender -b review/TriAct.blend --python-exit-code 1 -P film.py -- --scene 08
blender -b review/TriAct.blend --python-exit-code 1 -P verify.py -- --require-stills
blender -b review/TriAct.blend --python-exit-code 1 -P cup_interface.py
blender -b review/TriAct.blend --python-exit-code 1 -P slide_path.py
blender -b review/TriAct.blend --python-exit-code 1 -P transfer_clearance.py
blender -b review/TriAct.blend --python-exit-code 1 -P xy_motion.py
blender -b review/TriAct.blend --python-exit-code 1 -P objective_clearance.py
blender -b review/TriAct.blend --python-exit-code 1 -P export_fit_kit.py -- --slicer prusa-slicer
python3 review_book.py
```
