# Rev D rotary clutch reader

The common rotary cartridge has a 2.35 mm fork stroke. Two stationary Sharp GP1S396HCPSF photointerrupters read a single aperture in a metal vane integral to the fork. One beam passes at each seated end, and the vane blocks both through mid-stroke. A fresh optical challenge allows the pod to distinguish fork engagement, manual release and loss of a usable observation. The spindle encoder separately observes rotation. A seated fork cannot establish dog integrity, cuff grip or the registered position of an instrument control. [Installed hardware and receiving limits](../../design/clutch-reader/CURRENT.md) · [Firmware and handback procedure](../../firmware/stm32/CLUTCH.md)

| Build item | Fabrication archive | Review |
|---|---|---|
| Rev D replacement controller, four layers, 0.80 mm, original Ø44.60 annular envelope | [Gerbers, drills, positions and IPC-D-356](main/fab/gerbers-drill.zip) · [BOM](main/bom.csv) | [Native board](main/pod-clutch.kicad_pcb) · [Schematic PDF](main/review/schematic.pdf) · [ERC, DRC, parity and hashes](main/review/verification.json) |
| Passive optical head, two layers, 0.80 mm, 9.00 × 9.00 mm | [Gerbers, drills, positions and IPC-D-356](head/fab/gerbers-drill.zip) · [BOM](head/bom.csv) | [Native board](head/clutch-head.kicad_pcb) · [Schematic PDF](head/review/schematic.pdf) · [ERC, DRC, parity and hashes](head/review/verification.json) |

## Electronics and harness

At reset the MCU inputs are high impedance. Each collector has a 100 kΩ pull-up at the controller. Two separate active-high GPIOs each source an infrared emitter through 240 Ω. The optical scan runs dark, ENG illuminated, REL illuminated, nominally 1 ms per slot. The MCU inverts the two collector levels and requires all three phases for an engaged result. A stray response with its emitter off, either wrong-channel response or both beams passing in a cycle makes the scan invalid. The motor controller withdraws its bridge and ARM commands on an unsafe observation. This sampled indication depends on working logic and firmware. Hard STOP, motor-rail supervision and the original mechanism for dropping torque are separate. [Pin map](main/connections.csv) · [Three-slot decoder](../../firmware/clutch.h)

| Main J5 → head J1 | Net and connection | Controller GPIO |
|---|---|---|
| 1 → 1 | CL_ENG_LED, ENG anode via R30 | PA10, U1.21 |
| 2 → 2 | CL_ENG_N, ENG collector, R28 to V3V3 | PA8, U1.18 |
| 3 → 3 | RTN, both LED cathodes and phototransistor emitters | Common local return |
| 4 → 4 | CL_REL_N, REL collector, R29 to V3V3 | PA9, U1.19 |
| 5 → 5 | CL_REL_LED, REL anode via R31 | PA11, U1.22 |

Rev D uses a dedicated firmware image. Hard straps take PB9 (U1.1) high and PB6 (U1.30) low. Existing phase-aware Rev C ties PB9 low. The Rev D image checks both straps with opposing internal pulls and rejects Rev C. The released Rev C phase-aware image rejects Rev D on PB9. Check the programmed firmware identity and both independent physical end positions during handback. [Board revision comparison](../pod-phase/README.md) · [Guarded target](../../firmware/stm32/CLUTCH.md)

## Layout and manufacture

The main board retains its donor's board edge, all original land positions and all original component positions. It adds the five-land J5 bank and four 0603 parts on B.Cu. Six MCU pin assignments change. Specify resin fill, planarization and a copper cap **at all four U1 pads 18, 19, 21 and 22**, and for the donor's pad-intersecting vias at driver U4. At each of the four U1 land centres, the via is Ø0.43 with 0.20 mm drill. Use the donor's symmetrical four-layer stack, nominal 35 µm copper, and agree final 0.80 mm and stencil/flatness with the fabricator before assembly. The five J5 wires are soldered by hand after reflow. Clean flux and inspect each joint on both boards. [Donor fabrication process](../pod-internal/README.md) · [J5, passive and head placement in cartridge coordinates](review/geometry.json)

