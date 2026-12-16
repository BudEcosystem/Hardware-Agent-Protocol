# Push–pull photo-path selector

One TriAct rotary pod can stay fitted to an external rack drive that moves the Olympus **U-TR30-2** photo-path selector in both directions. The BX43 instructions identify three detents: pushed in sends 100% to the eyepieces, the middle sends 20% to the eyepieces and 80% to the camera, and pulled out sends 100% to the camera. The study uses the existing small cup, clutch, handwheel and reaction stay. It is a separate head fixture for evaluating an installation. The Gemko assembly remains the source for the 142 pod components. [BX43 instructions, printed p. 23, selector table](https://adobeassets.evidentscientific.com/content/dam/mis/bx43/manuals/AX9436_08_BX43_Inst_E.pdf#page=27) · [Editable animated assembly](review/Push-pull-adapter.blend) · [Dimensioned review](review/selector-review.pdf)

| Installed fixture | Rack, fork and selector rod |
|---|---|
| ![Rear of the head fixture with the continuous reaction bar and permanently attached handwheel](review/installed.png) | ![Fork on the original knob with reversible cross-bolt and pinion below the pod](review/mechanism.png) |

## Instrument datums and fit

The manufacturer's plan gives a 175 mm housing width and a 30° viewing inclination. The side drawing locates the front and rear housing edges 60.6 and 43.5 mm from the camera axis. The camera flange height is 62.5 mm above the reference surface, and the side roof is at 47.9 mm. The guide shows the solid and phantom selector outlines with 18 and 59.65 mm callouts. The numerical trial deliberately covers 60 mm of selector travel. Neither the projection on the drawing nor the half-travel pose establishes an installed detent coordinate. [Evident Microscope Components Guide, §9-2, PDF p. 76](https://adobeassets.evidentscientific.com/content/dam/downloads/847251313/M1703E_MicroscopeComponentsGuide_EN_2023_10_Web.pdf#page=76)

The housing, camera flange and eyepiece approach are simplified external envelopes. The model places the right side at X +87.5 mm, its rear face at Y +43.5 mm and the selector axis at Y −18, Z +25.5 mm. The selector-axis location, knob section, sidewall accessibility and contact suitability are fixture assumptions. No physical BX43, U-TR30-2, camera body or complete stand was available.

| Interface | CAD trial and installation condition |
|---|---|
| Opposed sidewalls | Fixed right pads bear on the housing. Two left M4 pressure screws and shoes close onto 170–175 mm widths. The gauge check leaves 10.45 mm of thread overlap at both limits. Provide two safe 10 × 13 mm pad lands per side and clear rear lands for the registers. Verify that the casting can carry the clamping force and overhanging mass. |
| Selector knob | Nominal Ø8.6 × 10.0 mm, Ø5.8 mm shank. The checker resizes the actual knob mesh over Ø8.0–8.8 × 9.8–10.2 mm, up to a Ø6.0 mm shank and ±0.15 mm centre error in each transverse axis. All sixteen envelope corners clear the captive pin and fork. The fork's two end cheeks catch the knob in opposing directions. |
| Inboard setting | An axial slot allows ±3.5 mm adjustment of the fork relative to its carriage. The nominal seated knob centre stands 15.8 mm outside the right face. The trial therefore accommodates 12.3–19.3 mm initial projection to its centre. Align the crosshead with the rod in both transverse directions. Change the rear register shims or frame if gauging falls outside these conditions. |
| Manual handover | A Ø15 mm fingertip probe reaches the native pod's wheel and clutch selector. The respective approach margins are 4.69 and 1.15 mm to the nearest other surfaces in the fixture. The user can release the clutch and turn the same handwheel while the yoke remains fitted. Two fork screws and one cross-bolt release the original knob for service. Test the actual user, camera, leads and full ocular adjustment. |

## Drive and motion

The brass-coloured trial pinion has 20 teeth at module 1.25 and 20° pressure angle. It rolls on a straight rack carried by two Ø6 mm guides. The Ø5 mm shaft runs in two 625 bearings and ends in a Ø16 mm stub for the native cuff. The fork catches both end faces of the knob. The rod passes freely between the inboard fingers. The cross-bolt keeps the knob captured if the actuator is disturbed. Near the mesh, an acetal wear pad has 0.16 mm clearance beneath the rack and takes its separating load when the rack deflects. [SKF 625 boundary dimensions](https://www.skf.com/dk/products/rolling-bearings/ball-bearings/deep-groove-ball-bearings/productid-625)

| Frames | Modeled action |
|---|---|
| 1–3 | The pinion takes up 0.20 mm of pitch-line backlash. The carriage then traverses 0.60 mm of fork end play before the rod starts moving. |
| 3–35–46 | The first fork face moves the rod to a 30 mm middle-position proxy and holds. |
| 46–79–90 | The rod moves to the 60 mm outer proxy and holds. |
| 90–92–156 | The pinion changes flanks and the opposite fork face takes up the clearance. The drive returns the rod to its initial detent proxy. |

The pitch radius is 12.5 mm, giving 78.54 mm per output turn. A 60 mm rod excursion plus the two reversals of clearance requires 60.8 mm of pitch-line motion from the initial inward-loaded state to the outer outward-loaded state, about 279° or 328 reference motor microsteps. At 96 spindle edges per turn, a single edge represents 0.818 mm of ideal rack motion. One newton of rod force requires 12.5 mN·m at the pinion before losses and produces 0.364 N of separating force. Measure detent breakaway, sustained force, back-drive and cup slip on the installed head. The spindle encoder ends upstream of the cup, gear clearance, fork and optical detents. [Existing drive ratios and sensing](../../firmware/README.md)

A continuous triangle sweep covers the moving carriage and captured rod against the fixed fixture through the trial stroke and fork adjustment range. The shank enters the tube through its intended opening in the simplified housing. A separate 1,516-position check reads the actual pinion/rack flank sections. At the neutral phase the conservative continuous lower bound is 0.052 mm, including between-sample motion. The loaded flanks approach within 0.0011 mm at the sampled phases. Shifting the rack by ±0.25 mm at zero rotation produces a tooth collision in both directions. The calculated clearance will require finishing or a changed print allowance if the printer cannot hold it. These checks use rigid meshes and frictionless kinematics. [Measured checks](review/fit.json) · [Verification source](verify.py)

## Fabrication and commissioning

Print one each of the [sidecar frame](review/sidecar-frame.stl), [left jaw](review/left-jaw.stl), [rack carriage](review/rack-carriage.stl), [pinion](review/pinion.stl) and [selector fork](review/selector-fork.stl). All five deliverables are single manifold solids. Trial slices used a 0.4 mm nozzle, 0.15 mm layers and generated supports. Remove supports and measure guide bores, tooth form, fit and fork clearance. No parts were built. [Per-part slicer measurements](review/slice.json)

1. Make the 199 × 12 × 14 mm aluminium reaction bar, two Ø6 × 101 mm guide rods and Ø5 mm journal shaft with its integral Ø16 mm output stub. The shaft flat is 1.92 mm from centre. The printed gear slides over the round shaft and its radial M3 set screw meets the local flat. Fit two 625 bearings, two Ø5 shaft collars, M2 guide locks, the acetal pad, brass inserts and an M4 stay socket. Finish or retain the bearing outer rings in the Ø16.2 mm trial seats. The longitudinal shafts, radial locks and retaining collars must hold against measured axial and reversing loads. The model gives the fasteners their nominal clearance envelopes. Cut and finish the threads in the selected commercial hardware.
2. Locate both jaws on stationary sidewalls and seat the rear spacers. Install the two M4 crossbar bolts and clamp the padded side cheeks. Check stability through the complete stroke, axial alignment of the shaft and knob, and clearance around the tube's mount, accessories and wiring. Determine a permissible clamp preload for the actual casting. Keep any adjustment or optical barrel free of clamp load.
3. With energy removed, set the fork slot, secure both fork screws and fit the cross-bolt below the knob. Play the manual clutch and wheel through all three stops with a force gauge. Set the fitted range from those observations. Commission a jam force or slip limit below the measured host damage threshold and qualify the exposed gear/rack pinch area and cable route before powered use.
4. Bind the mounted pod, head and passive adapter to a new instrument profile. Confirm each optical detent downstream with an independent detector or a controlled optical path observation. A camera frame can detect a dark port; resolving the middle and fully pulled positions also needs a stable source, calibrated optical levels or independent detent sensing. Repeat after hand operation, clamp movement, cup slip or replacement. This study provides no automatic detent witness.

The **CX23T** directs the operator to rotate its selector against each stop. The Nikon ECLIPSE Ei's specified EC-T-TF tube has a fixed 50:50 splitter. Neither uses this three-position push–pull profile. Iris levers trace arcs and require a different follower. Slide holders, filter drawers, immersion service and wet-slide handling retain their separate mechanical requirements. [CX23T operating instructions, p. 9](https://adobeassets.evidentscientific.com/content/dam/mis/cx23/manuals/AX9474_06_CX23T_E_Inst.pdf#page=13) · [Nikon Ei optical options](https://www.microscope.healthcare.nikon.com/products/upright-microscopes/ei/specifications) · [Compatibility map](../controls.md)

From this directory, rebuild with Blender 4.5 LTS and PrusaSlicer 2.7.2.

```sh
blender -b --python-exit-code 1 -P build.py -- --render
blender -b review/Push-pull-adapter.blend --python-exit-code 1 -P verify.py
python3 slice_parts.py --slicer prusa-slicer
python3 drawing.py
```
