# An off-axis tool for the three-primitive arm

The indexing fixture tests the same machined tool on a single rotary spindle and a six-axis arm. It exercises a feature the original generic payload could not represent. The center of mass is 23.56 mm off axis, while the working point at the flag aperture is 150 mm off axis. A sideways force at that aperture produces wrist torque even on a vertical spindle. The arm still uses the rotary joint, link and elbow. The flag, yokes and wiring are removable installation parts. [Implementation plan](PLAN.md) · [Spindle manifest](spindle.json) · [Six-axis manifest](six-axis.json)

![Spindle-mounted flag passing through the first optical yoke, with the second yoke behind it](cad/bench-preview.png)

The current inspection rocks the installed flag to both sides of each station. This caught a wire fault and a channel swap that could each pass a simpler procedure. [Motion sequence, engineering limits and live-agent receipts](proof-cycle.md)

## Build package

| Component | Design and evidence |
|---|---|
| Moving flag | Single 6061-T6 part with the standard TA90-A input face, four M6 screws and washers. Its Ø5 mm aperture and narrow alignment tab are machined from the same datum. The installed tool has a modeled mass of 282.66 g. The flag body cleared the keyed interface at all four indexing positions. The CAD also checks a Ø12 mm driver path above each screw. The thread models are nominal envelopes. [Flag STEP](cad/flag.step) · [Installed tool STEP](cad/installed-flag.step) · [Mass, inertia and fit](cad/fit.json) |
| Index station | Two identical yokes are mounted to a 295 × 215 mm base at −15° and +30°. Their 19 mm optical gap straddles the blade. A continuous conservative rotational envelope clears each yoke by 5 mm and the exterior fiber-head keepouts by 10 mm. The housing keepouts reserve space for procurement. [Station STEP](cad/station.step) · [Yoke](cad/yoke.step) · [Base](cad/base.step) · [Clearance and beam intersections](cad/station-fit.json) |
| Six-axis transfer | The exact nine-piece tool assembly mounts to the same mating interface at a 90° clock. The STEP and Blender files reopened with matching aperture positions to within 0.001 mm. The Blender file contains two editable scenes and the indexed spindle poses. [Six-axis STEP](cad/six-axis-flag.step) · [Blender](cad/index-station.blend) · [Blender readback](cad/blender-readback.json) |
| Wiring and assembly | Revision D uses one repeated field/cabinet PCB for each supervised fibre channel. An open conductor at the last station fooled the former binary input. A real Claude run detected the same fault on the revised station. [Board, wiring, fault limits and live results](line_board/README.md) · [Dimensioned drawings](cad/drawings.pdf) · [Installation BOM](bom.csv) |

## Installing another rigid tool

Use `payload_kg` and the optional `rigid_tool` object in any supported one- to six-axis TA90-A serial arrangement. Older axial payloads continue to use `payload_offset_mm`. Camera profiles already specify their own end-tool geometry. The layout reader accepts one terminal description. All installed tool values and its clock contribute to the assembly identifier. Layout selection exports the full loadable manifest, including installed harness and joint calibration records when present. [Manifest reader](../kit.py) · [Physical input validation](../rigid_tool.py)

| Manifest field | Definition |
|---|---|
| `center_mm` | Three coordinates of the installed center of mass. Use the unclocked flange frame with the mounting face at z = 0 and positive z outward. |
| `inertia_kgm2` | Six entries Ixx, Iyy, Izz, Ixy, Ixz, Iyz of the symmetric tensor **about the center of mass**, expressed in those same unclocked axes. Off-diagonals are signed tensor entries. The reader checks positive principal moments and the moment triangle inequalities. |
| `work_point_mm` | Three coordinates of the process-force application point and Cartesian target. It can differ from both the flange origin and center of mass. |
| `mount_bounds_mm` | One box as xmin, ymin, zmin, xmax, ymax, zmax. The mating pad begins at z = 0. Only its contact with the last module's output face is exempt from collision checks. |
| `body_bounds_mm` | A list of boxes in the same format for exposed metal, tool bodies and fastener heads. These are checked against **every** module and the table. Thread engagement inside the mating holes is modeled in the assembly CAD. |
| `clock_quarters` | Integer 0–3, default 0. Positive steps rotate the complete tool 90° about flange +z. This rotates inertia, working point, collision bodies and Cartesian orientation together. |

The TriAct device exposes `working_point_mm` and, for six-axis arrangements, `move_working_point`. The latter checks a 0.25 mm position and 0.05° orientation allowance on the simulated settled trajectory before publishing the pose. Generic STEP and Blender exporters can visualize declared collision envelopes. The two exact assemblies above use the machining geometry. HMS discovery, leases, operation receipts, property reads, the MCP bridge and the protocol remain shared with other devices.

## Load and transfer checks

