# AX08 reversible photo-path selector

The rotary beam pod drives a captive crank, two guided plungers and the selector rod on the reference Gemko head. The proposed range is **5.957 mm of axial rod travel for 36° of cup rotation**. Two adjustable mechanical stops bound that range at the lower crank. The operator can turn the original handwheel after releasing its clutch. The actual instrument’s port positions, operating force and optical transmission need measurement. [Mounted editable workstation](review/Beam-selector-workstation.blend) · [Dimensioned fixture sheets](cad/AX08-fixture-dimensions.pdf) · [37-solid hardware STEP](cad/AX08%20linkage.step) · [Formed conduit STEP](cad/Formed-conduit.step) · [Exact six-span forming path](cad/Formed-conduit-centerline.step) · [Per-part materials and volumes](cad/parts.json)

| Actuator-side GFM bearing, yoke and stops | Phototube clamp and actual captured selector |
|---|---|
| ![Crank-side mechanism isolated for inspection](review/Actuator%20and%20crank.png) | ![Head-side mechanism isolated for inspection](review/Photo%20port%20and%20selector.png) |

The images isolate the hardware at mid-travel. The native assembly includes the complete left loader, microscope, nine low-play cartridges and right hub.

## Travel and force

| Pod +Z input about stand +Y | Lower eye height, mm | Core projection from lower gland, mm | Grip extension along stand +X, mm |
|---:|---:|---:|---:|
| −18°, ocular-side trial setting | 220.101 | 24.786 | 0.000 |
| 0°, mechanism neutral | 216.981 | 21.439 | 3.347 |
| +18°, camera-side trial setting | 214.549 | 18.829 | 5.957 |

The crank radius is 11.40 mm. Its centre is at X53, Z224. At zero input the eye is 38° below +X. Its vertical motion drives the crosshead along the original lower gland tangent, proportional to (0,7,18). Shortening the lower free wire raises the upper rider. A −45° slot converts that rise to axial selector travel. The receiver, spindle, handwheel and engaged bronze idler rotate together. The motor and 17T pinion turn through the opposite angle multiplied by 45/17. These are rigid-body commanded positions. Cup slip, tooth and slot clearance, contact compliance, liner clearance and host detents affect a reversal. The source knob’s drawn X39–46 position is the pulled endpoint. At the pushed setting the knob lies 5.957 mm farther in. The visible rod stays engaged by at least 7 mm in the reference head. [Single-source input and output mapping](../../beam_geometry.py) · [Verified mechanical dimensions](review/Engineering.json)

At the endpoints the geometry requires **11.49 and 6.84 mN·m per N** of ideal axial selector force. The cartridge’s 5.294 mN·m *ideal holding* reference corresponds to only about **0.46–0.77 N** at the selector before losses. Running torque at the set current, friction in the conduit and slot, cuff traction and the real detent force determine whether powered operation is viable. Measure the peak push and pull forces at the rod, then motor current, position and actual light transmission through both loaded transitions. A crossed slot or a motor-count change cannot establish optical selection. [Cartridge loading evidence](../../drive-load/README.md) · [Force and free-span calculations](review/Engineering.json)

## Physical mounting

