# Loader-mounted slide identity reader

The reader travels with the left loader. A split shoe hugs the loader bridge's right upright and rests on its existing foot. A removable frame seats on three pads, a round pin and a relieved diamond pin. One captive knob holds it down. The change removes four bench holes and brings the front of the reader 39.5 mm closer to the microscope. The released camera, lens, opposed lights, label and stage position are retained. [Complete workstation](review/workstation.png) · [Docked reader](review/docked-reader.png) · [Released joint](review/released-register.png) · [Editable assembly](review/Reader-dock.blend)

| Installed geometry | Dry workstation with bench foot | Loader-mounted reader |
| --- | ---: | ---: |
| Width × depth × height | 751.5 × 407.5 × 342.8 mm | 751.5 × 368.0 × 342.8 mm |
| Most forward Y | −243 mm | −203.5 mm |
| Reader fixture to the bench | Four hole locations | None |
| Initial structural fastening | Bench foot hardware | Two permanent M4 clamp screws |
| Recurring structural fastening | Bench foot hardware | One captive M5 hand screw |

The split shoe uses an accessible fixed load path immediately beside the read station. The loader’s leveling feet keep their original adjustment and the electronics tray can be serviced independently. Clamping to the Y rail itself would put the mounting hardware on a precision guide.

## Installation and removal

1. Verify both post flats, the 28 × 23 mm section, the 24 mm cast-foot seating height and the front decorative-strip relief against this loader. On a supported, stationary unit, seat the two clamp halves onto the foot and install both M4 screws from the right. Confirm the post, guide alignment and foot remain within their measured pre-install tolerances. This receiver is specific to the released R4 loader bridge.
2. Clean and inspect the three pads and locating pins. Lower the head/frame onto the pins. Tighten the hand screw to the installation’s measured preload setting. Clip the service leads to strain relief at the frame and loader. Survey the **loaded** camera against the seated reference slide at the operating temperature and run the registered decoder. Commission the allowable forces and image displacement below.
3. To carry the assembly, first park the loader and disconnect the camera USB and lamp supply. Support the frame, unwind the captive M5 screw ten turns (8 mm), lift vertically at least 18 mm and carry by the tube. The microscope and stage are independently supported. Following movement of the loader or microscope, check their relative datum and the physical label image, and re-survey if either has shifted.

The 18 mm release clears both pins by 11.6 mm. CAD checks the released screw tip’s 1 mm clearance to the lower shoe and its remaining 2 mm of motion before the thread catches the top retainer. The full-stroke check includes the optics, lighting, clamp, bracket and knob. A 25 × 25 × 24 mm thumb approach, both hex-key passages, the reader USB’s 14 mm straight pull, 12 mm cassette lift and cassette-register keys are clear. An installed cable harness, a gloved operator’s whole hand and the subsequent carrying path need on-site checks. [Saved-assembly inspection](review/dock-fit.json)

## Fabrication

Use the three-page shop drawing and editable native solid model together. The lower rail, post and upper rail are hollow 25 × 25 × 2 mm 6060-T6 aluminum tube. Fixture and weld the rails, base plate and socket block. Finish the detachable plate after welding. Match-machine the receiver and both keys. Measure finish thickness, pad coplanarity and fit after coating. Use metal for the load path. The actual stem is cross-bored on this derivative only. [Dimensioned fabrication drawing](review/shop-drawing.pdf) · [Editable geometric construction](build.py)

Bond the fixed portions of the locating pins, the Ø10.4 mm optical stem in its Ø10.5 mm socket and the Ø3 mm transverse pin after jig alignment. Keep the working register lands clean and removable. The pin captures the head mechanically. The cured cylindrical joint takes up play under load reversal. Follow the retaining-compound manufacturer's substrate preparation and curing instructions and proof-test a matching joint. [Henkel LOCTITE 638](https://next.henkel-adhesives.com/us/en/products/industrial-adhesives/central-pdp.html/loctite-638/BP000000450822.html)

## Clearance and imaging

The derivative opens the frozen dry-workstation model, removes its three bench-support solids, and preserves the optics and all hardware outside the receiver and frame. The narrowest conservative gap between any new member and a full operating motion envelope is **10.5 mm**, between the vertical tube and Y drive cover. Sweeping the lifted 30-member frame against 3,211 fixed meshes finds 11 close pairs and zero intrusions. The three pads meet the actual plate underside at Z36. Rays through the original rounded host at three heights and three Y positions confirm that the clamp bears on its X flats. Unmodeled weld fillets must stay out of the gauge passages and clearances shown. [Fit evidence](review/dock-fit.json)