- Sixteen arrangement/clock combinations completed simulated outward and return moves. An independent calculation from the module transforms checked tool position, gravity torque, external-force moments and the joint-space inertia added by the tool. The largest inertia discrepancy was below 2 × 10⁻¹⁴ kg·m². The first article still needs a physical inertia measurement. [Transfer results](results/transfer.json)
- A 140 N base-X force at 45° produces 14.85 N·m at the indexing spindle, above the configured 14 N·m design allowance. A leased move was refused with no effect and the joint readbacks matched. The axial control at the same mass completed the move and predicted zero torque. This force is a simulated overload challenge. The optical indexing cycle is contactless. [Force case and operation receipts](results/transfer.json)
- On the six-axis arm, a 2 mm working-point move settled 0.056 mm from the requested position. Injecting a 0.8° final-axis shift caused rejection before pose publication. An additional return lip projecting behind the mounting plane failed the collision screen. [Verification source](verification.py)

## Optical bug and correction

The original rectangular blade placed its web beam at radius 142 mm, inboard of the aperture at 150 mm. As the blade swept past a station, the outer beam could clear the blade edge while the inner beam remained blocked. At a 4.7° error a narrow beam gave exactly the nominal registration signature. The revised design places the web beam at radius 164 mm on a 6 mm wide outer tab. A dark web at this station requires the tab to be present, while the aperture beam remains inside the main blade. [Original geometry](results/first-flag/flag.step) · [Revised flag](cad/flag.step)

The sweep used the reopened STEP meshes, three beam radii (0.2, 0.4, 0.6 mm), three tangential offsets per beam (−0.5, 0, +0.5 mm) and 0.05° angular steps over −95° to +80°. With a five-of-nine digital switching threshold the original flag had a second acceptance interval in all 27 cases. The revised flag had one interval in every case, including a sensitivity that permits either digital level on any partially obscured beam. Across those 27 cases the broadest possible registration reached ±1.35°. Use this as an index-presence check. Finer angular calibration requires a separate measurement. The nine rays per beam and binary thresholds approximate the fiber optics. [Independent sweep and all intervals](results/beam-sweep.json)

## Initial digital-input commissioning

A real Claude model discovered two simulated devices through the HMS gateway and MCP bridge. At park it read all four through-beam channels before requesting motion. At each reached station it read the beams again. The station calculated occlusion from the reopened flag mesh, the simulated shaft angle and a separate fixture clock. The underlying shaft state comes from the simulated arm. The station and arm do not provide independent physical encoders.

| Challenge | Expected observable outcome | Receipts |
|---|---|---|
| Registered tool | All four channels light at park. Both station moves complete and each web is dark while its aperture is light. | [Live run](results/claude/trial.json) |
| Tool clocked 90° off | First joint motion completes, the flag misses station A and Claude ends the inspection there. | [Live run](results/claude-shift/trial.json) |
| Narrow beam and 4.7° indexing error | Revised tab prevents the earlier false registration at A. Claude reports the inspection failure. | [Live run](results/claude-edge/trial.json) |
| Open A-web input at park | Park check fails and Claude issues zero motion requests. | [Live run](results/claude-wire/trial.json) |

In the first open-input run the model correctly left the arm parked but returned prose alongside its JSON. The report validator rejected it. The final trials used a provider-enforced response schema. The raw operation and observation checks also run independently of the model's report. [Earlier rejected report](results/first-wire-report.json)

Receipt replay verified that the model requested a fresh reading at park and after every completed move. Each delivered sample had a valid quality flag, an increasing sequence number in the same sensor epoch and the expected four channel values for the recorded pose. Controls that reuse a sequence number, request a cached reading or move before the parked reading fail replay. All 18 focused tests passed, as did the 544-test modular suite, 21 shared device/gateway/MCP checks and 41 selected adapter tests. [Focused tests](results/focused-tests.txt) · [Modular suite](results/modular-tests.txt) · [Generic conformance](results/generic-tests.txt) · [Adapter checks](results/adapter-tests.txt)

## First-article acceptance

1. Measure flange/key fit, screw engagement, true flag inertia, bore position and tab profile. Check the anchor, fastener preload, full angular sweep, tool retention, wiring clearance and yoke stiffness on the supported assembly.
2. Characterize the installed fiber spot, thresholds, hysteresis, crosstalk and input delay over working distance, ambient light, temperature and contamination. Repeat approach and return at both stations with an independent angular reference. Measure whether the required application accuracy fits the admitted angular interval.
3. Prove physical clock registration and the park check after each tool exchange. Measure broken, stale and high-resistance inputs on the assembled supervised circuit. The after-park open conductor now has a simulated and live-agent regression. The model's park check is an inspection procedure. Protective stops, power-loss response, real drive integration, life and rated load still require cell qualification.

From the modular simulation environment, use the existing workcell Python paths and a fresh output directory for each live trial. CAD scripts use CadQuery. The scene uses Blender 4.5.

```bash
python design.py /tmp/index-mesh
python fixture_cad.py /tmp/index-mesh
python transfer_cad.py
blender -b --python-exit-code 1 -P scene.py -- /tmp/index-mesh
python drawing.py
python beam_sweep.py
python verification.py
python trial.py /tmp/index-nominal --live
python trial.py /tmp/index-late-open --wire-opens-at B --slip-at-break --live
python trial.py /tmp/index-binary-control --binary --wire-opens-at B --slip-at-break --live
python trial.py /tmp/index-wrong-clock --misclock --live
python trial.py /tmp/index-edge --edge-error --live
python trial.py /tmp/index-open-wire --dark-wire --live
python -m pytest -q test_rigid_tool.py
```
