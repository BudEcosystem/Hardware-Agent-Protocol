# Rev C rotary pod with current-free phase preparation

Rev C lets the STM32 restore the DRV8428 electrical phase before the bridge energizes a winding. All nine rotary cartridges can use the same board. The DRV8428 resumes at 45° electrical after sleep or loss of logic power. Asking for one more microstep after every wake on the original board could repeatedly return the rotor toward that starting phase. The new circuit can keep both bridges off while STEP advances the indexer. The driver still uses the separate nSLEEP supervisor and upstream switched motor supply. [TI DRV8428, pp. 15 and 24–26](https://www.ti.com/lit/ds/symlink/drv8428.pdf#page=15) · [Compatible STM32 target](../../firmware/stm32/README.md)

| Physical connection | Behavior |
|---|---|
| U1.1, PB9 to RTN | Read at startup with an internal pull-up. A high reading rejects the old or open-strapped board before arming. A short to RTN can imitate this passive board identity. Check the actual enable and feedback transitions as well. |
| U1.17, PB2 through 150 kΩ R17 to U4.15 EN/nFAULT | Push-pull high requests winding drive. With PB2 low or high impedance, 330 kΩ R18 pulls EN toward RTN. C11 is 47 pF. In the original circuit the resistor sourced EN from DVDD. The new signal crosses the local logic/motor power domains through 150 kΩ with a common isolated tile return. |
| U4.15 through Q3 to U1.12, PA5 | PB2 low gives high FAULT_H. While enable is requested, a healthy EN yields low FAULT_H. The driver's internal fault sink pulls EN low and Q3 releases PA5 high. The MCU deliberately imposed off state masks an internal EN fault during preload. Require the subsequent positive transition after requesting current. |
| U1.15 PB0 through Q2/Q1 and U5.1 to U4.16 nSLEEP | The existing hardware inhibit operates independently of PB2. The MCU permit and the switched rail above the supervisor threshold must both be present for the translator to wake. Hardware removal of VM remains available upstream. |
| U1.13 PA6 and U1.14 PA7 | The original open-drain buffer drives STEP/DIR in the motor domain. After the 30 ms wake, clock 0–31 forward microsteps while EN is low and confirm PA5 remains high. Wait for the last dry STEP to finish. Assert PB2, allow the configured 2 ms, require PA5 low and supervise it during movement. |

The firmware can restore an already established electrical reference. Any shaft rotation while the motor is off, manual clutch release, mechanical slip or loss of trustworthy boot/reference data requires an independent position check. The optical encoder sees the spindle upstream of the cuff. The pod cannot recover the position of a loose knob by counting dry STEP edges. [MCU package and I/O characteristics, pp. 31–37 and 71–74](https://www.st.com/resource/en/datasheet/stm32g031k8.pdf) · [Mechanical load limits](../../design/drive-load/README.md)

## Electrical evidence

Four ngspice transient cases screened the actual resistor values, capacitance, MCU output release, fault-current path and independent sleep gate. The model uses 3.0–3.6 V logic, ±1% on the enable divider, 48–120 pF total EN capacitance, 1.6–2.4 MΩ driver bias and 12–24 kΩ fault resistance around TI's typical 16 kΩ. The 120 pF drain-node allocation includes C11, gate/input parasitics and layout. Q3 uses a low-current MOSFET approximation matched to an assumed 0.85–1.50 V threshold at 1 mA. The pull-up is 10 kΩ. Reset includes an imposed PB2 leakage case of +1 µA. TI specifies a typical enable delay around 100 µs and recommends an external RC below 20 µs. The largest modeled R17 × total capacitance is 18.18 µs. [Circuit input](preload.cir) · [Transient output and test conditions](review/enable-spice.json) · [TI shared control/fault terminal](https://www.ti.com/lit/ds/symlink/drv8428.pdf#page=24) · [onsemi BSS138LT1G, p. 2](https://www.onsemi.com/download/data-sheet/pdf/bss138lt1-d.pdf#page=2)

| Observation | Modeled result |
|---|---|
| Reset with PB2 high impedance | EN ≤0.293 V in the tested cases |
| Phase preparation with VM at 12 V | nSLEEP 3.20 V, EN low and PA5 high |
| Healthy bridge request | EN 1.925–2.388 V, PA5 ≤0.010 V |
| Active fault while PB2 remains high | EN 0.237–0.468 V, PA5 follows 3.0–3.6 V |
| Rising EN to 1.8 V, then separate command-off transition to 0.6 V | 8.73–33.30 µs for enable, 6.36–16.10 µs for command-off |
| PB2 disconnect while high | ≤63.1 µs to 0.6 V in the four tested cases |
| Forced PB2 high with ARM withdrawn, or VM below the supervisor threshold | nSLEEP remains low |

The model treats the supervisor release delay as a nominal input and uses TI's typical internal fault circuit with sensitivity cases. It does not emulate the current regulator, transistor junction temperature, rail transients or rotor. No production threshold or guaranteed maximum bridge turn-on delay for this exact EN circuit follows from these runs. Current-free phase preparation, fault detection and stop distance need physical observation. Use a first article with a supported load. Scope both winding currents, PB2, EN, PA5, nSLEEP, DIR and STEP before, during and after every preload phase. A high FAULT_H is an electrical proxy for EN low. If PB2 sticks high while the supervisor holds nSLEEP low, PA5 can also read low with the bridge asleep. It does not sense nSLEEP or winding current. Measure the off-state winding current and shaft movement independently. Verify the sticky stop, short/open EN failures, rail order, watchdog reset, active fault, loaded release and first ordinary microstep at each saved phase. [Commissioning limits and measured signals](../../firmware/stm32/README.md)

## Fabrication and fit

KiCad 9.0.9 reopened the schematic and routed PCB with zero ERC findings, DRC violations, unconnected pads or schematic parity errors. The verifier checks all 208 native pin assignments, the three reassigned pins, identical body/land/mount positions for all 68 footprints, board edge, four layers and 0.8 mm board thickness. Rev C has 827 routed segments and 96 vias. The case, spindle, optics, winding terminations, six-pole field insert and SWD jig inherit the donor's nominal packaging. Its physical limits still apply. [Native PCB](pod-phase.kicad_pcb) · [Native schematic](pod-phase.kicad_sch) · [Schematic PDF](review/schematic.pdf) · [Release checks](review/verification.json) · [Donor cartridge fit](../pod-internal/README.md)

Use the Rev C plots for all nine channels if building the phase-aware system. R17 and R18 substitute two 0603 parts of the same package. The board retains the same number of assembled parts and placements. Stock cost deltas depend on supplier pack sizes. Existing fabricated Rev B hardware requires a new board or separately qualified rework. Specify the donor's filled, planarized and capped via-in-pad fabrication and check thermal-pad stencil/wetting with the assembler. [Gerbers, drills, positions and IPC-D-356](fab/gerbers-drill.zip) · [BOM](bom.csv) · [Pin map](connections.csv)

Run from this directory with Python 3, NumPy, KiCad 9 and ngspice on PATH. The verifier reads the neighboring donor design in this checkout.

```sh
python3 verify.py
python3 verify.py --export
python3 simulate.py
```