At the seated stage pose the full optical frustum is clear in the 3,219-member host test. The existing production decoder read **2HG6KM71** at 9.71 pixels per module with zero module errors from the 2688 × 1536 Blender camera frame. This image uses the real project label geometry and released camera transform. The pixel test covers projection, mark orientation, registration and occlusion. Sensor noise, actual illumination and glass reflections remain bench measurements. The external field wiring in this derivative has the same disconnected service interfaces as its dry-workstation parent. [Native camera rendering](review/acquisition-through-reader.png) · [Decoder receipt](review/pixel-check.json)

## Load, stiffness and repeatability

The analysis uses 69 GPa elastic modulus, 26 GPa shear modulus and 2,700 kg/m³ density. It integrates bending, torsion, shear and axial compliance over five connected spatial members. The analytical camera stem is an 8 mm effective round section to allow for the cross-bore. The camera manufacturer gives 0.67–0.70 kg in its weight table and repeats that range for the boxed camera in the packing list. The lens manufacturer specifies 74 g. The calculation allows a **1.25 kg complete head** anywhere within its CAD bounds, plus 0.338 kg from the volumes and centers of mass of all nine removable frame members in the saved assembly. The model assigns steel to the cross pin and screw spindle and aluminum to the remaining frame members. Weigh the completed head in its operating configuration; the allowed mass includes both lamps, their clamps and the supported end of the leads. [Hydro material data, pp. 1–2](https://www.hydro.com/globalassets/08-about-hydro/hydro-worldwide/germany/extrusion-germany/alloy-data-sheets/hydro-en-aw-6060.pdf) · [ToupTek C3CMOS04100KPA](https://www.touptekphotonics.com/Microscopy/C3CMOS/C3CMOS04100KPA) · [Edmund Optics 59-870](https://www.edmundoptics.com/p/16mm-c-series-fixed-focal-length-lens/16525/)

| Quantity | Calculated bound or installation acceptance |
| --- | --- |
| Static 1g head displacement / rotation under the bounded mass | ≤0.077 mm / 2.73 mrad; initial loaded optical survey absorbs up to 18.90 px |
| Return between two independent dockings | ≤3.435 px from matched pins and pad-height budget |
| Reconnected leads and temperature | 0.659 px/N and 0.145 px/K; require ≤0.50 N variable load after strain relief and ≤2 K difference from the survey |
| Summed first-order model budget | **4.06 px**, within the existing 5 px example profile; remaining allowance about 0.94 px for measured effects |
| Vertical 3g equivalent head/member loading plus an arbitrary-direction 5 N tug | Up to 6.07 N·m at studied interfaces and 51.75 N resultant-force upper bound |
| Captive clamping and cast-post receiver | Require ≥260 N measured preload at the M5 after a 1.5× margin over the worst pad-edge uplift demand. Separately proof the shoe’s overturning load on a representative post. |
| Free-standing loader against tipping on its actual four support feet | Require at least 3.02 N·m additional restoring moment from the loader about the worst foot edge for a 2× margin on a 5 N horizontal tug |

The pin bound permits the two seatings to land at opposite sides of **0.010 mm maximum diametral fit clearance**. It independently changes measured pad heights by up to 0.0025 mm between dockings. These tight limits depend on clean seats, machined metal surfaces and real repeated measurements. The gravity case uses a rigid receiver, linearized optics and a fully bonded head joint. Differences in clamp and loader stiffness, dirt, creep, friction and play consume the remaining pixel budget. With the stated 3g vertical and 5 N load case the analytical nominal beam stress envelope reaches 18.1 MPa for tube and 112.8 MPa for the reduced effective stem. Weld toes, cross-bore stress concentrations, bonded surfaces and the cast-foot attachment require separate physical proof. The 3g case is a static vertical challenge, with the optics still mounted; carrying impacts in other directions are outside it. [Reproducible calculation](mechanics.py) · [Numerical results](review/mechanics.json)

**Prototype release measurements.** With a tether or catch, measure post deflection, pad lift and clamp slip under the scheduled force/moment. Independently verify loaded center of gravity against the support polygon, screw preload at the attainable hand setting, real bond and weld integrity, and return after repeated detachments at both temperature limits with the leads reconnected. Test the optical return on at least 20 independent re-dockings by a second operator, preserving the first registered corner coordinates and inspecting each raw frame against the original 5 px limit. Any drift or failed decode requires correction and a new loaded survey before using unattended slide identification. These are proposed acceptance tests; this package contains CAD, render and elastic-model evidence.

## Reproduce

Run from this directory with Blender 4.5, NumPy, Matplotlib, OpenCV and the repository importable. The geometry verifier checks the source digest before use. Rebuilding Blender files may change the saved-file digest, so regenerate the dependent evidence in order.

```sh
blender -b --python-exit-code 1 --python build.py
blender -b --python-exit-code 1 --python verify.py
python3 mechanics.py
python3 drawing.py
blender -b review/Reader-dock.blend --python-exit-code 1 --python render.py
python3 pixel_check.py
```
