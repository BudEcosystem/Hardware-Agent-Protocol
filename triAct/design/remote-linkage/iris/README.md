# AX07 • rear drive for the condenser aperture

The original rear saddle intersected the turning coarse-focus cup. The replacement moves the saddle's load-bearing wall behind the cup and guides a push–pull core between two pinned slider-cranks. It preserves all nine pod datums, the original iris lever, tip, condenser optics and left/right workstation layout. The cable's front termination travels with the condenser through the modeled AX09 range. [Installed Blender assembly](review/Iris-workstation.blend) · [Rear mechanism](review/Rear%20crank%20and%20guide.png) · [Condenser mechanism](review/Condenser%20aperture%20drive.png)

| Released geometric check | Result |
|---|---|
| Complete 360° coarse-focus receiver rotation, iris stroke −40° to +40° | ≥1.30 mm conservative clearance to the retrofit, including the keeper, cuff and detent parts |
| Iris input, core and original lever travel end to end | 80° at the common pod, 12.856 mm of axial core travel, 25.094° at the lever |
| Fixed condenser height | 161 iris angles at 0.5° intervals, 18,045 narrow-phase mesh comparisons, zero unexpected intersections |
| Condenser raised and lowered continuously between −2 and +2 mm | 22 carried meshes, including both ends of the front link, tested against the stand at 41 iris angles. No added collision along any of the 1,015 candidate sweeps |
| Installed sheath at changing condenser heights | 327.137 mm neutral centerline, ≥1.08 mm clearance from the fixed host, 24.14 mm smallest sampled bend radius, ≤0.0125 mm sampled length change |
| Service and fabrication | Nine straight tool approaches, one short-leg key turning/withdrawal sweep, four rigid and two compliant printed shapes sliced individually |

The native file and clearance receipts use SHA-256 `738e905e9b7967c241df1a00f44910fc83387fb3f30cd94a108429c4ef864c27`. The denominator for the fit checks includes 5,312 installed surface meshes and instances. The 12-component coarse-cup check encloses each rotating part in its own swept cylinder. The remaining moving-solid tests have the angular sampling stated in the table. [Neutral fit](review/fit.json) · [Coupled condenser travel](review/coupled-height.json) · [Service-tool reach](review/access.json) · [Print results](review/slices.json)

## How force reaches the factory lever

The common pod grips a machined Ø15.96 mm land. Its integral Ø6 shaft runs in an oil-bronze Ø6.05/8.00 journal. An axial M2 keeper retains the D-bored crank. At the original pod axis, the 10 mm crank drives a 14 mm connecting rod and a guided crosshead. The rear casting clamp carries the bearing, core stop and captive M4 shoe nut. Two M3 frame ties enter from the back and seat in the front jaw's captured nuts. The installed jaw pads isolate the stand finish. [Editable parts and manufacturing solids](cad/parts.zip) · [Neutral STEP assembly](cad/AX07-linkage.step)

At the condenser, the split collar grips the Ø34 land of the original Abbe body. Its screw ears lie toward the front and rear, within the gap between the two stage saddles. A relief clears the fixed slideway. The front crosshead drives a 12 mm link to a shoulder pivot under the original 5.4 mm tip. A relieved cap with an M1.6 radial clamp accepts the factory stem. Two Ø0.8 mm transverse pins positively retain the brass housing ferrules. Swage the jacket and core into their respective terminations before fit-up, checking that the jacket crimp leaves the liner open. The model shows the nominal running bores, pin locations and socket engagement. Final swage deformation and screw helices require real tooling. The native donor represents the internal stage rack and diaphragm as solid envelopes, so the original lever enters the carrier and the original rack interfaces share material as in the base file. [Solid generator](solids.py) · [Condenser detail](review/Condenser%20aperture%20drive.png)

