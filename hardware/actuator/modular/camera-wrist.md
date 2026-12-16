# Through-cabled microscope camera wrist

One TA90-A joint and two identical straight links give a camera 130° of modeled roll travel. A single Ethernet camera cable passes through the central bore. The drive and its radial motor leads stay on the fixed side. Clock the modules using the normal four positions, register optical zero, and close the two end clamps with the cable relaxed. [Layout](layouts/camera-wrist.json) · [Installation section](generated/camera-wrist/installation-section.pdf) · [STEP assembly](generated/camera-wrist/camera-wrist.step) · [Editable Blender assembly](generated/camera-wrist/TriAct-camera-wrist.blend) · [Installation BOM](camera-wrist-bom.csv)

## Arrangement and assembly

The base and camera carrier are terminal fittings. The base has a common TA90-A output and four M6 tapped support holes at Ø116 mm. Mount it over an open passage with access for the fixed clamp and the cable tail. The carrier uses the normal TA90-A input, four M4 accessory taps at Ø54 mm and two M3 saddle taps. Each end uses the same saddle, cap and split liner. The model shows the unloaded 1 mm split and nominal Ø7.5 mm liner ID. Set liner size and closure using the measured jacket diameter and a pullout test. The candidate assembly uses 6061-T6 machined fittings. The modeled terminal carrier and clamp weigh 202 g before screws, and their four screw envelopes add about 6 g. The 500 g terminal load at a 70 mm offset includes these components, camera, lens, bracket, tail and fasteners. Weigh the finished assembly and measure its center of mass. Mount the camera coaxial to the microscope image path. Its optical adapter depends on the actual instrument. [Individual STEP parts](generated/camera-wrist/) · [Primitive BOM](bom.csv)

The STEP file includes 33 solids with contact at the intended surfaces. The camera jacket has 5.25 mm minimum clearance to the neutral coaxial metal passage. A 6 mm lateral displacement makes the jacket intersect the joint by 388 mm³. These values measure CAD geometry. The tool-side clamp and flange in the Blender assembly follow the rotary axis. The fixed clamp stays on the base. The three clock markers show the assumed distribution of twist. Reopening the scene checked both travel endpoints, the leased arrival pose and the neutral bounds against STEP. [Solid readback](generated/camera-wrist/cad-readback.json) · [Blender readback](generated/camera-wrist/blender-readback.json)

## Cable limits and the elbow

The selected igus CFROBOT8.PLUS.045 has a maximum 7.5 mm jacket diameter. Its November 2026 sheet gives minimum bend radii of 5 diameters fixed and 10 diameters flexing/twisted. For the −15 to +60 °C range we used the supplier's 180°/m torsion case and a 60°/s² normal acceleration limit. These catalog conditions are inputs to this design. The installed clamp, temperature range and cycling have to be qualified together. [Manufacturer data sheet, pp. 2, 4 and 6](https://www.mouser.lt/datasheet/3/6018/1/EU_Data_sheet_chainflex_CFROBOT8.PLUS.pdf) · [Manufacturer cable family](https://www.igus.com/cables/news/cfrobot8-plus-with-360-degree-torsion)

The 420 mm stack has its clamp outer faces at Z −26 and +446 mm. The model credits 380 mm of torsion length by excluding 20 mm from each end of the module span. A 3° installation-zero allowance remains in every size. The design assumes the lead can distribute twist along the credited span without rubbing, intermediate clamps or snagging. A one-metre catalog test cannot establish fatigue life at 380 mm. Inspect witness marks at neutral and both stops, measure twist distribution, and log link errors during flex testing.

| Stack | Credited length | Cable travel from neutral | Motion exercised under 10 N transverse load |
|---|---:|---:|---|
| Joint | 120 mm | ±18.6° | Both limits and return |
| Joint + link | 250 mm | ±42.0° | Both limits and return |
| Joint + two links | 380 mm | ±65.4° | Both mechanical study limits at ±65° and return |

The optional `--axial-camera-cable` setting constrains the algebraic rotation of the two ends, speed and acceleration while HMS evaluates the entire motion before publishing a pose. Under this profile the damping acts on measured velocity as a move settles. The original bare-arm servo rejected the exact 65° target because its trajectory crossed the travel limit. The full wrist reached 64.9999° in the loaded run. The study also checked a counter-rotating coaxial pair and all 64 clock settings of the three-module wrist. In a modeled power cut from +64° at 15°/s, the simulated joint reached +65.10° and exceeded the cable's normal acceleration criterion. This is an open physical stop and cable-survival test. [Trajectory samples and fault results](generated/camera-wrist/trajectories.json)

