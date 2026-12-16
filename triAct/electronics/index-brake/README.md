# Loader index brake optical reader

Build one two-sided, 18.0 × 28.6 × 1.0 mm, two-layer FR-4 assembly for the fixed brake head. The two downward-facing Omron EE-SX1320 photointerrupters sit at the existing LOCK and FREE witness locations. A dual Schmitt inverter on the top sends two separately wired active-high indications to the loader. The 12 V release coil remains on the independent gated J15 path. [Fabrication, drill and placement](fab/gerbers-drill.zip) · [BOM](bom.csv) · [Schematic](review/schematic.pdf) · [Two-face assembly drawing](review/assembly.svg) · [Board layers](review/board-layers.pdf) · [Installed mechanism](../../design/index-brake/README.md)

## Assembly and wiring

Use 1 mm finished stock, plated through signal holes, separate nonplated 2.30 mm mounting holes and paste on both faces. The absolute KiCad XY uses its upper-left corner (100,100) mm. Place bottom Q1/Q2 respectively at board-local (8.0,21.9) and (8.0,6.7) mm, using the bottom-side land pattern and pin-1 marker. The sensor's A/K/E/C map to pads 1/2/3/4. Place the six 1% resistors, 100 nF X7R and SN74LVC2G14DBVR on top. Check actual package polarity using the manufacturer's **bottom view**, inspect fork seating and optical slot access, then measure output at both ends of stroke before installing a load. [Native terminal map](connections.csv) · [Omron drawing and terminal diagram, p. 3](https://omronfs.omron.com/en_US/ecb/products/pdf/en-ee_sx1320.pdf)

| Head land | Loader | Function |
|---|---|---|
| J1.1 | J6.1 | V3 from the loader Pico regulator on protected EXT housekeeping input |
| J1.2 | J6.2 | HRET, shared sensor return |
| J1.3 | J6.8 | Z_LOCK to TCA9535 U5.9, RN6 10 kΩ to HRET |
| J1.4 | J7.7 | Z_FREE to TCA9535 U5.17, RN8 10 kΩ to HRET |

Solder four individually identified 28–30 AWG conductors through the 0.60 mm plated holes on 1.75 mm pitch. Trim underside protrusion to at most 0.60 mm and anchor insulation to the fitted cable clamp. Check actual insulation, solder fillet, tug retention, radius to the clamp, strain through full cassette travel, proximity to J15 coil wiring and the complete returned signal levels. The PCB receives the shared loader V3 rail. A branch-short can affect other housekeeping circuits. Use an inert load and external support for initial checks. [Host carrier and field wiring](../../loader/electronics/README.md)

## Fit and endpoint optical evidence

Both bottom fork centres coincide with the original holes and brake rack in the installed Blender assembly. Housing tips are at z 87.25 mm. The vendor drawing places the optical centre 1.00 mm from the tip, at z 88.25 mm. The earlier mechanical 35-ray study sampled 0.55 mm higher. The revised model casts 600 rays across the actual 0.30 × 1.00 mm detector aperture at five dog strokes. At nominal applied and released endpoints the intended window transmits 95% of the sampled rays. With X centre challenged ±0.20 mm and Z ±0.40 mm the intended endpoint spans 55–100% and the opposite endpoint stays dark. Midstroke 1.10 mm blocks both channels. At 0.40 mm the applied-channel opening spans 0–100% and at 1.80 mm the free channel spans 0–26.7%. Current from a cropped aperture depends on the actual lens and light distribution. Measure switch points in both directions and establish their mechanical overlap/release margins with the real vane. [Fit and ray results](review/fit.json) · [Omron package drawing](https://omronfs.omron.com/en_US/ecb/products/pdf/en-ee_sx1320.pdf)

Swept solid screening covers the modeled index carriage from −15.0 to +22.62 mm and dog from 0 to +2.45 mm against 82 nearby instances. The tightest clearance for the protected solder-tail envelope is 0.85 mm to the folded foot. The closest conservative top-side component separation is 1.00 mm. A 2.1 mm radius screw tool has at least 4.79 mm remaining radial clearance to new top-side parts. Confirm actual assembled dimensions and cable dressing on the installed stand. [Coordinate and envelope replay](fit.py)

## Circuit and fault checks

At a nominal 3.30 V supply and assumed 1.10 V forward drop, each 330 Ω LED branch takes 6.67 mA. A shorted emitter branch takes up to 10.56 mA in the 3.45 V, −1% resistor check. Each collector has its own 68 kΩ pull-up. Each inverter drives its own 1 kΩ series resistor and original 10 kΩ receiver pull-down. Within the 3.00–3.45 V screening interval and ±5 µA input leakage, the acceptance target at each collector is ≤0.40 V clear and ≥2.40 V blocked. This requires at least 50.31 µA of clear-channel sink at 0.40 V, and at most 3.74 µA total external sink in the blocked state. Scope the collectors and loader pins while running the coil and Z drive, with the longest fitted harness, minimum and maximum rail, temperature, contamination and ambient light. Measure actual Schmitt thresholds and edge chatter, and reserve 0.20 V for coupled disturbance. TI lists a hysteretic threshold range at 3.0 V. Omron lists 150–1500 µA light current at 5 mA and 5 V across the transistor; its saturation guarantee uses different conditions. Neither establishes assembled endpoint current. [TI SN74LVC2G14 electrical characteristics](https://www.ti.com/lit/ds/symlink/sn74lvc2g14.pdf) · [Omron electrical characteristics](https://omronfs.omron.com/en_US/ecb/products/pdf/en-ee_sx1320.pdf) · [TI TCA9535 receiver](https://www.ti.com/lit/ds/symlink/tca9535.pdf)

| Exercised condition | Predicted receiver behavior |
|---|---|
| Applied, transit, released, transit, applied | 10 → 00 → 01 → 00 → 10 |
| Open applied emitter/detector or insufficient released light | Affected true endpoint fails to assert |
| Both output leads unplugged | Both receiver pull-downs read zero |
| Both beams clear | Contradictory 11 |
| 3.0 V supply and larger input/cable capacitance | Five settled states retained in the modeled sequence |
| Applied collector short to HRET | Can falsely report 10 in transit and 11 when released |

The netlist sets illustrative 90 µA light current, nominal 1.0/1.9 V switching points and lumped cable/receiver impedances. The measurements are ngspice results. A stuck output, stray light or mechanical break can imitate one valid endpoint. The existing firmware requires free and unlocked before stepping, removes step pulses at the target, re-applies the brake while holding torque, and requires stable exclusive lock before disabling the motor. Physical optical edges, holding strength, failed-spring behavior, coil actuation time, temperature, power loss and catch capacity require separate loaded tests. [Signal cases](review/signal.json) · [Loader index logic and tests](../../loader/test_index_gpio.c) · [Mechanical commissioning](../../design/index-brake/README.md)

## Reproduce

Run from this directory with KiCad 9 and matching pcbnew Python, NumPy with ngspice 42, and Blender 4.5 LTS. The verifier checks the saved KiCad projects, all 32 terminals, two-sided positions, loader schematic-to-pin mapping and copper routes. Export also regenerates the PDFs and plot ZIP.

```sh
python3 verify.py
python3 signal_check.py --ngspice ngspice
blender -b ../../design/index-brake/review/Index-brake.blend -P fit.py
make -C ../../loader build/index-gpio-test
../../loader/build/index-gpio-test
```

The cost workbook already includes two brake sensors, conditioning components, loom and installation in its loader allowances. This separate 1.0 mm PCB needs an actual panel quote. Ask for the small board together with the five 1.0 mm OR1 heads and price separate design, double-sided assembly and stencil charges. If separately billed, ₹550–1,600 is a planning comparison to the existing small prototype panel allowance; an actual minimum can exceed it. [Existing workbook](../TriAct-build-cost-INR.xlsx)
