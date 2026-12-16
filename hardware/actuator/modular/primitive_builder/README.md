# TriAct primitive assembly builder

Build an articulated TA90-A structure from three reusable primitive types. A **joint** supplies one powered rotary axis, a **link** adds 130 mm of axial spacing, and an **elbow** turns the chain through 90°. The standard six-axis arm uses six identical CHD-25 joint modules and five identical elbows. The link is optional. Each interface uses a locating key and four screw-and-washer pairs. [Primitive and arrangement drawing](primitive-arrangements.pdf) · [Nominal interface and inspection drawing](interface-inspection.pdf)

## Generate a STEP, structural BOM and editable Blender file

Run from the extracted `primitive-builder` directory. Linux x86-64, CPython 3.12, CadQuery 2.7.0 and Blender 4.5.16 were tested. The package includes the CAD stock, recipes and source. Install the pinned Python packages into a new environment. Blender is an external executable.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python build.py recipes/six-axis-microscope.json ../my-arm --blender /path/to/blender
```

Omit the Blender option for STEP and tables only. Use a fresh output directory. In Blender, rotate the empties named `J1 rotate local Z` through `J6 rotate local Z` about their local Z axes. Their moving components and downstream modules follow. The script reopens the saved blend and perturbs each axis separately to check all mesh placements and the output flange.

## Specify an arrangement

Copy a JSON recipe. The first module is at the base. Each module entry contains its type and incoming clock index, from 0 to 3. Positive rotation follows the right-hand rule about the preceding output face's +Z axis. The fixed incoming clock is 90° times the index. Enter one model and one motor angle, in order, for each powered joint. The builder accepts 1–24 modules, 1–6 joints, CHD-20-100 and CHD-25-100, with joint coordinates inside the ±65° modeled range. [Mixed three-axis example](recipes/mixed-three-axis.json)

| Primitive | Output measured in the clocked input frame at zero motor angle |
|---|---|
| Joint | +160 mm along Z. Rotate the output about local +Z by the motor angle. |
| Link | +130 mm along Z. Output axes parallel to input axes. |
| Elbow | +76 mm along X and +76 mm along Z. Rotate output axes +90° about local Y. |

Reference the joint coordinate to the mechanical zero on the installed unit. Identify the output key at local X = +34 mm. The input has four pockets at quarter turns. Seat the Ø48.00 mm pilot in the Ø48.08 mm recess, then fit four M6 × 20 flanged screws and washers at the Ø80 mm bolt circle. Confirm actual thread engagement, seating, preload and repeatability on the article. The flange-center coordinates and full input/output orientation at every station are in `frames.json`.

## Change the length of a straight link

The optional `link_lengths_mm` array gives the distance between mating faces for each straight link in base-to-tool order. The standard spacing is 130 mm. The [180 mm example](recipes/mixed-three-axis-180mm.json) adds 50 mm to the mixed three-axis arm. The input and output flanges are 10 mm thick. The circular span between them has 44 mm outside and 32 mm inside diameters. The generator needs positive tube length. The manufacturable length range and structural rating depend on material, process and loading.

A resized body gets its own solid STEP in `custom-parts`, dimensions in `link-details.csv`, and a length-specific BOM row. The builder moves the output key and all downstream modules. To compare two builds with one changed length, run `python verify_resize.py original-build changed-build`. The check measures both mating regions in the exported CAD and tests the predicted displacement of the remaining solid vertices. Recheck stiffness, loads, cable lengths and swept clearance before using a changed reach.

## Read the outputs

- `structure.step` and optional `structure.blend` contain the configured moving structure. The two solids representing an actuator housing and rotor count as one purchased drive.
- `parts.csv` is the structural BOM at the selected drive sizes. `solid-to-piece.csv` links each STEP leaf to one physical piece and BOM row.
- `kinematics.json` gives the flange linear and angular velocity for unit joint rates in radians per second. The matrix is expressed in base coordinates. Rank calculations normalize the linear rows by 160 mm. Numerical rank uses a relative singular-value threshold of 10⁻⁸. Rank measures instantaneous geometric freedom. Position accuracy, load capacity and stopping response require separate analysis.
- `build.json` records the number of inter-station solid intersections checked at the specified pose. A positive-volume intersection over 0.0001 mm³ between tested parts rejects the build. Known screw-to-tapped-output-face pairs are exempt because the STEP models represent threads with cylinders. Same-station internal fit, cable clearance, swept motion and tool access are outside this check.
- The standalone kit includes each preset's numerical readbacks in `verification`. The full arm archive supplies foundations, harnesses, tooling, electrical files, microscope simulations and separate qualification evidence for the reference builds. Reconfiguring modules or mixing drive sizes requires new installation, load, motion and metrology checks.

## Compare with the released geometry

From the full arm ZIP, use the matching preset and reference STEP. This compares named structural solids, centroids, topology counts, boundary vertices and volumes while allowing the installed reference to include site hardware and tools.

```sh
.venv/bin/python compare.py ../my-arm/structure.step ../6-axis-CHD25/microscope-pickup/dc-harness-fit-study/can-grip-trial/motion-selected/six-axis-dc-can.step
.venv/bin/python campaign.py ../six-axis-runtime-results
```

## Static loads and elastic deflection

Run the calculation on a generated build directory. The example applies gravity in base −Z, a 250 g payload 70 mm along flange +Z, a 10 N force in base +X and a 1 N·m couple about flange +Z. Edit a copy of the load JSON to change gravity direction, payload, point of application, force or couple. The payload center and process force share that point.

```sh
.venv/bin/python static_load.py ../my-arm ../loads.json --load bench-load.json
```

The report lists the static balancing torque at every joint, with separate contributions from the structure, payload and process. The signed reaction force and moment act on the arm at the base origin. The equivalent normal reaction point on base Z = 0 can be compared with a surveyed support polygon for a level, compression-only contact under positive normal force. A bolted mounting needs its own foundation, anchor and support analysis. See the full arm package's foundation drawing for the standard six-axis bench article.

The analysis takes solid volumes and centers from the posed STEP. It uses 2,700 kg/m³ for aluminum bodies and 7,850 kg/m³ for steel hardware. The CHD-20 and CHD-25 models weigh 1.1 and 1.7 kg respectively. The calculation distributes each catalog mass 10:1 between the housing and rotor envelopes and places those masses at the envelope centroids. The mass distribution needs measurement. The calculation includes the modeled structure and seam hardware. Add installed tooling to the payload and assess cable dress, bearings, joint stiffness, backlash, friction, preload, vibration and acceleration separately.

Elastic motion is the incremental TCP translation and rotation under the process wrench contributed by the machined links and elbows. Each body uses the complete 6 × 6 compliance matrix with its input mating land fixed and output wrench distributed over its output land. The solver transfers forces and moments through each downstream lever arm. Gravity and payload contribute to joint holding and base reactions. The elastic result excludes their sag. A fully rigid joint-only chain therefore reports zero passive contribution. Whole-arm positioning accuracy requires assembled measurements.

The included matrices use nominal isotropic 6061-T6 aluminum (E = 69.6 GPa, ν = 0.331), linear tetrahedra and a finest global mesh size of 2.4 mm. Each record retains all mesh levels and reaction checks. The lookup uses a digest of the STEP data section. Missing records are listed in the results and suppress the total displacement. For a new link length, generate a record from the actual machined body and repeat the analysis. Run the mesh solver in an environment with NumPy, SciPy, Gmsh 4.15.2 and scikit-fem 12.0.2. Gmsh also requires the platform OpenGL libraries.

```sh
python link_fea.py ../my-arm/custom-parts/link-150.0mm.step 150 ../link-150-fea.json
.venv/bin/python static_load.py ../my-arm ../loads.json --mesh-record ../link-150-fea.json
```

For an independent static check, install MuJoCo 4.0.1 in the builder environment and run `python check_static.py ../my-arm ../loads.json ../mujoco-check.json`. This places each solid in a MuJoCo articulated model, reads the prior reference joint masses, and applies payload gravity, force and couple. See [calculated cases and mesh refinement](static-load/README.md) for the reference results and limits.

To replay the six microscope missions from the full archive, run this command inside `primitive-builder`. The solver uses the recorded poses and the working point from the captured pickup assembly. The results give the maximum axial projection and a conservative three-dimensional bound under the specified wrench. Each maximum identifies the operation, dial and pose.

```sh
python microscope_elastic.py ../six-axis-runtime-results ../six-axis-runtime/hardware/actuator/modular/generated/post-mount/chd-25/pickup/assembly.json ../mission-elastic.json
```