The six-axis arm still needs an external dress pack or a different verified route. In the stock cross-drilled elbow, a centered circular fillet at the fixed 37.5 mm bend radius interferes with 295 mm³ of metal. At the moving 75 mm radius, interference reaches 1,722 mm³. A 10 mm radius clears the solid but is below the cable specification. HMS rejects an elbow-containing layout at startup when the axial installation is requested. This assessment only covers the specified camera lead. The other motors' power, brake and feedback looms require their own routing, shielding and strain relief. [Elbow sweep and tooling generator](camera_wrist_cad.py)

To check representative stops, the simulator also interrupted 403 sampled position/velocity pairs from commanded motion with the holding brake available and the same 403 with it disabled. No sample exceeded 65.4° cable twist in the first 0.8 s. Braked peak deceleration reached 2,574°/s². With the brake disabled the joint reached 65.063°, beyond the commanded range. Peak acceleration during ordinary intact trajectories was 31.83°/s². The stop response depends on modeled brake timing, friction and compliant numerical joint limits. These results leave emergency-stop durability, final stopping distance and the allowable physical speed open. [Stop conditions and numerical maxima](generated/camera-wrist/trajectories.json)

## Camera alignment through HMS

The simulated camera wrist, the microscope spindles and the recorded-bead camera were discovered through one HMS gateway. Actual leased wrist position determines the sampling angle in the recorded Liu optical volume. The camera mount starts at an angle hidden from the agent. Claude commands a known X-stage displacement, measures the bead displacement in two camera bursts, indexes the wrist, then repeats the measurement to verify the result. Wrist and spindle moves have separate receipts. The image renderer uses settled wrist readback. Moving-wrist exposures, physical Ethernet, optical vignetting, mounting runout and live camera electronics remain outside this test.

| Hidden mount angle | Leased wrist readback | Optical residual from two fresh bursts | Frames replayed |
|---:|---:|---:|---:|
| +27° | −27.400° | +0.334° | 8 |
| −32° | +32.000° | −0.005° | 14 |
| +52° | −52.200° | +0.168° | 12 |

All three live runs used the same instructions. An independent SciPy reconstruction checked the 34 native 12-bit images from the source stack, exposure-time dial positions and wrist angle. The maximum frame RMS difference was 0.784 DN. An earlier +27° run aligned the mechanism but cited a frame from before indexing. The grader rejected it. Submitting a stale pair can now reopen the two fixed X stations and the camera for evidence while keeping the wrist locked. Repeating the +52° task with one link removed caused a cable-limit refusal with no change to the wrist readback. [+27°](workcell/results/camera-roll/claude-verified-positive/replay.json) · [−32°](workcell/results/camera-roll/claude-verified-negative/replay.json) · [+52°](workcell/results/camera-roll/claude-large-offset/replay.json) · [Incorrect citation](workcell/results/camera-roll/claude-positive/replay.json) · [Shortened stack](workcell/results/camera-roll/one-link-control/roll.json)

With one link, the scripted controller also completed a −32° offset calibration with a measured 0.003° optical residual. That arrangement supports the smaller move and refused the +52° case at its ±42° limit. [One-link accepted trial](workcell/results/camera-roll/one-link-reachable/replay.json) · [One-link refusal evidence](workcell/results/camera-roll/one-link-control/replay.json)

## Reproduction

Run the following from the repository root. The CAD script uses CadQuery and OpenCASCADE. The optics trial uses the existing native IgH build and microscope Python environment. The Blender scene starts at the measured angle of the archived +52° trial. [Fieldbus environment](workcell/fieldbus/README.md)

```sh
m=hardware/actuator/modular
python "$m/camera_wrist_cad.py" --meshes /tmp/hms-wrist-meshes
python "$m/camera_wrist_drawing.py"
blender -b --factory-startup --python-exit-code 1 --python "$m/camera_wrist_blender.py" -- /tmp/hms-wrist-meshes
blender -b "$m/generated/camera-wrist/TriAct-camera-wrist.blend" --python-exit-code 1 --python "$m/camera_wrist_blender.py" -- verify
python "$m/camera_wrist_trial.py"
python "$m/device.py" "$m/layouts/camera-wrist.json" --axial-camera-cable --listen unix:/tmp/camera-wrist.sock
```

For a self-contained optical trial, run the last pair of commands below in the workcell environment. The trial starts its own gateway, leases, native bus fixture and wrist device. Use a fresh directory for each run. The scripted reference runs with `--agent reference`.

```sh
w=hardware/actuator/modular/workcell
unshare -Ur -i "$(command -v python)" "$w/camera_roll.py" --agent claude --offset-deg 52 --out /tmp/hms-wrist-inspection
python "$w/camera_roll.py" --out /tmp/hms-wrist-inspection --replay
```
