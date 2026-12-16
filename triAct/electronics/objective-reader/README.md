# Independent objective-reader carrier

This 80 × 64 mm two-layer board checks which dry objective is seated on the Gemko. A socketed USB Pico H strobes each of five optical forks on the stand. A common MCP3008 reads all five collectors and LED current. J1–J3 identify the 4×, 10× and 40× barrels. J4 reads the angular registration aperture and J5 reads the moving seat follower. Power and signal return come from the dedicated reader USB port. The AX05 motor branch has its own return. [Native KiCad project](objective-reader.kicad_pro) · [Schematic PDF](review/schematic.pdf) · [Board layers](review/board-layers.pdf) · [Mechanical readhead](../../design/objective-reader/README.md)

## Fabrication and assembly

The fabrication archive contains both copper layers, masks, paste, legends, outline, separate plated and unplated drill files, placement CSV and an IPC-D-356 electrical netlist. Use 1.6 mm FR-4 for this carrier. The five remote fork boards use their own 1.0 mm stack and miniature solder pads. [Gerbers and drills](fab/gerbers-drill.zip) · [Carrier BOM](bom.csv) · [Off-board assembly parts](assembly.csv) · [Remote fork PCB and manufacturing files](../../design/objective-reader/endpoint/fork-board/)

| Assembly item | Quantity per instrument | Fit |
|---|---:|---|
| Pico H sockets | 2 | Single-row 20-position, 2.54 mm pitch. Samtec SSQ-120-01-T-S has a 2.64 mm solder tail. The carrier has Ø1.05 mm plated holes. [Samtec socket drawing and dimensions](https://www.samtec.com/products/ssq-120-01-t-s) |
| Mating harness | 5 | JST PHR-4 housings and 20 SPH-004T-P0.5S contacts. Use 30 AWG wire within the contact’s 0.5–0.9 mm insulation diameter and verify the stripped bundle fits the Ø0.34 mm fork holes. [JST PH connector drawing, pp. 2–3](https://www.jst.com/wp-content/uploads/2025/06/ePH.pdf) |
| Carrier mounting | 4 | Use M2.5 standoffs with enough underside clearance for solder tails. Provide strain relief for the fork leads and the Pico’s Micro-USB data cable. |
| Remote heads | 5 | Fit one EE-SX1320 and a 215 kΩ, 1% end-of-line resistor at each fork. Connector pins 1–4 are LED anode, LED cathode, detector emitter and detector collector. [Fork schematic connections](../../design/objective-reader/endpoint/wiring.csv) |

The board mounts on four standoffs inside a two-piece printed case on the right-hand hub. The removable lid exposes all five plugs. The cable schedule gives each conductor’s fork pad, connector pin, color and blank length. [Case and service sequence](../../design/objective-carrier/README.md) · [Harness cut list](../../design/objective-harness/review/cut-list.csv)

Align the Pico USB end with pin 1 on the carrier. J1 pin 3 uses a solid ground-plane connection and may take more heat during hand soldering. Mark both ends of each harness with the matching barrel or registration function. With a known objective on axis, observe the physical engraving and confirm its readback before enrolling it. Exchanging the J1 and J2 harness plugs at the carrier can change the reported barrel while preserving valid electrical readings.

## Electrical checks

KiCad 9.0.9 reported zero ERC or DRC findings, zero unconnected items and zero schematic/board differences. The native netlist contains 165 assigned or explicitly unused pins. The verifier compares every assignment to the connection table and checks the per-channel values and the Pico and ADC pinout. [Electrical verification](review/verification.json) · [Pin-level connections](connections.csv)

The circuit model ran the endpoint’s actual strobe and SPI acquisition routines against a simulated clock. It drove the same decoder used by the reader with 2,898 retained ADC readings in 69 seven-phase bursts. At the nominal 10× setting the dark collector read 698 counts, a clear path read 6 and the active shunt read 51. Each LED open or short, grounded or open collector, and open end-of-line resistor inhibited identification. Partial shading, unwanted light on a neighboring receiver and slow detector recovery also inhibited identification. Exercising all 32 optical words produced three eligible barrel identities. [Transient inputs and raw output](review/signal-response.json) · [Channel model](fork.cir)

The effective dark load is 68.25 kΩ. At 400 µs modeled recovery time, the 3% gain case yielded a valid optical word. At 30% gain, the Q2, Q4 and Q5 illuminated receiver readings reached zero. The current monitor rejected that rail clipping at both 400 and 600 µs. The 600 µs case also exceeded the dark drift limit. Measure both rise and recovery with the assembled readhead and the real steel masks before setting commissioning limits. [Omron load-response curves, p. 4](https://media.digikey.com/pdf/PCNs/Omron/PMS-013.pdf)

The model uses an ideal 10-bit transfer with a switched sampling capacitor and a behavioral optical response. Detector transfer through the steel windows, actual harness capacitance, ADC offset, USB noise, maximum hand-index speed and the installed wiring identity require bench measurements. The fork datasheet characterizes photocurrent at 5 V across the detector. The carrier runs at 3.3 V. [Omron EE-SX1320 datasheet](https://components.omron.com/us-en/system/files/2021-12/datasheet_pdf/E454-E1.pdf) · [Microchip MCP3008 timing and analog input model](https://ww1.microchip.com/downloads/aemDocuments/documents/MSLD/ProductDocuments/DataSheets/MCP3004-MCP3008-Data-Sheet-DS20001295.pdf) · [Firmware and commissioning](../../design/objective-reader/endpoint/README.md)

From this directory, with KiCad 9 and ngspice on PATH, run

```sh
python3 verify.py --export
python3 signal_check.py
```
