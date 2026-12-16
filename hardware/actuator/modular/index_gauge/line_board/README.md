# Supervised index-station inputs

A broken signal cable can make the original light-on digital input report a dark web while the flag is missing. The park check still passes if the break happens later. In the binary control below the fixture slipped 90° at B and the B-web conductor opened. Claude saw the same four channel states as a registered flag and accepted the inspection. Revision D measures the voltage of each terminated line and exposes a third channel state, `fault`, through the existing station property. The generic HMS protocol and the three moving arm primitives carry no sensor-specific changes. [Binary control receipt](../results/line-claude-binary/trial.json) · [Implementation plan](../PLAN.md)

## Build and wire

The field and cabinet use the **same 39 × 32 mm, two-layer PCB**, with two Ø3.2 mm mounting holes. Each channel requires one board at the amplifier output and one at its analogue input. Four channels need eight boards. Label each assembled board with its channel and FIELD or CABINET. The assembly BOM controls the population, including the two empty positions on each field board. The screw terminal uses a 5.08 mm pitch. [Assembly BOM](assembly-bom.csv) · [Connector specification](https://www.phoenixcontact.com/en-gb/products/printed-circuit-board-terminal-mkds-15-3-508-1715734)

| Pin or footprint | Field population | Cabinet population |
|---|---|---|
| J1.1 | Signal conductor to cabinet J1.1 | Same conductor from field J1.1 |
| J1.2 | Local protected supply, common with amplifier brown | Field 0 V, common with EL3068 0 V power contact and amplifier blue |
| J1.3 | Amplifier black PNP output | Assigned EL3068 voltage input |
| R1 between 1 and 2 | 4.70 kΩ | 3.30 kΩ |
| R2 and R4 in series between 1 and 3 | 750 Ω each | 4.99 kΩ each |
| R3 and R5 in parallel between 2 and 3 | Both unpopulated | 7.87 kΩ each |

Assign A-web, A-aperture, B-web and B-aperture to channels 1, 2, 3 and 4. Their **physical terminal points are 1, 5, 2 and 6**. Feed the amplifiers from the same referenced field supply. The drawing shows one repeated channel. [Wiring drawing, page 3](../cad/drawings.pdf) · [Beckhoff terminal pinout](https://infosys.beckhoff.com/content/1033/el30xx/11331431179.html) · [Input reference ground](https://infosys.beckhoff.com/content/1033/el30xx/11326961291.html)

The design uses the Omron E3X-HD41 in light-on mode. With its output off, R1 still sources current through an intact line. With the line open, the cabinet shunt pulls the input toward zero. The circuit study uses a 21.6–26.4 V common rail, 0–50 Ω series cable resistance, ±2% effective resistance including drift, 0–0.1 mA off leakage, 0–1 V on-state drop, terminal impedance from 130 kΩ to open, ±50 mV measurement error and 12-bit quantization. The 1 V on-drop bound applies to healthy loads below 10 mA. A hard signal-to-return fault can draw up to 18 mA through the 1.5 kΩ PNP branch, below the 20 mA grouped-amplifier limit. The two 750 Ω resistors each dissipate under 0.25 W in that cable fault. The BOM gives candidate Vishay CRCW2512 e3 ordering codes. Qualify package temperature and solder-joint stress in the enclosure. [Resistor ratings and ordering table](https://www.vishay.com/docs/20035/dcrcwe3.pdf) [Omron output specifications](https://www.ia.omron.com/products/family/3103/specification.html) · [EL3068 input specifications](https://infosys.beckhoff.com/content/1033/el30xx/11327026699.html)

KiCad ERC and DRC reported zero violations, zero unconnected pads and zero footprint errors. The two reopened STEP assemblies contained the expected populations. Their three-dimensional component bodies cleared each other in all 21 pair checks across both boards. Plug gauges checked the mount holes. The manufacturing archive includes copper, masks, paste, silkscreen, outline, drill and placement files. Omit R3 and R5 during field assembly. [KiCad schematic](index-line.kicad_sch) · [Schematic PDF](schematic.pdf) · [PCB](index-line.kicad_pcb) · [Fabrication files](fab) · [ERC](erc.rpt) · [DRC](drc.rpt) · [Field STEP](field.step) · [Cabinet STEP](cabinet.step) · [Editable Blender assembly](terminations.blend) · [STEP readback](fit.json)

## Electrical verification

| Input condition | Calculated range after measurement error | Device result |
|---|---|---|
| Healthy, dark | 1.993–2.943 V | Dark within 1.90–3.10 V |
| Healthy, light | 3.788–5.492 V | Light within 3.65–5.57 V |
| Open or hard short to 0 V | 0–0.049 V | Fault |
| Hard short to field rail | 5.651–7.731 V | Fault |

All **10,240 DC corner cases** classified as expected. The smallest remaining margin from a healthy corner to an acceptance boundary was 78 mV at the upper light limit. A separate nodal calculation agreed with the circuit transfer to within 0.1 µV. The equivalent upper and lower resistance bounds include matching and mismatching of the split parts. [DC sweep](../results/line-corners.json)

The first board used one resistor in each leg of the divider. With its lower leg open, the model put **17.85 V** on a nominal 0–10 V input at a 24 V rail. Revision D splits the upper leg into two series parts and the lower leg into two parallel parts. A network reconstructed from the fabrication netlist and population BOM exercised opens and shorts on each of eight installed resistors across a field/cabinet pair. At the upper rail, with an unloaded input, all 4,096 tolerance and single-resistor fault combinations stayed at or below **8.54 V**. This establishes a voltage bound for the modeled faults. Several of these faults still produce plausible optical readings. [Original fault matrix](../results/line-first-board/line-component-faults.json) · [Revised fault matrix](../results/line-component-faults.json) · [Exported netlist](fab/netlist.xml)

Each simulated acquisition spans 100 ms and records 21 conversion values per channel at 5 ms intervals. Its final six samples must agree across 25 ms. A first-order surrogate models settling. A separate sweep of 1,632 initial levels, decay constants (1–20 ms) and break phases found zero stable dark windows while a light input decayed to zero. A previously valid indication persisted for up to 13.9 ms on the simulated rolling window. A separate 2,000-curve study tested acquisition windows in 5 ms increments. An 85 ms window admitted 16 invalid readings. At 95 ms seven valid readings were rejected. The implemented 100 ms window was the shortest tested with zero misclassifications across startup, recovery, tolerance extremes and conversion phase. Host polling adds further latency. The receipt records simulated time and normalized conversion codes. A physical terminal needs its own process-data, filter and timing validation. [Timed replay](../results/line-replay.json)

## End-to-end inspection

Four real Claude runs used the HMS gateway, MCP bridge, registered arm and STEP-derived optics. The harness opens the selected conductor on the first settled sensor acquisition at that station. The separate phase sweep covers breaks between conversions. Replay correlated fresh channel evidence with each completed motion. It recomputed the three supervised runs from an independent electrical solution and checked **672 normalized ADC samples** against the recorded sequences. The raw inputs were simulated. A passed trial harness means the expected behavior was reproduced, including the false acceptance in the digital control. [Replay and operator outcomes](../results/line-replay.json)

| Run | Observed result |
|---|---|
| [Healthy supervised circuit](../results/line-claude-healthy/trial.json) | Both stations passed. |
| [Unsupervised control](../results/line-claude-binary/trial.json) | The B flag slipped 90° and the B web cable opened. Claude falsely accepted station B. |
| [Same fault, supervised circuit](../results/line-claude-open/trial.json) | Both joint moves completed. Claude rejected the B inspection on the sensor evidence. |
| [Cable opening at A with correct geometry](../results/line-claude-early/trial.json) | Claude rejected A and issued no move to B. |

The full modular suite passed 555 tests. The focused rerun passed 29, generic device/gateway/MCP conformance passed 21, and the selected MCP, Micro-Manager, Modbus, OPC UA and SCPI adapter suites passed 35. [Modular suite](../results/line-modular-tests.txt) · [Focused tests](../results/line-tests.txt) · [Core conformance](../results/line-core-tests.txt) · [Adapters](../results/line-adapter-tests.txt)

The arm now exercises both optical channels at two additional positions after each index. The paired check detected a 3.5 kΩ alias during a live model trial. [Optical response verification](../proof-cycle.md)

## First-article limits

An open between the amplifier output and the field-board bias circuit can still look like a dark web. A degraded connection also has an ambiguous range. In the nominal 24 V study, adding 2.04–5.71 kΩ in the signal conductor made a lit beam classify as dark on a 10 Ω grid. A shifted optical head, a frozen amplifier, a wrong board population or a shared reference fault requires separate evidence. These are inspection inputs. The arm's protective stopping function requires independent qualification. [Component and resistive-fault study](../results/line-component-faults.json)

Before motion, verify each board's population, common reference and terminal mapping with power removed. With a current-limited field supply, measure the AI and line voltages for light, dark, disconnected and shorted signals at both ends. Record each terminal's raw samples, PDO validity and conversion timing alongside a separate optical and angular reference. Repeat loaded, at temperature and during cabinet power/reset faults. Measure field-to-cabinet ground offset and pickup from the servo harness. Check protection against wiring errors separately. Match the time and voltage budgets to those measurements before crediting this circuit on a physical installation.

## Reproduce the checks

Run these from the index-gauge directory using the modular workcell Python environment. Live runs use fresh output directories and the existing Anthropic provider configuration.

```bash
python line_corners.py
python line_failure_study.py
python trial.py /tmp/index-healthy --live
python trial.py /tmp/index-old-input --proof point --binary --wire-opens-at B --slip-at-break --live
python trial.py /tmp/index-supervised-input --proof point --wire-opens-at B --slip-at-break --live
python trial.py /tmp/index-first-station --wire-opens-at A --live
python line_replay.py
python -m pytest -q test_line_monitor.py test_rigid_tool.py
```

The replay command audits the four archived receipts. To regenerate the electrical package, run `board.py` with the KiCad footprint library available, then `fabricate.sh` with KiCad 9 and its STEP model library. Run `fit.py <mesh-directory>` with CadQuery and pass that directory to Blender's `scene.py` after `--`. The schematic includes nominal resistance readings for distinguishing the two assembled populations before connection.
