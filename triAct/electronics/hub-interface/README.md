# TriAct rear I/O board · Rev A

This 64 × 25 mm passive interconnect carries eight five-wire actuator branches and two independent two-wire focus limits through one rear-panel plug. Every external pin continues to the same numbered pin on the internal carrier header. The board can be fabricated for prototype fit and continuity tests. Its active carrier, populated harness and enclosure insert still require integration and bench tests.

| Item | File |
|---|---|
| Editable KiCad 9 project | [Project](hub-interface.kicad_pro), [schematic](hub-interface.kicad_sch), [routed PCB](hub-interface.kicad_pcb) |
| Printable reviews | [Schematic](review/schematic.pdf), [six board layers/views](review/board-layers.pdf), [full-size rear-panel overlay](panel-template.pdf) |
| Ordering and assembly | [Manufacturer BOM](bom.csv), [44-pin contact and position map](pin-map.csv) |
| Fabrication and evidence | [Gerbers, plated and nonplated drills, IPC-D-356A](fab/gerbers-drill.zip), [native verification](review/verification.json), [mechanical registration and lengths](review/registration.json) |

Open the project with both library tables, the TriAct symbol library and its footprint directory alongside the KiCad files. J1 goes on the front copper side facing the rear opening. J2 goes on the back facing the active carrier. Both are through-hole parts.

## Electrical interface

For branch AX01 through AX08, the first contact is `5 × (axis number − 1) + 1`. The table gives positions within each branch. Each return and differential pair stays local to that axis throughout the PCB. The downstream pod's sixth position is unconnected. The loader and its local AX09 use the separate EXT interface.

| Branch position | Net suffix | Allocation |
|---|---|---|
| 1 | LOG12 | Current-limited 12 V housekeeping feed, proposed 0.10 A |
| 2 | RTN | Dedicated branch return shared by that branch's two feeds, 0.50 A design target |
| 3 | RS485_P | Point-to-point non-inverting data conductor |
| 4 | RS485_N | Point-to-point inverting data conductor |
| 5 | VM_SW | Hardware-interrupted motor energy, proposed 0.30 A |

J1/J2 pins 41 and 42 carry DATUM_SEND and DATUM_RETURN. Pins 43 and 44 carry CEILING_SEND and CEILING_RETURN. Detection and supervision of the two normally closed circuits, power limiting, isolation, motion interruption, communications termination and ESD protection belong on the active electronics. The metal shell has no circuit pad on this board. Establish the shield/chassis bond with the metal hood and panel hardware on the assembled system.

## Connector parts and panel fit

J1 is NorComp **180-M44-113R001**, a male vertical machined-contact HD44, shell B. The drawing shows a 53.05 × 12.50 mm flange, an 8.30 mm mating shell height, 2.286 mm within-row pitch and 1.9812 mm between rows. The manufacturer's 3 A individual contact rating has to be derated for the populated cable and enclosure. The female cable solder-cup mate is **180-M44-203L001**. Select 24–28 AWG wires to fit the cups, then check the complete bundle and strain relief against the chosen hood. [NorComp 180-M male drawing, sheets 1 and 3](https://content.norcomp.net/rohspdfs/Connectors/18Y/180-M/180-MYY-11YRYYY.pdf) · [NorComp solder-cup range](https://www.norcomp.net/series/180m-series-solder-cup)

The [1:1 template](panel-template.pdf) shows the **outside face viewed from behind the hub**. Print landscape at actual size and measure both 20 mm calibration bars. The solid panel opening is nominally 42.52 × 10.67 mm with 2.51 mm corner radii. Two Ø3.05 mm panel holes are 47.04 mm apart. The gray EXT registration centre is 58.00 mm to the left of J1 in this view. Clear the gray 53.05 × 12.50 mm J1 flange behind the opening. NorComp's rear-mount cutout assumes a panel up to 1.65 mm thick, subject to the mating hardware. Prototype a thin panel insert and check the chosen hood and screwlocks on the actual molded parts. The optional 4-40 jackpost kit captures the panel and J1 flange. Provide separate support for the card and carrier. [NorComp rear-mount panel cutouts, rev 13](https://www.norcomp.net/storage/components/Panel_Cutout_D-Sub-Single.pdf) · [NorComp 160-000-010R031 jackpost drawing](https://content.norcomp.net/rohspdfs/DSubHardware/16Y/160-000-01yR03y.pdf)