- **Rear clamp.** A U-shaped pair of 6061 jaws grips the existing cast side flats at the Z194 stand station. Two M3 tie rods at Y37 and Y79 pass outside the casting. Both right nuts sit in 5.62 mm AF antirotation pockets. The two left nuts set the clamp preload. The 0.78 mm installed soft pads clear the stand nameplate. The right jaw extends continuously into a tower. Two M3×12 screws through X37/44, Z224 connect B01 to its rear face. The bore and press seat are in the retrofit parts. No hole is required in the microscope.
- **Shaft and crank.** An igus GFM-0608-06 flanged bearing supports a 5.976–5.992 mm ground journal. Its installed bore limits are 6.020–6.068 mm in an 8.000–8.015 mm housing. The stock component measures 6 mm long, with an Ø8 mm sleeve, Ø12 mm flange and 1 mm flange thickness. Specify a 16.00 ±0.02 mm drum for the existing four TPU cuff ribs. A D flat transmits bidirectional torque into B03. An axial M2 retaining head captures it. Assemble this small stack on the removed bracket, set and measure 0.12–0.34 mm axial endfloat, then install B01. Verify the actual cuff breakaway torque and keep oil away from the drum. [igus installed limits and dimension table](https://www.igus.com/ContentData/Products/Downloads/iglide_G300_FM_USen.pdf)
- **Cable.** The formed outer conduit has Ø3.50 mm OD and Ø2.30 mm ID. It carries a close-fit, custom 2.28 mm OD × 0.70 mm ID PTFE liner and one continuous Ø0.50 mm superelastic NiTi core. The registered centreline is about 162.719 mm long. The first four cubic spans, lower gland, source housing position and actuator axis are preserved. The last two spans and upper gland move 5 mm toward −Y for access to the adjacent clutch. The upper gland is now (59,−26,264), axial +Z. Use a mandrel or form jig for the thin duct, bond the jacket into its ferrules and validate retained bore, ovality, adhesive compatibility, drainage and pullout. The removable upper brass socket uses an M5×0.5 thread. Deburr the end transitions. Swage both core ends in the stepped plunger bores and pull-test the terminals.
- **Wire qualification.** Treat the small-radius path as a product-specific formed guide. The tightest lower bound is approximately 7.47 mm. Check the incoming or mandrel-formed duct with a 2.29 mm bore gauge before liner insertion, or pre-fit the liner on a sacrificial mandrel and verify a continuous 0.60 mm passage after forming. Allow for liner thermal growth and avoid heat after the polymer is installed. The 0.50 mm wire can reach about 3.4% geometric surface bending strain if it runs on the inside of that bend. A published room-temperature superelastic wire tension result at 6% strain does not qualify this moving bend for fatigue. Order straight superelastic wire with an appropriate transformation temperature and a batch certificate. Test the loaded guide for return force, hysteresis, wear, fatigue and reversal over a declared service life. If the bought liner, duct or core cannot pass, re-form the path at a larger radius and recheck access. [Confluent SE508 wire data](https://confluentmedical.com/wp-content/uploads/2021/03/se508_wire_data-Converted_v2.pdf) · [Primary 0.5 mm NiTi bending-fatigue study](https://link.springer.com/article/10.1007/s40830-022-00375-0)
- **Output clamp.** Two rear-accessible M3 screws draw B06/B07 onto a Ø30 mm phototube land at Z286.2–291.2, with 0.32 mm protective shims. The frame supports the upper square guide, the M5 outlet and the slotted cam follower. A two-piece axial yoke with two M2 screws captures the original Ø9.60×7.00 mm grip at both ends. The 4.20 mm native rod slides through a nominal Ø4.54 clearance passage in the illustrative head casing. That opening corrects the previously solid host envelope in CAD. Do not drill the actual instrument. Survey the fixed phototube land, clamp suitability, guide condition, available rod stroke and end positions before fitting. Keep optical alignment loads and clamp pressure within the head manufacturer’s limits.

## Assembly and acceptance

1. Measure the stand side flats, bar orientation, available space around the two tie rods and clearance to the nameplate. Verify the actual head has a suitably stiff fixed Ø30 mm land and an axial selector. Measure the two optical endpoints, load against the intended coupler, hysteresis and safe travel beyond each endpoint. If those are incompatible, revise the fixture before applying motor power.
2. Fit the B13/B14 pads and captive nuts. Close the stand clamp from the accessible left side. Check the pads for motion, marking and preload loss under the worst measured lever load. Install the shaft, crank, stops and cable in B01 at the workbench. Couple the drum, bolt B01 to the right tower, and check the receiver's grip and reaction on the installed pod. A 1 N axial test at the outlet produces about 60 N·mm of overturning moment about the phototube. Inspect clamp movement and optical alignment under a safely agreed proof load before declaring the attachment load-bearing.
3. Fit the photo collar, ferrule and two-piece jaw. Set zero with the observed ocular detent and the core under neutral tension. Set the two M2 travel adjusters using the actual measured end positions. Secure the settings using removable thread retainer, then test manually in both directions with power removed. In CAD each stop is 0.18 mm beyond its commanded endpoint. A further 0.14 mm clears and 0.22 mm physically intersects the appropriate adjuster. [Stop negative controls and neighbouring selector sweep](review/Stops-and-service.json)
4. Check digital-camera and ocular output downstream at fixed lamp, exposure and sample. Calibrate both stop angles on that scope. Repeat after manual operation, a jam, disconnection, axial clamp movement or a cup slip. Record the running torque or loss-of-step threshold and stop independently before reaching the instrument’s safe load.

The saved-file evaluation compares independent Blender motion samples to the analytic linkage, screens hard parts across the complete angular interval, checks the clamp surfaces and checks bare tool approaches. Bare tools do not represent wrench handles or human hands. The AX05 hand test evaluates an 8 mm radius pad through an 80 mm approach and withdrawal at 25 beam settings. Subtracting 0.2622 mm of possible intervening motion leaves continuous lower bounds of **0.321 mm for the clutch stroke** and **3.395 mm for a wheel quarter-turn** across the full beam range. At the two endpoints and midpoint the clutch margins are 0.789, 0.671 and 0.584 mm. [Continuous fit screen with named contacts](review/fit.json) · [Mount and service-tool check](review/Service-access.json) · [Nosepiece manual access](review/Nosepiece-hand-access.json) · [Fit-print slicing](review/Fit-prints.json)

## One-off hardware allowance

| Increment above the existing AX08 pod | Low | High |
|---|---:|---:|
| Setup, fixture and programming, 2–4 h at ₹500–900/h | ₹1,000 | ₹3,600 |
| Machine jaw/tower and rear bracket, 1.5–2.5 h. Machine collar, guides and arm, 1.5–2.5 h. Turn shaft and pins and cut crank, sliders and cam, 2–3.5 h. Form tooling and conduit, 0.5–1 h. Total 5.5–9.5 h at ₹1,000–1,500/h | ₹5,500 | ₹14,250 |
| Assembly, crimp and initial proof, 1.5–3 h at ₹500–900/h | ₹750 | ₹2,700 |
| Metal and acetal stock | ₹400 | ₹1,000 |
| Bearing, fasteners, nuts and pads | ₹300 | ₹900 |
| Short NiTi, liner, formable duct and ferrules | ₹900 | ₹3,000 |
| Fit-print material | ₹150 | ₹500 |
| **Gross one-off engineering allowance** | **₹9,000** | **₹25,950** |

These are pre-tax planning allowances. The existing pod, cup, motor, encoder, cabling and electronics are outside the amount above. The previous workbook gives no separately quantified AX08 passive bracket credit. An iris/beam combination quoted by one shop may save one common journal/drum setup of 0.5–1 h (₹250–900). Each axis needs its own fixed stand jaw and mechanism. Short-cut material supply, whole-coil minimum purchase, taxes, freight, tooling outside a fitted shop, acceptance on a particular head and any resulting rework need separate quotes.

## CAD and reproducibility

`patch.apply()` installs the linkage once in the open low-play workstation. `patch.pose(q)` then sets all of its moving geometry, the actual selector/knob and the isolated AX08 rotating group. The function also works after reopening the self-contained native. Both functions use millimetres and right-hand input rotation. The saved model is at `q = −1`. [Scene patch](patch.py) · [Station-local pod rotation](pod_motion.py) · [Machining solids and seven printable fit models](cad/)

```sh
# Run from triAct/design/remote-linkage/beam with paths to the release's executables.
python make_cad.py
blender -b --python-exit-code 1 -P build.py
blender -b review/Beam-selector-workstation.blend --python-exit-code 1 -P extract.py -- /tmp/beam-checked
python sweep.py /tmp/beam-checked review/fit.json
python commission.py /tmp/beam-checked
python engineering.py /tmp/beam-checked
python conduit.py /tmp/beam-checked
blender -b review/Beam-selector-workstation.blend --python-exit-code 1 -P service_check.py
blender -b review/Beam-selector-workstation.blend --python-exit-code 1 -P nose_access.py
blender -b review/Beam-selector-workstation.blend --python-exit-code 1 -P render.py
python draw.py
python slice.py prusa-slicer
```

Geometry uses Blender 4.5 LTS, CadQuery/OpenCascade, Python-FCL, NumPy and Matplotlib. Seven supported prototypes were sliced at 0.15 mm layers with a 0.4 mm nozzle. Machine and inspect final journals, threads, rod slots and running bores. Printed parts serve as fit gauges pending material, preload and endurance qualification.
