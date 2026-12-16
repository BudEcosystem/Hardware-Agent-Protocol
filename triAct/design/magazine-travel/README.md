# Six-slot registered cassette

All six slots of the saved left-hand magazine accept and return the modeled 75 × 25 × 1 mm slide. All six loaded shelves clear the installed tool during a continuous 37.5 mm index at park. The engineering sibling adds two locating pins, accessible flush screws, a printable retaining comb and dressed geometric reference slides on the five neighbouring shelves. Both designs passed independent saved-file checks. [Original geometry certificate](review/six-slot-travel.json) · [Registered cassette certificate](review/registered-travel.json) · [Editable assembly](review/Registered-cassette.blend)

![Loaded cassette raised 12 mm above the receiver; metal locators and withdrawn clamp screws visible, orange comb closed](review/cassette-register.png)

## Datums and permitted sequence

World XYZ are millimetres. The exchange plane is Z156. The selected slide center is (−80, −144, 156) at the cassette and (0, −32, 156) on the stage. The signed index travel raises the entire cassette. The screw rotates −0.5 revolutions per positive millimetre.

| Slot, bottom first | Unindexed glass center Z | Lift offset | Screw turns from slot 04 |
|---|---:|---:|---:|
| 01 | 133.5 | +22.5 | −11.25 |
| 02 | 141.0 | +15.0 | −7.50 |
| 03 | 148.5 | +7.5 | −3.75 |
| 04 | 156.0 | 0 | 0 |
| 05 | 163.5 | −7.5 | +3.75 |
| 06 | 171.0 | −15.0 | +7.50 |

Index only with all six slides stowed, comb closed and slide jaw open and retracted. Frame 164 is the saved witness. Transfer X is −174 and local transfer Y is −112 (world Y −144). At a selected level, the comb rises 3.75 mm to admit the jaws, then recaptures all label ends after withdrawal. At neutral park, remove both screws and disconnect the cassette actuator before lifting the loaded cassette off the two dowels. The first 12 mm of vertical lift is checked; continued removal beyond this corridor and cable handling need a bench fit. No slot identity, brake state or electrical registration tolerance is inferred from these coordinates.

## Fixed dimensions and trial parts

The slide bottom rests on both rails. Mesh probes measure 0.65 mm above its bare long edges, 0.50 mm at either side, 0.40 mm at the distal end and 0.22 mm to the closed tooth at the label end. The open comb clears the same outgoing ray on all six shelves. The spring centerline spans 9.25 mm closed and 5.50 mm open. Keep fingers and slides clear during adjustment.

| Fit-trial STL | Installed detail | Orientation supplied |
|---|---|---|
| [Six-slot cassette](review/six-slot-cassette.stl) | Consolidated case, cheeks, rail pairs, grip webs, fixed spring/coil seats and bored guide supports | Distal face on bed, channels upright |
| [Keyed receiver](review/keyed-receiver.stl) | Coplanar Z130 seat, metal dowel sockets and two captive M2 nut pockets | Plate underside down |
| [Six-tooth comb](review/six-tooth-comb.stl) | 0.65 mm thick active tooth by 1.0625 mm tall, Ø2.52 eye on Ø2.20 pin, Ø1.62 plunger pilot | Long spine side down |
| [Loaded slide-envelope gauge](review/slide-envelope-gauge.stl) | 75 × 25 × 1.00 with 22 × 22 × 0.25 raised window | Broad face down |

For assembly, locate two Ø3 × 4.21 mm steel dowel envelopes at cassette-local (−22, −15.7) and (+24, +15.2). Fit their receiver sockets to the chosen metal stock. The removable floor has Ø3.26 at the first pin and a 4.06 × 3.26 oblong at the second; nominal transverse radial clearance is 0.13 mm. Two 90° M2×6 flush screws at (−31, −16.1) and (−31, +15.2) clamp the floor into captured 4 mm AF nuts. The head top is 0.029 mm below the floor. A 1.60 mm square driver corridor extends 52.18 mm above either head at park. Compare the chosen hardware with the modeled heads and AF1.3 recess. Fit the Ø2.20 guide pin to the housing and through the sliding eye. Fit the actuator, plunger and return spring as separate working components. Their electrical isolation, termination, force and holding strength remain bench work.

The first trial geometry collided with a jaw guide when its teeth were 1.00 mm thick; proud clamp heads also crossed the bottom-slot jaw path. The delivered tooth keeps its mating face while leaving 0.18 mm nominal X separation from the jaw-guide box at closest approach. Flush screws and a relieved spine remove the other contacts. This small clearance and the printed tooth stiffness warrant a slow test with the gauge at all six levels ahead of loaded glass.

PrusaSlicer 2.7.2 reports one manifold solid per STL. All four files produce extrusion on every layer change. The verification profile uses three perimeters, 25% fill, a 0.40 mm nozzle for the case/receiver/gauge and 0.25 mm for the comb. Support generation is enabled for the case and comb. Inspect support access, flatness and all running fits, deburr the rails and finish the locating holes before use. These are unprinted fit trials. [Hashed mesh and slicer evidence](review/print-trials.json)

## What the certificates cover

Each original slot test checks the carried slide envelope across 26 continuous keyed-motion intervals and the 35 moving XY parts across 1,244 conservatively bounded quarter-frame intervals against the installed assembly. Five occupied neighbours accompany every exchange. In the registered fixture, each neighbour also carries a geometric target and coverslip. For a slot other than 04, its reference geometry occupies the original empty shelf 04 while the selected payload executes the same motion. The payload always represents the saved geometric reference; these checks do not establish camera identity.

The parked index check sweeps every edge of the translated triangles and reverse-tests static vertices plus initial solid containment. It checks every moving/fixed pair through the full index stroke, including the slide at the transfer datum. Gate motion is checked separately against the loaded cassette and the installed machine. An intermediate collision and an offset clear case exercise the detector. The two guides retain 14 mm engagement with 4.50 mm minimum distance to their ends. The nut retains 14 mm engagement with 3.50 mm minimum end margin. The screw's non-mating contacts use a conservative all-angle envelope; mating thread flanks pass 70 sampled positions including one full pitch sampled every 0.03125 mm and all six detents. A deliberate half-lead error produces interference.

The transfer bound admits 0.01 mm numerical boundary tolerance for intended surface contact. Printed variation, slip, acceleration, tooth stress, spring force, static friction, cable drag, actual microscope differences, independence of the slot flags and the brake demand physical measurement. The simulated controller should require a commissioned slot observation before transfer. It should never interpret a geometric certificate as a real sensor reading.

## Reproduce

Run these commands from the repository root with Blender 4.5 LTS and PrusaSlicer 2.7.2. A regenerated blend can have a different file hash; certify that new file before use.

```sh
dir=triAct/design/magazine-travel
python3 "$dir/certify.py" --blend triAct/design/review/TriAct.blend --out /tmp/r4-six.json --jobs 3
blender -b --python-exit-code 1 -P "$dir/build.py" -- --out /tmp/registered-magazine
python3 "$dir/certify.py" --blend /tmp/registered-magazine/Registered-cassette.blend --out /tmp/registered-magazine/registered-travel.json --jobs 3
python3 "$dir/slice_check.py" --dir /tmp/registered-magazine
blender -b /tmp/registered-magazine/Registered-cassette.blend --python-exit-code 1 -P "$dir/render.py" -- --out /tmp/registered-magazine/cassette-register.png
```
