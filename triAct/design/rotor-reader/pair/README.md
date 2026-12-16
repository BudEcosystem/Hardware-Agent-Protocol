# Two stage motor readers on the nine-drive workstation

The Stage X and Stage Y motors each carry a shaft-mounted magnetic target and an independent angle reader. A dedicated camera sees absolute stage position using four fixed and two moving marks. All nine motors retain their original drive wiring and guarded manual clutches. The left slide loader, central microscope and right controller are present in the editable scene. [Open the standalone Blender installation](review/Stage-pair-workstation.blend) · [Operator view](review/Stage-pair-workstation.png) · [Rear rack view](review/Stage-pair-rack.png)

| Installation item | Fitted quantity and location |
| --- | --- |
| Magnetic target, extended motor shaft, sensor PCB and bored housing | One set each on AX03 and AX04. The other seven stations use their standard CR01B shaft, shell, bezel and cartridge seat. |
| Six-core field cable and bridge | Two independent cables end at two GH plugs and two Pico bridge assemblies. AX03 uses rack slot 7, AX04 uses slot 8. Jacket lengths in the model are 503.642 mm and 455.573 mm respectively. Allow separately for leaders, splices and installation slack. |
| Common rack and guides | One nine-position rack and both RR07/RR08 guides. Seven card lanes are empty. Each populated bridge has one micro-USB port for the host. Host USB cords, hubs and the computer are installation items. |
| Absolute stage camera kit | One camera, permanent pedestal, six coded marks and the XY21B foot. The two rotor readers indicate shaft angle. The separate camera observes where the carriage is. |

The special extended shaft requires supplier confirmation and magnetic calibration on each fitted motor. The housing and linkage clearances below come from CAD. Physical shaft retention, stage positioning accuracy, travel limits and manual comfort require checks on the actual instrument. [Reader drawings, parts and qualification conditions](../README.md) · [Stage registration and fit](../../stage-datum/README.md) · [Electronics and cost workbook](../../../electronics/README.md)

## What the saved model verifies

- At six timeline positions, 6,387 visible part instances exactly match the selected release donors in both mesh and pose. The seven standard cartridges match the original CR01B release. Both stage cartridges, the powered equipment and the rack match the all-nine installation with the revised RR08 guide. The standalone file has no external Blender libraries, images or fonts. [Geometry and donor hashes](review/geometry.json)
- Each stage station has 76 tagged reader members, including the extended shaft. All seven other stations have zero. The reopened file contains exactly two field jackets. Both rack connections have six wire–tail–terminal contacts, with zero cross-pin intersections. Electrical continuity, connector seating and USB readout require a physical assembly. [Rack checks](review/geometry.json)
- Across the continuous 18 × 14 mm stage rectangle there are zero unexpected witness contacts and zero obstructions in the six marker viewing volumes. Four adhesive bondlines contact the stage plate, and the moving shoe and its two clamp screws contact the X vernier. [Stage sweep and visibility](review/stage-fit.json)
- The parked operator study finds clear paths for all nine quarter-turn handwheel approaches and all nine clutch presses. The narrowest modeled margin is 0.207 mm at the Stage X handwheel. The eye-axis clearances are 48.82 mm left and 24.06 mm right. The slide-transfer check bounds the carried glass, label and coverslip over the full 312-frame cycle against 309 added witness instances, with at least 14.458 mm clearance. [Hand, optical and specimen results](review/access.json)

## Reproduce with Blender 4.5 LTS

Run the commands from the repository root. The builder checks the full-installation and standard-cartridge source hashes before assembling the pair. The verifier opens all three projects independently. Both product photographs use the original installation cameras and the saved pair geometry. [Render settings and image digests](review/renders.json)

```sh
pair=triAct/design/rotor-reader/pair
native="$pair/review/Stage-pair-workstation.blend"
blender -b triAct/design/rotor-reader/review/Complete-workstation.blend --python-exit-code 1 -P "$pair/build.py"
blender -b --python-exit-code 1 -P "$pair/verify.py"
blender -b "$native" --python-exit-code 1 -P triAct/design/stage-datum/check.py -- --output "$pair/review/stage-fit.json"
blender -b "$native" --python-exit-code 1 -P "$pair/access.py"
blender -b "$native" --python-exit-code 1 -P "$pair/render.py"
```
