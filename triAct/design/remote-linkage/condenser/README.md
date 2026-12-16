# Condenser reaction mount on the existing focus yoke

This AX09 fixture lets the common coarse-focus cup rotate beside the condenser-height pod. A short fork bolts through the condenser cartridge jacket into a curved internal nutplate. Its existing M4 screw clamps the fork to a tapped bridge. The bridge and a lower keeper grip the left jaw of the existing focus-reference yoke, whose four pads and two cross-bolts carry the reaction to the fixed gearbox. All nine pod transforms and the original coarse, fine and small receivers are retained. The standalone fit uses the Low-play workstation donor. The operative dimensions describe that design fixture. [Donor](../../service-fit/workstation/review/Low-play-workstation.blend) · [Existing yoke and gearbox registration](../../focus-reference/README.md)

## Fabrication and assembly

All dimensions are millimetres. Four separate closed STEP solids and their STL counterparts are supplied. Mill the bridge and fork from 6061-T6, the keeper and nutplate from steel. The STL meshes are fit gauges. Finish and gauge the threaded holes from the callouts below. CAD thread envelopes show the major diameter with working clearance. Using the CAD-envelope diameter as the tap drill would remove the thread.

| Part and registration | Finished features |
|---|---|
| [Short fork](cad/short-fork.step), in pod coordinates | The feet span X −8.7 to +8.7. M4 clamp centre (0, −31), 15 closer to the spindle than the original. The 7.60-wide guide slot opens toward the pod. Ø2.24 through holes on 13.30 centres at X ±6.65 and Z24.00 accept two M2×8 socket screws. The flat head seats are at Y−28, curved mounting land R26.00. |
| [Saddle nutplate](cad/nutplate.step), in pod coordinates | M2×0.4-6H through on the same axes. Stock face R23.80 seats inside the jacket after preload. Ensure the plate cannot touch the installed motor, circuitry or wiring at the final measured torque. |
| [Upper bridge](cad/upper-bridge.step), in workstation coordinates | M4×0.7-6H through at the 31 mm reaction radius. Two vertical Ø3.40 holes for M3×16 screws centre at world X−44.90 and Y10.00 / 22.00. Upper jaw bears at Z68.0. Machined shoe locators have 16.90 clear width around the existing 16.50 pad. |
| [Lower keeper](cad/lower-keeper.step), in workstation coordinates | M3×0.5-6H through on 12 mm centres. The jaw bears at Z60.0. The return catches the inner yoke edge around Y8.5…17.0. Deck, heel and return are one part. |
| Existing factory drive and printed retrofit shell | Copy the jacket for this AX09 station. Fixture-drill two Ø2.24 holes along pod +Y at X ±6.65, Z24.00. Remove swarf before reinstalling the internal controller. All other jacket apertures are inherited. |

