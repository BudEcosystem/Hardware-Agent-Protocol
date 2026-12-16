# Low-play rotary cartridge

This optional cartridge reduces nominal reversal between the 45-tooth idler and the keyed cup from **14.66° to 3.87°**. Including the generated tooth mesh gives **4.40° nominal** from motor to cup, expressed at the output. The upper bearing bridge moves 0.50 mm away from the MCU. Its minimum axial clearance is now **0.690 mm**, with **0.390 mm** left after package growth, board bow and mounting allowances. The handwheel rim, motor, control board, gear centers, keeper, release travel and all three existing cup geometries retain their mounted locations. These results describe unloaded geometric travel in the saved cartridge. The fit at the microscope knob and any movement inside the microscope require measurement on that instrument. [Editable assembly](review/Low-play-cartridge.blend) · [Neutral views of the drive and service stack](review/Low-play-service-views.png) · [Earlier cartridge](../service-spindle/README.md)

The complete operator-view workstation installs this cartridge at all nine drives. The separate native scene retains the covered left-hand loader, microscope and right-hand hub. Its fit review includes the common short keeper pin, one rerouted optical selector sheath and the lower bracket dimensions that require a stand survey. [Full workstation scene](workstation/review/Low-play-workstation.blend) · [Operator view](workstation/review/Low-play-workstation.png) · [Installed fit and service review](workstation/README.md)

| Workshop deliverable | Files and scope |
|---|---|
| One-cartridge shop order | [First-article fabrication ZIP](review/Cartridge-shop.zip) · [Shop index and reproduction](shop/README.md) · [One- and nine-drive quantities](shop/parts.csv). Includes current machining sheets, active shell and deck, free cuffs and the AX09 jacket, with single-body and slicer checks. The standard stay joint and body connector still need physical qualification. |
| Dimensioned machining drawings | [Three revision sheets F01–F03](review/Fit-revision-drawings.pdf) cover dog flanks and flats, upper bearing/PCB stack, cup register and inspection plugs. Apply the revised dimensions to the [original four machining sheets](../service-spindle/review/Spindle-and-support-drawings.pdf). [Gear and clamp drawings](../service-gears/review/gear-drawings.pdf) |
| Complete mechanical transmission STEP | [45-solid STEP assembly](cad/Low-play%20transmission.step). It includes the 42 spindle/support solids and the actual matched 17T, 45T and DIN 84 clamp screw in their mounted positions. The Blender assembly also carries the housing, cup, keeper, motor, active PCB, electrical leads and operator controls. |
| Five revised production solids | [Integral spindle](cad/01%20Integral%20output%20spindle.step) · [Sliding dog collar](cad/02%20Sliding%20D%20dog%20collar.step) · [Keyed encoder sleeve](cad/04%20Keyed%20encoder%20and%20upper%20journal.step) · [Handwheel](cad/05%20D-bore%20handwheel.step) · [Upper bearing bridge](cad/07%20Floating%20upper%20bearing%20bridge.step) |
| Inspect existing or finished receivers | [GO plug](tooling/GO%20receiver%20plug.step) · [NO-GO plug](tooling/NO-GO%20receiver%20plug.step). Dry, finish and calibrate the two shop tools. Inspect all three opposing face pairs and each corner. One tight pair can prevent the NO-GO plug from entering even if other pairs have excess clearance. |
| Formal checks | [Native part and motion audit](review/native-check.json) · [Three full cup/keeper checks](review/three-cups.json) · [Tolerance and tooth calculations](review/fit-limits.json) · [STEP index and part manifest](review/cad.json) · [Extracted gear sections](review/gear-sections.npz) |

## Where reversal occurs

The bronze idler still has three 59° fixed dogs spaced at 120°. The matching C54400 collar now uses 58.8° dogs, with full-depth faces at 60.60° and 119.40° relative to the gear tooth on +X. A 0.22 mm axial lead relieves both entry flanks by 2°. Two opposed ground flats on each shaft section give the sliding collar, wheel and encoder sleeve a positive stop in either direction. The enlarged spindle hex has a short lead and relieved corners. These are hard-fit changes. Axial screw friction may improve measured performance, but the calculations allow the keyed members to traverse their full geometric clearance.

| Interface, full flank-to-flank output angle | Prior nominal | Revised nominal | Revised conservative maximum |
|---|---:|---:|---:|
| 45T fixed dogs → moving collar | 8.00° | 2.20° | 3.99° |
| Sliding collar → spindle | 1.95° | 0.85° | 1.42° |
| Spindle hex → rigid cup socket | 4.71° | 0.82° | 1.26° |
| **45T idler → cup** | **14.66°** | **3.87°** | **6.67°** |
| 17T/45T tooth mesh, output equivalent | 0.53° | 0.53° | 0.95° |
| **Motor → cup, including mesh** | **15.19°** | **4.40°** | **7.62°** |
| Handwheel → cup, motor released | 7.63° | 2.15° | 3.37° |
| Encoder sleeve → metal spindle, separately | 2.08° | 1.32° | 2.11° |

