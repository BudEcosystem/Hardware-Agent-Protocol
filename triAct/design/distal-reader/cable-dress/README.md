# Cable-dressed distal readers

Two intact UB0240 USB leads and the two independent LED supply/return pairs leave the stationary camera cradles. They join in a **340 mm removable rear sleeve**. The free ends are two identified USB-A plugs for the host and a separate polarized two-position 5 V lighting plug. The specimen camera, hub and loader use their existing connections. The workstation includes no extra USB hub or PC.

[Complete native workstation](review/Dressed-distal-workstation.blend) · [Operator render](review/Dressed-distal-workstation.png) · [Compact preview](review/Workstation.webp) · [Source and release hashes](review/checksums.json)

| Run | Modeled length | Installation |
|---|---:|---|
| Iris USB | 1,000 mm | Leaves the original molded camera boot, clears the front stage and follows the lamp-housing roof. A low saddle on the rear lamp roof and a tall desk saddle support the branch above the separate loader EXT cable. |
| Selector USB | 1,000 mm | Returns toward the stand in a loose service bend. Three twin saddles share the existing nosepiece loom corridor and keep the jackets separately retained. The lower bend clears the manual fine-focus clutch approach. |
| Iris LED pair | 929.7 / 934.4 mm | Separate insulated conductors from the two LED terminals to the rear source-side junction. |
| Selector LED pair | 950.0 / 948.7 mm | Independent pair to the same junction. Each positive branch has its own 220 Ω resistor. Both returns join at the 0 V splice. |
| Rear sleeve | 339.5 mm centreline | 8.4 mm outside diameter, 7.48 mm nominal bore. Two short end finishes and two removable desk saddles retain the shared section. |

Lengths are geometric developed jacket or insulated-conductor lengths. The stock USB cable is modeled from the camera boot exit to the host plug's strain-relief entry. Arducam specifies a default 1 m cable but gives no cable-length convention, actual jacket diameter, stiffness or minimum installed bend. The model uses a 2.84 mm USB jacket, 0.90 mm insulated LED wires and 18.5 mm minimum USB bend radius. Gauge the supplied assembly and redistribute the service bends before fixing the pads. The 5 V lead ends in an unplugged two-contact PHR-2 envelope with 2 mm contact pitch. Confirm supply polarity and current before mating on site. [Arducam camera and supplied cable](https://www.uctronics.com/download/Amazon/UB0240_8MP_Auto-Focus_UVC_Camera_Datasheet.pdf) · [JST PH housing dimensions](https://www.jst-mfg.com/product/pdf/eng/ePH.pdf)

## Fit and servicing

- The six routed insulation bodies retain at least **0.224 mm** modeled surface separation from one another. This is the minimum straight-segment centreline separation with both jacket radii subtracted. Each LED branch has at least **3.2 mm** measured three-point bend radius in the fitted path. The underlying USB direction changes use analytic radius-18.5 mm fillets or broader curves. [Routing and endpoints](review/routing.json)
- The two camera leads retain about **24 mm and 46 mm** of path length beyond the straight chord to the first fixed anchor for iris and selector, respectively. This measures available curved length. Release the proximal clip, unplug at the camera and release its board fasteners before extracting the board. Check actual unplugging force and supported bend with the supplied harness. The free plug tails can be dressed to the selected computer. [Connector and insulation checks](review/insulation.json)
- The assembly mesh audit checks the six conductors and their fittings against every existing visible solid at five coupled iris/height/selector poses. The accepted contacts are the two factory boots, the four LED terminals, three wrap grips on the static nosepiece loom and three adhesive soles on the lamp housing. The eight entire optical quiet zones retain line of sight at every checked pose. The release also repeats the nine handwheel/clutch approaches and both eye probes. [Native fit and cable extents](review/fit.json) · [Nine control stations](review/Hand-access.json) · [Eye access](review/Ocular-access.json)
- The raised iris USB spans from **(−56, 78, 41)** to **(80, 174.86, 41) mm**. The lower bound from this span to the loader EXT is **30.03 mm**, versus 0.256 mm at the previous crossing. The closest part anywhere on the revised harness is the tall saddle, at **6.00 mm** from EXT. The iris USB’s loose rear tail clears EXT by **6.42 mm**. The two independent keyed EXT plugs and their freely rotating coupling collars retain at least **28.66 mm at the hub and 322.06 mm at the tray** from the reader harness for the full 16 mm draws. [Complete continuous clearance check](review/EXT-service.json) · [Previous native](comparison/Dressed-before-raise.blend) · [Previous crossing result](comparison/EXT-before.json)
- The neutral assembly and four additional action frames preserve the original component meshes and transforms. Only the two original short USB routing placeholders were replaced. The independent eight-megapixel metrology images belong to the sealed parent. [Inherited geometry](review/donor.json) · [Parent native and pixel checks](../README.md)

