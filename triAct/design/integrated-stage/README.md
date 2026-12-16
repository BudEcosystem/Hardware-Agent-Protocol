# Positive stage drives on the cable-dressed workstation

[Open the editable workstation](review/Workstation.blend) · [Operator view, full resolution](review/Workstation.png) · [Under-stage service view](review/Stage-detail.png)

The left six-slide loader, centre microscope and right desktop hub share one self-contained Blender assembly. The upper X and lower Y knobs each have a toothed belt, two matched pulleys and an adjustable backside idler. Eight removable forks secure the common drives to their keyed motor decks. AX09 retains the short fork on its condenser lift. The stage and stay fit the same host geometry without moving a pod or introducing a new manufactured part. The original dressed harness, both distal cameras and the standard manual illumination control are present.

![Cable-dressed workstation and two installed stage transmissions](review/Workstation.webp)

## See the two drives move

Open the native in Blender 4.5 or later. The operator view is saved at frame 350. The original loader and optical demonstrations remain on the earlier timeline. Scrub **1500 through 1692** for the stage drives. The teeth, OEM knobs, motor pinions, keyed outputs, cups and idlers move on their own axes. The demonstration is embedded and needs no external Python, CAD or textures. [Saved motion checks](review/stage-motion.json) · [Reopened pod transmission and label sight](review/actuation.json)

| Frame | AX03 upper X | AX04 lower Y |
| --- | --- | --- |
| 1500 | Home | Home |
| 1532 | One pitch forward | Home |
| 1564 | Returned | Home |
| 1596 | Home | One pitch forward |
| 1628 | Home | Returned |
| 1660 | Half pitch forward | Half pitch forward |
| 1692 | Returned | Returned |

Each 2.5 mm belt pitch advances the 32-tooth X wheels by 11.25° or the 30-tooth Y wheels by 12°. Both transmissions are 1:1 from the pod to the OEM knob; the two physical shaft directions are opposite in workstation coordinates. The specimen remains on its registered loading datum. The OEM carriage feed per knob revolution, available X/Y travel, and focus-dependent knob/bridge displacement have not been measured. The motion illustrates the complete add-on drive to the OEM knob. No conversion to specimen micrometres has been assigned.

## Combined mechanical checks

The neutral stage triangles match all 76 solids from the final released STEP tessellation at their actual installed coordinates. Screening the merged assembly found eight intended stage-to-host seats: two protective liners on the OEM knobs and three protected clamp contacts per stage jaw. The only consumed solids were the 22 earlier smooth-drive proxies. Each of the other **5,440 visible physical mesh instances** matches the keyed-stay donor exactly in local mesh and world transform at five retained operating poses. This includes all 301 AX09 instances, 90 reader-loom instances and the eight five-part reaction joints. All nine pod station transforms match. [Full host and cross-axis clearance](review/stage-fit.json) · [Identity, optical and packaging checks](review/retained.json)

| Simultaneous or continuous envelope | Smallest modeled clearance |
| --- | ---: |
| X rotating knob sleeve to Y stationary jaw | 1.800 mm |
| Two independent idler take-up stacks across their full slots | 2.200 mm |
| X and Y running tooth envelopes to a new stay component | 18.013 / 6.648 mm |
| X and Y idler slot envelopes to a new stay component | 19.129 / 2.034 mm |
| X and Y idler slot envelopes to any external host member | 3.075 / 1.802 mm |
| Belt side to its own retaining flange, X and Y | 0.200 mm nominal |
| Neutral Y toothed belt to Y fork, nearest actual stage/stay solids | 6.799 mm |

The phase check covers both pulleys and all 24,870 belt mesh vertices over all **193** demonstration frames. Maximum belt error against the analytic pitch path was 0.001786 mm. No cap triangle reversed its winding between frames. The continuous flank-clearance bounds for the nominal tooth drawings are 0.01109 mm on X and 0.01083 mm on Y. Those small clearances make vendor tooth geometry, pitch length, tracking and runout important receiving measurements. [Exact phase, geometry and interpolation evidence](review/stage-motion.json)

## Operator and technician access

