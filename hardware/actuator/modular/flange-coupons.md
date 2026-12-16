# TA90-A flange reseating coupons

These two coupons reproduce the joint, link and elbow mating features for a bench measurement before machining complete modules. The receiver indexes by quarter turns. The output carries the same pilot and diamond pin as the arm. The dimensions below are nominal. Shop release still requires the measured pin retention fit, surface finish, permissible clamp load and fastener engagement. [Interface drawing](generated/interface-inspection.pdf) · [Primitive BOM](bom.csv)

| Qty | Item | First-article specification |
|---:|---|---|
| 1 | [Input coupon](generated/flange-coupons/input-face.step) | 6061-T6, Ø96 × 10 mm. Ø48.08 × 2.25 recess, Ø18 passage, four Ø4.02 × 4.5 pockets on Ø68, four Ø6.6 through on Ø80. |
| 1 | [Output coupon](generated/flange-coupons/output-face.step) | 6061-T6, Ø96 × 10 mm body. Ø48 × 2 pilot, Ø18 passage, four M6 × 1 through on Ø80. STEP models the tap drill. |
| 1 | [Locator](generated/flange-coupons/diamond-pin.step) | Ground steel, nominal Ø4 × 7 mm stem. Head Ø3.98 × 3.5 mm with 3.40 mm across radial flats. Inspect retention after finishing the bore and stem. |
| 4 each | M6 × 20 socket screws and washers | Verify the installed grip and clearance behind the through threads with the chosen washers and fixture. |
| 1 set | Bench metrology | Rigid output mount, calibrated CMM or equivalent XY and face measurement, torque tool, traceable length reference. Record uncertainty and part serials. |

### What the nominal fit permits

The radial pilot clearance is 0.040 mm. The pin has another 0.020 mm of tangential clearance in its pocket. For a clock displacement θ, the pocket center moves along a chord of length 2 × 34 × sin(|θ|/2) mm. When the receiver floats toward the pin, the two clearances sum to 0.060 mm along this chord. The resulting one-sided clock allowance is 0.1011°. The pin's full-diameter arc faces this nearly tangential displacement. The steel pin remains fixed in the output bore.

The solid-model check reopened both machined plates and the pin, placed each of the four receiver indexes, and tested both rotation directions. At 0.0911° the pilot, pin and four Ø6 shank envelopes cleared. At 0.1111° the pin interfered by 0.0379 mm³ while the pilot and shanks still cleared. At opposite limiting seats a point 130 mm away along the mating plane's +X direction moved **0.379 mm**. This is one modeled unloaded reseating excursion. Physical clamping, surface contact, manufacturing variation, wear and accumulated errors along the assembled arm require measurements. [Sixteen STEP interference cases](generated/flange-coupons/reseating.json) · [Geometry and calculation](flange_reseat.py)

### First-article measurement

1. Measure the pilot and recess diameters and depths, the four pocket centers relative to the pilot, pocket diameters, pin projection and tangential width, and both seating lands. Record which pocket meets the pin at each quarter turn. Indicate the output's axis and face on the fixture.
2. At each index, remove and reseat the receiver from each tangential direction. With the faces seated, record the receiver center and the angle of its measured hole pattern relative to the fixture. Use the two fitted transforms to compute the separation of the virtual point at +130 mm in the output plane. Record axial gap and tilt separately.
3. Repeat after applying the shop-established screw preload with the same tightening sequence. Record serials, torque, finish, temperature, approach direction, index and individual measurements. Repeat after removal and after the intended service-cycle test. Compare each arrangement's measured tool displacement with its task allocation before reusing a calibration after reassembly.

The editable Blender scene has controls for the four receiver indexes and axial separation. The generator reopens it and checks the pocket-center transform at all eight combinations of index and open or seated position. From the modular directory, regenerate it with CadQuery and Blender. [Editable assembly](generated/flange-coupons/flange-coupons.blend) · [Assembly verification](flange_reseat_blender.py)

```sh
python flange_reseat.py --mesh-folder /tmp/ta90-coupon-mesh
blender -b --python-exit-code 1 --python flange_reseat_blender.py -- /tmp/ta90-coupon-mesh
```

### Propagation through the assembled arm

A seam number is the count of upstream modules. Seam 1 lies between modules 1 and 2. The calculation applies each seating error in the parent's output frame before the child's specified quarter turn. It evaluates the sensor center at its configured axial offset. The load model used in the subsequent microscope trial adds the local seating transform to the calibrated elastic pose. Reassembly-dependent changes in bolt preload, stiffness and cable reaction require bench data.

