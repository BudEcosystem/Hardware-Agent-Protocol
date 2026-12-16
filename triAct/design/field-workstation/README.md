# Cabled Gemko field workstation

Open the complete editable file to review the left loader and docked label camera, microscope with independent objective reader, right-hand hub, 44-way stand cable and six-contact loader EXT lead together. Frame 350 shows the seated reference slide and a physical 10× tag. The full-assembly camera includes both routed cables. “Camera | Independent objective reader” gives the close-up, and “Camera | Slide label” uses the registered acquisition view. [Complete Blender assembly](review/Field-workstation.blend) · [Full-workstation rendering](review/complete-workstation.png)

![Complete cabled microscope workstation](review/complete-workstation.png)

## What the assembly checks

| Check in the saved file | Result |
| --- | --- |
| Complete operating envelope at the reference pose | 1007.63 × 528.13 × 342.80 mm, including the full external cable route. No additional allowance for hands, wall clearances, host computer or power-supply placement. |
| Donor mesh comparison | 3,337 visible donor mesh instances compared at frame 350. The 72 objective-reader solids were added. The Ø2.1 mm cross-bore in the replaceable turret pulley hanger is the sole changed donor mesh. The label-camera transform is preserved. |
| Both cable paths vs the complete new optical kit | The HD44 jacket retains ≥78.71 mm against the full turret sweep through its 22 mm service stroke. The EXT jacket retains ≥18.13 mm throughout its published two-ended 16 mm withdrawal envelope. |
| Assemblies vs optics | Expanding each rigid receiver/dock envelope by 25 mm in all axes leaves ≥38.52 mm to stand cable hardware, ≥11.02 mm to EXT hardware, ≥105.69 mm to the dock and ≥33.73 mm to the label-reader head. These conservative bounds include the 18 mm dock lift and both rigid cable pulls. They do not model a person's carrying path. |
| Objective recognition | The independent ray/depth test on the complete file covers 7,200 angular positions. Correct 4×, 10× and 40× words occurred at sampled nominal ±0.25°. No other station passed. The pessimistic perturbed/gray-state envelope reaches ±0.95°. |
| Seated label image | The actual installed camera frustum was clear against 3,387 meshes. The existing field decoder read **2HG6KM71** in all three 2688 × 1536 camera frames at 9.71 pixels per module and zero module errors. The tests rotated the native barrels, revolving nosepiece and attached cuffs about their actual axis between renders. |
| Printed fits, spring and optical dynamics | These parts retain the independent kit's measured CAD clearances, 0.045–0.197 N calculated spring force and 12.1 N·mm maximum ideal additional indexing torque. Loaded cuff retention, native detent co-registration, real photocurrent, actual torque and high-stage clearance still require bench acceptance. |

[Composition, cable envelopes and frustum](review/composite.json) · [Source mesh comparison](review/provenance.json) · [Rigid-body and operator approaches](review/installed-fit.json) · [Optical sweep](review/optical-sweep.json) · [Three decoded frames](review/seated-pixels.json) · [EXT native harness check](review/loader-ext-fit.json)

The positive index is the auxiliary steel cam on each actual barrel. An installer must align it with the original click and optical field. The physical label camera reads the specimen ID only. The three preserved rendered frames test the geometric field, projection and decoder. Actual magnification, focus, reflections, mount repeatability and the response of the physical sensor remain commissioning measurements. [4× label frame](review/label-4x.png) · [10× label frame](review/label-10x.png) · [40× label frame](review/label-40x.png)

## Source assemblies and service limits

The model derives from the docked, fully cabled workstation. Its original loader, hub and controller assemblies remain editable. Inspect the labeled groups “EXT field umbilical”, “Stand cable • service assembly”, “Reader dock • fixed receiver”, “Reader dock • removable frame” and “Objective reader • independent barrel and detent”. The long straight screwdriver approach to the HD44's rear jack screw passes through the cable jacket. Consult the stand cable's own tool study before selecting the commissioning tool and installing the hood. The optical service check measures separation from that assembly. [EXT lead and complete cabled donor](../loader-umbilical/README.md) · [Stand lead and connector registration](../stand-umbilical/review/registration.json) · [Reader dock](../reader-dock/README.md) · [Objective kit, working spring, field-stop prints and bench protocol](../objective-reader/README.md)

## Reproduce

The builder requires the cabled donor's matching merge receipt. The checks compare the saved assembly with that donor and repeat the native optical and cable tests. Run from the repository root.

~~~sh
D=triAct/design/field-workstation
O=triAct/design/objective-reader
B="$D/review/Field-workstation.blend"
C=triAct/design/loader-umbilical/review/Cabled-workstation.blend
blender -b --python-exit-code 1 -P "$D/build.py" -- "$C"
blender -b "$B" --python-exit-code 1 -P "$D/provenance.py" -- "$C"
blender -b "$B" --python-exit-code 1 -P "$D/check.py"
blender -b "$B" --python-exit-code 1 -P "$O/fit.py" -- "$D/review"
blender -b "$B" --python-exit-code 1 -P "$O/optics.py" -- "$D/review"
blender -b "$B" --python-exit-code 1 -P triAct/design/loader-umbilical/verify.py -- --output "$D/review/loader-ext-fit.json"
blender -b "$B" --python-exit-code 1 -P "$D/render.py" -- --view label
python3 "$D/pixels.py"
blender -b "$B" --python-exit-code 1 -P "$D/render.py" -- --view overview
~~~
