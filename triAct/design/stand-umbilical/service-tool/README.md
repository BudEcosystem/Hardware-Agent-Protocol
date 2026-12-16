# HD44 jackscrew offset key

A removable, one-piece steel key can drive both captive screws while the thick microscope cable and neighbouring loader connector stay seated. The 21 mm arm turns outwards across 184°. Its ground tip reaches the slotted portion of the NorComp combination head. The model checks clockwise and counterclockwise engagement. [Installed view](review/installed.png) · [Dimensioned shop drawing](review/offset-key.pdf) · [Editable tool](review/Offset-key.blend) · [Machining reference STL, mm](review/offset-key.stl)

![Blue offset key driving the lower-X screw at the mated microscope backshell; the neighbouring EXT connector is visible](review/installed.png)

## Installed service

1. De-energize the equipment. Keep both cable plugs seated and support the 959 hood against its mating face. Approach the chosen jackscrew from above with the handle pointing away from the connector centre. The lower-X screw lies at X 276.48 mm and the higher-X screw at X 323.52 mm. The hood stays stationary as the captive screw backs out.
2. With the tip 4 mm back from its engaged depth, clock the handle within 92° of the outward horizontal. Seat the blade squarely in the long slot. Keep light axial pressure as the blade takes up approximately 3.3° of clearance and the two edges meet opposing flanks.
3. Turn toward the end of the working sector. To continue, withdraw 4 mm axially, swing the handle back 180° through the outward sector, and re-seat. The slot accepts the reversed blade. Alternate screws to avoid cocking the shell. The nominal 4-40 pitch is 0.635 mm per turn. The checked 3.40 mm screw travel covers 5.35 turns and clears the nominal jackpost face by 0.281 mm.
4. With the tip clear, return the handle to the outward horizontal and lift the key. Full rotation is clear 68 mm above the screw axis. Remove the tool before the hood's separate 22 mm extraction. Reverse the sequence for installation, using the qualified fastener preload. [Plug service travel](../review/registration.json)

## Fit and force

| Quantity | Nominal result |
| --- | --- |
| Slot width × depth on both supplier solids | 0.80 × 1.00 mm. The long flanks were probed on both sides of the Phillips recess at 0.12, 0.40 and 0.73 mm insertion. |
| Ground parallel tip | 2.80 × 0.64 mm, inserted 0.80 mm. Side clearance 0.080 mm per face, floor clearance 0.200 mm, opposing contact separation 2.759 mm. |
| Key body | Ø3.00 mm bar, 3.00 mm centreline bend radius, 21.00 mm axis-to-end reach. Working finger position 16 mm from axis. A 5 N tangential test force at that radius produces 0.080 N·m of input moment. |
| Working and reindexing sweep | Both ends pass at least **0.90 mm** to installed hardware around a conservative full-diameter steel envelope. A Ø10 mm local fingertip envelope keeps at least **3.70 mm**. The separate jacket check at the lower-X screw bounds steel and fingertip clearance by at least 3.0 mm. |
| Captive screw rotation and axial withdrawal | A full rotation at every location along 3.40 mm of backout clears both casting halves and the socket flange. The smallest nominal radial margins are 0.170 mm around the thread, 0.122 mm around the narrower shank and 0.386 mm around the head past its bearing plane. The seated head bears on the casting and the threaded tip engages the jackpost as designed. |
| Straight-shaft positive control | At the lower-X screw, the original straight centreline passes through the cable from 24.721 to 39.222 mm behind the cap. At the higher-X screw this ray clears the jacket. |

The receipt reopens the frozen stand lead, the cabled loader and the field workstation with its independent objective reader. It compares a continuous family of direct, withdrawal, reindexing and overhead approaches with evaluated native surfaces. It bounds midpoint-to-cell displacement with centreline arc length, rotation chord and translation, including a 0.001 mm numerical allowance. The production assembly must provide free space above the rear panel for the outward-facing tool. The operator services one stationary plug at a time. [Hash-bound native audit](review/access.json)

## Fabrication and bench acceptance

Form the round steel bar, then grind the tip's paired flats parallel for the first 1.20 mm and blend into the round stock over 2.90 mm. The wide blade edge follows the handle direction. Deburr the end without removing the opposing drive lands. Specify the steel and heat treatment with the toolmaker and proof-test the finished tool. The blue surface in the image identifies the tool. Commercial offset drivers demonstrate the general drive arrangement, but require their own size and swept-volume checks for this narrow hood. [STAHLWILLE offset slotted driver](https://stahlwille.com/en_de/products/detail/880288)

Measure the purchased slot, verify full-depth engagement without bottoming, and cycle both fasteners to the connector supplier's approved assembly preload and measured breakaway torque. Inspect for blade twist, slipping, slot damage and captive-screw binding. Check actual glove access, cable dressing and casing tolerances through all steps. The 0.080 N·m lever example is a force calculation. Actual mating torque, grip and blade strength await a bench test. The vendor's drawing specifies zinc-plated steel 4-40 jackscrews, a 45° backshell and a general linear tolerance of ±0.38 mm. Bench-fit the blade to the purchased heads because the model's side clearance is smaller than that general tolerance. [NorComp assembly drawing](https://content.norcomp.net/rohspdfs/BackShells/95Y/959-025-030R121.pdf) · [NorComp native 959 STEP assembly](https://content.norcomp.net/3d-drawings/step/959series/959-025-030R121.STEP.zip)

## Reproduce

Run from the repository root with Blender 4.5 and Python with NumPy and Matplotlib. Each command writes only to this package's review directory. The checks require the three released workstations at the SHA-256 values in the verifier.

```sh
tool=triAct/design/stand-umbilical/service-tool
python3 "$tool/drawing.py"
blender -b --python-exit-code 1 -P "$tool/build.py"
blender -b --python-exit-code 1 -P "$tool/verify.py"
```