| Arrangement and joint angles | Internal seams | Sign combinations | Largest tested lateral excursion between opposite assemblies | Conservative 3D bound between any two seats |
|---|---:|---:|---:|---:|
| Compact, pose A | 10 | 1,024 | 11.777 mm | 12.35 mm |
| Compact, pose B | 10 | 1,024 | 11.449 mm | 12.44 mm |
| Two-link, pose A | 12 | 4,096 | 16.579 mm | 17.20 mm |
| Two-link, pose B | 12 | 4,096 | 16.229 mm | 17.21 mm |

The four rows use the same two joint-angle vectors on both layouts. The compact arm has a loaded calibration at those stations. The two-link rows evaluate the geometry at the same angles. The sign combinations enumerate two limiting contact directions for every internal flange. The neutral pose plus each isolated seam were also evaluated by two forward-kinematics constructions. The result describes an unloaded rigid fit envelope under full face contact at the selected angles. It gives no probability of different seats occurring in service. [All seam displacements and configurations](generated/flange-coupons/assembly-excursions.json) · [Calculation](flange_stack.py)

For the continuous bound, let p be pilot radial clearance, h the pin's tangential clearance and R the pin radius from the axis. For the selected index, the intact tangential diameter of the diamond pin requires |R sin θ| ≤ p + h. A single seat can translate by at most p and rotate by at most asin((p+h)/R). If the nominal perpendicular distance from that seam's axis to the sensor is L, the one-sided displacement is at most p + 2 L sin(|θ|/2). Replace the seams from base to tip, with the downstream chain still nominal at each replacement, and add the displacement magnitudes. Twice the sum bounds the separation of two allowed configurations. The base mount, tool attachment, face tilt and dimensional errors require their own allowances.

At pose A, reversing just the compact arm's distal seat moves the sensor laterally by 80.0 µm. Reversing seam 2 moves it by 2.302 mm. A stage-assisted microscope inspection, a locked-stage inspection and a stationary full-field reticle test now exercise the consequences through HMS. [Acquired images, real-model trials and remaining limits](workcell/README.md#microscope-registration-after-reassembly)

The compact arm has now returned the field after a loaded, 1.103 mm upstream refit at seam 2. A real Claude session used six HMS arm corrections. Its final reserved-mark error was 0.613 µm while the sensor remained 313 µm axially displaced in the model. The two-link installation exceeded its holding allowance at one of the screened poses. First-article coupon measurements and optical checks need to record depth as well as lateral return. [Acquired frames, probe intervals and arrangement screen](workcell/README.md#upstream-refit-under-10-n)

### Recommissioning two disturbed interfaces

Record the layout digest, module order, quarter-turn indexes and the two seam numbers before service. Each seam is identified by the number of upstream primitives. For example, `[[2, +1], [4, -1]]` places the first change after module 2 and the second after module 4. The signs represent the two modeled clearance extremes. They are simulation inputs. During commissioning the controller observes the reticle, housing and specimen without access to those signs.

For a pair, compose the proximal seating transformation before the distal one. Both the independent primitive-chain calculation and the receiver-frame calculation were exercised on every signed pair at the enrolled loaded dock poses. Their largest sensor-position discrepancy was below 0.000001 µm. This checks consistency of the mathematics. The unloaded machining dimensions and housing model still need physical repeatability measurements.

| Loaded installation | Signed seam pairs | Initial field identifiable inside 1.6 mm travel | Identifiable outside travel | No accepted initial correspondence |
| --- | ---: | ---: | ---: | ---: |
| Six-axis compact, ten seams | 180 | 144 | 11 | 25 |
| Six-axis extended, twelve seams | 264 | 189 | 30 | 45 |

These are first-acquisition geometry screens at the two installed poses. They use exact projected mark locations, the tested roll bound and the simulated sensor footprint. A complete recovery additionally requires a matching pair of noisy camera frames, a feasible leased motion, fresh corner errors, valid housing contacts and the optical checks. Do not transfer a commissioning result across layout digests. [All pairs and predicted initial fields](workcell/results/axial-refit/compound/study.json)

The compact arm recovered seams 2 positive and 4 negative. The same pair exceeds initial travel on the extended arm. The extended trial instead exercised seams 2 negative and 11 positive, confirmed hardware return and detected its displaced slide. The compact Blender file contains the machined module meshes and fourteen stopped configurations. Its timeline is indexed by reticle acquisitions. Each disturbed input carries its seam number, and a separate datum shows the loaded sensor position. Reopening the file compared both the flange and the loaded sensor against independent forward composition. [Editable compact assembly](workcell/results/axial-refit/compound/compound-arm.blend) · [Blender readback](workcell/results/axial-refit/compound/blender-readback.json) · [Extended trial](workcell/results/axial-refit/compound/extended-negative/replay.json)