Three removable pads sit on the actual lamp housing, including the new low rear guide. The raised desk saddle and two shared-sleeve saddles stand on the bench. Use removable pads compatible with the actual paint, lamp temperature and desk finish. The routed cover is openable or split at assembly so both stock USB plugs can stay intact. The lamp leads are dressed with the USB jackets only after their soldered terminals are supported. The camera ends remain independent. The three nosepiece-loom saddles require a physical pull, sag and manual-motion check on the existing harness. Confirm adhesive retention, nonabrasive ties, connector access, working clearance to the hood, and the last free tail length to the actual computer. The routing receipt concerns static dressed jackets and the registered control poses; cable fatigue and freely hanging motion require physical checks. Each LED branch draws about 9 mA on a regulated 5 V source with a 3 V LED drop.  [Lighting and original fitting allocation](../COST.md)

## Crossing supports and installation

Print one of each PETG fit part on its supplied axial face. Both solids have an 18 × 9 mm adhesive footprint, a 2.50 mm throat and a round-bottom channel for the 2.84 mm modeled USB and its two separate 0.9 mm lighting wires. Each STL is one closed manifold and has extrusion on all 60 layers at 0.15 mm with a 0.4 mm nozzle and no supports. The original two desk posts are replaced by these two fittings. The lamp and desk parts stand 7.08 mm and 45.76 mm high. The control layout, open stock plugs and front operator access are preserved. [Lamp STL](cad/lamp-crossing-saddle.stl) · [Desk STL](cad/desk-crossing-saddle.stl) · [Lamp STEP](cad/lamp-crossing-saddle.step) · [Desk STEP](cad/desk-crossing-saddle.step) · [Slicer evidence](cad/slice.json)

1. Measure both supplied cable jackets and check the printed throat on a matching mandrel. Insert the USB first and dress the lighting conductors above it. Check that the fingers release without damaging the jacket and retain the group after it is dressed. Nominal deflection per finger admitting the modeled USB is 0.17 mm; PETG recovery and adhesive retention require a physical check.
2. Install the guide seats at the listed coordinates and align each channel with the local cable tangent. Secure the low seat on the left rear of the lamp roof and the tall seat on the desk. Dress the relaxed USB through them. The center-to-center chord is 166.97 mm and the native route through its shoulder is 179.63 mm. These clips can allow axial slip. Gauge the harness after connection to the actual computer and after a service cycle.
3. The clearance budget allows 0.25 mm excess radius on **each** jacket, 1.0 mm relative placement, pad or surface variation, and 2.0 mm relative excursion outside the raised span. The sum leaves **2.50 mm** at the limiting tall saddle. The raised span separately allows **10 mm** relative excursion in any direction, keeping **18.53 mm** after the same radius and placement allowances. These are allowances for the received hardware. Measure actual OD, relative movement and vertical fall. A thicker pad, softer cable or added slack must fit the combined allowance.
4. With the USB tails dressed, pass a 2.5 mm noncompressing gauge at the closest desk-foot and rear-tail locations. Check both plugged, both fully withdrawn and moving each connector through its entire 16 mm stroke with the other parked and withdrawn. Measure at least 18.5 mm on the raised USB span through the same operation. Reposition the reversible feet and remeasure if the setup exceeds the budget. Both leads and both 220 Ω source-side resistors keep their original terminations.

The proof uses the saved Ø7.3 mm EXT jacket centerline and all 90 fitted native solids. The near portion of the guided EXT retains its coordinates as either end retracts. The loader hairpin that shifts under withdrawal stays left of the reader loom, and the occupied straight at the hub shortens. The continuous spatial cover subtracts 0.093 mm for the maximum unsampled centerline distance and a further 0.081 mm for surface representation. The original sealed optics and the prior cable dressing are retained for comparison. [EXT source and service model](../../loader-cable-guide/README.md) · [Archived dressing build recipe](comparison/previous-recipe.tar.gz)

## Reproduce

Use Blender 4.5 with the factory workstation dependencies, Python with NumPy/SciPy for route dimensions and Pillow for the display export. Set `BLENDER` to the executable. To regenerate the printable guides, install CadQuery 2.6.1 and PrusaSlicer 2.7.2 and use the first Python command from the repository root. The released native can also be reopened and audited directly.

```sh
d=triAct/design/distal-reader/cable-dress
n="$d/review/Dressed-distal-workstation.blend"
python "$d/saddles.py" --slicer prusa-slicer
"$BLENDER" -b --python-exit-code 1 -P "$d/assemble.py"
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/audit.py"
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/internal.py"
"$BLENDER" -b --python-exit-code 1 -P "$d/source.py"
python "$d/electrical.py"
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/ext_service.py"
"$BLENDER" -b "$n" --python-exit-code 1 -P triAct/design/remote-linkage/hand_access.py -- --out "$d/review/Hand-access.json" --frame 350 --require-all
"$BLENDER" -b "$n" --python-exit-code 1 -P triAct/design/remote-linkage/ocular_access.py
"$BLENDER" -b "$n" --python-exit-code 1 -P triAct/design/remote-linkage/render.py
python "$d/publish.py"
```
