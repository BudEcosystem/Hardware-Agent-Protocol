# Rotary cartridge clutch pickup

[Editable nine-drive workstation and animated bench section](review/Clutch-reader.blend) · [Section view](review/First-article.png) · [Three shop sheets](cad/Clutch-reader-first-article.pdf) · [Dimensioned deck-drilling DXF](cad/E03-reader-drill.dxf)

Two stationary Sharp GP1S396HCPSF slot sensors observe the metal fork that lifts the sliding dog collar. A single window in a vane machined integrally with that fork passes the lower beam at engagement and the upper beam at full release. The 2.35 mm separation of the beams matches the actual axial shifter stroke. Neither a turn of the handwheel nor a change in motor count supplies the indication. The pickup fits inside every standard Ø52 cartridge, including the independently mounted condenser drive. The reader uses the existing controller with its routed Rev D changes and five internal soldered leads. [Sensor housing and finite apertures, p. 2](https://global.sharp/products/device/lineup/data/pdf/datasheet/gp1s396hcpsf_e.pdf) · [Routed controller and head](../../electronics/clutch-reader/) · [Firmware and safe handback](../../firmware/stm32/CLUTCH.md)

The native opens in **Clutch pickup | bench detail**. Frames 1, 30 and 59 show engaged, transit and released. Frame 133 returns to engagement. Switch to **Cabled Gemko field workstation** for the complete loader-left, microscope-centre, hub-right installation. The bench view sections away the jacket and overhead electronics and retains a small piece of the actual controller substrate at the solder bank. All complete boards and covers are present in the installed scene. [Host identity and nine installed datums](review/installed.json)

![Metal shifter and two slot sensors](review/First-article.png)

## What the reader can establish

| Lower ENG beam | Upper REL beam | Observation |
| --- | --- | --- |
| Clear | Dark | Fork inside the qualified engagement window |
| Dark | Clear | Fork inside the qualified manual release window |
| Dark | Dark | In transit, blocked optics or an unavailable optical state |
| Clear | Clear | Invalid. A removed vane gives this pattern. |

Light and dark in this table refer to the independently interrogated optical paths; the collector voltage has the opposite polarity. The controller must check emitter-off and one-emitter-on phases, reject stale/ambiguous responses and qualify the actual thresholds and windows. An ordinary powered move needs a valid ENG observation. Reaching ENG again following a manual shaft movement does not restore a lost instrument reference. [Electrical connection map](../../electronics/clutch-reader/head/connections.csv) · [Production firmware behavior](../../firmware/stm32/CLUTCH.md)

A ray trace on the reopened steel fork sampled the finite 0.12 × 0.60 mm detector slit at 189 shifter positions. The two nominal stop codes are complementary. Both full apertures are dark throughout sampled lift 0.1875–2.1625 mm. Some light enters during the short transitions. Semiconductor transfer, beam divergence, or ambient illumination can move the electrical thresholds. **The accepted ENG indication must end within 0.15 mm of the gauged engaged datum. REL must start at or above 2.20 mm.** Verify both approach directions; reject a unit whose measured electrical behavior falls outside either boundary. [Geometry and missing-vane control](review/transfer.json)

The original collar/gear design has 0.98 mm nominal full-depth face overlap and 1.15 mm nominal disengaged separation. The shifter groove can float 0.44 mm relative to the fork. Deducting 0.20 mm stop/dog stack, 0.08 mm idler float and 0.20 mm for the accepted inner edge plus drift leaves only **0.060 mm inferred overlap** or **0.230 mm free separation** at the respective worst accepted edges. An off-phase dog-on-dog stop requires at least 0.48 mm of fork lift with those same allowances, beyond the ENG guard. This is evidence for distinguishing manual release and obstruction. Rated torque needs direct inspection of the actual part. **Before powered use verify at least 0.260 mm of actual, full-depth dog engagement at the last accepted ENG position**, or a higher value from the intended load. Do not force a dog-on-dog return. The sensors cannot detect a fractured fork upstream of the vane, prove a grip at the microscope knob, or measure transmitted torque. [Existing collar and dog limits](../service-fit/README.md) · [Positive and blocked returns](review/dog-return.json)

## Parts and assembly for one drive

| Item | Qty | Shop scope |
| --- | ---: | --- |
| CR01 coded fork | 1 | Machine a single 17-4 PH H1150 fork from the revised complete STEP. Finish or wire-EDM the open 0.240 ±0.015 mm optical notch; gauge and deburr. This replaces S03 from the service-spindle pack. [CR01 STEP](cad/CR01.step) |
| CR02 sensor bracket | 1 | Machine 6061-T6, face the two board seats and tap four M1.6×0.35 holes. Inspect the actual threads; CAD uses major-diameter envelopes. [CR02 STEP](cad/CR02.step) |
| Existing E03 deck | 1 rework | Fixture the existing spindle bore and stem direction. Drill two Ø1.72 +0.04/0 through holes; countersink 90° from the underside to seat the selected heads flush. The drawing depicts only the two added cuts. [1:1 template and 20 mm check bar](cad/E03-reader-drill.dxf) |
| Slotted cheese-head M1.6×3 | 2 | Head PCB to bracket, Fabory 55120.016.003, A4-70; drawing allows Ø3.0 × 1.0 mm head. [Fabory dimensions](https://www.fabory.com/en_BE/slotted-cheese-head-screw-din-84-stainless-steel-a4-70-m1-6x3/p/55120016003) |
| 90° slotted flat-head M1.6×4 | 2 | Bracket to deck, Bossard BN 654 A2 or equivalent matched to the actual countersink. Inspect Ø3.0 maximum head, overall length and installed flushness. [Bossard purchase reference](https://www.tme.eu/html/EN/slotted-flat-head-machine-screws-din963a-stainless-steel-a2/ramka_9641_EN_pelny.html) |
| Reader head, two Sharp sensors, Rev D controller | 1 set | The electrical order includes the two sensors and four controller passives. Preserve all nine existing field/coil leads. [Editable head PCB](../../electronics/clutch-reader/head/clutch-head.kicad_pcb) · [Editable controller PCB](../../electronics/clutch-reader/main/pod-clutch.kicad_pcb) |
| Internal signal harness | 5 leads | TE/Raychem 55A0111-30-x stranded, form and fixture before soldering. Nominal tip-to-tip formed lengths are 16.65, 14.74, 12.83, 10.96 and 9.41 mm; cut oversize, form and trim to the landed joint. Inspect against the captured routes and strain-relieve at the board per the electrical assembly process. [Conductor reference](https://www.te.com/en/product-5642253001.html) · [Land-by-land route and clearances](review/wire-fit.json) |

The two machined board seats share the shifter coordinate system. The head substrate spans X13.20–14.00, Y1.90–10.90 and Z27.70–36.70 mm. The optical centres lie at X15.24, Y4.20, Z31.45 and 33.80. The lower optical axis aligns with the vane notch at engagement. All five leads terminate on separate Rev D lands, with 26 real pad positions and four added 0603 bodies imported from the released PCB data. The largest reserved passive protrusion is 0.75 mm. The artwork and placement files define the board manufacture. [PCB/geometry cross-check](review/pcb-fit.json)

The head uses a 1.2 mm nominal slot and 0.34 mm vane. At the 1.10 mm minimum slot, 0.355 mm maximum vane, 0.15 mm burr per side and **0.105 mm maximum fitted lateral offset**, 0.1175 mm side clearance remains. Nominal slot-floor clearance is 0.420 mm. Deducting 0.140 mm for adverse housing/slot-depth variation, 0.150 mm burr, 0.070 mm as-fitted normal offset including solder standoff and 0.020 mm edge finish leaves **0.040 mm**. Measure those as-built offsets on the unloaded and loaded fork, and reject unqualified devices or assemblies. Both threaded joints have about 2.2 mm nominal thread overlap. The receiving estimate credits 1.40 mm after two incomplete pitches and 0.10 mm allowance. Set preload on sacrificial stock and inspect the polymer deck after warm cycling. This thin vane and notch are finished-metal features. [Receiving limits](review/receiving.json) · [Deck bore probes](review/installed.json)

## Access, removal and first powered test

The complete fitted installation passed 90 finger-pad checks at all nine handwheels and clutch buttons over five operating poses. The smallest modeled margin remains 0.207 mm at the X stage wheel. The scoped pickup changes only the deck and fork geometry on the original installation; all 5,498 other visible mesh instances, including the exterior controls and loom, have identical local geometry and world transforms at the service pose. The continuously swept added vane clears neighboring hardware by at least 0.407 mm nominally from −0.20 to +2.55 mm of fork lift. The five Ø0.65 mm surveyed wire jackets clear the installed solids, with a minimum bend radius of 3.266 mm versus a 3.05 mm static forming assumption. These are native CAD results. Hand comfort, actual solder shape, worn guide clearance and cable life remain physical checks. [Hand-access receipt](review/hand-350.json) · [Nominal solid sweep](review/clearance.json) · [Five net routes](review/wire-fit.json)

1. Isolate and unload the drive, support the pod and follow its station-specific removal sequence. Bench-service the electronics with the jacket, thumb cap and cap screw removed. Retain both card screws and support the cord before disconnecting it. [Existing stay and extraction sequences](../integrated-stage/README.md)
2. Remove the two head-card screws and desolder/park the five head leads. Draw the fork **3.0 mm +X**. Lift the head **0.60 mm +X** off its seats, then slide it **18 mm +Y**. The fork can withdraw the remaining **6 mm +X**. A single 9 mm pull with the head fitted crosses the board after 6 mm. The staged path clears the fixed parts throughout. Reverse the sequence to assemble and regenerate all optical registrations after disturbing a head. There is no automatic restart or assumed return spring. [Retraction, tool approach and original interference](review/service.json)
3. Before energizing VM, hand-operate each stop and sweep both directions on an external test stand. Gauge actual dog height/overlap and released separation independently of the reader. Advance against a deliberate wrong dog phase gently, and verify ENG remains unavailable. At full release the checked collar can rotate through a full turn independently of the idler. Repeat the engagement window at the three 120° intervals. Check manual force and absence of sticking on each of the nine mounting orientations. [Rotation and wrong-phase tests](review/dog-return.json)
4. Log dark/one-on optical samples and shaft position on a slow indicator-referenced sweep through each endpoint. Test maximum/minimum emitter current, warm/aged sensor, ambient light, dirt, shifter side load, wire-open/short and interruption/return. Verify stopping distance on the actual inertia and alignment at rated duty with the host isolated. Reject an assembly if observed overlap or optical guard fails anywhere. The design and native suite neither measure hardware performance nor extend existing motor envelopes. [Firmware checkout and acceptance procedure](../../firmware/stm32/CLUTCH.md)

## Reproduce

The Blender build reads the integrated-stage native with SHA-256 `65bd6d2da5ca8c914fdf488ce355f57f51e7120fc2872ee7006ced517c4727ad` and imports the released electrical geometry export. The STEP builder uses CadQuery 2.6.1. The mesh checks use python-fcl and NumPy; drawing requires matplotlib and ezdxf. From the repository root, set `BLENDER` to Blender 4.5.16 and `CADPY` to the CAD/geometry Python. An analytic STEP rebuild may receive a different timestamp and digest. [Release manifest](review/release.json)

```sh
d=triAct/design/clutch-reader
n="$d/review/Clutch-reader.blend"
scratch=$(mktemp -d)
"$CADPY" "$d/solids.py"
"$CADPY" "$d/drawing.py"
"$BLENDER" -b --python-exit-code 1 -P "$d/native.py"
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/check_native.py" -- "$scratch"
for t in fit rotation wire_check pcb_fit service; do "$CADPY" "$d/$t.py" "$scratch" || exit 1; done
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/transfer.py"
for f in 350 431 495 803 1211; do "$BLENDER" -b "$n" --python-exit-code 1 -P "$d/hand_check.py" -- "$f" || exit 1; done
"$BLENDER" -b "$n" --python-exit-code 1 -P "$d/render.py"
"$CADPY" "$d/tolerance.py"
"$CADPY" "$d/release.py"
```
