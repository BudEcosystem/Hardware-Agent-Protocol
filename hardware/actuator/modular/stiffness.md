# TriAct primitive and arrangement stiffness

A 10 N external force at the six-axis tool point gives a predicted **0.702 mm** of displacement at home in the most compliant direction. The model attributes **0.518 mm** to gear wind-up, **0.151 mm** to bending of the five elbows and **0.032 mm** to bearing tilt in that direction. This is an unloaded reference calculation with the motor input held and the base fixed. The rigid-body motion trial and this elastic-load calculation answer different positioning questions. [Reproducible matrices and poses](generated/stiffness.json) · [Rigid-body trajectories](generated/workspace.json)

## Machined bodies

The solver imported the link and elbow STEP assemblies, separated their steel index pins and meshed each aluminium body with first-order tetrahedra. It clamped the input face land and transferred forces and moments over the output mating land. The pin, pilot projection and bore walls carry no applied traction in this load case. The finest mesh represented about 5,240 mm² of input land and 5,340 mm² of output land per primitive. The required translations and rotations are weighted over the output land and referred to its drawing datum. [Solver](stiffness.py) · [Mating surfaces and dimensions](generated/interface-inspection.pdf)

The isotropic material inputs are 69.6 GPa Young's modulus and 0.331 Poisson ratio. Six independent loads give the symmetric 6 × 6 compliance matrix in each part's input coordinate system. The upper three rows give output translation in mm, and the lower three give rotation in radians. Columns represent Fx, Fy, Fz in N and Mx, My, Mz in N·mm. Reactions balance the applied forces and moments, and all six eigenvalues are positive for each individual body. [NBS 6061-T6 material property data](https://srd.nist.gov/NSRDS/NSRDS-NBS-61-V.pdf#page=14)

| Machined body | Applied transverse force at output | Deflection along force | Finest mesh | Largest change in any diagonal compliance, 3.0 to 2.4 mm mesh |
|---|---|---:|---:|---:|
| Link | 100 N along input X | 0.00863 mm | 116,066 tetrahedra | 2.41% |
| Link | 100 N along input Y | 0.00862 mm | Same mesh | Same refinement |
| Elbow | 100 N along input Y | 0.00584 mm | 148,122 tetrahedra | 2.84% |
| Elbow | 100 N along input Z | 0.00402 mm | Same mesh | Same refinement |

The analytical bending term of the link's 110 mm hollow tube between rigid flange offsets is **0.00624 mm per 100 N**. It accounts for about 72% of the full solid's transverse response. The solid calculation includes the flange deformation and material shear. The last refinement change measures numerical sensitivity. Absolute error also depends on material properties, load transfer and fixture compliance. The 100 N load normalizes component compliance and carries no payload rating.

## Assembled reference cases

Each module's pose and the declared 70 mm tool offset come from its arrangement file. A force at the tool loads every upstream component through its own moment arm. For the FHA-17C at 100:1, the small-load torsional stiffness is 13,000 N·m/rad up to 7 N·m. The nominal output bearing tilting stiffness is 64 N·m/arcmin. The model places those rotational springs at the nominal mating plane. Across the seven studied poses, the highest incremental axis torque under any 10 N force is 6.24 N·m, starting from zero preload. Gravity preload, actual contact geometry, cage flex and fastener compliance can change the installed result. [Harmonic Drive engineering guide, tables 35.2 and 36.1](https://harmonicdrive.de/fileadmin/Downloads/Produkte/Projektierungsanleitungen/ED_FHA_C_E_1018853_11_2019_V03.pdf#page=35)

| Arrangement | Machined link and elbow contribution, worst direction alone | Combined worst-direction motion at 10 N |
|---|---:|---:|
| Single spindle at home | 0 mm | 0.00022 mm |
| Planar at home | 0.063 mm | 0.129 mm |
| Spatial at home | 0.094 mm | 0.319 mm |
| Six-axis at home | 0.151 mm | 0.702 mm |
| Six-axis at the three recorded round-trip endpoints | 0.134–0.147 mm | 0.655–0.666 mm |

The single-spindle value includes only nominal bearing tilt under a transverse force at the axial tool offset. Actual bench, flexible shaft and cup motion have to be measured separately. For the six-axis case, gear wind-up makes the largest contribution. A change to the elbow wall alone could therefore recover only part of the 0.702 mm. The JSON records the load direction for each worst case so a dial indicator or laser displacement sensor can reproduce the comparison. [Pose-by-pose predictions](generated/stiffness.json)

For the first article, fixture the input of each passive primitive and measure the tool datum and reference base simultaneously while cycling a calibrated transverse force in both directions. For an assembled chain, record the pose, gravity load, applied wrench, motor state, temperatures, bolt preload and independent tool displacement. Measure the unloaded return to distinguish compliance from play. Include at least one reassembly at another index. Root stress, fatigue life, bolt slip, gearbox hysteresis and closed-loop loaded accuracy remain open.

## Static reserve with gravity and an applied tool force

The loaded twin applies a constant force in world coordinates at the layout's payload offset. It screens the combined holding torque against the existing 14 N·m allowance and includes the tool reaction in the output-bearing calculation. The motion simulation includes the external force in MuJoCo and feeds its known value forward to the commanded motor torque. On a simulated power cut the external force persists and motor drive is removed. This describes a known constant bench load. Contact transients, force sensor accuracy, an unexpected release of contact and the physical brake still require separate evidence. [Rigid-body implementation](twin.py) · [Seven-pose study and HMS receipts](generated/static-tool-loads.json)

At each pose the study checks the tool Jacobian against independent MuJoCo finite differences, and the gravity torques against the weight and center of mass downstream of each joint. For elastic response it computes the change in catalog gear wind-up between gravity preload and gravity plus tool force. It uses all three catalog stiffness branches and places the tilt springs at the modeled bearing centers. Five of 56 signed reference load cases crossed a catalog stiffness breakpoint. The six-axis home estimate is **0.704 mm per 10 N** with the revised bearing datum. Deflections recorded for refused loads are diagnostic predictions. [Load study source](load_trial.py) · [Catalog tables 35.2 and 36.1](https://harmonicdrive.de/fileadmin/user_upload/ED_FHA_C_E_1018853_11_2019_V03.pdf#page=35)

| Six-axis pose | Force magnitude with holding-torque reserve in every direction |
|---|---:|
| Home | 22.44 N |
| Prior 431 mm round-trip endpoint | 1.10 N |
| Prior 418 mm round-trip endpoint | 1.98 N |
| Prior 379 mm round-trip endpoint | 0.84 N |

These values are torque-only limits at fixed poses. At the single-spindle axial test point a 5,000 N compressive force produced zero axis torque and was independently refused by the bearing check.

With the same seed and 2,048 poses used in the gravity workspace study, **77** retained static motor and bearing reserve for a 10 N tool force in every direction. Of the 175 gravity-eligible endpoints, 98 lost the required holding reserve. The farthest retained candidate moved its flange **391.79 mm** from home. The out-and-back simulation checked 6,848 states and reached a worst-direction static holding requirement of **12.26 N·m**. A leased HMS move and return ran under the endpoint's limiting 10 N direction. In a separate approach, the same arm admitted +10 N along world Y and refused +20 N before publishing a new pose. The directional envelope bounds static loads at the sampled states. The dynamic runs used specified constant load directions. [Selection, operations and return poses](generated/static-tool-loads.json)

A power cut from rest at home under +10 N world Y produced 0.551° maximum modeled drift with the assumed delayed brake and 42.01° over the same 0.8 s with the brake disabled. These give a first-article test case for external loads and a reason to measure actual stop travel.

```sh
python -m pip install gmsh==4.15.2 scipy==1.18.1 scikit-fem==12.0.2
OPENBLAS_NUM_THREADS=1 python hardware/actuator/modular/stiffness.py --out /tmp/triact-stiffness.json
```

Run the following from the repository root in the BHMS/MuJoCo environment. The load study uses the archived primitive compliance matrices and confirms the input STEP digests.

```sh
python hardware/actuator/modular/load_trial.py --out /tmp/triact-static-loads.json
python hardware/actuator/modular/twin.py hardware/actuator/modular/layouts/six-axis.json --tool-force-n 0 10 0 --to-deg 6 -7 10 8 -9 15
```