J2 is the **Samtec TMM-122-01-G-D**, a 2 × 22 through-hole male header on 2 mm pitch. The body is 44.0 × 3.94 mm. Lead style 01 uses 3.20 mm mating posts. Register the active carrier's **SMM-122-01-S-D** socket from the physical pad table below. The header is unshrouded. Fit asymmetric guides or keyed carrier supports to H1/H2 so the header cannot be engaged one position off or reversed. Carrier mounting hardware and the final enclosure stack require a fit trial. Check J1's tails against the carrier. Its drawing gives a 6.50 mm nominal PCB-side pin projection. Where they face the carrier, trim the soldered J1 tails to 1.0–1.5 mm beyond the board, remove debris and inspect the joints. [Samtec TMM exact part](https://www.samtec.com/products/tmm-122-01-g-d) · [TMM through-hole print](https://suddendocs.samtec.com/prints/tmm-th.pdf) · [SMM dual-row mating socket print](https://suddendocs.samtec.com/prints/smm-1xx-xx-xx-d-xx-xx-x-xx-mkt.pdf)

## Carrier and enclosure coordinates

Dimensions below are millimetres. Looking from outside the rear panel, board coordinate **u increases right** and **v increases down**. Start at the theoretical upper-left corner before the 2 mm corner chamfer. That point is KiCad X = 100.00, Y = 80.20. Convert board coordinates to the approved Blender hub's local frame with **X = 16.00 − u** and **Z = 27.80 − v**. Hub Y increases toward the rear.

| Feature | u | v | Detail |
|---|---:|---:|---|
| Board outline | 0 to 64.00 | 0 to 25.00 | Hub X −48.00 to +16.00, Z +2.80 to +27.80 |
| J1 panel datum | 32.00 | 10.30 | Hub X −16.00, Y +45.10, Z +17.50 |
| J1 left and right PCB clearance holes | 8.4792 and 55.5208 | 10.30 | Ø3.25 mm nonplated |
| J2.1 and J2.2 | 11.00 | 20.80 and 18.80 | Hub X +5.00, Z +7.00 and +9.00 |
| J2.43 and J2.44 | 53.00 | 20.80 and 18.80 | Each consecutive pin pair increases u by 2.00 |
| H1 / H2 support guides | 3.10 / 60.50 | 2.70 / 19.80 | Ø2.70 mm nonplated |

The provisional F.Cu plane is hub Y +39.00 mm, 6.10 mm inboard of the J1 flange datum. The B.Cu plane is +37.40 mm for 1.60 mm stock. Measure the selected connector, panel insert and socket stack on a sample before fixing carrier spacers. The physical HD44 numbering increases toward **negative hub X** within each row. For example, J1.1 is at X −0.506, Z +19.4812, while the concept artwork draws the first pin near X −31.50, Z +19.72. Use the molded pin numbers, manufacturer mating-face drawing and CSV for wiring. The existing Blender file preserves its approved external form and depicts the contacts schematically. [Manufacturer footprint and numbered pin view, sheet 3](https://content.norcomp.net/rohspdfs/Connectors/18Y/180-M/180-MYY-11YRYYY.pdf)

## Fabrication and acceptance

Order four-layer FR-4, 1.60 mm finished thickness, nominal 35 µm copper per layer, plated through-holes, two-sided solder mask and lead-free finish. All four copper layers carry independent signals. The routed width is 0.32 mm with a 0.17 mm spacing rule and 0.35 mm minimum copper-to-edge rule. Vias are Ø0.64/0.30 mm. The signal footprints use Ø1.10 mm finished drills for J1 and Ø0.89 mm for J2. The fabrication ZIP includes the four copper films, mask and legend on both sides, the outline, Gerber job, plated and nonplated drills and electrical test netlist.

KiCad 9.0.9 reported **zero ERC violations, zero DRC violations, zero unconnected items and zero schematic/PCB parity errors** across 44 independent two-terminal nets, 296 routed segments and 17 vias. Run `python3 verify.py` with KiCad 9 on PATH to reproduce these checks. Use `python3 verify.py --export` to regenerate the review files and fabrication archive. With KiCad's pcbnew Python bindings, `python3 check_registration.py` independently reopens the saved board and compares all pad positions, drills, nets, mounting holes, connector sides and CSV coordinates. [ERC](review/erc.json) · [DRC](review/drc.json) · [Registration evidence](review/registration.json)

Copper track lengths excluding via barrels range from 8.77 to 74.74 mm. AX05 has the largest onboard P/N length difference at 65.97 mm. This prototype routes those point-to-point signals without controlled impedance or length matching. Qualify the chosen transceiver edge rate, cable length, termination and eight-channel crosstalk with the actual drive electronics. The PCB has undergone digital verification only.

For first articles, continuity-test J1.n to J2.n on all 44 paths with power removed, then check insulation across the 946 unique pairs of independent nets. Inspect shell bonding, header orientation, solder tails, panel seating, plug retention and clearance to the active carrier. After the active electronics are available, verify current limits and full-load temperature rise at the connector and harness. Open each limit circuit independently and record motor-power interruption and retained telemetry.
