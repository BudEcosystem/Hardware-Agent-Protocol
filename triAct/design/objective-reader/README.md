# Independent dry-objective and detent reader

Each fitted 4×, 10× and 40× objective carries its own keyed sleeve and optical identity vane. A separate spring follower enters a V seat on the same sleeve and reports its actual depth. Slipping the AX05 drive collar cannot change either reading while the turret stays still. The 100×, missing tag and intermediate positions yield no eligible dry objective. [Editable installed assembly](review/Objective-reader.blend) · [Optical sweep](review/optical-sweep.json) · [USB endpoint](endpoint/README.md) · [Carrier schematic, PCB and circuit simulation](../../electronics/objective-reader/README.md)

![Installed independent objective reader, colored vanes and spring follower](review/installed.png)

## The existing label camera

Reprojecting the actual color-band meshes through the 16 mm label camera at 2688 × 1536 puts the bottom of every band above the image. The short 4× objective is entirely out of frame. Part of the 10× and 40× metal barrels appears near the top, but their profiles do not identify the barrel or show a seated detent. A mirror or extended marker could create another ray path near the slide. Dedicated forks leave the label camera available for slide reading. [Numerical camera projection](review/optical-sweep.json) · [Original stand and drive](../controls.md)

## Mechanical and optical interfaces

| Part | Trial dimensions and construction |
| --- | --- |
| Three indexed cuffs | The trial bore follows the 46-flute Ø17.7 mm modeled grip with 0.095 mm radial assembly clearance. Install from the specimen end after removing the objective. The shallow mating flutes carry clocking and a brass-tipped M2 retains the axial setting. Actual barrel diameters, flute profiles, shoulders and thread clocking require individual measurement. |
| Upper identity vane | Each 0.8 mm opaque steel vane has one ID aperture and a separate registration aperture. Four Omron EE-SX1320 forks share a 38.6 mm read radius at −15°, −7.5°, +7.5° and +15°. Windows measure 1.02 mm tangential × 1.95 mm radial. The long opaque ends prevent entering or departing edges from imitating a valid code. |
| Lower registration cam | Two through-fasteners and two Ø2.52 × 4 mm spacers attach the second 0.8 mm steel cam to the cuff and upper vane. A tapered steel follower enters the 1.65 mm deep external seat. A Lee CB0050C 09 E spring, Ø1.65 mm guide bush and hard stop constrain the follower. |
| Depth readhead | A fifth fork reads a 0.52 mm radial window in the 0.4 mm steel flag attached to the follower. Losing the cam advances the tip another 1.45 mm to a physical stop and extinguishes the depth witness. Paired 0.075 mm opaque field stops restrict each beam to 0.30 × 1.00 mm. |
| Fixed support | The removable readhead attaches to the replaceable Ø7.2 mm AX05 pulley hanger by a recessed M2 bolt and locknut through one Ø2.10 mm cross-hole. Drill the aftermarket hanger off the instrument. Verify bracket deflection with the actual spring and cable forces. |
| Electronics | Five identical 9.20 × 4.40 × 1.00 mm sensor PCBs feed a dedicated USB Pico H/MCP3008 endpoint. Four individual emitters read the vane, and the fifth reads depth. Twenty leads run from their fork pads through one sleeve to five keyed plugs under the hub-mounted cover. [Cable cut list and service geometry](../objective-harness/README.md) · [Printable case](../objective-carrier/README.md) |

Two 0.075 mm masks and a nominal 0.8 mm vane in the minimum 1.80 mm vendor slot leave 0.425 mm per side. A 0.20 mm total opposing thickness, placement and runout allocation per side leaves 0.225 mm. The 4 × 4 × 5.1 mm package, 2.8 mm slot depth, optical center 1 mm below the tip and recommended solder lands come from the manufacturer drawing. The selected spring's free length is 15.875 mm and its rate is 0.049 N/mm. [Omron datasheet, pp. 1–3](https://www.aratas.com/us-en/system/files/datasheet_pdf/E454-E1.pdf) · [Lee Spring, Bantam series](https://www.leespring.co.uk/sites/default/files/2020-01/Compression_Springs_Lee_Spring_UK_Eng.pdf) · [Native sensor PCB](endpoint/fork-board/EE-SX1320.kicad_pcb)

## Saved-geometry checks