The motor-to-physical-spindle path accounts for 3.58° nominal and 6.36° at worst. The remaining physical spindle-to-cup path accounts for 0.82° nominal and 1.26° at worst. Relative movement of the separate encoder sleeve matters when comparing commanded travel with reported position. Count the sleeve once when forming that comparison. A cuff can slip, and a control can have its own backlash, so a microscope-position error limit requires a stage or optical measurement. [Reproducible bounds](limits.py)

## Tolerance corners and manual release

- **Dogs.** At the adverse corner, allocate 0.020 mm for idler radial travel on its journal, 0.015 for collar radial travel, 0.007 and 0.006 for respective dog-set eccentricities, 0.010 per tangential flank for both parts and another 0.004 for remaining effects. At a conservative 4.60 mm radius this consumes 0.897° of the nominal 1.10° per-flank clearance. At least ±0.203° of centered alignment remains, equivalent to 0.0163 mm per flank. The verifier also applies the maximum relative center displacement in 24 directions, both signs of phase error and an extra 0.15° assembly offset. All 48 fully engaged poses clear. Inspect the existing gear's dog locations before accepting it for the tighter collar.
- **Opposed flats.** Grind the shaft's lower working faces to X = ±2.320 ±0.003 and cut the collar at ±2.334 ±0.003 mm about the fixed shaft datum. Gauge the whole 2.35 mm stroke. Allow 0.004 mm total for straightness/twist, thermal difference and residual contamination. The tight corner retains 0.004 mm per face and the minimum diametral running clearance is 0.018 mm. The two upper matched pairs retain 0.006 mm per face under the same allowance. These values require clean finished surfaces, protected edges, matched gauges and a free sliding test before assembly.
- **Cup interface.** Machine the shaft hex to 15.440 ±0.006 mm across flats. Accept the receiver at 15.490–15.522 mm across all pairs, with at most 0.30 mm internal corner radius. Limit centered entry error to 0.010 mm and remaining local form/temperature variation to 0.004 mm. The adverse algebraic residual is 0.008 mm per face and 0.0187 mm at the relieved corner. Sector and cup angle limits use the effective contact width after tip relief and deburring. Condition and measure the cup in its intended operating environment. Print a trial first. An undersized face may be finish-scraped against a guided datum, an oversize or creeping receiver requires replacement. Accept every cup on the GO tool and every candidate spindle against the same reference profile if shared interchangeability is needed.
- **Axial contact.** At full release the 1.15 mm nominal dog separation retains 0.43 mm after 0.44 mm fork play, 0.20 mm stop allowance and 0.08 mm idler float. At engagement the combined adverse allowances leave 0.260 mm axial and 0.782 mm radial dog overlap. At an illustrative 0.10 N·m carried by a single dog the mean pressure is about 107 MPa before local edge concentrations. Measure contact pattern, wear and allowable torque before a loaded duty cycle. Avoid shifting under transmitted torque.
- **Indexing.** Three 120° windows each passed full axial insertion and withdrawal at three nominal phase offsets. Nine deliberately off-phase insertions hit the hard dogs. The released collar rotated through 73 phases and the fork cleared at 93 sampled combinations. With mechanism power isolated, lift completely, manually rotate, then align and lightly reengage. A partial or forcibly engaged dog can damage its edge. Establish the operating load, engagement feel and full seating on actual parts. [Results by pose](review/native-check.json)

