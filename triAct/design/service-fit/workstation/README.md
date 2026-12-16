# Full workstation with nine low-play rotary cartridges

The fitted derivative corrects the three interface collisions documented here. It preserves this source assembly for comparison. [Corrected workstation and validation](../../remote-linkage/README.md)

[Open the editable workstation](review/Low-play-workstation.blend) · [View the full-resolution operator render](review/Low-play-workstation.png) · [Inspect the cartridge section and machining drawings](../README.md)

The optional drivetrain is fitted to all nine mounting stations. The slide cassette and its covered electronics sit at the left, the Gemko microscope stands in the centre and the hub sits at the right. The loader, objective reader, wiring, covers and controls are present in the operator view. The drivetrain itself is inside the familiar housing. To inspect it in Blender, open the `Low-play | common 258-part cartridge` collection from any receiver, or use the separate section views. The three receiver collections share a single editable core.

![Optional low-play workstation from the operator side](review/Low-play-workstation.png)

| Installed element | What was checked in the saved assembly |
|---|---|
| Fine, coarse and seven small receivers | All original station transforms and 108 cup members match the donor. The coarse cup retains its 17 mm offset. Each mounted common core contains the 258 members from the checked cartridge, including 111 controller and wiring members. Local mesh hashes match throughout. The maximum absolute difference per transform-matrix element is 0.000030 (translations in millimetres). |
| Interfaces and stand | All nine cable backshell centres and axes register to their pod. The M4 mounts have 3.2 mm nominal nut engagement and clear a bare Ø4 × 25 mm driver envelope. Fastener flank/load strength and complete pod removal remain physical checks. |
| Full assembly | At seated frame 350, 2,582 protected non-cartridge instance records, all retained cup members, 17 camera/light transforms and the corresponding control types match the source. The one rerouted Bowden sheath is documented below. The option introduces zero new cartridge-to-workstation mesh-contact pairs. The inherited contact list includes the designed shoe-to-carrier interfaces, contacts against the remote iris and beam-selector saddle/bearing proxies, and the condenser stay washer against the coarse-focus cup. Check the latter two stations with their neighbours in place before accepting full rotation or service extraction. |
| Scene delivery | Blender 4.5.16 LTS reopened a copy in a directory outside the repository with the repository concealed. It evaluated 2,322 registered cartridge members and rendered the operator frame using local data. The full render uses the original operator camera, frame 350 and 64 Cycles samples at 2080 × 1248. |

[Installed fit and contact receipt](review/Station-fit.json) · [Isolated open-and-render receipt](review/Portable-open.json) · [Full-resolution render receipt](review/Operator-render.json)

## Upper selector cable and service tools

Two interior knots redirect the last three spans of the optical-path Bowden sheath around the nosepiece pod's manual selector. Both terminals and the first three incoming spans retain the source coordinates. At the upper ferrule the tangent is vertical. Developed centreline length changes from 156.528 mm to 159.591 mm. Across the nosepiece selector's complete 2.35 mm travel, the conservative gap to the new upper cable route is **1.445 mm**. The nearest fixed obstacle is the upper ferrule bracket, at **0.929 mm** beyond the immediate termination. Clearance to the nosepiece belt is **11.199 mm**. The three changed spans have minimum bend-radius bounds of 59.36, 38.84 and 27.73 mm. The lower run retains a tighter 7.46 mm bound. A specified cable and a force/travel test are needed to qualify those bends. [Native route check, bounds and scope](review/Bowden-clearance.json)

A **Ø1.0 × 26 mm straight release pin** fits all nine keeper eyes in their stopped service orientation, with 23.3 mm extending toward the user along local +Y when seated. The free-space test covers straight insertion and withdrawal at either endpoint and the entire 13.2 mm transverse keeper pull. With the 38.7 mm reference pin, straight insertion or withdrawal at Stage Y with its keeper open intersects the right-hand hub's lift-off cover. Cut the common 26 mm pin from the same stock in place of the longer pin. It requires no extra bracket or separately purchased tool. Bare pin and tab clearances were tested. Grip space, pull force and hand comfort require an installed check. [Per-station tool sweeps](review/Station-fit.json)

