# USB focus reader, revision B

This 50 × 64 mm carrier accepts a socketed Raspberry Pi Pico H. It reads the four-wire Vishay optical fork and the three-wire Omron park switch on the fixed focus attachment. One USB data cable powers the reader and carries both observations to the host. The microscope’s two independent hard-limit loops connect directly to the main hub through HD44 pins 41–44. They have no copper connection on this board. [Editable KiCad project](focus-reader.kicad_pro) · [Schematic](focus-reader.kicad_sch) · [PCB](focus-reader.kicad_pcb) · [Schematic PDF](review/schematic.pdf) · [Board layers](review/board-layers.pdf)

## Field wiring

| Board connection | Field connection | What the Pico reads or drives |
|---|---|---|
| J1.1 `HEAD_A`, J1.2 `HEAD_K` | TCST2202 LED anode and cathode | GP2 drives Q1 through R3. R1 limits current from 3V3 and R2 senses the return current. GP28 reads the anode through R8 and GP27 reads the 27 Ω shunt through R7. |
| J1.3 `HEAD_C`, J1.4 GND | Fork collector and emitter | Fit the 10 kΩ, 1% end-of-line resistor **at the fork**, across C/E. R5 pulls the collector up to 3V3. GP26 reads it through R6. GP29 reads the original Pico’s onboard VSYS/3 divider. |
| J2.1 `PARK_DRIVE` | D2F-01F COM | GP3 high commands wetting voltage. GP3 low or reset releases the driver. |
| J2.2 `PARK_NC` | D2F-01F NC | GP4 high during the driven phase indicates the outside-park contact. |
| J2.3 `PARK_NO` | D2F-01F NO | GP5 high during the driven phase indicates the inside-park contact. |

