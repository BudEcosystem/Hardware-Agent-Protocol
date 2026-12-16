# Lift-off cover for the left loader deck

The complete guided workstation now has a one-piece, ventilated cover over its 185 × 110 mm loader carrier, split-supply AX09 board and servo converter. Four pocketed feet sit around the existing M3 deck screws. The cover lifts off with every cable connected. Its 216 × 193.4 × 64 mm envelope fits inside the guided workstation's **989.65 × 487.15 × 342.80 mm** seated bounds.

[Editable workstation](review/Covered-field-workstation.blend) · [Operator view](review/operator-overview.png) · [Installed cover detail](review/service-deck.png) · [Roof-down printable STL, mm](print/loader-cover.stl) · [Actual-size A4 alignment sheet](print/deck-registration-A4.pdf)

![The covered loader, microscope and desktop hub viewed from the operator's position](review/operator-overview.png)

## Removal and mounting

Grip the opposing slots near the rear half of the shell. Lift 56 mm to clear the tall field wires, shift the lid 35 mm rearward, then lift it away from the cassette and microscope. To inspect the motion in Blender, select **Cover | service travel** and change its **Removal stage** custom property through 0 seated, 1 raised, 2 shifted and 3 removed. Reverse the sequence to refit. The open-bottom harness passages straddle the front solder tails and rear WAGO service loops. The underside screw pockets locate the shell horizontally. Gravity seats it on a stationary level deck. Lift the tray by its deck and pack the cover separately for transport.

| Interface on the existing 196 × 168 mm head pattern | Nominal fit in the saved assembly |
|---|---|
| Front left M3 head | Ø6.24 mm round pocket over Ø5.30 mm head, 0.47 mm radial clearance |
| Front right M3 head | 7.14 × 6.24 mm slot, 0.92 mm axial X allowance and 0.47 mm in Y |
| Rear M3 heads | Ø7.30 mm reliefs, 1.00 mm radial clearance |
| All four 1.80 mm-high heads | 2.65 mm pocket depth, 0.85 mm overhead |
| Four annular landing pads | 30.49–41.75 mm² of seating area per pad |
| Electronics and connectors | Board mounts, plugs, solder loops, feet, optical reader and field seals remain visible/editable under the shell or through its ports. |

Print the template at 100%, measure its 100 mm check bar and check all four centers before printing the shell. The STL is already roof-down. The native PrusaSlicer trial used a 0.4 mm nozzle, 0.2 mm layers, three perimeters, 25% infill and supports. Allow room for a brim beyond the 216 × 193.4 mm geometry. Remove supports behind the cable mouths, finger slots and feet. Measure the four seating pockets, check the shell for warping, and deburr the open ports before fitting over wires. The parametric source supports a local tolerance adjustment. [CAD generator](shell.py) · [Slicing report](review/slice.json)

For one successful cover print, the centered 250 × 210 mm PETG job uses **74.11 m of 1.75 mm filament (226.39 g)** and estimates **17 h 24 min** of printer time. The total includes **21.37 g of removable support and interface**. The mass uses an assumed PETG density of 1.27 g/cm³. The extruding paths, including support, occupy 223.09 × 192.95 mm on the bed. Add separate allowances for any purge, failed jobs and operator cleanup when budgeting a build. [G-code consumption and machine settings](review/print-consumption.json)

## Access and evidence

The reopened native contains every one of the source's 3,410 evaluated solid instances. The sole added physical object is the cover. The CAD check sweeps the actual shell vertices, edges and faces over each translation, checks fixed receivers and terminals, and includes full-motion envelopes for the cassette, stage, glass, brake and field plugs. Four bearing pads touching the original deck are the only seated mesh contact. Offsetting the seated shell by 1.2 mm prevents all four fasteners from entering their pockets. [Reopened fit and removal report](review/fit.json) · [Guided source and withdrawal envelope](../loader-cable-guide/README.md)

| Activity | Verified CAD result |
|---|---:|
| Cover installed vs moving loader and specimen | ≥40.50 mm, nearest swept glass |
| Left Binder plug in its 16 mm removal envelope | ≥39.20 mm to installed cover |
| Three-stage cover removal with both plugs and all wires installed | Zero intersections through all three continuous translations |
| Left coarse wheel, Ø16 mm upper-rim fingertip probe | 5.84 mm clearance along 80 mm of approach, 7.59 mm through the upper 90° roll |
| Established right fine-wheel approach, Ø16 mm probe | 249.21 mm to the cover |
| Existing binocular approach at the reference IPD, Ø36 mm probes | ≥251.95 mm to the cover |
| Slide identity camera | 3,389 scene members tested, zero seated occluders; regenerated 4×, 10× and 40× images have zero changed pixels |

The handwheel and ocular figures measure the added shell's clearance to the specified probes. The earlier full-system check still defines access at the other hardware. The cover occupies the space immediately left of the coarse wheel below its upper rim. Use the checked upper approach for manual adjustment and remove the shell for wiring or lower-sector service. Human reach, glove fit and produced corner clearances need a bench trial. [Camera comparison](review/optical.json) · [Original manual-access study](../manual_access.py)

## Airflow and heat

Twenty obround roof slots provide **4,746.86 mm²** of actual open area. Six low side slots provide **717.54 mm²**, and the two opposing grip openings add **921.27 mm²**. These values come from cross-sections through the solid CAD. Independent rays pass through every opening in the reopened Blender mesh. The bottom perimeter and harness passages supply additional open paths excluded from these totals. [Aperture measurements](review/geometry.json)

Airflow and electronics temperatures require a loaded prototype. For scale, removing 5 W in air with a 15 °C rise would require roughly 1.0 m³/h of throughflow at an assumed air density of 1.2 kg/m³ and specific heat of 1.0 kJ/(kg·K). The installed boards' actual dissipation, passive flow rate and hottest-component temperature have not been measured. Compare the open and covered tray at the intended ambient while running the cassette, index, jaw, clip and condenser through their working duty cycle. Record converter, driver, regulator and enclosure temperatures after they stabilize, and verify loaded rail voltages and fault behavior. Keep vents clear when installed. Open slots and cable mouths remain accessible to liquid and dust, so this is a dry-bench cover. [Loader hardware](../../loader/electronics/) · [AX09 power and commissioning data](../../electronics/axis-power-loader/README.md) · [Servo converter data](https://www.pololu.com/product/2851)

## Reproduction

Use Python with manifold3d, NumPy and trimesh for the shell. The optical check uses Pillow. The A4 template uses matplotlib. Run the native jobs with Blender 4.5 LTS and PrusaSlicer.

~~~sh
D=triAct/design/loader-cover
B="$D/review/Covered-field-workstation.blend"
python3 "$D/shell.py"
python3 "$D/template.py"
blender -b --python-exit-code 1 -P "$D/build.py"
blender -b "$B" --python-exit-code 1 -P "$D/check.py"
python3 "$D/slice.py" prusa-slicer
python3 triAct/design/loader-cable-guide/print_cost.py prusa-slicer cover
python3 "$D/optical.py" blender
blender -b "$B" --python-exit-code 1 -P "$D/render.py"
~~~
