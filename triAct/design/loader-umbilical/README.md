# Six-contact loader field lead

The separate field cord connects the hub’s six-contact EXT port to a new fixed inlet under the cassette service deck. It carries housekeeping, RS-485 and switched motion power. The left-hand slide loader, stand mechanisms, right-hand hub and AX09 split remain in their approved positions. The service lead is a drawing-based design for a dry bench. No connector, harness or power stage has been physically commissioned.

Open the [editable assembly](review/Loader-umbilical.blend), [mechanical report](review/fit.json), [electrical check](review/electrical.json) or [centerline in workstation coordinates](review/field-centerline.csv). Blender units are millimetres. The design derives from the full [dry workstation](../dry-workstation/review/Dry-workstation.blend), SHA-256 `8516115e488be376bc8aa5d54e44b4d8d89bb9b866f492d20586c56b55689ace`. The [cabled workstation](review/Cabled-workstation.blend) carries the same lead and machining into the released reader dock and 44-contact stand cable assembly. The [merge receipt](review/merge.json) records both donor files and every superseded part. [Field cord overview](review/field-lead.jpg) · [Loader inlet](review/loader-inlet.jpg) · [Hub socket](review/hub-socket.jpg)

## Cable and connector selection

Both ends use Binder's keyed 06-a DIN insert. The cable plugs have different sexes. This leaves a recessed female panel at the source. Contact numbers below follow the manufacturer’s plug-in-side views. The solder-side pattern is mirrored.

