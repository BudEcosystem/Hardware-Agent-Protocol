# Six-axis through-arm camera installation

The compact assembly uses six stock rotary joints and five copies of one side-opening elbow. The camera lead passes through every shaft. Adding one or two stock 130 mm links after joint six extends the last torsion span. The same three primitive types cover both the loaded approach and the optical calibration experiments. The two jobs have different demonstrated workspaces. [Arrangement manifests](layouts/guided-camera/) · [Compact STEP](generated/guided-elbow/six-axis-loaded.step) · [Compact Blender](generated/guided-elbow/six-axis-camera.blend) · [Two-link optical STEP](generated/guided-elbow/optical/six-axis-camera.step) · [Two-link optical Blender](generated/guided-elbow/optical/six-axis-camera.blend)

## Elbow and installation

| Feature | Design dimension or requirement |
|---|---|
| Input and output | Input datum at Z = 0. Output at X = 76, Z = 76, axis +X. Both retain TA90-A seating, pilot, diamond pin, bolt pattern and the four clock positions. |
| Jacket and route | One igus CFROBOT8.PLUS.045, Ø7.5 mm maximum. Input centerline follows X = 0 to Z = 31. A tangent R45 quarter circle centered at X = 45, Z = 31 joins the line Z = 76 at X = 45. The nominal inner jacket radius is 41.25 mm. |
| Body | Monolithic 6061-T6 billet. Ø18 axial entry and exit passages meet a side pocket on the +Y face. The pocket follows the route from 20 mm inside each mating face. Width 16 mm, floor Y = −7, side opening Y = +20. Maintain the original mating datums. |
| Guide halves | Two aluminum shoes, nominal width 15.8 mm, form a Ø10 smooth curved channel. Pocket them for Ø11.5 × 8 mm split liners at both straight ends. The lower shoe seats on the pocket floor. The upper shoe and ears finish flush at Y = 20. The square-ended pocket requires a form electrode or a dimensioned corner relief agreed with the machinist. |
| Cover fasteners | Four M3 × 12 socket heads enter along −Y. Their X,Z centers in mm are (−11,25), (−6,54), (26,83), (51,87). Counterbore Ø5.8 × 3, clearance Ø3.4, tap drill Ø2.5 to Y = 3. Nominal engagement 9 mm. CAD represents the engaged thread by its core. |
| Grip qualification | Four nominal half liners per elbow, two at each station. The drawing shows the assembled Ø7.5 jacket. Use measured jacket OD, grip torque and pullout tests to select free-state liner ID, hardness, allowable compression and fastening torque. The no-slip boundary condition depends on these measurements. |
| Cable length | Compact centerline between arm faces is 1,623.4 mm. Including the 36 mm pictured beyond each face gives 1,695.4 mm. Add 130 mm per stock link plus the actual camera and cabinet tails, termination and dressing allowances. |
| Installation | Thread the unconnectorized lead through the joint bores and flange passages. With covers removed, seat each bend and both liner pairs. Set all axes to registered zero and release residual twist before closing the covers. Mark the grip and jacket to witness slip. Terminate and test the data pair after routing. Provide an opening under the fixed clamp. |

The stock elbow intersected the swept jacket by 445.46 mm³ at a centered 41.25 mm radius. Even a 5.25 mm offset, which spends the entire radial allowance in the straight passage, left 1.62 mm³ of interference. The R45 assembly had zero positive-volume overlap across 78 part and cable pairs. Nine sampled cover withdrawals, through 45 mm along +Y, also cleared the installed lead with the screws removed. STEP and Blender reopened with 146 components in the compact assembly and 152 in the two-link assembly. [Section drawing](generated/guided-elbow/installation.pdf) · [Elbow STEP](generated/guided-elbow/elbow.step) · [BOM](guided-camera-bom.csv) · [Fit results](generated/guided-elbow/fit.json)

## Torsion and assembly selection

The guide grips isolate the curved portion from the rotating spans. For each straight span, sum the signed rotations of the coaxial joints between grips. The two terminal grip edges lie 10 mm outside their mounting faces and the inner elbow grips start 20 mm inside theirs. Deduct 4 mm at each grip edge and 3° of registration error per span. Each installation binds the selected cable condition and the elbow design to its HMS assembly identity. The normal HMS motion path screens each span's position, speed and acceleration. The absolute joint limit remains ±65°.

