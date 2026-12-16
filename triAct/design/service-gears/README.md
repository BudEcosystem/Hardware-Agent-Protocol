# Service gear pair for the common rotary cartridge

This drawing set replaces the trial 17T pinion and 45T idler with two machined solids. The pinion is a split-hub steel part with a commercially available M1.2 screw. The bearing-bronze idler runs directly on a finished steel journal and carries its three clutch dogs in the same blank. Motor centre, output centre, handwheel, cup and selector positions remain at their original datums. The phase relationship gives **45/17 motor turns per spindle turn** when engaged. The companion spindle design supplies the finished shaft, positive thrust seats, sliding collar and fork. [Drawing set, three pages](review/gear-drawings.pdf) · [Native gear cartridge](review/gear-cartridge.blend) · [Combined service cartridge](../service-spindle/review/Service-cartridge.blend)

| Manufacturing file | Use |
|---|---|
| [17T pinion STEP](review/17T-pinion.step) · [17T full tooth outline DXF](review/17T-profile.dxf) | Machine one S17400 / 17-4 PH, H1150 split pinion per pod. |
| [45T idler STEP](review/45T-idler.step) · [45T full tooth outline DXF](review/45T-profile.dxf) | Machine one C54400 integral gear and dog ring per pod. |
| [DIN 84 screw STEP](review/DIN84-M1.2x4.step) | Purchase one SFE-M1.2-4-A2. The modeled thread flanks permit physical engagement and removal checks. Check purchased screw threads with a gauge. |
| [Pair render](review/gear-pair.png) · [Clamp detail](review/pinion-clamp.png) | Two views of the same solids, with neighbouring parts hidden for visibility. |
| [Editable solid generator](make_solids.py) · [Rack and flank function](tooth.py) | Parametric source. The CAD kernel reimports each STEP as one valid solid. DXF units are millimetres; cut the `FINISHED_TOOTH` layer. The other two layers are references. |

## What changed at the mesh

