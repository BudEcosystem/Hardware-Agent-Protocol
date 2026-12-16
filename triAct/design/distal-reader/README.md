# Factory iris and selector position readers

[Current cable-dressed product assembly and operator render](cable-dress/README.md) · [Agent camera inspection across two sessions](review/manual-inspection/receipt.json)

Two independent Arducam UB0240 cameras observe marks fitted to the **factory iris lever** and **factory selector shaft**. If either cable, drive socket or cup slips, the moving mark follows the microscope control. A separate specimen image is still needed to establish the resulting optical effect. No physical unit has been assembled or surveyed.

[Editable complete workstation](review/Distal-reader-workstation.blend) · [Operator view](review/Distal-reader-workstation.png) · [Rendered mounts and sensor views](review/Distal%20reader%20assemblies.jpg) · [Six custom STEP solids](cad/Distal%20reader%20custom%20parts.step) · [Print-scale tag masters](cad/Marker%20masters.svg) · [Parts, fitting and qualification allowances](COST.md)

## Installation geometry

| Feature | AX07 iris | AX08 optical path selector |
|---|---|---|
| Factory member | Ø2.8 mm stem between the condenser carrier and existing socket | Ø4.2 mm shaft between prism housing and existing captured grip |
| Moving marker | ID 12 on a 3 mm wide spring saddle and horizontal tab | ID 22 on a 0.70 mm thick formed spring flag |
| Station reference | IDs 10, 11, 13 on a shoe gripping the retrofit collar's front tongue | IDs 20, 21, 23 on a frame clamped independently to the B07 photo arm |
| Camera support | Two-strut foot on the lamp-housing roof with removable adhesive film; fixed while the condenser lifts | One-piece bridge and board cradle, two M2 clamp screws, resilient pads and lower jaw around the retrofit arm |
| Lens centre to frame aim | (21, −90, 70) to (24, −51, 113.4) mm | (65, −91, 265) to (43, −33, 270) mm |
| Camera field | Long board axis across the microscope | Long board axis nearly vertical |
| Minimum complete black edge in native image | 107.49 pixels | 141.41 pixels |
| Nearest black-corner optical depth across checked poses | 50.93 mm | 56.16 mm |