At eight saved poses, an 8 mm-radius spherical finger pad clears each of the nine manual wheels over a 90° turn and each clutch over its full 2.35 mm stroke. The narrowest modeled margin is **0.207 mm** at the X wheel. Use the more lateral X-clutch approach recorded in the receipt. The two R18 mm eye-axis probes have 48.82 mm and 24.06 mm conservative clearance at the 63 mm IPD setting. The two independent distal cameras retain an unobstructed full quiet zone around all eight marks in eight poses. The dedicated slide-ID camera was checked separately at its read datum. These are geometrical probes. Firm grip, binocular comfort and the camera's measured image quality still require the actual station. [Operator checks](review/hand-350.json) · [Ocular checks](review/Ocular-access.json) · [Distal marks](review/retained.json) · [Slide-ID view](review/actuation.json)

The compact T1 key and 10 mm M2 withdrawal clear all 16 radial fasteners. The two-pad grip test found a working regrip for 15. For the right M2 on AX04, leave the radial screws in place, park the disconnected field plug, draw the cup keeper 13.2 mm and remove the foot M4 and loose parts. The supported pod and fork can withdraw 12 mm axially over their retained cup and bridge. The continuous release envelope covers all 284 moving mesh instances. The coarse-focus clamp thumb screw still obstructs M4 head back-out. The actual AX03 wheel also crosses the AX06 nut carrier by 5.5 mm of axial withdrawal, and the AX05 wheel crosses the beam-reader cradle by 5 mm. Release/support the interfering neighbour before extraction and requalify the disturbed reader registration. [Integrated stay checks](review/joint-service.json) · [Finger access to service screws](review/tool-grip.json) · [Stage Y removal](review/stage-y-removal.json) · [Blocked straight extractions](review/extract-limits.json)

## Manufacturing and fit on the real stand

The two source drawings remain the shop authority for the mechanical parts. No mounting shim, bracket or rerouted termination was needed to combine them at the modeled station. Fit the upper X sleeve/belt first and release lower Y before removing X. Measure the actual stage lip and both knob diameters, axle locations and axial bands at the four XY travel corners and both permissible focus heights. The drawings allocate ±0.15 mm to the shaft centre distances and ±0.40 mm to unstretched pitch length under the vendor's specified test tension. Check lateral tracking against the nominal 0.200 mm flange reserve, acceptable shaft radial load, breakaway torque and bidirectional slip before powered travel. A moving OEM axle or lip outside the centre allocation requires a mount on the same moving member or a revised transmission. The evidence covers this modeled Gemko geometry and gives neither a cross-model fit nor a loaded motion rating.

- [Stage manufacturing drawing](../stage-drive/cad/Stage-drive-dimensions.pdf) · [76-solid neutral STEP](../stage-drive/cad/Stage-drive-first-article.step) · [Stage bill, receiving and fit notes](../stage-drive/README.md)
- [S0/S1/S2 and service-tool drawings](../service-stay/review/Stay-joint-drawings.pdf) · [Stay production STEP files](../service-stay/cad/) · [Bed-oriented fit prints](../service-stay/fit-prints/) · [Reaction load, assembly and fit notes](../service-stay/README.md)
- [Base dressed workstation](../distal-reader/cable-dress/review/Dressed-distal-workstation.blend) · [Released stage native](../stage-drive/review/Stage-drive-study.blend) · [Released eight-stay native](../service-stay/review/Stay-workstation.blend) · [Native and receipt digests](review/release.json)

## Reproduce

From the repository root, set `BLENDER` to Blender 4.5.16 and put `uv` on PATH for the Shapely and FCL checks. `build.py` verifies the three native donor SHA-256 hashes and the neutral STEP hash before merging. The anatomy scripts read the native after reopening. Only the render scripts change the active view in memory.

```sh
d=triAct/design/integrated-stage
n="$d/review/Workstation.blend"
"$BLENDER" -b --python-exit-code 1 -P "$d/build.py"
for audit in validation_stage retained service actuation; do
    "$BLENDER" -b "$n" --python-exit-code 1 -P "$d/$audit.py" || exit 1
done
for frame in 350 431 495 803 1211 1532 1596 1660; do
    "$BLENDER" -b "$n" --python-exit-code 1 -P triAct/design/stage-drive/hand_check.py -- --frame "$frame" --require-all --out "$d/review/hand-$frame.json" || exit 1
done
"$BLENDER" -b "$n" --python-exit-code 1 -P triAct/design/remote-linkage/ocular_access.py
for view in render detail; do
    "$BLENDER" -b "$n" --python-exit-code 1 -P "$d/$view.py" || exit 1
done
python3 "$d/release.py"
```
