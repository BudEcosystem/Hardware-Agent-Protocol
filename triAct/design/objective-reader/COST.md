# One objective reader and the two field cords

The 21 November 2026 India planning estimate adds **₹7,635.60–₹15,460.89 in hardware and fabrication** for the independent 4×, 10× and 40× objective reader. Allow an additional five to ten hours to populate the heads, wire the endpoint, fit the cuffs and check initial registration. At the existing rates this adds ₹2,500–₹10,000. Formal optical, mechanical and electrical qualification is a separate cost. [Editable workbook, Current build estimate tab](../../electronics/TriAct-build-cost-INR.xlsx) · [Objective kit design](README.md)

| New hardware or service for one kit | Quantity | Lower (₹) | Higher (₹) |
|---|---:|---:|---:|
| EE-SX1320 cut-tape forks at ₹117.746 each | 5 | 588.73 | 588.73 |
| Dedicated Raspberry Pi Pico H SC0917 | 1 | 477.75 | 477.75 |
| Microchip MCP3008-I/P ADC | 1 | 304.05 | 304.05 |
| OR1 carrier lot, headers, Pico sockets, five switches and passives | 1 lot | 1,870.41 | 2,571.41 |
| Five identical bare 1 mm sensor PCBs | 1 fabrication job | 550 | 1,600 |
| Twenty head leads, sleeving, ties, USB lead, JST housings and terminals, printed case and fixings | 1 lot | 994.66 | 1,518.95 |
| Three optical cuffs, sensor hanger and spring cover | 1 print job | 450 | 1,200 |
| Three vanes, three cams, ten field stops and a depth flag | 1 precision-cut lot | 1,500 | 4,000 |
| Spring, follower, guide bush, spacers and small fasteners | 1 lot | 900 | 3,200 |
| **Hardware and fabrication** | | **7,635.60** | **15,460.89** |