Each module has a nominal 62 × 9 mm board and 6.22 mm package depth. The manufacturer's drawings give the slot and hole sizes. Lens and hole centre offsets in this model were scaled from the outline, so gauge the delivered boards before cutting a production mount. The manufacturer's range starts at 50 mm. The near iris corner has only 0.93 mm of nominal margin. Check contrast and focus over the entire field at both condenser extremes with exposure and focus locked on both serial- or port-bound cameras. Each head has a local five-millimetre diffused emitter, an open service saddle, two M2 fasteners and a proximal cable restraint. The model ends just beyond each restraint; host-side cable lengths, restraints and computer ports depend on installation. [Arducam dimensional and imaging datasheet, pp. 3–5](https://www.uctronics.com/download/Amazon/UB0240_8MP_Auto-Focus_UVC_Camera_Datasheet.pdf) · [Manufacturer focus-range table](https://docs.arducam.com/UVC-Camera/USB2-UVC-Camera-Kit/Specs-and-Selection-Guide/)

All centres below use the donor's world millimetres. Each matte ArUco 4×4/50 square has a 4.00 mm black edge and 0.8 mm white margin. AX07 columns point +X and rows +Y at neutral. AX08 columns point +X and rows −Z. Print to size and gauge the black square and scale bar. Use measured as-installed corners for the commissioned profile. [Original vector master](cad/Marker%20masters.svg) · [Datums in source](geometry.py)

| Station | Reference centres | Moving centre and motion |
|---|---|---|
| AX07 plane Z = 113.4 mm at nominal height | 10 (13, −57), 11 (36, −57), 13 (41, −41) in XY | 12 (23, −46) at neutral. Rotates about (0, −32) through −12.2091° to +12.8853°. All four marks follow the condenser's ±2 mm lift. |
| AX08 plane Y = −33 mm | 20 (36, 277), 21 (55, 277), 23 (55, 258) in XZ | 22 (35, 264) when pushed. Translates +X by 5.95705 mm to the drawn position. |

## Fit, service and evidence

The derivative preserves all 5,330 original visible mesh-instance fingerprints and transforms at five inherited animation checkpoints. At 31 coupled poses, the seven intended host contacts comprise the two stem clips, iris collar shoe and film, two photo-arm pads, and lamp-foot film. All **248 quiet-zone viewing pyramids** cleared the complete visible installation. The visibility test encloses the full area of each marker and ends 0.04 mm before the ink. These are evaluated poses; continuous solids checks are separately stated below. [Donor comparison](review/donor.json) · [Contact and sightline receipt](review/fit.json)

- A continuous AX08 sweep tested the relative translation of 15 potentially crossing pairs and the union of both longest exposed NiTi-core ends. The spring flag has **0.600 mm** between its inner axial face and the casting at the pushed position and **0.493 mm** between its outer clip lip and the existing jaw. Verify these two gaps on the stand. [Selector sweep](review/selector-sweep.json)
- The closest of 18 moving iris-to-reference/collar pairs was the new flag to its fixed reference rail. The bounded native clearance is **1.190 mm** through the complete 25.0945° lever stroke. The calculation subtracts the maximum surface displacement between 181 samples and an additional 0.0001 mm numerical allowance. Both members share the condenser lift. [Iris sweep](review/iris-sweep.json)
- With both screws and the unplugged camera lead removed, the board components have a clear 8 mm normal withdrawal. Both stations accept a Ø1.64 × 20 mm driver approach to their two M2 fasteners. In the pushed ocular position, the right prism obstructs forward removal of the bare selector flag. **Fit or remove the selector flag with the rod drawn and motor rail isolated.** The 5 mm release stroke clears there and at mid-stroke. The iris saddle releases toward −Z at both extremes and neutral. Verify spring recovery and the real finger/tool grasp on the part. [Service sweeps](review/service.json)
- The existing quarter-turn manual handwheel and clutch approach cleared at all nine controls in the registered working pose. The right-eye access probe retained **24.06 mm** of conservative clearance at the modeled 63 mm interpupillary spacing. Actual operator comfort depends on the user's head and glasses. [Manual access](review/Hand-access.json) · [Ocular access](review/Ocular-access.json)
- Four tags decoded from each of six original 3264 × 2448 Blender camera images through the assembled instrument. The shared reader measured the three lever positions within **0.014°** and the three shaft positions within **0.007 mm** of their native geometric values. These are ideal pinhole image errors. [Production-detector results and image hashes](review/pixel-check.json) · [Independent distortion and lighting exercise](review/vision/README.md)

An alternative AX08 lens centre at X38, Y−91 mm would reduce the apparent axial shift caused by a marker lifting out of plane. The actual right-hand prism obstructed fixed marker 20 from every tested height Z245–285 mm. At Z285 the eyetube also obstructed it. The retained camera therefore views obliquely. With a 0.020 mm target-normal displacement, perspective alone can shift the apparent rod position by roughly 0.01 mm near the pushed end. Measure flag seating, plane error, clip slip and reseat repeatability and propagate these uncertainties into reported position. [Alternative sightline tests](review/fit.json) · [Gauge and optical qualification](review/vision/README.md)

## First article

Four bed-oriented, millimetre-scale STLs are available for first fitting. The iris reference rail rests on its three target pads, the iris cradle on its flat base, the selector cradle on its broad side and the selector lower jaw on its underside. The slicer used a 0.25 mm nozzle, 0.10 mm layers and supports on both cradles and the reference rail. Each file contains one closed shell and yields extrusion on every slicer layer. Keep the mark faces flat when clearing supports. Use the original spring-metal specification for the two moving flag clips. A printed jaw or cradle still needs its deflection, reseating and retention checked before serving as a measurement reference. [Four printable fit samples](cad/print-fit/) · [Per-part slice records](cad/print-fit/slice-check.json)

Deburr and radius the two spring retainers. Gauge their free and fitted throats on sacrificial Ø2.8 and Ø4.2 pins, then measure pull-off force and movement under the maximum working cycle before fitting either to the instrument. The CAD gives loaded clip geometry; free spring force, fatigue, finish compatibility and friction remain unmeasured. Make the reference rails and cradles from a stiff dimensionally stable stock, check the two reference planes with an indicator and measure lens/board centring. Verify lens focus across all eight marks, LED glare, fastener access, the lamp foot’s adhesion to the actual finish and clearance to both rod stops. Repeat gate checks after a witness flag, collar, lens, camera or cradle is reseated. [CAD source](parts.py) · [Stored manufacturing estimates](COST.md)

## Reproduce from the repository root

Set `BLENDER` to Blender 4.5 and use the console Python environment with OpenCV ArUco, NumPy and Pillow. `uv` supplies isolated CadQuery and python-fcl tools. The checkpoints and renderer use a separate child file.

```sh
d=triAct/design/distal-reader
native="$d/review/Distal-reader-workstation.blend"
uv run --python 3.12 --no-project --with cadquery==2.6.1 python "$d/parts.py"
python "$d/artwork.py"
"$BLENDER" -b --python-exit-code 1 -P "$d/build.py"
"$BLENDER" -b "$native" --python-exit-code 1 -P "$d/check.py"
"$BLENDER" -b "$native" --python-exit-code 1 -P "$d/service.py"
"$BLENDER" -b "$native" --python-exit-code 1 -P "$d/linear_sweep.py"
"$BLENDER" -b "$native" --python-exit-code 1 -P "$d/iris_sweep.py" -- --export /tmp/triact-distal-iris.npz
uv run --python 3.12 --no-project --with python-fcl python "$d/iris_sweep.py" /tmp/triact-distal-iris.npz
"$BLENDER" -b --python-exit-code 1 -P "$d/donor.py"
"$BLENDER" -b "$native" --python-exit-code 1 -P triAct/design/remote-linkage/hand_access.py -- --out "$d/review/Hand-access.json" --frame 350 --require-all
"$BLENDER" -b "$native" --python-exit-code 1 -P triAct/design/remote-linkage/ocular_access.py
"$BLENDER" -b "$native" --python-exit-code 1 -P "$d/render.py" -- proof beauty
python "$d/pixels.py"
python "$d/plate.py"
```
