# Five-fork objective harness

Twenty continuous conductors connect the five Omron sensor breakouts on the fixed readhead to five individually unplugged JST PH housings in the OR1 enclosure. A single flat sleeve crosses from the stand to the right-hand hub. The seated workstation occupies **989.65 × 487.15 × 342.80 mm**. All six envelope faces coincide with those of the packaged donor. The native model and renders include the retained left loader, reader, stand lead and EXT lead. [Editable workstation](review/Harnessed-workstation.blend) · [Operator overview](review/operator-overview.png) · [Overhead plan](review/desk-plan.png) · [Lid-off service view](review/fork-harness-detail.png)

## Route and termination

| Carrier | Fixed readhead | Black wire | White wire |
|---|---|---|---|
| J1 | 4× code | E / GND | C / SIG1 |
| J2 | 10× code | E / GND | C / SIG2 |
| J3 | 40× code | E / GND | C / SIG3 |
| J4 | Angular registration | E / GND | C / SIG4 |
| J5 | Seated-depth follower | E / GND | C / SIG5 |

All five use pin 1 red on A (emitter anode), pin 2 blue on K (switched cathode), pin 3 black on E (phototransistor emitter) and pin 4 white on C (collector). The installed cable runs **256.17–290.24 mm** between jacket ends. Cut the twenty blanks on the schedule, **270–305 mm** each. Follow the molded circuit-1 mark to preserve emitter polarity. The same housing mates at all five channels, so identify both ends before soldering. [Pin-by-pin cut list](review/cut-list.csv) · [KiCad fork board](../objective-reader/endpoint/fork-board/EE-SX1320.kicad_pcb) · [Carrier shell interface](../objective-carrier/review/harness-interface.json)

