# Objective reader enclosure

The 80 × 64 mm objective acquisition board mounts on the rear-left corner of the desktop hub. Five labelled openings face the microscope. The USB data plug exits towards the operator, behind the original front controls. The complete assembly keeps the covered workstation’s **989.65 × 487.15 × 342.80 mm** occupied envelope with the cables parked. The carrier detaches with one screw after the leads are disconnected. [Editable workstation](review/Objective-carrier-workstation.blend) · [Operator view](review/operator.png) · [Closed enclosure](review/carrier.png) · [Open enclosure](review/open.png)

## Board, plugs and mounting

KiCad supplied the exact outline, 1.60 mm board thickness, drilled pads, four Ø2.70 mm mounting holes, all footprint datums and twenty sensor contact centers. The board top lies at Z177 mm. At a KiCad location (u,v) in millimetres from the upper-left, world XY is (288−u, −23+v). The four bosses register on a 74 × 58 mm pattern. The printed floor leaves 7.60 mm below the bare board for solder tails. The model includes all connectors, the socketed Pico H, forty individual header pins, the MCP3008 DIP and the surrounding passives. Small body details, spring contacts and final solder fillets have been simplified for fit checking. [Native PCB](../../electronics/objective-reader/objective-reader.kicad_pcb) · [Footprint and pad extraction](review/kicad-datums.json) · [Assembly BOM](../../electronics/objective-reader/assembly.csv)