The first three lines total ₹1,370.53 at advertised distributor prices. They are purchasing snapshots with freight, duty, GST and stock subject to the actual order. The remaining lines combine editable fabrication allowances and advertised small-quantity parts. If a compatible fabrication panel can absorb the five new boards, enter only the incremental panel cost. Each fork has its own board and sensor. The original focus reader, the two brake forks and the AX05 pulley hanger already appear elsewhere in the budget. The reference parts identify one Lee CB0050C 09 E spring, 33 resistors and nine capacitors across the five channels and shared circuit. [Five-piece sensor listing](https://www.digikey.in/en/products/detail/omron-electronics-inc-emc-div/EE-SX1320/6600982) · [SC0917](https://www.digikey.in/en/products/detail/raspberry-pi/SC0917/16608257) · [MCP3008-I/P](https://in.element14.com/microchip/mcp3008-i-p/10bit-adc-2-7v-8ch-spi-16dip/dp/1627174) · [Wiring schedule](endpoint/wiring.csv) · [Printed parts](review/slices.json)

## Carrier revision and displaced costs

OR1 uses a separate 80 × 64 × 1.6 mm board. The prototype-fab cash allowance for five copies is ₹999–₹1,500. CircuitForge lists ₹999 plus applicable GST, with domestic shipping included. WAY2PCB lists ₹1,500 including GST, customs and delivery. Both offer one two-layer design within 100 × 100 mm. The five 1 mm remote head PCBs need their own process and remain in the earlier line. These are public service prices, subject to artwork review. [Board and fabrication data](../../electronics/objective-reader/README.md) · [CircuitForge offer](https://circuitforge.in/product/pcb-prototype-offer-5-boards-up-to-100-x-100-mm/) · [WAY2PCB offer](https://way2pcb.com/pcb)

| OR1 connector or terminal | Qty | INR per unit | Extended INR |
|---|---:|---:|---:|
| JST B4B-PH-K-S, straight board header | 5 | 19.11 | 95.55 |
| JST PHR-4 housing | 5 | 9.51 | 47.55 |
| JST SPH-004T-P0.5S contact for 30 AWG | 20 | 13.57 | 271.40 |
| Samtec SSQ-120-01-T-S 20-way Pico socket | 2 | 312.93 | 625.86 |
| **Connector basket** | | | **1,040.36** |

The two credits are ₹100–₹250 for the previous perfboard and ₹150–₹300 for the earlier generic plug allowance. The net change is **₹1,789.36–₹1,990.36**. Rows 55–63 of the workbook expose each unit price, batch and credit. A landed override on the carrier or harness line replaces its whole lot. The initial five to ten hours already include soldering, harnessing and checkout. [Board header](https://www.digikey.in/en/products/detail/jst-sales-america-inc/B4B-PH-K-S/926613) · [Housing](https://www.digikey.in/en/products/detail/jst-sales-america-inc/PHR-4/608606) · [Cut-tape contact](https://in.element14.com/jst-japan-solderless-terminals/sph-004t-p0-5s/contact-crimp-receptacle-32-28awg/dp/1830762) · [20-way socket](https://www.lioncircuits.com/parts/SSQ-120-01-T-S)

## Finished objective-reader wiring and case

The twenty cut blanks total 5.725 m. Buying one 2 m pack of each color at ₹71.33 costs **₹285.32** and leaves 2.275 m for repairs. At the same rate the cut blanks use ₹204.18 of wire, rounded to the nearest paisa. The remote head ends are soldered. Only the five carrier ends need housings and crimp contacts. [Cut list by pin](../objective-harness/review/cut-list.csv) · [Adafruit 30 AWG wire at DigiKey India](https://www.digikey.in/en/products/detail/adafruit-industries-llc/2002/6827149)

| First-build purchase | INR |
|---|---:|
| Four color packs of wire | 285.32 |
| One 2 m, 8 mm braid and one pack of 100 ties for seven restraints | 113.90 |
| One 30 cm Micro-B data lead | 41.99 |
| Packs of three screw sizes and M2.5 nuts | 140.00 |
| **Purchased parts before delivery** | **581.21** |

The base and lid use 94.50 g of PETG including support. The slicer predicts 7 h 51 min of machine time. The material charge from an existing spool at ₹1/g is **₹94.50**. The higher estimate uses ₹6/g, or **₹567**, for a print service. At the supplier rate recorded in the workbook, ₹5.50/g, the same mass would cost ₹519.75 at pickup or ₹598.75 with standard delivery. Actual pricing depends on the shop’s sliced mass and finish. Four M2.5 × 12 screws secure the board, two M2.5 × 10 screws close the lid and one M3 × 12 screw shares a hub mounting post. The six small screws each use a captured nut. [Print jobs](../objective-carrier/review/slices.json) · [Printing service](https://x3dstudios.com/in/about) · [M2.5 × 12](https://www.fastdep.in/product/allen-socket-head-screw-m2-5x12mm/) · [M2.5 × 10](https://www.fastdep.in/product/allen-socket-head-screw-m2-5x10mm/) · [M3 × 12](https://www.fastdep.in/product/allen-socket-head-screw-m3x12mm/) · [Nuts](https://www.fastdep.in/product/hex-nut-m2-5/)

The loom and case come to ₹675.71 with filament on hand or ₹1,148.21 with the service allowance. The earlier non-JST provision was ₹350–₹1,200. Raising its lower end by ₹325.71 and retaining the higher allowance gives **₹994.66–₹1,518.95** after adding the five housings and twenty terminals once. The estimate assumes a combined parts order. DigiKey lists a ₹1,200 delivery charge for a separate INR order below ₹7,000. The short USB lead has nominal plug envelopes that need checking on the purchased cable. [Braid](https://roboticsdna.in/product/nylon-8mm-expandable-braided-sleeve-for-wire-protection-2m-length/) · [Tie pack](https://electronicspices.com/product/2-5mm-x-100mm-black-color-multi-purpose-self-locking-nylon-66-industrial-grade-cable-tie-pack-of-100pcs) · [USB data cable](https://roboticsdna.in/product/usb-to-micro-usb-data-cable-30-cm/) · [DigiKey India freight](https://www.digikey.in/en/help-support/delivery-information/delivery-time-and-cost)

## Loader cover and rear cable shoe

The centered 250 × 210 mm PETG jobs consume 226.39 g for the cover, including 21.37 g of supports, and 4.93 g for the shoe. A ₹1,000/kg planning price corresponds to **₹231.32 of filament** or **₹1,000 cash** if buying a new kilogram spool. PrusaSlicer estimates 17 h 56 min 28 s of machine use in total. The current build assigns these parts to the loader mechanics allowance and assumes **₹0 incremental charge**. A fabrication quote should include machine occupancy, adhesion material, support removal and failed prints if applicable. [Cover job](../loader-cover/review/print-consumption.json) · [Shoe job](../loader-cable-guide/review/print-consumption.json)

## Field cords in the same forecast

| Material or fabrication | Lower (₹) | Higher (₹) |
|---|---:|---:|
| NorComp socket, complete hood and two female panel jackposts | 3,225.14 | 3,225.14 |
| Two Binder panel connectors | 1,676.59 | 1,676.59 |
| Two Binder cable connectors | 2,853.76 | 2,853.76 |
| 0.626 m of Belden 1401A, assuming a local short cut | 915.09 | 1,768.37 |
| Two whole metres of LAPP 0031322 for the 1.60 m cut | 548.96 | 936.98 |
| Inlet bracket, restraints, crimp parts and internal conductors | 950 | 2,800 |
| Incremental cable-shop fabrication and continuity checks | 1,200 | 3,800 |
| **Gross one-build basket** | **11,369.54** | **17,060.84** |
| Credit for generic harness materials in the existing budget | **−2,000** | **−4,000** |
| **Increment above existing provision** | **9,369.54** | **13,060.84** |

The HD44 prices are US$20.79 for the 180-M44-203L001 socket, US$12.84 for the 959-025-030R121 hood with its clamp and male screws, and US$0.34 each for two SFSO4403NR posts supplied for trimming. The estimates use ₹94/US$ and ₹104/€, editable from the workbook. The existing fixed PCB connector stays in the base hardware. [Socket](https://www.digikey.com/en/products/detail/norcomp-inc/180-M44-203L001/1812447) · [Hood](https://www.digikey.com/en/products/detail/norcomp-inc/959-025-030R121/5250528) · [Jackposts](https://www.digikey.com/en/products/detail/norcomp-inc/SFSO4403NR/5972955) · [Bank exchange-rate reference](https://centralbankofindia.co.in/sites/default/files/2026-11/Card%20Rate%20for%2020.11.2026.pdf)

The fixed Binder sockets are listed at ₹871.45 and ₹805.14 before GST. The field plug pair is €13.58 plus €13.86 before VAT. Existing AX09 splices and electronics retain their original budget. Incremental purchased fabrication includes the precision termination and continuity work specific to the new connectors. General equipment assembly and first checkout stay in the existing labour rows. The ₹2,000–₹4,000 credit is an editable allocation within the ₹7,000–₹18,000 generic hub, connectors and harness line. The earlier workbook did not price that share separately. Cells I13 and I16:I24 accept net harness and per-unit objective landed quotes respectively, including explicit zeros. [Binder hub socket](https://in.rsdelivers.com/product/binder/09-0124-00-06/binder-circular-connector-6-contacts-panel-mount/2616203) · [Loader inlet](https://in.rsdelivers.com/product/binder/09-0123-00-06/binder-circular-connector-6-contacts-panel-mount/2616118) · [Male field plug](https://www.evg.de/en/99_5621_00_06-binder_kabelstecker) · [Female field plug](https://www.evg.de/en/99_5622_00_06-binder_kabeldose)

The short Belden cut still needs a local quote. The bounds use two historical US pricing references of $4.74 and $9.1598 per foot. The manufacturer's 500 ft and 1,000 ft put-ups matter when stockists cannot cut a short length. At ₹94/US$, a full 500 ft purchase at those historical anchors would consume **₹2,22,780–₹4,30,511** before freight and taxes, with nearly the entire spool left for future builds. The 1,000 ft examples double those figures. Replace the cut charge with the actual reel quote if bulk purchase is unavoidable. [Historical US MSRP](https://www.insight.com/content/dam/insight/en_US/ips/pdfs/Belden%20MSRP%20Report%20%28DIR-TSO-2675%29.pdf) · [June 2021 price per thousand feet](https://www.networkcablingservices.com/wp-content/uploads/2021/07/Belden.pdf) · [Belden factory lengths](https://www.mouser.com/datasheet/2/46/1401A-966263.pdf)

TME lists LAPP 0031322 by the whole metre at US$2.92/m. The Indian list gives ₹468.49/m before tax. Both scenarios buy two metres. RS India also lists a complete 50 m reel at ₹19,341.29 before GST or ₹22,822.72 including GST. Freight, duty, taxes and the seller's minimum order value still depend on the actual purchasing channel. [TME metre sale](https://www.tme.com/in/en/details/li2ycy-tp4x2x0.22/multicore-cables-shielded/lapp/0031322/) · [LAPP India price list](https://jaipurscientifics.com/priceList/electrical/lapp.pdf) · [RS India reel](https://in.rsdelivers.com/product/lapp/0031322/lapp-unitronic-series-data-cable-4-pairs-022-mm-50/8079029)

A separate purchase study found a three-foot 3M 3600B/50 cut for ₹3,152.85 before final taxes and delivery. Replacing just the historical Belden consumption charge would bring both leads’ net increment to ₹11,607.30–₹14,445.32 and the assembled prototype baseline to ₹2,05,242.22–₹3,97,271.82 before cartridge machining. This scenario assumes the small machined or moulded grip sleeve fits within the relief allowance. It requires physical harness qualification. [One-build purchasing and fit study](../stand-cable-sourcing/README.md)