The head front surface lies at local X14.00 and the back at X13.20 mm. Two Ø1.72 mm non-plated holes locate the board on the fixed deck. The beam centres are at X15.24, Y4.20, Z31.45 and Z33.80 mm. The two slit openings face the vane on the +X side. Use the exact HCPSF phototransistor output package. The HCP0F logic-output part has different pins and behavior. Each HCPSF land is 0.545 × 0.40 mm. Pad centre spacing is 1.955 × 1.00 mm across the four lands. At the populated side, inspect both sensor slits, polarity and solder stand-off optically before attaching the head. The five rear wires use 30 AWG Raychem 55A0111-30-x. The mechanical study reserves a 0.65 mm jacket and uses a 3.05 mm bend-radius assumption. Form the five leads on a fixture before landing wires on both boards. The fixed wire lengths range from 9.41 to 16.65 mm. Measure solder-fillets, clearances, body orientation and bend radius against the fitted unit. [Sharp package, terminals and recommended lands, p. 2](https://global.sharp/products/device/lineup/data/pdf/datasheet/gp1s396hcpsf_e.pdf#page=2) · [Wire specification](https://www.te.com/en/product-5642253001.html) · [Fitted mechanical study](../../design/clutch-reader/CURRENT.md)

## Electrical margins and fault behavior

At 25 °C Sharp specifies 100–400 µA collector current at 5 mA LED current **with VCE = 5 V**. The separate 0.4 V maximum saturation voltage is specified at 10 mA LED current and 40 µA collector current. The rise/fall maxima of 120 µs apply with a 1 kΩ load in the datasheet circuit. This controller uses 3.3 V and 100 kΩ. For a provisional 3.135–3.465 V rail, a conservative 1.4 V LED, 0.4 V GPIO droop and a 242.4 Ω high-tolerance resistor, 5 mA leaves 0.123 V of drive headroom. The nominal collector pull-up requires at most 35.0 µA at 3.465 V and 99 kΩ. Temperature, illumination, geometry, device spread and saturation storage at the fitted operating point require measurement. [Sharp electro-optical characteristics, p. 3](https://global.sharp/products/device/lineup/data/pdf/datasheet/gp1s396hcpsf_e.pdf#page=3) · [STM32 output-drive and input-level characteristics](https://www.st.com/resource/en/datasheet/stm32g031k8.pdf)

The ngspice circuit uses separately pulsed outputs, the actual LED series and collector pull-up values, diode and finite-saturation phototransistor approximations, variable light transfer, receiver storage, cable capacitance, leakage and five individually interruptible leads. It links its sampled voltages to the same C decoder as the STM32. Every input between 0.30 and 0.70 VDD is evaluated as either digital level. Early and late samples can vary independently in each slot. The transient is evaluated on both sides of each challenge at 0.699 and 0.996 ms, over a repeated pulse sequence. At the three healthy corners, lit LEDs draw 6.25–8.45 mA in this model. The largest valid lit input is 0.054 V and the smallest unlit input is 3.018 V. The stressed low corner assumes 1.2% light-to-collector current transfer, 100 µs first-order storage, 180 pF input capacitance and 1.1 µA combined dark leakage. [Circuit input](pickup.cir) · [All 120 fault and boundary cases with raw voltages](review/electrical.json)

| Modeled condition | Observed result |
|---|---|
| Physically engaged / released / mid-stroke / missing vane, healthy circuit | Engaged / released / transition / invalid, in all three component scenarios |
| Reset, both drive outputs high impedance with 1 µA leakage per lead | Neither beam decoded as engaged across all four physical positions |
| Whole pickup unplugged | Both collector pulls return high in all three slots. Decoder returns transition. |
| Released or fully occluded vane with tested wire opens, pair shorts, stuck drivers, leakage, single channel exchanges and other modeled conditions | Zero possible engaged verdicts in 58 cases, excluding the separate simultaneous exchange below |
| Both channel pairs exchanged end-to-end | A released fork can produce a valid engaged code. Commission from physical identification of both detents. |
| Missing vane plus a fault disabling the release channel | An open REL sense or LED lead, a REL LED-to-return short, REL sense stuck at supply, or a stuck-low REL driver can mimic engagement. Inspect the integral vane and prove the change between the two physical positions. |

A fault in a channel already blocked by the vane can be silent in that position. Optical attenuation can also place a collector in the input's unspecified voltage band. Board-level tests must exercise the full stroke and both individual channels. Both failures and success here refer to the defined electrical simulations. Motion under load, residual coasting, facet contact, worn dogs and subsequent instrument position require independent physical tests. [Mechanical limits and end-position checks](../../design/clutch-reader/CURRENT.md)

## First-article acceptance and cost scope

1. With motor power isolated, inspect U1 and U4 joints and the controller revision straps. Ring out all five leads separately and check isolation to both neighbors and the case. Verify sensor part/order and collector polarity. Check frame alignment, vane travel and service harness against the mechanical receiving sheet.
2. Apply logic power with the motor supply held off. With a scope, record 3V3, PA10, PA11, PA8 and PA9 through at least two cycles at each end and in transit. Check each sample is on the correct side of 0.30/0.70 × measured VDD by 0.70 ms from the drive transition, with time margin for the real MCU sample. Repeat at the installation's temperature, ambient light and supply bounds. Measure low collector voltage, high collector voltage, current and charge storage by comparison to the actual rail.
3. Use a wired test fixture to disconnect the entire head and then interrupt individual conductors. Verify mid-stroke/invalid classifications and that a motion request cannot arm with the mechanism released. Independently trace torque removal at the actual bridge on a restrained, supported load. Verify both detents, the sticky manual epoch, encoder readback, datum recovery, and deliberate ambiguity after release/re-attachment. [Firmware bench and handback procedure](../../firmware/stm32/CLUTCH.md)
4. A nine-cartridge first build substitutes nine Rev D controllers for the nine Rev C controllers. It adds nine passive head boards, 18 optical sensors, 36 resistors, 45 short wire lengths and the mechanical fork/seat changes. The indexed DigiKey India cut-tape listing observed on 21 November 2026 showed ₹35.545 per sensor at quantity 10, or ₹639.81 for 18, before applicable tax/freight. At single-unit pricing the two sensors are ₹86. Board fabrication including the high-density plated-and-filled process, assembly, fork machining, fit checks and checkout require separate pricing. [Price snapshot, tier and access limits](review/optical-price.json) · [Distributor's exact HCPSF cut-tape part](https://www.digikey.in/en/products/detail/sharp-socle-technology/GP1S396HCPSF/4103809) · [Mechanical scope](../../design/clutch-reader/CURRENT.md)

On **Current build estimate**, rows 188–196 price the optional nine-cartridge change. Row 189 displays only the listed sensor cost. Enter the complete landed and fitted amount in **I193** and the displaced Rev C provision in **I194**. Enter 0 for a confirmed zero. For a supplier’s net saving, enter 0 in I193 and the saving in I194. Row 196 applies the signed change once to the dry-system budget in row 176 and stays unquoted until both entries are present. [Editable INR workbook](../TriAct-build-cost-INR.xlsx)

Reopen both KiCad projects using KiCad 9 and Python 3 from this checkout. The verifier checks the original Rev C board, the two saved schematics, the two saved PCBs, BOMs, Gerber archives and pin maps. For the electrical test use ngspice and a C compiler. Hardware qualification and statistical production capability remain outstanding.

```sh
python3 verify.py
python3 simulate.py
```

Use `python3 verify.py --export` to regenerate manufacturing plots and their hashes after a reviewed design change. It writes fresh KiCad plot timestamps.