The supplier gives a 5D fixed bend and a 10D moving bend. For −15 to +60 °C the listed torsion conditions are 360, 270 and 180°/m at 5, 7.5 and 10 million cycles respectively. This model scales those twist densities to the usable straight length. The catalog endurance fixture uses a metre of cable. Endurance, grip slip, cable migration, attenuation and the assumption that the elbow bend remains stationary require tests on the short installed spans. [Manufacturer data sheet, pp. 2–6](https://www.mouser.lt/datasheet/3/6018/1/EU_Data_sheet_chainflex_CFROBOT8.PLUS.pdf)

| Torsion case | Distal links | Credited distal span | Usable distal rotation including mechanical stop | 55.3° imaging move | Modeled assembly mass |
|---|---:|---:|---:|---|---:|
| 360°/m | 0 | 182 mm | ±62.52° | Completed | 33.54 kg |
| 270°/m | 0 | 182 mm | ±46.14° | Refused | 33.54 kg |
| 270°/m | 1 | 312 mm | ±65° | Completed | 34.20 kg |
| 180°/m | 0 | 182 mm | ±29.76° | Refused | 33.54 kg |
| 180°/m | 1 | 312 mm | ±53.16° | Refused | 34.20 kg |
| 180°/m | 2 | 442 mm | ±65° | Completed | 34.85 kg |

The four middle spans of the compact arm each credit 192 mm. Each distal link adds 0.658 kg and shifts the neutral camera flange 130 mm in world X for this clocking. The local IK search seeded from the historical six-axis pose failed to recover that same loaded world target with either extension. An optical station using those assemblies needs a matching camera datum. [Six-way comparison and seed method](guided_arrangements.py) · [Numerical results](generated/guided-elbow/arrangements.json)

## Loaded motion and stiffness

The normal BHMS device accepted the compact 360°/m assembly's historical 10 N approach and return. A second trajectory replay checked 7,848 states, with a minimum modeled clearance of 10.0 mm and peak span acceleration of 9.45°/s². The 270 and 180°/m compact assemblies rejected the same move at span one and kept the previous pose. At the loaded endpoint, the simulated power cut at +15°/s on all six axes and assumed 100 ms brake engagement produced 1.65° maximum drift. Peak cable acceleration reached 2,576°/s², above the 60°/s² normal rating. Brake characterization and cable survival under a stop remain open. [MCP operations, trajectory samples and stop results](generated/guided-elbow/motion.json)

The guided elbow weighs 0.907 kg excluding the shared clock pin, 60 g more than the stock elbow. The static finite-element model credits the machined body alone, with the input mating land fixed and six independent force and moment loads on the output land. Four refinements reached 151,843 tetrahedra. The largest last-step change in a diagonal compliance term was 4.30%. At the reached pose the computed peak passive deflection under a 10 N load rose from 0.159 mm to 0.287 mm. Including the nominal zero-preload gear and bearing terms raises the estimated totals to 0.667 and 0.796 mm respectively. Those figures are direction maxima of the linear reference model. Fastener preload, flange slip, strength, fatigue, camera mount flexibility and physical accuracy remain to be established. [Mesh and reaction balance](generated/guided-elbow/stiffness.json) · [Six-axis load-path comparison](generated/guided-elbow/structural-comparison.json)

## Live microscope benchmark

A live Claude Sonnet 5.5 agent observed two-frame bursts from a recorded fluorescent bead volume, moved the X dial between −20° and +20°, estimated sensor roll from bead centers, commanded the terminal joint through the leased six-axis HMS device and verified the result from fresh images. The rig set focus during commissioning. The camera and dial devices shared the gateway with the arm. Independent replay checked PNG hashes, pixel reconstruction from the source volume, frame citations, leased operations and measured dial readback.

| Assembly and hidden camera offset | Agent outcome | Independent optical result |
|---|---|---|
| Compact 360°/m, −54° | Aligned | −1.06° residual, 8 frames |
| Compact 270°/m, −54° | Stopped on span-six fault | All six axes held their previous positions, 6 frames |
| Two distal links at 180°/m, −54° | Aligned | −1.07° residual, 8 frames |
| Compact 360°/m, +52°, scripted reference | Aligned | +0.15° residual, 8 frames |

The optical model rotates the recorded camera field about the simulated optical axis. The other five joints hold their home positions during this task. The replay independently bounds the displacement and tilt of the terminal flange at exposure poses. The separate 10 N trial exercises all six axes. The optical and loaded trials use different starting registrations and loads. [Compact live run](workcell/results/guided-camera/claude-negative/replay.json) · [Live refusal](workcell/results/guided-camera/claude-control/replay.json) · [Two-link live run](workcell/results/guided-camera/claude-two-links/replay.json) · [Dataset provenance](workcell/dataset/recorded-bead/)

## Camera interface and payload

The reference microscope's ToupTek UCMOS03100KPA connects by USB. The moving cable selected here carries industrial Ethernet. A through-arm installation needs a compatible Ethernet camera and host endpoint, or a separately designed USB harness for the ToupTek. The recorded-bead benchmark lets us test the frame path before either camera is available. [Existing ToupTek interface](../../../triAct/camera/README.md)

For a sizing reference, the Basler acA1300-60gm is a monochrome GigE camera with PoE. Budgeting its catalog 90 g plus the modeled 208 g tool fitting already exceeds the original 250 g combined payload. A 350 g case leaves 52 g for the bracket, optical coupling, connector and tail. A 400 g case leaves 102 g. The compact arm completed the 10 N round trip at 350 g with an assumed 70 mm center and at 400 g with a 90 mm center. The two-link assembly also completed the 55.3° optical roll and return at each mass. These runs use the twin's lumped tool inertia and simplified envelope. Actual camera mounting, center of mass, optics and connector clearance still need a detailed tool assembly. [Basler dimensions, interfaces and power](https://docs.baslerweb.com/aca1300-60gm) · [Catalog mass](https://www.baslerweb.com/en/shop/aca1300-60gm/) · [Four payload trials](generated/guided-elbow/camera-payload-screen.json)

The optional Aravis fixture sends every recorded exposure through a GigE Vision software camera and consumes it with a GigE Vision client on a private loopback interface. Acquired frame IDs, device timestamps and raw-pixel digests are checked against the saved images. The test uses a 48 × 48 Mono16 region containing the original 12-bit counts. [Fixture and reproduction](workcell/gige/README.md) · [Reference run](workcell/results/guided-camera/gige-reference/replay.json)

On the 350 g two-link configuration, live Claude completed ten model turns, moved the stage and the terminal joint, and verified an optical residual of −1.07° from eight retained images. The native GigE client delivered 786 complete exposures. The independent image reconstruction had a maximum RMS difference of 0.775 digital counts across the retained images. The scripted reference transferred 445 exposures and reached +0.31°. [Live model, operations and frame receipts](workcell/results/guided-camera/gige-claude/roll.json) · [Pixel and motion replay](workcell/results/guided-camera/gige-claude/replay.json)

The subsequent camera-head design replaces the lumped tool with a 437 g mounted-camera model, measured-model sensor datums and the complete six-axis image-centering trial. [Mounted head and fit disposition](camera-head.md)

## Physical acceptance still open

1. Machine one elbow. Inspect datums, groove continuity, edge finishes, alignment and tap engagement. Measure body stiffness and slip through the registered flange with the cover seated.
2. Commission the cable and both grip types. Measure local curvature, load transfer, pullout and GigE link errors under representative temperature, repeated operating travel and independently measured brake stops.
3. Weigh the actual camera, optical adapter and tail. The simulated 250 g terminal allowance includes 208 g of carrier, grip and screws, leaving about 42 g for the remaining tool. Replace the assumed 70 mm center of mass and collision envelope with measured values. Validate the microscope optical registration on the chosen arrangement.
4. Qualify the six motor and feedback leads, real sleeve stiffness, pigtail retention, rack transitions and loaded motion. The external rack now has a carrier design and an optically tested installation. The 10 N approach needs a different routing or controlled payout. [Motor harness design and trials](motor-harness.md) The inspection PCB, fabrication files and drive-interface work are tracked separately. [Reader electronics](workcell/electronics/README.md) · [Workcell plan](workcell/PLAN.md)

## Reproduction

From this directory use the repository's CAD, FE and simulation environments as described in the arm and workcell readmes. The camera benchmark requires the native IgH fixture library and the recorded bead crop. Each live invocation requires an authorized Anthropic account.

```sh
python guided_elbow.py
python guided_camera_trial.py
python guided_arrangements.py
python guided_stiffness.py --remesh
python guided_elbow_drawing.py
python loaded_scene.py --guided --step
blender -b --factory-startup --python-exit-code 1 --python loaded_scene.py -- --guided
blender -b generated/guided-elbow/six-axis-camera.blend --python-exit-code 1 --python loaded_scene.py -- --guided verify
unshare -Ur -i python workcell/camera_roll.py --agent claude --offset-deg -54 --layout guided-camera/six-axis-180-2link --out /tmp/hms-guided-optical
python workcell/camera_roll.py --out /tmp/hms-guided-optical --replay
```

Use `--optical` in the scene exporter to regenerate the two-link pose from the saved live model's motion receipt. Its Blender file and readbacks are under `generated/guided-elbow/optical`.
