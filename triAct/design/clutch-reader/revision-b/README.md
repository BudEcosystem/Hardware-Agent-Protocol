# CR01B matched clutch-reader fork

**One replacement metal fork brings the adverse modeled engagement from 0.060 to 0.285 mm at the last position that could indicate ENG.** The required full-depth dog overlap is 0.260 mm, leaving 0.025 mm. The opposite optical edge retains 0.465 mm of separation against the released-cartridge criterion of 0.430 mm. These results apply to a fork ground for its own collar and cartridge, with its optical head measured over the intended operating conditions. No physical sample has been qualified. [Tolerance corners](review/tolerance.json) · [Two-sheet shop drawing](cad/CR01B-finish-and-gauges.pdf) · [Production STEP](cad/CR01B.step)

The editable installation contains the full workstation and a second scene showing the pickup at cartridge scale. The model has the nominal matched fork on all nine drives. The head board, controller, five wires, control positions and 6,074 other visible physical instances match the released reader assembly. [Blender assembly](review/Clutch-reader-B.blend) · [Bench detail](review/First-article-B.png) · [Station-by-station comparison](review/installed.json)

## What to order

Machine one new **17-4 PH H1150 CR01B fork per cartridge**, leaving 0.31 mm of finish stock per working face for matching. The stem and integral optical vane retain the existing cap and bracket registration. The revised front edge inserts 0.895 mm into the nominal package. The fork uses a solid jaw. The original thinner fork has insufficient material for regrinding to this size. The bracket, two Sharp heads, fasteners, C54400 sliding collar, steel spindle and bronze idler come from the preceding releases. Pair-mark the fork, collar and registered cartridge. A new pairing requires a new fit and optical inspection. Matching, indicating and final inspection need a shop quotation. [Machining STEP](cad/CR01B.step) · [Original drawing for unchanged detail](../cad/Clutch-reader-first-article.pdf) · [Original pickups and electrical parts](../README.md#parts-and-assembly-for-one-drive)

| Feature | Rev B manufacturing or receiving value |
| --- | --- |
| Ground fork jaw | 1.760 ±0.005 mm thick, R4.13–7.45 mm through ±68°, centred on Z32.080 + the paired offset |
| Ground offset | Supplied nominal STEP uses +0.010 mm. Select within −0.300 to +0.300 mm, then finish to ±0.005 mm at the paired gauge datum |
| Bronze groove | 1.840 ±0.008 mm accepted; new total axial float 0.067–0.093 mm |
| Worn assembly | Total fork-to-collar lost motion ≤0.110 mm including rocking and wear. The adverse new fit leaves 0.017 mm of wear allowance |
| Opaque edge insertion | 0.880–0.910 mm from **each installed sensor top**, including load, thermal and inspection uncertainty. Nominal blade front X14.705; available finished edge X14.595–14.815 mm. Minimum worst-case floor clearance 0.040 mm |
| Optical notch | Open 0.320 ±0.010 mm at Z31.450. Deburr edges ≤0.015 mm. Both stop centres and the fixed reader remain on their original datums |
| Torque-bearing faces | At least 0.770 mm actual full-depth axial overlap at the installed equivalent reference before subtracting the service float, motion and optical boundary allocations |

## Why both features change

Even an ideally sharp ENG edge placed exactly at the seated stop gives only 0.260 mm after the old 0.440 mm lost motion, 0.200 mm stop/dog stack and 0.080 mm idler float. A narrower opening, an offset or a second shutter reading the same loose stem cannot provide a positive reserve. The matched jaw removes most of the lost motion. The slightly wider optical notch supplies capture area for both real head locations. At the worst permitted optical edges, even partial transmitted light is treated as a possible positive. [Corner calculation and rejected alternative](review/tolerance.json)

The 0.285 mm overlap uses 0.980 mm nominal full depth, less 0.200 mm coarse stop/dog allowance, 0.010 mm intentional lift for root clearance, 0.080 mm idler float, 0.110 mm service lost motion and 0.295 mm possible early light. The corresponding release calculation is 1.150 − 0.200 − 0.080 − 0.110 − 0.295 = 0.465 mm. At an independently enforced 0.200 mm endpoint guard the new overlap is 0.380 mm. A wrong-index dog can arrest the collar only at 0.800 mm or more under the same adverse budget. The actual three dog phases passed aligned return; all nine deliberately misaligned returns collided at 1.1875 mm in the nominal assembly. [Solid-contact sweep and deliberately blocked returns](review/mechanical.json)

## Match the fork before fitting the optics

1. At the idler's highest permitted axial float, align the three dog indexing positions in turn. From both directions identify the first **nonworking** root contact (fixed crest against collar floor or moving tip against web). Raise the collar 0.120 ±0.005 mm from that surface. Indicate the groove midplane on the mating cartridge with the shifter held at its actual ENG stop. Select the fork-jaw centre independently of the stem and optical notch. A stock centred fork encountered hard interference when the model's relative gear/reference discrepancy was +0.280 mm. The matched version restored 0.1200 mm to first axial face contact in the same case. [Positive and negative controls](review/mechanical.json)
2. Establish ≥0.770 mm **true minimum** full-depth flank overlap across the three aligned phases at the installed equivalent reference. Deduct measurement uncertainty, midplane transfer, finish and applicable seating repeatability from the reading. For example, a shop with 0.015 mm combined bounded uncertainty must read ≥0.785 mm. Record the actual uncertainty. The ±0.300 mm finish range covers the available adjustment; it cannot qualify a stack whose root, overlap and upper-sleeve fit intervals do not intersect. With the idler successively forced to each float limit, prove both nonworking faces clear at seated stop, ≥0.260 mm overlap at the last real ENG, ≥0.430 mm separation at the first real REL, and clear sleeve travel at maximum release.
3. Full-turn sweep the collar with representative side load on the working guide, at the receiving temperature extremes. The worst new 0.067 mm width reserves 0.020 mm for combined running face TIR including stem tilt, 0.012 mm for additional form/nonparallelism and 0.008 mm for thermal/clean film, leaving 0.027 mm. Record signed one-sided play as well as total lost motion. At end of service, either side may use at most 0.055 mm relative to the accepted midpoint. In the root and upper-sleeve budgets, reserve another 0.005 mm for match error, 0.015 mm for endpoint repeatability, 0.010 mm for root/sleeve TIR and 0.005 mm for thermal shift. The seated root retains 0.025 mm (including the 0.005 mm gauge allowance); the released sleeve retains 0.050 mm. Reject a sticking or worn pair. [All offsets and strokes](review/continuum.json) · [Signed end cases](review/tolerance.json)
4. With VM isolated, trace each beam on the fitted assembly using opaque test edges and a position indicator. Use the most permissive electrical threshold, worst power/ambient/thermal conditions, shifter side load and both directions. Require the entire effective axial light support to fit within 0.150 mm, and its centre to stay within 0.055 mm of the registered endpoint, including drift. Bound transverse light to X14.91–15.63 mm. Keep the earlier reader’s lateral slot and vane side-clearance checks. For insertion and slot-floor clearance use the Rev B paired procedure below. Measure true end travel and account for all endpoint registration in those limits. The Sharp drawing describes its slit and optical centre as reference dimensions; the receiving test supplies the effective beam bound. [Sharp GP1S396HCPSF drawing, p. 2](https://global.sharp/products/device/lineup/data/pdf/datasheet/gp1s396hcpsf_e.pdf) · [Fixed head and slot checks](../review/receiving.json)

**The opaque blade must enter each head by at least 0.86 mm according to Sharp, page 7.** The inherited 0.740 mm nominal insertion was too shallow. CR01B extends the opaque edge 0.155 mm to X14.705, giving 0.895 mm insertion and 0.265 mm floor clearance in both reopened head meshes. Finish the actual edge to lie between the higher of the two measured top coordinates minus 0.910 and the lower top minus 0.880, with all load/heat, edge-finish and measurement uncertainty inside that interval. This leaves at least 0.020 mm beyond Sharp’s minimum and 0.040 mm to the floor even at 1.100 mm minimum slot depth and 0.150 mm floor burr. A board with one package at the low catalog height and the other at the high height can fail this intersection. Screen both packages or select a compatible head pair, fit and gauge the assembled board. Do not release an empty or unmeasurable interval. [Reopened head depths and incompatible in-spec pair](review/depth.json) · [Sharp opaque-board placement, p. 7](https://global.sharp/products/device/lineup/data/pdf/datasheet/gp1s396hcpsf_e.pdf)

At a terminal, the smaller 0.310 mm notch still covers the full measured beam with 0.025 mm edge reserve. At any other position the last possible light is (0.330 + 0.150)/2 + 0.055 = **0.295 mm** from that terminal. Both paths are fully blocked for 0.295 < lift < 2.055 mm. A removed vane gives both clear. Test electrical dark, stray light, cross-channel light, disconnection, stuck outputs and deliberately unseated return, using the existing independent illumination challenge. Record the first and last accepted signals with the indicator, retaining the existing system-specific ENG/REL commissioning thresholds (ENG ceases by 0.15 mm, REL begins at or above 2.20 mm for the preceding profile). A cartridge that passes the geometric limits can still fail those electrical thresholds. A broken torque path downstream of the vane or excessive loaded contact stress also needs separate inspection. [Finite-aperture rays and missing-vane check](review/optics.json) · [Guarded firmware and powered checkout](../../../firmware/stm32/CLUTCH.md)

## Installation and service evidence

The bounded swept volume covers every selectable jaw centre and the complete translating stroke, including ±0.015 mm end repeatability. The closest of 362 nonmating cartridge parts is the bronze gear at 0.4525 mm for the high-idler discrepancy. A second swept solid covers the entire added blade front between X14.595 and X14.970, including maximum accepted side shift and thickness. It clears the nominal packaged ENG head by 0.155 mm; the separate catalog-and-assembly floor bound is 0.040 mm. The stem and both extreme fork geometries were also checked. Sampling and bounding the rotating collar throughout a full turn leaves 0.02778 mm nominal per-face clearance at the working arc. This geometric value is distinct from the 0.027 mm tolerance reserve for total running width. [Swept envelope](review/continuum.json) · [Fitted fork and rotating collar](review/mechanical.json)

All 90 installed handwheel and release-control checks cleared over five workstation poses; the narrowest modeled finger-pad clearance was 0.207 mm at the X-stage handwheel. The existing bench removal order still applies: isolate and unload the cartridge, remove shell, cap and cap screw, disconnect and park the internal head leads, remove the card screws, draw the fork 3 mm +X, withdraw the head 0.6 mm +X then 18 mm +Y, and finish pulling the fork another 6 mm +X. The first slide's minimum nominal separation is 0.030 mm and the conservative continuous bound is only 0.005 mm. Centre and unload the collar for service and prove the staged withdrawal on the fitted unit. One uninterrupted pull strikes the optics. [Five pose receipts and hashes](review/release.json) · [Service paths, tool reach and straight-pull counterexample](review/service.json)

Before powered duty, check loaded contact pattern, dog torque capacity, thermal and wear stability, calibration drift, required stop timing and seat repeatability on each article. The drawing and model do not establish a duty rating, a service interval or measured hand comfort.

## Reproduce the check

Use Blender 4.5.16 and a Python environment with CadQuery 2.6.1, NumPy, python-fcl and matplotlib. The first command regenerates the STEP and triangulations. STEP timestamps can vary. The released files' SHA-256 values are recorded in the manifest. [Manifest](review/release.json)

```sh
d=triAct/design/clutch-reader/revision-b
n="$d/review/Clutch-reader-B.blend"
scratch=$(mktemp -d)
"$CADPY" "$d/fork_b.py"
"$CADPY" "$d/drawing.py"
"$BLENDER" -b --python-exit-code 1 -P "$d/build.py"
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/installed.py" -- "$scratch"
"$CADPY" "$d/envelope.py"
"$CADPY" "$d/mechanical.py" "$scratch"
"$CADPY" "$d/continuum.py" "$scratch"
"$CADPY" "$d/depth.py" "$scratch"
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/optics.py"
for f in 350 431 495 803 1211; do "$BLENDER" -b "$n" --python-exit-code 1 -P "$d/hand.py" -- "$f" || exit 1; done
"$CADPY" "$d/release.py"
```