A passive superelastic NiTi core near Ø0.81 mm, in a compression-resistant lined housing of Ø2.00 mm outside and Ø1.04 mm inside, is a candidate for the tight return path. The highest nominal outer-fibre strain from the studied curves is 1.69%. Specify the austenite-finish temperature below the coldest operating temperature and obtain the actual size, bend and fatigue specifications for the lot. The supplier's recoverable-strain figure describes material behavior. Installed friction, hysteresis, cyclic life and the ability of a dressed housing to hold the studied bow under load are open. The existing opaque core drawing gives its external envelope. [Superelastic stock and material properties](https://sachinsteelcentre.com/nitinol-superelastic-wire/) · [Supplier's listed 0.032-inch straight stock](https://wytech.com/product-category/nitinol/)

## Motion and optical implications

Positive input is right-hand rotation about installed +Y through (−54, 94, 150) mm. Positive factory lever output is right-hand rotation about +Z through (0, −32, 117) mm at the zero condenser height. The rear crosshead slides vertically. As the crank feeds core toward the lens, the front crosshead moves along −Y. Both rods retain their pin spacing at every input angle. [Pure Python law](../../iris_geometry.py)

| AX07 input | Core displacement from neutral | Factory lever angle |
|---:|---:|---:|
| −40° | −6.625 mm | +12.885° |
| 0° | 0 mm | 0° |
| +28.05°, equivalent to +33 downstream-oriented command pulses | +4.653 mm | −9.165° |
| +40° | +6.231 mm | −12.209° |

With 160 pulses per motor turn and a 17T drive pinion engaging a 45T gear, one signed output-oriented pulse corresponds to 0.85° here. Iris radius, percentage opening and transmission require an optical readback at the actual installed settings. AX09 shifts the optical carrier vertically and changes illumination even when the lever holds exactly the same relative angle. The shape keys sketch a nearly constant housing length as the distal terminal moves. The 0.0125 mm residual would correspond to roughly 0.025° of lever motion if converted entirely to axial lost travel at neutral. Real sheath seating and core friction can dominate that geometric estimate. [Pose implementation](build.py) · [Height-shape law](height_path.py) · [Full station results](review/coupled-height.json)

The effective rear radius varies from 6.57 to 10.00 mm per radian. Applying the earlier hypothetical 3.388 mN·m spindle-equivalent capacity gives only about 0.34 N of available core force at the 10 mm neutral radius. The assumed efficiencies and the motor's holding-torque rating do not establish running force. Measure both increasing and decreasing aperture forces, reversal deadband, slip, housing-end motion and repeatability across condenser height. Verify the requested optical field on fresh images and set working stops within the measured lever range. [Drive load assumptions](../../drive-load/README.md)

## Fabrication and cost for one prototype

| Increment beyond the common cartridge and generic mount | Low | High |
|---|---:|---:|
| Fixture setup and tool preparation | 1.0 h | 2.0 h |
| AX07-specific machining, finish reaming, slotting and fit | 2.5 h | 4.5 h |
| Assumed shop rate per hour | ₹1,000 | ₹1,500 |
| Machining subtotal | ₹3,500 | ₹9,750 |
| Metal blanks, bush, pins, ferrules and screw/nut stock | ₹300 | ₹850 |
| Core and lined housing procurement allowance | ₹900 | ₹1,350 |
| Incremental printed pieces and pads | ₹50 | ₹150 |
| **AX07 first article** | **₹4,750** | **₹12,100** |

These figures are planning allowances for one station. The Indian industrial rate cards give benchmarks by process. An Indian supplier lists generic NiTi stock from ₹469 per metre with a one-metre minimum, subject to the actual size/grade and trade terms. Get a landed quote for the specified passive grade, jacket and compatible terminations. A shop preparing the common Ø6 journal and Ø15.96 grip for AX07 and AX08 together can credit one 0.5–1.0 h common setup (₹500–1,500) if both quotations originally included it. The cartridge, existing clamp stock, electronics and general system commissioning are already included elsewhere. [IITRAM industrial rates](https://www.iitram.ac.in/public/frontend/Academics/Consultancy/20260211_IITRAM_Instrumentation_Facilities.pdf) · [IIT(ISM) rate order](https://www.iitism.ac.in/storage/Offficeorders/officeorder67d01b34d10b11741691700.pdf) · [Indian stock listing](https://www.sachinsteelcentre.in/nitinol-shape-memory-wire-rods-sheet.html)

Print the two pads in compliant material and the four rigid pieces in PETG for fit evaluation. The combined crossbeam uses a captive M4 nut inserted during printing. Use the print-oriented STLs for the prototype. Finish the journal and guide holes against actual bushes, check cap/pin retention, and determine long-term material and clamp preload from measured loads and creep. The supplied six files passed separate PrusaSlicer extrusion checks with a 0.40 mm nozzle and 0.15 mm layers. Reassemble the two collar bolts through both ears and check focus-stage clearance on the physical stand before energizing either drive. The rear left tie has an 8 mm short-leg 2.5 mm hex approach with a modeled 25 mm handle and ≥60° re-index arc. [Print files](review/print/) · [Individual slice reports](review/slices.json) · [Service approaches](review/access.json)

## Reproduction

Run the following from the repository root. CadQuery 2.6 rebuilds the nominal STEP/STLs. The Blender project has all operative meshes and shape keys embedded. Its saved neutral state can be inspected directly.

```sh
python triAct/design/remote-linkage/iris/solids.py
blender -b triAct/design/service-fit/workstation/review/Low-play-workstation.blend -P triAct/design/remote-linkage/iris/build.py -- /tmp/iris-review.blend
blender -b /tmp/iris-review.blend -P triAct/design/remote-linkage/iris/verify.py
blender -b /tmp/iris-review.blend -P triAct/design/remote-linkage/iris/height_check.py
blender -b /tmp/iris-review.blend -P triAct/design/remote-linkage/iris/access.py
python triAct/design/remote-linkage/iris/slice_parts.py --slicer prusa-slicer
```

In a combined project call `build.apply()` once on the compatible low-play source. Use `build.pose(q)` for the iris, and `build.height(h)` for condenser movement in millimetres. The latter moves the original three optic bodies, carrier arm and attached controls through one parent, and sets two native shape keys on both the curved housing and the core. Animation can key those transforms and values directly; reopened playback needs no external script execution. The head slot, tool-handle and housing-layout checks cover the installed frame-350 stage posture. Other microscope models, stage-focus extremes and measured cable deformation require their own checks. [Geometry verification](verify.py) · [Condenser verification](height_check.py) · [Source workstation](../../service-fit/workstation/README.md)
