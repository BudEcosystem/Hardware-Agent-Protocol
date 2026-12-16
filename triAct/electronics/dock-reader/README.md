# Stage dock contact reader

This 50 × 36 mm, two-layer bench board reports when the locating pin touches the actual X/Y receiver and when the plunger returns fully home. The four outputs are electrical observations for testing a proposed dock. The PCB has no motor or relay output. Its host connector carries signals up to 12.6 V. A separate supervisor must qualify supply, sequence and duration, isolate the signals, drive the actuator and interrupt incompatible motion before installation. [Editable KiCad project](dock-reader.kicad_pro) · [Schematic](review/schematic.pdf) · [Board layers](review/board-layers.pdf) · [Gerbers, holes, placement and IPC netlist](fab/gerbers-drill.zip)

## The two contact loops

Use an isolated bench supply regulated to 12.0 V ±5% and current limited to 30 mA. J1.1 receives positive and J1.2 is return. Use high-impedance instrumentation of at least 1 MΩ on J3. The two returns on J2 meet on the reader board. Keep separate paired conductors to the two contact assemblies. The three keyed connectors have different pin counts. [BOM](bom.csv) · [Terminal map](connections.csv) · [JST XH connector family](https://www.jst-mfg.com/product/pdf/eng/eXH.pdf)

| Remote location | Connection |
|---|---|
| Fixed contact block next to the pin | Run J2.1 and J2.2 to the stationary ends of the two probes. Fit a 6.80 kΩ resistor across them at the block so that an unplugged head gives a different code from a withdrawn pin. |
| Moving receiver | Keep the two landing pads isolated from the carriage. Connect the existing floating 2.20 kΩ resistor between the pads. When fully seated, this resistor appears in parallel with 6.80 kΩ. |
| Return switch on the frame | Run J2.3 to switch COM. Connect NO through 2.70 kΩ to the J2.4 wire, and NC through 4.70 kΩ to the same wire. Fit both resistors at the switch. The plunger depresses the switch at full withdrawal. The two throws distinguish a valid intermediate position from a severed return cable. |

Use 1% or tighter remote resistors. For 0805 Yageo parts the four values correspond to RC0805FR-076K8L, RC0805FR-072K2L, RC0805FR-072K7L and RC0805FR-074K7L. These are field parts in addition to the populated PCB BOM. Omron gives a reference minimum applicable load of 1 mA at 5 V for the D2F-01 family. At the lowest qualified supply and the larger tail code the modeled contact draws at least 1.7 mA. The smaller code leaves more than 6.7 V across the opposite open throw. Confirm contact resistance, bounce, pose and contamination on the real installed switch and landing pads. [D2F manufacturer data](https://components.omron.com/kr-en/datasheet_pdf/B036-E1_0.pdf) · [Mechanical contact locations](../../design/rotor-reader/transfer-dock/README.md)

| J3 terminal | High at equilibrium |
|---|---|
| 1 | Common return |
| 2 | SEATED, both pogo tips complete the floating receiver circuit |
| 3 | CLEAR, the fixed head is connected and the moving receiver is electrically absent |
| 4 | RETRACTED, the tail switch sees its depressed code |
| 5 | AWAY, the tail switch sees its released code |

A settled retracted head gives CLEAR + RETRACTED. A settled docked head gives SEATED + AWAY. CLEAR + AWAY also occurs during normal travel. SEATED + RETRACTED conflicts with the mechanical model. An open or short across either complete loop suppresses both status outputs for that loop after settling. A failed pogo can still look like a withdrawn pin. A foreign resistance matching a valid code, a comparator failure or a broken mechanical linkage can also report a plausible position. Motion permission requires independent evidence. [Supply, package, comparator pinout and output characteristics](https://www.ti.com/lit/ds/symlink/tlv1701.pdf)

## Verification and cost

KiCad found zero electrical errors, layout violations, parity differences and unrouted nets. The audit matched all 73 schematic terminals to the PCB and 199 routed copper segments to Gerber strokes. The separate ngspice test read the saved schematic and exercised 49 combinations at each of three rail voltages with a behavioral open-collector model. At nominal voltage it included open and short circuits, both tail throws closed, swapped sensor codes and loss of the fixed end-of-line resistor while seated. A monotonic corner calculation also allowed ±1.5% total resistor error, 10 Ω total series resistance, 1 MΩ leakage, 5.5 mV comparator offset, 5 mV input-bias allowance and 60 mV differential pickup. The smallest remaining endpoint margin was 77 mV. These are circuit predictions for a regulated bench supply. [Electrical results](review/contacts.json) · [Copper readback](review/board.json)

During a modeled 1 ms slow open on the receiver pair, CLEAR rose for 58.5 μs before the circuit settled into the open-wire state. A slower partial break can dwell inside a valid band for longer. A single edge or a fixed settling delay cannot prove a physical position. Bench measurements are still needed for stopping distance, real wiring under motor drive, falling supply, brownout and the contact travel of the fitted pin. [Reproducible simulation](check.py)

Both TLV1704AIPWR packages together list for **₹645.92** at ₹322.96 each at the one-piece cut-tape rate, checked 22 November 2026. This covers the two ICs only. Passives, field resistors, connector bodies and crimps, PCB fabrication, fitting, shipping, taxes and qualification need a supplier or shop quote. [DigiKey India](https://www.digikey.in/en/products/detail/texas-instruments/TLV1704AIPWR/5012683) · [Workbook, row 230](../TriAct-build-cost-INR.xlsx)

To repeat the readback, run the following from this directory with KiCad 9, its matching Python pcbnew module and ngspice 42 on the path.

```sh
python3 verify.py
python3 check.py
```
