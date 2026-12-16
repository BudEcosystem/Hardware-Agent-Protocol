# One-build stand harness using a three-foot cut

DigiKey lists **3M 3600B/50 100SF** by the foot on a continuous spool. For one stand select **19-3600B/50100SF-DS-ND**, enter **3 feet as one length**, and allow **₹3,152.85** for cable before final delivery charges and tax. The Indian listing showed ₹1,050.95 per foot, and the distributor’s cut-stock listing showed 90 ft available and a five-foot price break when checked on 21 November 2026. The purchased 0.9144 m leaves 0.2889 m beyond the longest 0.6255 m path, which already includes 90 mm for dressing and terminations. The original Belden 1401A study has a manufacturer-listed 500 ft minimum standard package. A one-build cut of that exact cable still needs a supplier. [DigiKey India length options and price](https://www.digikey.in/en/products/detail/3m/3600B-50-100SF/1190460) · [Exact continuous cut-stock SKU and order unit](https://www.digikey.com/en/products/detail/3m/3600B-50-100SF/28176416) · [Belden factory lengths](https://www.mouser.com/datasheet/2/46/1401A-966263.pdf)

The independent editable assembly fits the alternative jacket, clamp sleeve and moulded relief onto the covered dry workstation. The shelf, reader, optics, programmed port numbers and both field connectors retain their existing positions. Each RS-485 pair and each VM/return pair stays together. The 50-conductor construction provides 44 terminated cores and six individually insulated spares. The stripe colours change with this purchase, so the alternative has its own cup-by-cup schedule. For example, AX01 P/N on socket cups 3/4 uses black/red and red/black. Fold and bond the braid to the conducting backshell at the hub. The standard cable has no drain wire. Ring out both ends and the isolated spares before energising. [Editable Blender assembly](review/3M-stand-trial.blend) · [50-core wire schedule](review/3M-pin-to-pair.csv) · [3M TS-0388, connector colours and construction](https://multimedia.3m.com/mws/media/22279O/3m-round-shielded-jacketed-disc-wire-cable-3600x-series.pdf)

## Installation and service geometry

The 3M cable has an 8.128 mm nominal OD and a 7.620–8.636 mm drawing tolerance. NorComp’s 45° hood accepts 4.8–11.0 mm cables. The purchased clamp and upper casting can leave a gap around the smaller bare jacket at the inherited setting. Slide a **10.0 mm OD × 16 mm long compliant sleeve** onto the lead before soldering. Size its bore to the measured jacket. The saved nominal model uses an 8.128 mm installed bore. The new Ø8.76 mm jacket seat in the fixed moulded transition mates with a matching tapered boot. The sleeve material, moulded adhesion, jacket ovalisation and acceptable clamp torque require trials. [NorComp 959-025-030R121](https://content.norcomp.net/rohspdfs/BackShells/95Y/959-025-030R121.pdf) · [Purchased hood and connector geometry](../stand-umbilical/README.md)

| Checked on the saved assembly | Result |
|---|---:|
| Clamp travel from vendor STEP display position | 2.55 mm |
| Nominal undeformed sleeve overlap at clamp / upper shell | 0.450 / 0.291 mm |
| Minimum naked-jacket clearance to rigid metal at largest specified OD | 0.232 mm |
| Internal sleeve swept-box clearance to the independently moving EXT lead | ≥42.50 mm |
| Free jacket’s inward radial margin to original 36-sided sheath facets at maximum OD | ≥0.995 mm |
| Transfer stroke checked, sampled every 0.05 mm | 0–22 mm, 441 poses |
| Smallest sampled bend radius at *inside* of largest jacket | 110.448 mm |
| Change in calculated sheath length over withdrawal | <0.000001 mm |

The static check reopened 3,414 visible mesh instances. The sleeve contacts the two intended clamp surfaces. The fan-in relief embeds in the moulded transition. The jacket clears the rigid hood, new fan-in seat and other visible objects. The free lead follows the constant-length path of the original. The curvature calculation uses the extrema on each cubic at every sampled withdrawal. The diameter reduction gives room at the known neighbours throughout the inherited path. The analysis assumes that path is supported at both ends. Actual weight, handling and a free-hanging lead can change it. [Saved measurements and component hashes](review/study.json) · [Original lead and service geometry](../stand-umbilical/review/registration.json)

NASA’s general harness workmanship table gives 10 × OD as an optimum bend for a harness of small conductors without coax. At the supplier’s maximum OD this gives **86.36 mm**. The predicted inside radius also clears the prior stand design floor of 107.95 mm by **2.50 mm**. The 3M drawing gives no cable-specific minimum loaded radius or flex-life rating. To release this lead, measure its *installed* inside radius at rest and throughout unplugging and establish retention and repeated-use behaviour. The 107.95 mm requirement comes from the retained stand design. [NASA-STD-8739.4A, table 7-1](https://standards.nasa.gov/sites/default/files/standards/NASA/A/4/nasa-std-87394a_w_change_4_0.pdf) · [3M cable drawing](https://multimedia.3m.com/mws/media/22279O/3m-round-shielded-jacketed-disc-wire-cable-3600x-series.pdf)

## Power, heat and differential signaling

The cable uses 28 AWG, seven 0.127 mm tinned-copper strands per core, a foil and a 90% tinned braid. The manufacturer lists a US CL2 cable rating of 75 °C. The study sets a **lot-acceptance maximum 0.245 Ω/m per wire at 20 °C** for the cold copper resistance. This limit and a 0.50 A continuous conductor budget are harness design inputs. Verify each actual conductor before termination or use a four-wire fixture of known contact resistance on the finished assembly. [3M drawing](https://multimedia.3m.com/mws/media/22279O/3m-round-shielded-jacketed-disc-wire-cable-3600x-series.pdf) · [Card current limits and power allocation](../../electronics/axis-power/README.md)

| Stand operating calculation | Result |
|---|---:|
| Selected motor feed / one pod’s logic feed | 0.2985 / 0.1000 A nominal |
| Selected axis shared return, one motor grant | 0.3985 A nominal, 0.4583 A at +15% |
| Maximum motor drop at nominal currents, 60 °C conductor and 10 mΩ per HD contact | 0.1306 V |
| Motor voltage for 10.8 V at the hub lead origin, +15% current case | ≥10.6498 V |
| Extra series resistance in a focus end loop, same hot scenario | 0.2420 Ω |
| Longest pair capacitance / propagation delay | 37.97 pF / 3.47 ns one way |

The 10.6498 V is a harness-only estimate. The actual motor rail must exceed the firmware’s 9.3 V threshold **at the pod under load**, including other connectors, fuses, the relay, supply sag and motor turn-on. The general Mueller cable-reference table gives 3.8 A for 0.08 mm² and an 18% factor for 60 loaded cores at 20 °C. Taking all 50 cores at the next larger group gives **0.684 A**. An engineering heat-headroom screen with a conservative 70 °C conductor ceiling gives **0.530 A at 40 °C ambient** using a factor of √((70−40)/(70−20)). The reference table applies to generic cables. 3M does not specify ampacity or temperature rise for this cable inside this boot. Instrument the shared return, clamp, pod connector and transition at worst ambient, both normal and current-limited, before accepting continuous power. [Mueller current and loaded-conductor tables](https://www.muellergroup.net/technical/Current%20Ratings.pdf) · [Firmware voltage threshold](../../firmware/pod.h)

The balanced pair is nominally **91 Ω**, with 60.7 pF/m and 5.54 ns/m. The existing links have 120 Ω terminations at each end, so the ideal far-end reflection coefficient is **+0.137**. Worst modeled round-trip propagation is 6.93 ns, about **2.9%** of a 240 ns edge and 0.08% of an 8.68 µs bit. The point-to-point 115,200-baud links have slew-limited TI ISO1410 and SN65HVD72 drivers. These calculations support a trial with the existing terminations. Check differential amplitude, ringing, common mode and CRC under loaded motor switching in both directions on all eight links before adopting it. [TI ISO1410 switching characteristics](https://www.ti.com/lit/ds/symlink/iso1410.pdf) · [TI SN65HVD72](https://www.ti.com/lit/ds/symlink/sn65hvd72.pdf)

## One-build cost and reproduction

The 3M cut adds ₹2,237.76 to the low scenario and ₹1,384.48 to the high scenario compared with the prorated Belden allowance. With the housed OR1 carrier and its wired readhead, this gives **₹1,83,742.22–₹3,09,271.82 hardware and fabrication**, or **₹2,05,242.22–₹3,97,271.82 with assembly and first checkout**, before precision machining the nine operating cartridges. With the current machining allowances, the assembled prototype with this cable costs **₹2,23,242.22–₹4,73,996.82**. This scenario absorbs the small sleeve in the existing relief-material allowance. It excludes uncharged tax, freight, physical qualification and any first-article tooling or rework over that allowance. The main workbook retains the established stand design as its default. [Cost basis and editable workbook inputs](../objective-reader/COST.md)

Run with Blender 4.5 LTS from the repository root.

~~~sh
D=triAct/design/stand-cable-sourcing
blender -b --python-exit-code 1 -P "$D/build.py"
blender -b "$D/review/3M-stand-trial.blend" --python-exit-code 1 -P "$D/check.py"
~~~