| Check | Result |
| --- | --- |
| Actual shutter and cam mesh, full revolution | Of 7,200 poses at 0.05° spacing, 11 accepted each commissioned station within sampled ±0.25°. The other 7,167 rejected. |
| Alignment error and gray signals | A separate sweep expanded the detector points from ±0.15/0.50 to ±0.30/0.64 mm tangential/radial and the depth points from ±0.15/0.50 to ±0.26/0.56 mm. Even allowing each partial bit to resolve either way, the largest sampled deviation was 0.95° and there were zero wrong-station decodes. |
| Missing and wrong tags | Removing each plate from its sector gave zero valid reads over ±24° around that sector. The host test rejects a physically observed ID that differs from the requested ID. A deliberately transferred cuff, incorrectly identified barrel or changed objective thread seating requires manual re-registration. |
| Spring and load | The 1.44 mm wide tapered nose travels from radius 38.15 to 41.25 mm. The modeled spring load is 0.045–0.197 N. The maximum estimated extra cam torque is **12.1 N·mm** from the saved profile and spring curve. OEM detent and friction add load. The physical drive and clutch margin have not been measured. |
| Static and moving clearances | No unexpected mesh crossings in the 2° rigid-body sweep or 63 open-stroke follower placements. A separate test contacts the intended stop at −1.45 mm and clears it at −1.44 mm. All added parts clear the reference Z156.75 specimen plane by at least 5.75 mm. |
| Operator access | Against the added kit alone, two 18 mm radius eye probes retain ≥125.24 mm over their 80 mm approaches. The 8 mm radius fine-focus pad retains ≥111.24 mm on its side approach and face sweep. Direct access to the remaining manual turret grip and objective changeover still needs a hands-on trial. |
| Fabrication and logic | PrusaSlicer produced extrusion in every layer of all five one-piece manifold fit prints, 58–396 layers. Native KiCad DRC found zero violations and zero unconnected pads on the sensor breakout. Host tests cover all 32 optical words and exercise the actual device loop against a pin/SPI/USB fixture. |

At nominal geometry the 0.52 mm depth window passes the entire 0.30 mm beam within ±0.11 mm of the seated setting. Partial overlap extends to ±0.41 mm. Bench qualification must show where the chosen photocurrent thresholds switch under misalignment, wear and contamination. With the retaining screw released, independent rotation against the native grip first produces flank contact at 1.081–1.082° about the barrel axis in either direction, for all three collars. That free play can move an outer vane point up to 0.487 mm, exceeding the 0.15 mm setup budget. Seat the cuff against a repeatable flank, torque and mark its retention, then verify loaded reversals on the actual barrel before trusting registration. [Positive-key measurement](review/cuff-keying.json)

The fifth fork observes the add-on follower. The original OEM pawl is hidden. A jammed native pawl can coexist with an externally held, optically registered angle. The actual relation between the external V seat, native click and optical field must be commissioned on each instrument. Ray coverage cannot establish photocurrent, response time or performance under vibration. [Optical and load evidence](review/optical-sweep.json) · [Installed fit and access](review/installed-fit.json) · [Print evidence](review/slices.json) · [Service detail](review/reader-detail.png)

## Fabrication and field checks

1. Identify each objective by serial or witness mark. Survey flutes, shoulder, actual barrel envelope, collar slip, thread clocking and native-click repeatability in both directions. Print the three trial cuffs, guide/hanger and cover. The steel cam, nose, spring, bush and foil field stops are separate working parts. Use a metal hanger or a reinforced structure whose loaded deflection is measured. [Fit prints](print)
2. Cut and deburr 0.8 mm opaque stainless vanes and cams. Files ending in *transfer* omit both fixing holes. Seat each barrel at its actual native click, center a reference target, fixture the vane and V cam to the calibrated reader, and transfer-drill the two holes as a matched set. Record the collar clock, axial shims, focus height, optical magnification and center image. Recut from measured datums if matching would exhaust the hole edge or runout budget. [Millimetre DXFs](cut)
3. Gauge the 0.52 mm slot and finished point radius, polish the guide, then fit the spring, sleeve and cover. Verify a return under gravity and cable load, gauge dark/bright displacement with an indicator, and sweep both ways through all four stations. Keep total tangential setup error within 0.15 mm and depth-channel registration error within 0.11 mm. Measure extra torque against available drive torque and manual clutch margin.
4. Assemble all five heads and their masks. Measure actual light current and black, transparent, gray, missing, oily and dusty conditions under working and ambient illumination. Repeat at upper and lower allowed stage heights before introducing fragile slides. Record at least 100 bidirectional cycles per commissioned objective including full torque, glass clearance, optical field and raw counts.
5. Hold the turret stationary and slip the AX05 coupling. Interrupt between stations, remove a vane, restrain the follower, open/short each emitter and receiver, interrupt USB and reboot while seated. A fresh, stable challenge and matching serial commissioning record must precede capture. Time the fastest manual move against the independent polling interval, including leaving and returning to the same lens. [Wiring and protocol](endpoint/README.md)

## Reproduce

Run from the repository root with Blender 4.5, PrusaSlicer, KiCad 9 and Python. The native build reads the frozen dry workstation and writes this separate sibling.

~~~sh
blender -b --python-exit-code 1 -P triAct/design/objective-reader/build.py
blender -b triAct/design/objective-reader/review/Objective-reader.blend --python-exit-code 1 -P triAct/design/objective-reader/optics.py
blender -b triAct/design/objective-reader/review/Objective-reader.blend --python-exit-code 1 -P triAct/design/objective-reader/fit.py
blender -b triAct/design/objective-reader/review/Objective-reader.blend --python-exit-code 1 -P triAct/design/objective-reader/keycheck.py
blender -b triAct/design/objective-reader/review/Objective-reader.blend --python-exit-code 1 -P triAct/design/objective-reader/render.py
python3 triAct/design/objective-reader/slice.py prusa-slicer
python3 -m unittest discover -s triAct/design/objective-reader/endpoint -p 'test_*.py'
~~~