The production gear pair is the project's own generated 20° involute, with a 0.5 mm module. KHK's supplier reference explains pitch-circle lost motion and its conversion to shaft angle. The derivative independently recovered both profiles from the final Blender geometry, compared all 17 and 45 teeth with the generating curves and approached both flanks over 25 phases at each of three centers. This gave 150 opposite-flank contact checks. At 15.50 mm the modeled pitch-circle lash is 0.101–0.103 mm. Accounting for imposed thickness, profile, runout and center variation at 15.44–15.56 mm gives 0.0156–0.1863 mm and at least 1.401 contact ratio. The geometry and catalog method do not supply a purchased-gear tolerance certificate. Measure the mounted physical pair through 45 pinion turns / 17 idler turns to capture all tooth combinations. [KHK backlash reference](https://khkgears.us/media/1n2lxhd5/gear-solutions_khk_a-primer-on-backlash-and-its-purpose-in-gear-designs.pdf) · [Original production gear pair](../service-gears/README.md) · [Actual derivative profiles and limits](review/fit-limits.json)

## Electronics, fit and service

The 6061-T6 upper bridge retains its three arm feet at Z43.05. Only its central bearing hub rises. A deeper annular pocket under the handwheel clears the raised keeper without increasing the thumbwheel's outside diameter or rim height. The encoder track remains 0.500 mm from the two photoelectric heads. The floating upper MR126ZZ starts at Z43.43. Its axial room to either stop is 0.230 mm at nominal width. The housing-to-board clamp remains on the same three steel towers and the two existing locating pilots. A physical PCB hole gauge is still necessary given the 0.027 mm nominal radial clearance around each tower pilot. [Original electronic package and leads](../../electronics/pod-internal/README.md) · [EZO bearing datums](https://www.ezo-brg.co.jp/english/product/spec.php?eid=00597)

- All **270 evaluated mechanical/electronic geometry objects** are present in the mounted inspection scene. Five shapes changed and ten components moved +0.50 mm. The other 255 evaluated world-coordinate meshes, including all 111 controller, connector and wiring objects, match the original. Both alternative cup collections are embedded as separately selectable assets. The native surface check found only assigned mechanical seating and fastener contacts.
- Each of 57 component envelopes was expanded 0.20 mm per face in X and Y and 0.30 mm per face in Z and screened against every altered solid. The minimum MCU-to-carrier axial bound is 0.690 mm. Removing the 0.15 mm package allowance leaves 0.540 mm, compared with the earlier 0.040 mm. Deduct 0.10 mm board bow and 0.05 mm axial mounting variation to leave 0.390 mm. Measure the clamped and warmed board against the worst accepted assembly.
- The actual handwheel pocket has **0.540 mm** axial clearance over the complete keeper land. The adverse width, machining, clamping, mounting and axial excursion allowances total 0.270 mm, leaving 0.270 mm. The wheel load screw's top sits 0.420 mm below the existing outer rim. Washer-to-shaft clearance is 0.300 mm. The screw tip is 1.450 mm above the full-depth tap floor.
- With receiver, keeper, pin, detent and stop all present, each of three cup families passed 67 keeper motions, 61 axial removal poses and 120 coupled operating angles. The continuous changed-shaft tests additionally clear 13.2 mm keeper travel and 12.0 mm withdrawal. The aligned collar cleared 26 mm shaft removal, the upper transverse pin cleared the idler over 14 mm of extraction and the released, populated rigid board cleared 13 mm of lift after upper-stack removal. Free the five field leads and four motor leads as required on a physical unit. Check real puller access, PCB insulation, clamp preload, bearing drag and wheel clearance before applying power. [Cup audit](review/three-cups.json) · [Cartridge audit](review/native-check.json)

## Incremental cost for a batch of nine

The priced reference remains the original service cartridge. This option adds **₹3,850–₹13,275 per nine accepted units**, equivalent to **₹428–₹1,475 each** at that batch size. It reuses every installed fastener, both bearings, both gears, the enclosure, all boards and all three cup designs. The additional work comprises the second flat and mating bore finish, changed dog profile and inspection, revised bearing/handwheel pockets, cup gauging and final fit checks. [Reference build and nine-drive cost](../motor-cartridge/README.md#cost-of-nine-service-cartridges)

| Item | Incremental planning estimate |
|---|---:|
| One shared programming, setup and working-gauge operation | 1.00–2.25 hours |
| Additional machining and inspection for each accepted cartridge | 0.30–0.70 hours |
| Nine-unit shop time | 3.70–8.55 hours |
| Labor at the existing ₹1,000–₹1,500 per hour | ₹3,700–₹12,825 |
| Two short working gauge blanks and setup coupons, batch allowance | ₹150–₹450 |

The estimate assumes a suitably equipped precision shop and the original matched-fixture work is already funded. Obtain separate quotes for outsourced small wire-EDM or form-tool work, traceable gauge certification, environmental conditioning and excessive receiver rejects or rework. Rows 148–156 of the [INR workbook](../../electronics/TriAct-build-cost-INR.xlsx) price this option separately. Row 117 retains the original baseline.

## Reproduce the evidence

Use CadQuery 2.6.1, NumPy, Shapely 2, matplotlib, Pillow and Blender 4.5 LTS. From this directory, the commands below read the released original packages and write only to this directory and the supplied scratch location. An analytic STEP re-export can acquire a new timestamp and different digest.

```sh
python solids.py /tmp/tri-service-fit
python tooling.py
blender -b --python-exit-code 1 -P build.py -- /tmp/tri-service-fit
blender -b review/Low-play-cartridge.blend --python-exit-code 1 -P check_native.py
blender -b review/Low-play-cartridge.blend --python-exit-code 1 -P check_cups.py
python limits.py
python drawings.py
blender -b review/Low-play-cartridge.blend --python-exit-code 1 -P render_views.py -- /tmp/tri-service-fit/views
python plate.py /tmp/tri-service-fit/views
```