## Lower beam lever needs a measured mounting pocket

The original **solid 29 × 15 × 50 mm saddle occupies space required by the crank and free inner wire**. The saved model retains this placement proxy. At the crank centre plane a point inside the Ø24 × 3 mm disk lies 6.0 mm inside the saddle. A point on the inner wire and the fixed stop centre each lie 2.5 mm inside its surface. The fixed stop may ultimately seat in a formed pocket. The rotating lever and the moving wire need open swept space. These test points establish common material at the drawn pose, independently of the cable's upper-route clearance. [Dimensions and shared-material witnesses](review/Bowden-clearance.json)

| Lower-end feature | Model reference, world millimetres | Measurements required at the physical stand |
|---|---|---|
| Fixed saddle and bearing | Saddle faces cover X38.5–67.5, Y79.5–94.5, Z185.5–235.5. Shaft centre is X53, Z224 along Y. | Locate the actual fixed mounting face, usable bolt/clamp points, shaft axis, available pocket depth, wall thickness and axial space to both adjacent pods. |
| Crank and inner cable | Disk spans Y84–87. Its eye has 11.402 mm radial offset. The Ø1.3 mm core has 20 mm between the eye exit at (62,82,217) and stop centre at (62,82,197). | Measure the selector's actual end stops, swing, required travel and force in both directions. Sweep the crank, eye, core and keeper through those positions and preserve running clearance. |
| Fixed termination | Stop envelope 7 × 8 × 6 mm. Sheath Ø3.5 mm. | Verify actual ferrule/stop dimensions, entry direction, fixing engagement, free inner travel, cable maker's loaded bend radius and operating force. Check coarse-focus, condenser and iris motion with all neighbours fitted. |

The original full-size assembly and this option also have two confirmed coarse-focus cup interferences. The coarse cup and condenser stay washer share a volume containing a sphere of radius 0.150 mm. The coarse cup and iris saddle share one of radius 0.268 mm. These are lower bounds on shared material. Required offset or pocket depth depends on the sweep of the fitted parts. Check these adjoining stations together and allow for a bracket or washer-location correction if the actual stand reproduces the overlap. [Source and option interference witnesses](review/Inherited-cup-contacts.json)

A pocketed or separate stand bracket may be required after survey. Its design, physical fit and any resulting rework are outside the first-checkout estimate. The nominal upper reroute uses the same field-cut sheath and terminals. The shorter release pin is a length substitution within the original installation allowance. The cartridge manufacturing option is priced separately at **₹3,850–₹13,275 extra per batch of nine** in workbook rows 148–156. Row 117 is the baseline. [Workbook](../../../electronics/TriAct-build-cost-INR.xlsx)

## Reproduce

Run from this directory with the release's Blender 4.5.16 LTS. The build checks the input file hashes before composing the optional sibling. The workstation and stand-alone cartridge packages are separate immutable inputs. [Host assembly](../../drive-load/review/Relieved-workstation.blend) · [Cartridge assembly](../review/Low-play-cartridge.blend)

```sh
blender -b --python-exit-code 1 -P build.py
blender -b review/Low-play-workstation.blend --python-exit-code 1 -P check.py
blender -b review/Low-play-workstation.blend --python-exit-code 1 -P sheath_check.py
blender -b review/Low-play-workstation.blend --python-exit-code 1 -P inherited_contacts.py
blender -b review/Low-play-workstation.blend --python-exit-code 1 -P render.py
sh portable.sh "$(command -v blender)" /tmp
```

The final command uses Linux bubblewrap to hide the original checkout and render a relocated copy. The fit, route, render and portability receipts identify the released native by SHA-256.