Use ±0.10 for external machined profiles, ±0.05 for hole positions and mating surfaces as first-article targets. Break exposed edges 0.15–0.25. Retain flat bearing lands at the toe, nutplate and jaws. Nominal 3 mm and 2 mm head sizes, the original M4 head and the relieved screw paths are in the native audit. Fit the actual socket and driver before applying preload. [Holo-Krome socket head dimensional standard](https://www.fastenal.com/content/product_specifications/HK.M.SHCS.4762.12.9.BO.01.pdf)

1. Isolate power, disconnect the AX09 lead, detach the original condenser pod, and remove its long stay and the old unbolted support. Measure the actual yoke-jaw width, height, flat pad station, positive shoulder engagement and surface condition. The design jaw is 5.5 × 8 mm here.
2. With the pod open, position the curved nutplate inside the machined jacket and attach the external saddle fork using the two M2×8 fasteners. Check that both heads seat and the plate takes up its nominal radial clearance. Reinstall the original small receiver and electronics.
3. Place the upper bridge on the left yoke jaw and the keeper below. Two M3×16 screws secure the clamp. Measure holding force against the observed side load, safe tightening torque, yoke creep, brake switch registration and homing repeatability. The physical setup must retain the yoke's original function.
4. Seat the original M4 screw, cap, washer, guide and rubber shoe over the new tapped bridge. Check the complete coarse-cup revolution, focus travel, manual release, lead removal and pod withdrawal on the measured stand. Record clearance with loaded runout and assembled tolerances. For a given torque, reducing the arm from 46 to 31 mm increases the tangential reaction by 46/31 = **1.48×**. Material strength, instrument holding torque, fatigue, clamp preload, slip and thermal response need testing before powered use.

## Reopened native results

The positive control reproduced the coarse cup crossing its original washer. The revised washer clears by **at least 6.738 mm** for a full revolution, including the cuff, keeper and seating mark. The enclosing rotating cylinder has radius 31.6578 and world X limits −83.10…−48.30. The smallest conservative separation from any altered installed component is **2.847 mm** at the short fork. Each stationary native facet was compared with the finite cylinder using its full projection and axial limits. The condenser cup also clears the modified components through its own 360° rotation by at least **8.922 mm**. [Scoped mounted scene](review/Condenser-workstation.blend) · [Machine-readable results](review/clearance.json)

The stage plate and saddle have **1.153 mm** vertical separation above the highest altered part even with a −6.5 mm focus offset, independently of XY translation. The complete selected saddle and reference meshes clear the altered fixture throughout the continuous −6.5…+2.5 mm stress sweep. Four neighboring condenser optics/carrier meshes clear the fixture through their simulated −2…+2 mm height range. Actual as-built stage travel and sag set the permissible installed margin.

With the AX09 plug disconnected and its M4 screw and loose washer removed, the pod withdraws **18 mm axially**. Swept facets of its installed components show zero exterior intersections. The moving stay and the coarse cup retain a **2.023 mm** radial margin for any combination of coarse phase and withdrawal. The 25 mm straight Ø4 M4 driver, 14 mm cap draw, two 20 mm M3 driver approaches and two 15 mm M2 driver approaches clear their surroundings. These dimensions describe tool shafts and straight removal up to disengagement. Hand size, cable handling and subsequent carry-out require a physical trial.

The AX09 height animation uses the actual matched motor pinion, 45T wheel, spindle, handwheel, encoder, small cup, factory grip and factory pinion shaft. The neutral frame registers to the original stand location. A simulated AX09 pulse produces +0.85° at the output and +0.01 mm of height on the commissioned virtual profile. The 17T motor turns in the opposite direction at 45/17 times the output angle. Six readbacks through ±200 pulses (±170°) agree with the expected evaluated vertices within 0.000016 mm. The fixture records 53 output mesh instances, three motor-side mesh instances, two factory drive elements and 2,653 stationary instances. Physical rack pitch, sensed travel, slip and backlash need independent measurement. [Vertex readback](review/rotation.json)

The modeled M4 insertion is 4.80 mm, with 4.10 mm credited after a one-pitch entry/tip allowance. Both M2 screws span at least 2.287 mm of full-width threaded stock, and each M3 spans 4.00 mm. Drill and gauge each actual thread, set preload, and proof-load the completed reaction path in both directions. [Geometry and screw measurements](review/clearance.json)

## First-build India allowance

| Increment for one condenser station | Low | High |
|---|---:|---:|
| Shop programming, setup and fixtures | 0.8 h | 1.8 h |
| Saddle fork and tapped nutplate | 0.6 h | 1.2 h |
| Bridge and lower keeper | 0.7 h | 1.6 h |
| Jacket drill, threads, deburr and gauge | 0.4 h | 0.9 h |
| **2.5–5.5 shop hours, at ₹1,080/₹1,500 per hour** | **₹2,700** | **₹8,250** |
| Small aluminium/steel cutoffs | ₹180 | ₹450 |
| Two M2×8 and two M3×16 screws | ₹30 | ₹100 |
| **Hardware and machining** | **₹2,910** | **₹8,800** |
| Extra fitting, 0.3 h at ₹500 / 0.8 h at ₹1,000 | ₹150 | ₹800 |
| **One installed condenser variant** | **₹3,060** | **₹9,600** |

The estimate counts incremental tasks on one existing cartridge. The common cup, retained M4 hardware, drive and yoke are already paid. The budget combines the superseded long stay, captive nut and receiver with other generic parts, so this conservative first-build increment assigns zero separate rupee credit for them. A shop quote can replace the whole increment. Programming, stock and fitting hours are assumptions. Extra tax, freight, supplier minima, instrument measurement and independent qualification need local figures. [NITK industry milling and drilling](https://crf.nitk.ac.in/Micromachining.html) · [IIT (ISM) industry workshop charges](https://www.iitism.ac.in/storage/Offficeorders/officeorder67d01b34d10b11741691700.pdf) · [Existing build and labour basis](../../../electronics/README.md)

## Reproducing the installed audit

Run from the repository root with Blender 4.5 LTS. The correction itself only needs the supplied meshes and Blender. Regenerating the parametric fabrication solids requires CadQuery.

```sh
d=triAct/design/remote-linkage/condenser
python "$d/solids.py"
blender -b triAct/design/service-fit/workstation/review/Low-play-workstation.blend --python-exit-code 1 -P "$d/apply.py" -- /tmp/condenser-workstation.blend
blender -b /tmp/condenser-workstation.blend --python-exit-code 1 -P "$d/check.py" -- /tmp/condenser-clearance.json
```

Run `rotation_check.py` in Blender on the saved scene to reproduce the six shaft trials. The callable `apply.pose(angle_deg)` sets the AX09 spindle. The callable `apply.apply()` operates on the open Blender file. It returns the condenser-specific instanced collection. The fourth enclosure group is copied for the modified shell and stay, while its unchanged objects and its original small cup are linked. The other eight installations use the original shared groups. The new bridge is a stationary exterior collection. Independent optical, cable or iris studies can coexist.