The former tooth used four straight segments on each active involute and a sharp radial extension down to the root. The new flanks and root blends come from the envelope of a 20° rack cutter rolling on the pitch circle. The cutter has a 0.190 mm tip radius, a 1.25-module dedendum and a 0.500 mm module. The 17T pinion has +0.020 profile shift and the 45T idler −0.020. Each tooth is thinned 0.050 mm at its reference circle. The STEP carries spline flanks with tangent generated roots and circular tip/root lands. The fine DXF provides the same ordered section for wire or optical comparison. [Parametric geometry](tooth.py) · [KHK gear dimension equations](https://khkgears.net/new/gear_knowledge/gear_technical_reference/calculation_gear_dimensions.html)

The full-height Ø23.50 idler tip would run below the mating pinion's generated involute at the tightest effective centre. **Ø23.40 mm** leaves 0.089 mm of line-of-action margin above that transition at a 15.44 mm centre distance. Both gears have 2.80 mm face width. The pinion occupies Z25.45–28.25, the idler Z26.00–28.80, with 2.25 mm nominal axial overlap. The motor is centred at X−15.50, both axes at Y0. Fixed dog phase is measured from the idler tooth centred on +X. Finish the opposed thrust faces Z26.00/28.80 before measuring the bore and lead.

| Critical fit | Acceptance for the manufactured pair |
|---|---|
| Motor shaft and hub | Pinion bore Ø1.506–1.515 before clamping on the measured Ø1.490–1.500 shaft. This gives 0.006–0.025 mm diametral assembly clearance. The commercial screw enters a Ø2.40 spotface and Ø1.35 clearance in the free jaw. Its far jaw takes a through M1.2×0.25–6H tap. |
| Clamp manufacture | 0.22 ±0.02 axial split and 0.25 ±0.02 transverse relief. Tap, gauge and deburr first, then slit. Verify the kerf of the saw or fine wire. A 0.25 mm wire already exceeds the nominal axial slit width before discharge overcut. The opposite half of the hub remains integral with the gear. |
| Screw and tool | Accu DIN 84 SFE-M1.2-4-A2, 4 mm underhead, Ø2.30 × 0.80 mm maximum head, 0.30 mm slot. At nominal dimensions the far jaw provides at least 1.69 mm of full-circumference tapped length, before thread entry/runout. An example allowance of one full pitch across both ends leaves 1.44 mm, about 5.8 engaged turns. Inspect with actual gauges. [Accu fastener drawing and tolerances](https://www.accu.co.uk/slotted-cheese-head-screws/6436-SFE-M1-2-4-A2) |
| Idler and thrust | C54400 finished bore Ø6.018–6.030, matching the companion Ø5.990–5.996 journal for 0.022–0.040 mm diametral clearance. The 45T part replaces the former separate schematic gear sleeve. Both thrust faces carry annular lands R3.05–4.50. Shim the companion mechanical capture to 0.02–0.08 mm axial endfloat. [Concast bronze applications and specification](https://www.concast.com/files/reference-guide-download.pdf) |
| Dogs and selector | Three 59° dogs at 120°, R4.70–5.60, rise 1.35 mm. Check both driving directions, positive disengagement and alignment before reengagement. The gear-only donor contains the earlier sliding support. Use the spindle derivative for the working shaft and final selector. [Companion spindle design](../service-spindle) |

## Verification and shop acceptance

Reopening the Blender assembly gave zero unexpected host intersections. The swept pinion has ≥0.539 mm to the motor seat, the catalog screw ≥1.725 mm to that seat, and the idler ≥0.505 mm to the motor flange. These are nominal packaging bounds. The head seats on the shoulder, the original fork and sliding dogs block both signs of relative rotation, and the fully released dogs have 1.15 mm axial separation. All 46 retained exterior meshes and transforms match the baseline. The assembled screw withdrew through 16 corresponding helical poses. A 180° rotation at fixed axial insertion produced **6,861 intersections between the far-jaw and screw thread**. The head was excluded from that control. The pinion and screw also cleared the open-seat insertion route at 112 poses. [Native mesh and contact results](review/fit.json) · [Insertion and thread evidence](review/service-check.json)

Both flanks were approached independently at 25 relative phases spanning a whole tooth, at each of 15.44, 15.50 and 15.56 mm effective centre distance. Separating and then binding the actual saved transverse sections gave 150 physical-geometry contact controls. All 17 and 45 individual teeth were compared with the generated curve. Nominal native backlash from the sections is **0.101–0.103 mm** at the idler pitch circle, against 0.100 mm by involute calculation. The CAD geometry is periodic. On real parts measure the full hunting cycle of **45 pinion turns / 17 idler turns** to expose individual tooth and eccentricity errors. [Geometry, contact ratio and tolerance corners](review/fit.json)

| Effective centre | Analytical backlash, no errors | Lash including thickness/profile errors | Contact ratio with minimum tip sizes |
|---|---:|---:|---:|
| 15.440 mm | 0.0568 mm | 0.0156–0.0979 mm | 1.639 |
| 15.500 mm | 0.1000 mm | 0.0587–0.1413 mm | 1.519 |
| 15.560 mm | 0.1449 mm | 0.1034–0.1863 mm | 1.401 |

The ±0.060 mm effective centre envelope combines ±0.020 mm measured location, 0.020 mm maximum radial journal float, 0.007 mm maximum eccentricity on each gear, and 0.006 mm reserved for other movement and temperature. The separate tooth stack includes ±0.010 mm circumferential thickness per member and ±0.005 mm normal form error on each working flank. Root diameter tolerance is ±0.020 mm. Verify the imposed centre, parallel axes, lead and mounted TIR under the actual assembly load. At the tight corner the minimum tip/root allowance is 0.065 mm. Use the fit evidence and gauges to check whether the assembled instrument achieves these limits.

1. Inspect materials, tooth profiles, spans and runout on the finished reference bores. Use a span micrometer across 2 teeth on the pinion, target 2.2930 ±0.0094 mm, and across 6 on the idler, target 8.3797 ±0.0094 mm. Check the complete shape on a comparator or CMM, especially the pinion below its base circle. Record the actual bore, M1.2 thread, kerf, thrust faces, 45T bush clearance and dogs. A local supplier lists ASTM B139/C54400 rod; the specified grade, lot certificate and short-cut price need confirmation. [Indian C54400 stockist](https://unionsteel.co.in/products/phosphor-bronze/) · [H1150 stock condition](https://www.pennstainless.com/resources/product-information/stainless-grades/precipitation-hardening-grades/17-4ph-h1150/)
2. With the shell lifted off, side-load the pinion assembly 1.25 mm below its running position, raise it, then place the motor and establish axial overlap. Seat the housing on a clean, in-spec shaft. Establish the permissible tightening torque on a sacrificial hub, a representative supplied motor shaft, and the selected A2 screw. Record clamp closure, running TIR, pull-off force and slip torque against the measured service load before setting a shop torque. The proposed fit does not establish friction, fatigue life or motor torsional capacity.
3. Gauge idler float after final thrust capture. Use a low-transfer marking compound to confirm the contact band lies on the active flanks and clear of the root, with no edge loading at either end of the face. Measure lash, drag and full manual release at the tight positions. Bench-test wear, contamination control and material-compatible lubrication in the closed cartridge under the intended duty and temperature. Establish torque and axial margins with the actual microscope load and release mechanism.

## Incremental cost of the bronze idler

The current workbook includes both these bronze wheels and the matched spindle supports. The complete dry retrofit is **₹2,40,254–₹5,34,787 assembled with first checkout**. The nine complete cartridges account for **₹68,750–₹1,99,200**, or **₹7,639–₹22,133 each** at that batch size. [Current estimate and cost breakdown](../../electronics/README.md) · [Editable INR workbook, row 117](../../electronics/TriAct-build-cost-INR.xlsx)

The **earlier near-net estimate** allocated ₹1,250–₹2,150 per pod for stock, gear/clutch parts, bearings, mount and printed shell, plus **₹18,000–₹76,725 per batch of nine** for shop work. That historical machining allowance included machining the pinion, cutting **17T** teeth, the D spindle, the selector fork, **12–54 minutes per set for the idler dogs and collar**, inspection and batch tooling. The lower estimate assumed a near-net 45T gear. The earlier Mädler 21104500 comparison is a 4 mm-wide free-machining **steel** wheel. It does not provide the specified bearing-bronze wheel, bore, custom tooth allowance and integral dogs. [Existing batch assumptions](../motor-cartridge/README.md#cost-of-nine-service-cartridges) · [Current workbook](../../electronics/TriAct-build-cost-INR.xlsx) · [Mädler wheel material](https://www.maedler.de/Article/21104500)

| Additional work for nine identical bronze wheels, assuming an equipped shop | Lower case | Higher case |
|---|---:|---:|
| Extra shared 45T mandrel/program/first profile setup | 1 h | 3 h |
| Per wheel, turn the rough blank and generate its 45T profile | 12 min | 25 min |
| Net extra time across nine | 2.80 h | 6.75 h |
| At current ₹1,000/₹1,500 blended hourly rates | **₹2,800 / batch** | **₹10,125 / batch** |
| Net extra per pod, rounded | **₹311** | **₹1,125** |

Adding the bronze-wheel operation to the earlier baseline gives **₹20,800–₹86,850** for that portion of the nine-cartridge shop work, before the matched spindle supports. This engineering allowance awaits a supplier quote. It assumes reuse of the module-0.5 cutter or the shop’s existing fine-wire setup. Replace it with the actual incremental quote. Charge only any landed premium over the existing stock/fastener provision for traceable bronze, pre-aged steel and screws. The integral bronze bore eliminates the old separate radial sleeve. The two output bearings remain a spindle item. Published UK price for the A2 screw is £0.60 each at the six-piece tier, £5.40 for nine before VAT and delivery. Neither the purchased screw nor the ordinary bearing and stock lines should be added again at full value. An extra hob, rejected blanks, setup minima or outside gear metrology require pricing if the chosen shop needs them. [Industry hourly rates, IIT (ISM)](https://www.iitism.ac.in/storage/Offficeorders/officeorder67d01b34d10b11741691700.pdf) · [Accu screw](https://www.accu.co.uk/slotted-cheese-head-screws/6436-SFE-M1-2-4-A2)

## Reproduction

Use Python 3.12 with CadQuery 2.7.0, ezdxf, NumPy, Shapely and Matplotlib, plus Blender 4.5 LTS. Run the following commands from this directory. Manufacturing dimensions use the cartridge Z datum. The 17T and screw STEP files have their axis at local X0, while the assembled pinion origin is X−15.50. All three files use millimetres.

```sh
python make_solids.py
blender -b --python-exit-code 1 -P build.py
blender -b review/gear-cartridge.blend --python-exit-code 1 -P native_check.py
blender -b review/gear-cartridge.blend --python-exit-code 1 -P service_check.py
python check_mesh.py
python drawings.py
blender -b review/gear-cartridge.blend --python-exit-code 1 -P render.py
```