1. Fit the revised rigid hanger and five breakouts. Each 1.0 mm FR4 board has four Ø0.34 mm finished through-holes on 0.78 mm pads. The holes are at board coordinates (±3.96, ±1.10) mm. Two Ø1.25 × 1.10 mm relief pockets under the J5 emitter joints clear the fixed seat. Fit and finish the printed pockets before installing that board. A nominal Ø0.28 mm stripped tip is modeled. Use a short wire sample to verify strand bundle, finished plating, wetting and solder fillet under magnification. [Revised hanger STL](print/sensor-hanger-with-loom-rest.stl)
2. Sleeve the free leads before crimping the plugs. Form the 131.06 mm finished sleeved segment to its curved centerline. Its flattened external section is 12.36 × 3.22 mm in CAD. Check the actual braid circumference and installed axial shrinkage, then trim the braid after fitting. Seat and lightly restrain it in the hanger trough. Keep the five short four-wire runs out of the rotating rim and sprung follower.
3. With the bracket and hub in their installed positions, form the five arches between the common sleeve and the case. Route the four conductors vertically at each west exit. From top down, the colors are red, blue, black and white. Put a soft grooved pad under each stack and one tie through its two shelf slots. The tie captures the jackets without flattening them. The five pin-1 entries lie at world X225, Z185 mm and Y −16, −4, 8, 20 and 32 mm. Terminal pitch is 2.00 mm. Crimp the fine-wire SPH-004T-P0.5S and latch in PHR-4. JST specifies AWG 32–28 and jacket Ø0.5–0.9 mm for this terminal. Pull-test representative crimps and ring out every pad to the PCB before powering the reader. [Soft pad STL, print five](print/soft-stack-rest-print-five.stl) · [JST PH series, p. 2](https://www.jst-mfg.com/product/pdf/eng/ePH.pdf)
4. For service, disconnect host USB, lift the case lid, release the selected tie and lift its loose pad out. Pull the housing **8 mm vertically** by its body. The free arch flattens during withdrawal. The other four plugs and the readhead tie stay seated. Release all five plugs before moving the hub relative to the stand. Refit the restraints and recheck channel identity after service. The print-trial solids are watertight and produced extrusion at every layer in PrusaSlicer 2.7.2 with a 0.25 mm nozzle and 0.10 mm layers. [Slice evidence](review/print.json)

## Measured margins and physical release

Reopening the saved native assembly yielded 20 clear PCB axes, 20 seated wire datums and zero unexpected harness-to-host triangle crossings. The native label camera had no new occluder among 3,690 eligible visible instances. The full-angle envelope covers 54 rotating parts. Insulated wires have **≥1.174 mm** rotor clearance and **≥1.479 mm** follower clearance. The installed wire path clears 187 registered slide/loader envelopes by **≥7.429 mm** including the stated 4 mm stage allowance. During individual withdrawal, 320 moving-wire poses sampled at 0.5 mm increments gave **≥1.947 mm** to fixed hardware. Nominal minimum wire-to-wire jacket gap is 0.177 mm seated and 0.166 mm across the service samples. The smallest modeled wire bend radius is 2.757 mm, and the withdrawal model conserves every conductor length within 0.000001 mm. [Native clearance evidence](review/fit.json) · [Wire routing and service samples](review/routing.json)

**J4 pin 3, the phase sensor’s black emitter return, controls mechanical qualification.** The complete proposed solder fillet has a **0.124 mm CAD lower bound** to the continuously swept rotor envelope. This figure has **zero allowance for actual solder shape, runout, bearing play, vibration or installation error**. The corresponding 1.174 mm wire result cannot qualify that joint.

A tighter full-turn check identifies the outer upper edge of the **4×, 10× and 40× lower steel cams** as the closest moving surface. The nominal CAD gap is **0.30428 mm** for all three. Raising the cams 0.20 mm toward the joint leaves **0.12082 mm**. Adding 0.14 mm of outward movement at the closest passage leaves **0.07510 mm**. These two imposed shifts illustrate the scale of the existing fork-slot and optical alignment allocations. Physical release depends on measuring the finished solder joint and loaded cam travel. [Per-cam lower and upper bounds, joint dimensions and source digest](review/cam-joint-clearance.json) · [Reproducible Blender check](cam_joint_check.py)

- With drive power isolated and the readhead fully assembled, identify J4.3 with a continuity probe. Image its fillet and stripped end under a calibrated microscope, referenced to the fixed bracket. Include neighbouring pads so protruding strands or solder spikes are visible. Fit the fully populated turret and leads, including their installed tie loads.
- Index the turret manually through 360° in both directions. Measure radial and axial runout at the swept radius with a dial indicator. Observe the gap optically against a calibrated scale at the closest angles. Check stationary gaps with removable non-marring feelers where accessible, then withdraw the feeler before turning. Repeat after reseating the bracket and at the allowed cable deflections. Record minimum observed separation, uncertainty and additional play/deflection outside the measurement. Require a positive residual plus the commissioning team’s declared wear and operational margin before powered indexing. A rub or an unseen critical face leaves this build unqualified.
- If clearance fails, study a **new fixed-board tail that relocates the J4 through-hole land pair and both complete fillets at least 1 mm radially outward**. Keep the Omron footprint, beam and vane registration fixed. Recheck the full footprint, copper clearances and hole routing, full-angle swept mesh, optical capture and the witness after that revision. Maintain the complete specified solder joint throughout that study.

The model holds the installed wire shape between two fixed restraints. First-article checks also need actual inter-unit spacing, sag, spring force, jacket compression, chafe, crimp retention, flex life and access to the service plugs. The 0.5 mm service samples describe a feasible kinematic path. Verify the physical loop follows it under gravity and under the operator’s hand. [Carrier and USB evidence](../objective-carrier/review/fit.json) · [Objective reader seat qualification](../objective-reader/README.md)

## Loaded electrical model

The 30 AWG wire is specified at 331 Ω/km, giving about 0.101 Ω for the longest 305 mm blank. The ngspice study includes 1.5–2.0 Ω series per tested wire. An enclosing-cylinder screening calculation with assumed dielectric constant 4, copper diameter ≤0.31 mm and jacket diameter ≥0.75 mm gives 252 pF/m. The planning model uses 300 pF/m and adds 30 pF at the endpoints. This gives **122, 119, 115, 113 and 119 pF** for J1–J5. It additionally puts a full equal capacitance between each collector and a neighbouring switched cathode. The original adverse 300 pF shunt cases also remain. The dielectric and assembled bundle capacitance require measurement.

Seventy seven-phase captures exercised **2,940 retained ADC conversions** through the actual endpoint timing and optical decoder. Cases cover all 32 target words, rail variation, sampling-charge effects, coupled transitions and wiring faults. The nominal routed reference reproduced the bare reference's retained integer ADC codes. A whole-channel interchange can still decode a valid word, which is why physical ring-out and objective enrollment matter. Measure signal-to-return and switched-neighbour capacitance, then sample the completed unit under the full operating loads and measure margin to the actual light/dark thresholds. [Loaded electrical trials](review/electrical.json) · [OR1 circuit and sampling model](../../electronics/objective-reader/signal_check.py)

## Purchasing quantities

| Item | Qty used on this workstation | Small purchase unit / reference |
|---|---:|---|
| Adafruit 30 AWG silicone wire, nominal Ø0.8 mm | 5.725 m in 20 blanks | Four 2 m packs, one per color, at ₹71.33 each from DigiKey India, ₹285.32 total. There is 2.275 m remaining before test cuts. [India listing](https://www.digikey.in/en/products/detail/adafruit-industries-llc/2002/6827149) · [Red 2001](https://www.adafruit.com/product/2001) · [Blue 2002](https://www.adafruit.com/product/2002) · [Black 2003](https://www.adafruit.com/product/2003) · [White 2006](https://www.adafruit.com/product/2006) |
| Expandable 8 mm braid | 131.06 mm assembled centerline, fit before trimming | One 2 m sleeve listed at ₹64.90. [RoboticsDNA sleeve](https://roboticsdna.in/product/nylon-8mm-expandable-braided-sleeve-for-wire-protection-2m-length/) |
| 100 × 2.5 mm nylon ties | One head, five branch restraints, one additional carrier USB tie | One shared 100-piece pack listed at ₹49. Verify lock head and band thickness and orient heads away from neighbouring wires. [Electronic Spices ties](https://electronicspices.com/product/2-5mm-x-100mm-black-color-multi-purpose-self-locking-nylon-66-industrial-grade-cable-tie-pack-of-100pcs) |
| Connector set already budgeted on OR1 | 5 × PHR-4, 20 × SPH-004T-P0.5S, 5 × B4B-PH headers | Charge the matched housings, terminals and populated headers once across the carrier and harness. |
| Printed/hardware additions | 1 revised stationary hanger, 5 soft rests | Added rigid geometry is about 460 mm³ relative to the former hanger. The five soft inserts total 69.4 mm³. The harness adds no metal fastening hardware. |

The wire, braid and shared ties cost **₹399.22** as purchased before delivery. The complete wiring and case study adds the USB data lead and fastener packs, taking purchased parts to ₹581.21. The priced local and service-print alternatives, shipping thresholds and prior allowances are reconciled separately. [Finished wiring and case cost](../objective-reader/COST.md#finished-objective-reader-wiring-and-case) The carrier base and lid already consume 94.50 g PETG including support. Its shared M3×12, four M2.5×12 board screws and nuts, two M2.5×10 lid screws and nuts, USB cable, PCB and case come from the carrier budget. [INR budget](../../electronics/TriAct-build-cost-INR.xlsx) · [Carrier mechanical release](../objective-carrier)

## Reproduce

From the repository root, use Blender 4.5.16 LTS, Python 3 with NumPy and SciPy, ngspice and PrusaSlicer 2.7.2. The saved donor SHA-256 is `72b59037e56c249e45036f21531233f0af09d1bfa57b885cdb2e2aa42cab1ff8`. The integrated native SHA-256 is `11814f07a89de44dbbd4fd1b83399a2f081616a582be2782afd5d526f8ce0b98`.

```sh
H=triAct/design/objective-harness
D=triAct/design/objective-carrier/review/Objective-carrier-workstation.blend
B="$H/review/Harnessed-workstation.blend"
blender -b --python-exit-code 1 -P "$H/build.py" -- --source "$D"
blender -b "$B" --python-exit-code 1 -P "$H/check.py"
python3 "$H/routing.py"
python3 "$H/electrical.py" --ngspice ngspice
blender -b "$B" --python-exit-code 1 -P "$H/print_parts.py"
python3 "$H/slice.py" --slicer prusa-slicer
blender -b "$B" --python-exit-code 1 -P "$H/render.py"
```