The four- and three-position JST PH housings are different sizes. Use a separate cable for each head and strain-relieve the two harnesses on the stationary attachment. Meter A/K and C/E against the fork package drawing. Verify the three switch terminals with a continuity meter at both cam positions before plugging in J2. [Pin-by-pin copper manifest](connections.csv) · [Vishay TCST2202 pin designation, pp. 1 and 5](https://www.vishay.com/docs/81147/tcst2103.pdf) · [Omron switch terminals](https://components.omron.com/us-en/sites/components.omron.com.us/files/datasheet_pdf/B036-E1.pdf#page=4)

## Park contact load and input protection

Omron lists a **1 mA at 5 VDC minimum applicable load, as a reference value**, for the gold-contact D2F-01 family. U2 raises USB VBUS to a nominal 6.56 V so the driven terminal can deliver that load after the blocking diode and series resistance. R14/R15 set the rail. Q3 inverts `GP3_DRIVE` and switches Q2. D2 impedes reverse feed into that rail. Two 680 Ω, 1 W resistors in parallel limit the COM current. The 100 kΩ R20 bleeds COM when idle. [Omron D2F load ratings, p. 2](https://components.omron.com/us-en/sites/components.omron.com.us/files/datasheet_pdf/B036-E1.pdf#page=2) · [TI TPS61040 regulator and layout](https://www.ti.com/lit/ds/symlink/tps61040.pdf) · [Vishay SS14 rectifier](https://www.vishay.com/docs/88746/ss12.pdf)

Each sense contact has its own 3.30 kΩ load to the USB reader return. R12 and R13 feed the independent gates of Q4 and Q5 through 10 kΩ. The drains `NC_INV` and `NO_INV` are pulled up to 3.3 V. U3 restores active-high outputs `GP4_NC` and `GP5_NO`. The field contacts and Pico share a return. The DMN3023L gates provide field-voltage separation from the GPIO signal paths. The specified gate withstand is ±20 V. Observe absolute maximum ratings and qualify cabling, ESD and miswiring on hardware. [Diodes DMN3023L](https://www.diodes.com/datasheet/download/DMN3023L.pdf) · [TI SN74LVC2G14](https://www.ti.com/lit/ds/symlink/sn74lvc2g14.pdf)

| Quantity | Calculated or simulated result |
|---|---|
| Nominal selected terminal voltage and current | 5.643 V at COM, 1.710 mA through the selected contact. The voltage **across** a closed switch is its small contact drop. |
| Corner bounds with one contact closed | COM 5.124–6.290 V and selected contact 1.540–1.922 mA. Bounds include 1% resistors, feedback-reference endpoints, ±1 µA feedback current, 0–0.50 V diode drop, 0.10 Ω forward series allowance and an assumed ±0.10 V dynamic regulation allowance. |
| Short from COM to USB return | 20.64 mA maximum under the static corner assumptions. A forced −12 V at COM dissipates up to 0.534 W in each 1 W limiter. Confirm resistor derating on the assembled board. |
| Three-phase contact masks, bits GP5:GP4 | GP3 low/high/low yields 0,1,0 outside and 0,2,0 inside. Both open, both closed and the applied short/stuck conditions produce invalid records. A fault on the already inactive wire can require the opposite position to detect. |
| Simulated GPIO levels | 0–3.3 V in the evaluated static ±12 V field faults. An external +12 V on NC with USB removed left the ideal logic outputs at 0 V. Real leakage, transient voltage, ESD and current on unpowered supply rails require measurement. |

The reported sweep uses a prescribed regulated voltage and simplified semiconductor switches. Bench acceptance depends on actual boost startup, ripple, diode drop, switch bounce and field-terminal waveforms under cable load. In particular, check that the regulator and input capacitor network satisfy the assumed ±0.10 V dynamic allowance at minimum USB input. [ngspice cases and corner calculation](park_check.py) · [Complete numerical results](review/signal-check.json)

## Assembly and fit

Fabricate a 1.6 mm, two-layer FR-4 board. The wetting converter and protection components populate the underside. Orient Pico pin 1 to board pad 1. Mount the two 20-contact socket strips first using the module to keep their rows parallel, then remove it while soldering the remaining joints. Inspect polarity of D1 and D2 and the pin-1 marks on U2/U3 before powering the bare carrier. The fab ZIP contains two copper, mask, paste and silk layers, the outline, plated and unplated drills, placement data and an IPC-D-356 test netlist. [Board BOM](bom.csv) · [Field and socket parts](field-parts.csv) · [Fabrication package](fab/gerbers-drill.zip)

The four Ø2.7 mm PCB holes are at X 3.5 and 46.5 mm, Y 3.5 and 60.5 mm measured from the upper-left corner. The populated tray occupies 68 × 82 × 22.95 mm. Its four external Ø3.3 mm holes or four side slots anchor it to a stationary surface. Four M2.5 screws hold the PCB onto the bosses. Select and check screw engagement on a printed sample. The board underside sits 6.0 mm above the tray floor. The 4.10 mm inductor envelope leaves 1.90 mm below it. Trim through-hole tails to a maximum projection of 2.0 mm. The checked underside footprints clear Ø2.10 mm solder-fillet envelopes by at least 1.615 mm and the four printed bosses by at least 8.027 mm. A 0.4 mm nozzle, 0.2 mm layers, three perimeters and 25% infill produced 70 continuous layers for the one-piece tray without generated supports. [Editable populated mount](review/Focus-reader.blend) · [Tray STL](review/reader-tray.stl) · [Fit and print checks](review/tray-check.json)

The combined workstation places the reader at (209, 118, 0) mm on the fixed bench. Its conservative box clears the retained Stage Y loom by 7.551 mm and the desktop hub by 13.930 mm in six recorded poses. Size the head harnesses and USB lead on the installed instrument, and check strain relief and manual access with the actual plugs fitted. [Installed workstation](../../design/hub-chassis/review/Installed-workstation.blend) · [Reopened placement audit](../../design/hub-chassis/review/placement.json)

## Commissioning

1. With motion power disconnected, verify isolation from both hard-limit pairs and check J1 and J2 continuity. Measure 10 kΩ directly at the disconnected fork. Inspect the underside for solder bridges, and confirm continuity of the 340 Ω combined COM limiter.
2. Apply current-limited USB power. Check 3V3, `WET_RAIL`, GP3 reset-low behavior, and COM in the off/on/off challenge with an actual field cable. Record min/max rail and terminal voltages with the switch in both positions. Measure current through each selected contact. Check slow and repeated USB startup, contact bounce, cable disconnect and supply removal.
3. Fit the acquired Pico H and run the USB reader firmware. With motors still isolated, capture clear and blocked optical observations. The nominal diode example gives 16.15 mA; representative clear and blocked inputs yielded 1,389 and 8 counts of contrast. Measure your unit’s full contrast, light leakage and first- versus last-phase settling. The reader rejects the simulated open end-of-line resistor, shorted receiver, open or bridged LED and low USB supply.
4. Manually move the mechanism through both switch states. Confirm the challenge masks, unplug the switch to verify an invalid result, and independently check the lower and upper hard trips at the main hub. Use the firmware procedure to bind fresh observations to the installed clamp and board. This reader supplies a positioning observation. Motor-energy interruption remains at the hub. [USB reader and commissioning commands](../../firmware/focus-sensor/README.md) · [Park mechanism tolerance limits](../../design/focus-park/README.md)

## Reproduce the verification

Run from this directory with KiCad 9, Python 3, ngspice and PrusaSlicer installed. The release ran KiCad 9.0.9 and matched 137 schematic pin assignments and 29 connected nets to the PCB. All 319 trace segments and 13 vias passed DRC with zero unconnected pads, ERC violations or schematic/PCB mismatches. The reports identify the native sources and the fab ZIP by SHA-256. [Electrical verification](review/verification.json) · [ERC](review/erc.json) · [DRC](review/drc.json)

```sh
python3 verify.py
python3 signal_check.py --ngspice ngspice
python3 tray_check.py --slicer prusa-slicer
```

Use `python3 verify.py --export` to regenerate the PDFs and fab ZIP after editing the native project. To rebuild the local tray following a footprint edit, run `export_mount.py` with KiCad's Python environment, then `blender -b --python-exit-code 1 --python mount.py` and repeat the tray and installed placement checks.
