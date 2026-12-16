# Independent focus reference for the Gemko retrofit

The split frame grips the modeled 69 mm-wide gearbox below the focus wheels. A second clamp grips the rear of the 11 mm stage plate, moves with focus and carries two shallow endpoint cams and an opaque optical flag. A separate through-beam sensor supplies a repeatable edge inside the permitted travel. The two supervised limit contacts retain independent authority to remove power from both focus drives. The dossier records the physical adapter diameters and a removed upper switch; the gearbox, plate, clamp pads and available travel here are dimensions of the R4 design fixture. Measure these on the actual instrument. [Editable installed fixture](review/Focus-reference.blend) · [Hashed fit and homing evidence](review/focus-fit.json) · [Prototype dossier](../../TriAct_Micro_AF_CONTEXT.md)

| Installed clamp and focus gearbox | Independent beam and hard switches |
|---|---|
| ![Gearbox yoke beneath the stage, upper clamp at right](review/full.png) | ![Opaque blade crossing the fork, separate switch and cam on either side](review/detail.png) |

## Mechanical interfaces

| Item | Design dimensions and hardware |
|---|---|
| Fixed clamp | Two C-shaped jaws, four 0.80 × 10 × 5.6 mm compressible pads and two M3×20 socket screws into captive M3 hex nuts. The clamp halves have 0.80 mm total closure before the ears meet. Verify pad compression and grip under cable pull without damaging the stand. |
| Moving clamp | Rear edge grip at X53…62, Y19…35.5. Lower datum Z144, upper contact Z155. One M3×8 adjusting screw through a captured nut loads a removable pressure pad. Confirm manual X/Y, all operating Z, clip service, pocket depth and actual restraint. |
| Optical flag | Cut the 7.20 × 23.90 mm rectangular blade from 0.80 mm opaque stock. Two Ø1.74 holes on 4.40 mm centers accept M1.6×4 screws in the moving bracket. The printed blade is a sizing gauge; verify IR extinction with the selected metal blade. [DXF in millimetres](review/opaque-blade-mm.dxf) |
| Home fork | Vishay TCST2202, 24.5 × 6.3 × 10.8 mm body, 3.1 mm slot and 0.5 mm aperture. Its flange holes are Ø3.3 on 19 mm centers. Two M2×8 screws clamp the flange in an adjustable mount. Set the lateral position with the actual blade. The centered nominal gap is 1.15 mm per side, 1.10 mm at the minimum catalog slot width with a nominal blade. A deliberate 1.20 mm offset collides with the fork. [Vishay package drawing, p. 5](https://www.vishay.com/docs/81147/tcst2103.pdf#page=5) |
| Independent hard switches | Two Omron D2F-01F low-force pin-plunger microload switches. The 6.5 mm hole pair accepts M1.6×12 screws and nuts. The frame slots allow ±0.65 mm Y adjustment. At the nominal 5.5 mm operating position the 0.30:1 ramps reach trip at Z offsets −6.0 and +2.0 mm. The profiles flatten after a further 0.50 mm of stage travel, limiting nominal plunger overtravel to 0.15 mm. The catalog minimum permitted overtravel is 0.25 mm, operating-position tolerance ±0.30 mm. Set each switch against measured NC continuity, then retest with its housing and fasteners tightened. The plunger model uses a flat 1.2 mm contact span; compare the real contact tip, operating speed and release hysteresis. [Omron switch dimensions and ratings, pp. 3–4](https://components.omron.com/eu-en/system/files/2023-01/datasheet_pdf/B036-E1.pdf#page=4) |

The CAD substitutes the real fork and a pair of plunger-operated endpoint packages for the earlier illustrative roller mounts. Assemble and adjust the switch screws on the removable frame, then check the assembled contact heights with motor energy isolated. The two optical mounting screws have 1.3 mm diametral clearance in the vendor flange. Clamp positioning, seating wear and remounting can easily exceed the modeled lateral or threshold margins.

## Homing and hard-trip behavior

World +Z moves the stage toward the represented objective. The optical axis crosses (44, −12, 103.5) mm. It intersects the moving blade at a nominal stage offset of −3.0 mm. Two grooves on the moving cam and a fixed pointer mark the allowed initial park band −3.9…−1.8 mm. A trusted park observation and commissioned stage travel per limited jog are prerequisites. A prior spindle count on its own cannot establish the band after a hand turn or clutch release.

The model first observes a clear beam, then a blocked beam, then a clear beam and makes the final crossing in one direction. A fresh input check precedes every finite jog. A wrong direction, expired observation, missing permit, limit trip, cancellation, ±1.60 mm net displacement from the witnessed start or 4.50 mm total path inhibits referencing. Fifteen simulated starting positions acquired the same edge within one final 0.01 mm increment. Stuck bright, stuck dark, lost interlock, cancelled and absent initial witness cases fail. Shifting the optical threshold by 0.10 mm shifts the recovered reference by 0.10 mm. This experiment models occlusion through an idealized aperture; it does not measure repeatability, backlash or receiver delay. [Bounded search](homing.py) · [Measured mesh trials](review/focus-fit.json)

The observation references the common stage height. The two coaxial knob angles, motor positions and objective-specific focal planes need separate commissioning. A terminal hard trip invalidates both focus coordinates. Remove motion energy, disengage the manual drive, withdraw under observation, inspect the switch and cable, restore both supervised loops, and obtain the separate physical ARM edge. No reference search grants a powered escape from a tripped switch. [Hub interlock and reset circuit](../../electronics/hub-controller/README.md)

At the stand, connect lower COM to trunk pin 41 and return lower NC through its local 2.2 kΩ resistor to pin 42. Upper COM/NC and its independent 2.2 kΩ resistor use pins 43/44. Each loop has its own pair and returns to its existing supervised window. The home fork uses a separate powered optical input and cable. The original hub Pico has all accessible GPIO assigned. The fork never drives either limit loop, STOP, ARM, or motor permission. The four fork termination leads are represented up to the back of its cradle; sidecar wiring and strain relief are an installation interface. [Hub pin map](../../electronics/hub-interface/pin-map.csv) · [Hub supervision and simulated rail decay](../../electronics/README.md)

## Evidence and fabrication

The saved-file check tests 52 added parts against 2,070 original instances and the independently moving fixtures across a 9 mm range (−6.5…+2.5). It accepts the intended stage-clamp seating only after positive and negative 0.05 mm displacement controls. It measures the operating cams directly from their triangles. A centerline with twenty-one optical rays samples the blade across the modeled 0.5 mm aperture. At the upper check extreme the represented 10× objective clears the covered reference slide by 1.6915 mm in Z. That clearance applies to the drawn neutral turret and its specific slide. Profile actual glass, working distance, mechanical end stops, coast after hard power cut, tolerance stack, elastic compression and cable flex for every authorized objective. The result certifies neither a physical stop distance nor the complete microscope's focus range. [Saved checks](review/focus-fit.json)

| Fit trials | Supplied artifacts |
|---|---|
| Fixed jaws | [Left jaw](review/fixed-left-jaw.stl) · [Right frame with sensor mount](review/fixed-right-frame.stl) |
| Moving fixture | [Stage clamp and cams](review/stage-clamp-cams.stl) · [Opaque blade gauge](review/opaque-blade-gauge.stl) |
| Contact pads | [Gearbox liner, four required](review/liner-gauge.stl) · [Pressure pad](review/pressure-pad.stl) |

All six STLs are single manifold solids in print orientation. PrusaSlicer 2.7.2 produced extrusion at every layer change. Supports are enabled for the raised frame and stage clamp. The 0.25 mm-nozzle blade gauge and two compliant pad gauges should be checked against the actual fork, gearbox and stage plate. Avoid using this slicer test as evidence of print strength or wear life. [Print and mesh results](review/slice.json)

Run from the repository root with Blender 4.5 LTS and PrusaSlicer on the path.

```sh
d=triAct/design/focus-reference
blender -b --python-exit-code 1 -P "$d/build.py" -- --out /tmp/focus-reference
blender -b /tmp/focus-reference/Focus-reference.blend --python-exit-code 1 -P "$d/verify.py" -- --out /tmp/focus-reference/focus-fit.json
python3 "$d/slice_parts.py" --dir /tmp/focus-reference
blender -b /tmp/focus-reference/Focus-reference.blend --python-exit-code 1 -P "$d/render.py" -- --detail --out /tmp/focus-reference/detail.png
```