| Interface | Installation dimension or service requirement |
|---|---|
| Pico H | Two Samtec SSQ-120-01-T-S vertical sockets. The model uses an 8.51 mm socket body, 2.64 mm solder tails, a 2.54 mm Pico pin spacer and a 21 × 51 mm module. With the USB lead removed, lift the module 12 mm to clear its sockets. [Samtec drawing](https://suddendocs.samtec.com/prints/ssq-mkt.pdf) · [Raspberry Pi Pico drawings](https://datasheets.raspberrypi.com/pico/pico-datasheet.pdf) |
| Five optical leads | J1 4×, J2 10×, J3 40×, J4 PHASE and J5 SEAT. Each B4B-PH-K-S accepts a PHR-4 housing with four SPH-004T-P0.5S contacts. The mated height is 8 mm. The five housing rows are 12 mm apart. The shrouds reject a reversed housing in CAD. All five channels use the same housing, so label both ends and confirm identity by covering each fork in turn. [JST PH drawing](https://www.jst.com/wp-content/uploads/2025/06/ePH.pdf) · [Endpoint service and installation](../../electronics/objective-reader/README.md) |
| Cable egress | Each 7 mm wide top-open U-slot has a matching support shelf and two apertures for a 2.5 mm tie. Wire exits from J1 to J5 lie at Y −16, −4, 8, 20 and 32 mm. The slot centers lie at X201, Z195 mm. With the lid and local restraint released, each plug lifts 8 mm. [20 outlet coordinates and restraint datums](review/harness-interface.json) · [Five complete field leads](../objective-harness) |
| USB | The source cable is a USB 2.0 A to Micro-B data lead with a 0.30 m nominal length. The native includes a representative 11 × 6.2 mm overmold through a 16 × 10.2 mm opening, Ø3.5 mm cord and external strain tie. Developed length is 300.07 mm, minimum sampled centerline radius 29.85 mm and jacket-to-roof vertical gap at least 0.66 mm. The parked Type-A overmold rests on the hub. Check the purchased plug, boot, host reach and bend requirement. L-com permits variation in undimensioned features. [L-com overall length and pinout](https://www.mouser.com/datasheet/2/1641/CSMUAMICB_03M_2D-3556476.pdf) |
| Hub fixing | One M3 × 12 socket screw replaces the head-only screw representation at world (200,41). The Ø6.10 mm printed register fits the existing Ø6.70 mm recess. A side tongue gives nominal 0.25 mm lateral registration at the hub wall. The existing aluminum post has 4.85 mm nominal thread engagement and approximately 2.65 mm below the screw tip. Inspect post thread depth, head seating, side-wall fit and loaded resistance to yaw. The nominal major-diameter envelope has no modeled thread flanks. [Original hub construction](../hub-chassis/README.md) · [Measured registration](review/fit.json) |

The enclosure sits above the hub's side ventilation slots. The lid carries five channel marks visible from above. The field-lead derivative adds the actual twenty wires to this exact native. The local carrier file includes the mating PH bodies and crimp envelopes so both assemblies can be inspected separately. Before use check continuity and channel assignment end-to-end, USB communication, enclosure temperature and hub exhaust temperature under representative simultaneous use. The loose USB host end shown on the roof needs a reachable host port in use. [Complete field harness](../objective-harness) · [Hub vent placement](../hub-chassis/build.py)

## Assemble and service

1. Print the base upright and the lid top face down, as supplied. Remove support from the base, the six captive nut seats, the USB saddle, the five open channels and the fork tie apertures. Fit four ordinary 5 mm across-flats M2.5 hex nuts under the board bosses and slide two M2.5 nuts into the lid posts. Check the screw passages after printing.
2. Set the board onto its bosses. With the Pico and cable plugs removed, start above the final datum displaced 2.5 mm toward +X. Lower to 4 mm above the seats, move −2.5 mm in X, then lower the final 4 mm. Install four M2.5 × 12 socket screws. Inspect solder tails before fitting the board. Insert the Pico with its Micro-B port facing the front opening.
3. Set the feet on the hub, engage the register and side tongue, then fit the shared M3 × 12 socket screw. Confirm the screw clamps the base without bottoming and the cover still seats. Install five labelled PH plugs. Dress their bundles into the open notches, fit five 2.5 mm ties and attach the USB lead with one separate 2.5 mm tie. Close the lid with two M2.5 × 10 screws. No separate adapter plate, brass insert or additional hub hole is required by the drawing.
4. To service the PCB, disconnect the host and undo the two lid screws. Lift the lid vertically, release the ties, then pull each PH housing upwards using its body. Removing the USB restraint permits a 12 mm forward Micro-B withdrawal with the cover still fitted. To remove the carrier from the hub, disconnect all six cables, remove the shared M3 screw and lift the enclosure. Refit the original hub screw if carrying the hub separately.

## Print and fit evidence

| Printable piece | Size, mm | Filament | PETG mass including support | Normal machine time |
|---|---|---:|---:|---:|
| [Base and integral mounting arm](print/objective-base.stl) | 108.4 × 118 × 39.6 | 23.884 m | 72.96 g, including 16.18 g support | 5 h 59 m 26 s |
| [Lid](print/objective-lid.stl) | 96.4 × 82.3 × 5.85 | 7.052 m | 21.54 g | 1 h 51 m 46 s |
| **One set** | | **30.936 m** | **94.50 g** | **7 h 51 m 12 s** |

Both STLs are single watertight solids. PrusaSlicer 2.7.2 generated extrusion on every layer. The estimates use a 250 × 210 mm bed, 1.75 mm PETG at 1.27 g/cm³, a 0.40 mm nozzle, 0.20 mm layers, three perimeters and 25% infill. At the workbook’s illustrative ₹1,000/kg the set consumes ₹94.50 of filament. The published optical-reader lead and enclosure allowance already covers a case. Use these quantities in an updated fabrication quote including fasteners, printer time and cleanup. [Slicer commands and G-code evidence](review/slices.json) · [Existing budget scope](../objective-reader/COST.md)

Blender reopened the saved assembly and tested swept edges and vertex trajectories for the lid, five keyed connectors, Pico, host plug, populated board and mounted enclosure. All thirteen reported motion segments clear their checked obstacles. The stage and other bounded host motions have at least 135.40 mm to the enclosure set. The two field plug families have at least 28.89 mm over their withdrawal paths, the stand cable jacket envelope clears it by 41.68 mm, and the seated slide identity camera has zero modeled occluders. Original donor geometry was compared by world-space vertex/face hashes. The shared hub post gained a nominal tap bore, and the one original fastener head was superseded. Check fit on the physical print, connector contact retention, pull force, the threads and shock resistance before transporting populated equipment. [Native check, source hashes and dimensions](review/fit.json) · [Covered source](../loader-cover/review/Covered-field-workstation.blend)

## Reproduce

Run from this directory with KiCad 9 Python bindings, Python with NumPy, manifold3d and trimesh, Blender 4.5 and PrusaSlicer 2.7.2. The data extraction and build scripts read the referenced sibling designs. The second Blender invocation reopens the saved native and its predecessor. The render script keeps installed geometry and presents one service view with the two screws and lid removed.

```sh
python3 export_board.py
python3 layout.py
python3 case.py
python3 hardware.py /tmp/tri-objective-case-geometry
blender -b --python-exit-code 1 -P build.py -- /tmp/tri-objective-case-geometry
blender -b review/Objective-carrier-workstation.blend --python-exit-code 1 -P verify.py
blender -b review/Objective-carrier-workstation.blend --python-exit-code 1 -P render.py
python3 slice.py /path/to/prusa-slicer
```