| Position | Manufacturer article | Envelope used |
|---|---|---|
| Hub rear socket | [Binder 723, 09 0124 00 06](https://www.binder-connector.com/en/products/miniature-circular-connectors/m16-ip67/09-0124-00-06-m16-ip67-female-panel-mount-connector-contacts-6-din-unshielded-solder-ip67-ul) | M18 × 0.75 panel thread, 1–5 mm panel, recessed M16 interface |
| Hub-end cable plug | [Binder 423, 99 5621 00 06](https://www.binder-connector.com/en/products/miniature-circular-connectors/m16-ip67/99-5621-00-06-m16-ip67-male-cable-connector-contacts-6-din-60-80-mm-shieldable-solder-ip67-ul) | Male contact insert, approximately 62 mm overall, 6–8 mm gland |
| Loader-end cable plug | [Binder 423, 99 5622 00 06](https://www.binder-connector.com/en/products/miniature-circular-connectors/m16-ip67/99-5622-00-06-m16-ip67-female-cable-connector-contacts-6-din-60-80-mm-shieldable-solder-ip67-ul) | Female contact insert, approximately 58 mm overall, 6–8 mm gland |
| Loader fixed inlet | [Binder 723, 09 0123 00 06](https://www.binder-connector.com/en/products/miniature-circular-connectors/m16-ip67/09-0123-00-06-m16-ip67-male-panel-mount-connector-contacts-6-din-unshielded-solder-ip67-ul) | M18 × 0.75 panel thread, 1–3 mm panel, external shroud protrudes 9.5 mm |

Use LAPP UNITRONIC Li2YCY (TP) 0031322. Its nominal OD is 7.3 mm. The 4 × 2 × 0.22 mm² screened cable fits both 6–8 mm glands. Follow the actual plug assembly instructions for sheath stripping, conductor and shield preparation, grommet and nut tightening. Use the plug shielding clamp at the hub and measure its bond to chassis. Trim and sleeve the screen at the loader end. Keep the screen electrically independent of both power returns. Each Binder solder termination is rated up to 0.75 mm². The motion contacts each take two 0.22 mm² cores. Qualify the double-conductor solder fill and strain relief using the actual parts. [LAPP cable dimensions and construction](https://products.lappgroup.com/online-catalogue/data-communication-systems/low-frequency-data-transmission-cables/low-capacitance/unitronic-li2ycy-tp.html?type=1664268841) · [Core colour sequence](https://imager.lapp.com/e/lapp/cy37ARiqM_0KKX0I8Pbcqg~~/T9_Core_ID_code_as_per_VDE_colour_code_int.pdf)

| Contact | Field conductor | Loader destination |
|---|---|---|
| 1 | Pair 1 white, housekeeping + | HK12 WAGO port 1. Port 2 feeds loader J1.1 and port 3 feeds AX09 J3.1. |
| 2 | Pair 1 brown, housekeeping return | HRET WAGO port 1. Port 2 feeds loader J1.2 and port 3 feeds AX09 J3.2. |
| 3 | Pair 2 green, RS-485 positive | Loader J1.3 |
| 4 | Pair 2 yellow, RS-485 negative | Loader J1.4 |
| 5 | Pair 3 grey and pair 4 blue, motion + | Loader J1.5 |
| 6 | Pair 3 pink and pair 4 red, motion return | Loader J1.6 |

Use two continuous AWG 24 Alpha 6712 tails from the inlet HK cups to the existing WAGO 221-413 ports. The CAD represents each continuous inlet-to-WAGO conductor in two sections with a shared position and tangent below the front deck edge. Each WAGO’s second port feeds the corresponding J1 contact with one AWG 22 Alpha 3071 wire. The four remaining inlet cups each feed J1 with one AWG 22 conductor. Wire 3071 has 2.29–2.49 mm OD, inside the 1.7–3.0 mm range of the JST SVH-21T-P1.1 crimp. The two WAGO-to-J3 branches use the same AWG 24 wire. Four original schematic wire routes had centerline bends of 0.63–1.94 mm. Their replacements use the same WAGO and PH cavities with larger service loops and two local deck feedthroughs. The loader board still feeds the separate AX09 J1 from J2 with its original seven-way plug. No takeoff wire bridges the switched supply to housekeeping. [JST VH crimp and housing](https://www.jst.com/wp-content/uploads/2021/08/eVH.pdf) · [Alpha 3071](https://www.alphawire.com/disteAPI/SpecPDF/DownloadProductSpecPdf?productPartNumber=3071) · [Alpha 6712](https://www.alphawire.com/disteAPI/SpecPDF/DownloadProductSpecPdf?productPartNumber=6712) · [WAGO 221-413](https://www.wago.com/global/installation-terminal-blocks-and-connectors/compact-splicing-connector/p/221-413) · [Existing AX09 takeoff](../../electronics/axis-power-loader/harness.csv)

## Installation

The finished hub panel plane is at (358, 55.2, 123) and faces +Y. Its 2.6 mm plate receives a 1.5 mm proud flange. The derivative adds the orientation nib to its original double-D bore. The previous loader LINK marker at (−284, −39, 12) was a small housing with an approximately 11 mm opening. An M18 double-D hole would break through its top and base. The fixed alternative faces −X at (−384, 32, 16). A 2 mm bent aluminium bracket spans 38 mm in Y and extends 48.5 mm under the stationary electronics deck. Two Ø3.3 mm holes at (−339.8, 20) and (−339.8, 44) receive M3 through-fasteners. Register the inlet to the bottom R2 feature, fit its locknut on the inner face, provide two protected 2 mm feedthroughs at X−328.6 by Y146.8 and 161.0, and provide a 4.4 × 1.5 mm edge relief in the front deck lip for the two fine housekeeping wires. The face profile models the nominal sheet envelope. Confirm inside bend radius, alloy, fastener access and antirotation torque on the actual tray.

The upstream hub drawing has an unresolved production dependency. Its original J24 route represents six wires with a single 4.3 mm OD tube and about a 3.1 mm minimum centerline radius. The six short drawing tails in this model register the changed socket to that tube. The original hub loom does not establish clearance or bend compliance for six properly crimped VH wires. Build or reroute that short loom separately before releasing a complete powered connection from the hub PCB.

## Saved-assembly evidence

| Check | Result |
|---|---|
| Field lead and host travel | 141 new solids. The independent EXT donor has 3,207 other visible host solids and the combined reader/HD44 model has 3,196. The checks found zero unplanned intersections. The fixed EXT parts keep at least 50.71 mm from the continuously swept stage, brake, glass and six-slot cassette envelopes. [Native donor](review/fit.json) · [Combined workstation](review/combined-fit.json) |
| External cable | 1,459.26 mm of exposed centerline, with both ends independently pulled by up to 16 mm. Three R132 plan bends and a smooth vertical approach retain length. The sampled minimum centerline radius is 123.87 mm. The continuous lower bound for the inside of the jacket is 118.43 mm, above 15 × 7.3 = 109.5 mm for occasional flex. At rest the back route lies 0.20 mm above an ideal flat bench. Allow it to rest and measure real sag. |
| Clearance during service | The cable stays at least 28.72 mm outside the original stand/loader surfaces over both independent strokes. The cubic stand-lead envelope and its complete purchased hood are checked separately over their own 22 mm withdrawal. The two rigid service assemblies keep at least 20.00 mm apart; the EXT jacket to HD44 assembly has a simultaneous worst-case lower bound of 10.10 mm. [Two-file check](review/neighbor.json) |
| Rigid plug extraction | Each plug travels straight outward 16 mm after unscrewing. The hub’s nominal minimum projected metal-to-cutout margin is 0.410 mm. The loader’s closest axial slab gap is 1.18 mm and its plug remains 6.72 mm above the bench. The checker uses the full circular sweep of each part against projected host triangle slabs. [Continuous rigid sweep](review/rigid-service.json) |
| Contact clocking | All 12 pin/socket axes register. Modelled axial overlap is 4.03 mm hub-side and 7.16 mm loader-side. A 180°-clocked insert clashes with the polarization key at both ends. Thread pitch is 0.75 mm. The 0.035 mm radial gap is a drawing-model allowance. Spring contact pressure, shroud fit, dielectric gaps, insertion force and contact resistance need actual vendor parts. |
| Internal wires | The 12 insulated CAD paths terminate at the unchanged WAGO, six-way VH and two-way PH locations. The minimum measured inside radius is 6.06 mm for AWG 24 (required 5.715 mm) and 12.70 mm for AWG 22 (required 12.446 mm). The wire check includes pairwise clashes, not just an extruded envelope. |

The connector models use the manufacturer's scale drawings, front-face numbering, panel cutouts, electrical ratings and purchase identifiers. The metal profiles, insulator lengths and contact pitch are drawing-based fits. The nominal helix checks mate the modeled profiles while moving the collar at its lead. Body tolerances, exact vendor thread forms and contact spring mechanics require gauging on samples. This study releases a physical routing candidate for a static dry bench, with fit, strain relief, wear and temperature still subject to commissioning.

## Power and data

The external cable calculation limits each conductor to 1.60 m including termination allowance. It uses 93 Ω/km at 20 °C, a copper temperature coefficient of 0.00393/°C, 60 °C copper and a measured acceptance budget of 10 mΩ per mated contact including its joints. Each complete circuit crosses four mated contacts. The maximum calculated panel-to-panel drop is 0.139 V at the nominal 0.36 A housekeeping limit and 0.423 V at the nominal 1.99 A motion limit. A 10.8 V minimum at the loader socket therefore requires at least 10.939 V and 11.223 V respectively at the matching hub socket circuit. The internal harness, protection and converter drops require separate measurement. The model estimates 0.113 V on the external lead at the documented 0.2942 A housekeeping operating point and 0.101 V for the AX09 converter’s 0.4773 A near-limit motion load; the latter excludes other concurrent loader motion currents. [LAPP conductor data](https://vn.lapp.com/en/products/0031322) · [Power source](../../electronics/hub-controller/README.md) · [AX09 operating-point assumptions](../../electronics/axis-power-loader/review/verification.json)

Each contact is rated 5 A. As a preliminary cable screening calculation, LAPP’s small-conductor reference table gives 3 A for 0.14 mm² with its applicable 30 °C installation conditions. Applying the conservative ten-loaded-core factor of 0.55 gives 1.65 A per core for this comparison. Require ≤60% of the motion current through either parallel core, or at most 1.194 A per core at 1.99 A. Ring out each parallel branch separately before grouping the conductors. A single broken core can put the entire current on its partner. Verify sharing, actual jacket temperature at the installed ambient and both rails under simultaneous load. The tabulated screen is not a tested ampacity for this finished cord. [LAPP T12 current ratings and installation factors](https://products.lappgroup.com/fileadmin/catalog/en_T_pdf/T12_Current_ratings__basic_table_int.pdf)

The pair is specified at 100 ±15 Ω above 1 MHz. The two frozen boards terminate at 120 Ω (hub R44 and loader R1). Relative to the cable, the nominal single-end reflection coefficient is 0.091 and the worst catalog-endpoint value is 0.171. Preserve pair twist up to the termination. Test the complete 115200-baud differential link for errors, common-mode disturbance and waveform margin with the motors energized. Isolate both supply branches before unscrewing either plug. A torque stop leaves housekeeping energized. The connector family’s IP rating does not establish the sealing of a modified bench assembly. [Binder use and assembly instructions](https://www.binder-connector.com/en/products/miniature-circular-connectors/m16-ip67/99-5621-00-06-m16-ip67-male-cable-connector-contacts-6-din-60-80-mm-shieldable-solder-ip67-ul)

## Reproduce

Run from the repository root with Blender 4.5 LTS and Python 3.

```sh
d=triAct/design/loader-umbilical
blender -b --python-exit-code 1 -P "$d/build.py"
blender -b "$d/review/Loader-umbilical.blend" --python-exit-code 1 -P "$d/verify.py"
python3 "$d/electrical.py"
blender -b "$d/review/Loader-umbilical.blend" --python-exit-code 1 -P "$d/service.py"
blender -b "$d/review/Loader-umbilical.blend" --python-exit-code 1 -P "$d/neighbor.py"
blender -b --python-exit-code 1 -P "$d/merge.py"
blender -b "$d/review/Cabled-workstation.blend" --python-exit-code 1 -P "$d/verify.py" -- --output "$d/review/combined-fit.json"
blender -b "$d/review/Loader-umbilical.blend" --python-exit-code 1 -P "$d/render.py"
```
