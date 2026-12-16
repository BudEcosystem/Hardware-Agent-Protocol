# Two-card rear rack for the X/Y stage readers

The optional rack holds the two complete rotor-reader bridges in their existing positions and frees **8,899 mm² of desk area** at the rear of the microscope. Both original six-wire field leads, their upstream guides, the two readers, nine clutches, microscope, loader and hub retain their original geometry. See the [full editable installation](review/Compact-stage-workstation.blend) and [rack detail](review/Compact-rack.png). The [sealed two-reader donor](../pair/README.md) remains independently usable.

| Rack property | Two-reader donor | Compact option |
|---|---:|---:|
| Local desk footprint | 99 × 131 mm | 110 × 37 mm |
| Local desk area | 12,969 mm² | 4,070 mm² (68.6% smaller) |
| Bench fixing | Feet on the original deck | Four Ø3.7 mm holes on a 98.5 × 29.4 mm pattern |
| PETG with supports, matched slice | 28.21 g, bottom deck alone | 22.92 g, complete base and keeper |
| Machine occupancy, same setup | 2 h 44 min 52 s, deck alone | 3 h 10 min 10 s, both prints |

The extra 11 mm of length catches the jacketed leads before their fan-out. The two printed parts replace 43 modeled members, including the two wide card rails, 36 small retaining lips and four feet. The new pair saves 5.29 g against the old polymer deck alone and adds 25 min 18 s of modeled printer time. The two upstream cord guides occur in both installations. [Matched slice data](review/slices.json)

## Installation and service

1. Print one [CR1 base](cad/CR1_base.stl) and one [CR2 keeper](cad/CR2_keeper.stl) in the supplied orientations. Remove supports and deburr the guides, nut traps and tie tunnels. Check the two 2.0 mm guide widths with a 1.6 mm PCB coupon. Editable fabrication solids are in the [base STEP](cad/CR1_base.step) and [keeper STEP](cad/CR2_keeper.step).
2. Secure the base to a suitable bench fixture through the four Ø3.7 mm holes. Use an existing threaded plate or commission a removable bench clamp. Match screw length to the actual plate and avoid bottoming. Fit the bench screws before dressing the cables. Service of the fixing at X340, Y240.2 requires cutting the AX04 tie for straight driver access. The base spans world X334–444 and Y207–244 mm. Mounting requires no modification to the microscope.
3. Seat AX03 and AX04 in their original order, with USB sockets towards +X. The bridge PCBs are 60 × 26 × 1.6 mm. Their through-holes carry electrical connections, so this rack grips only the board edges. Nominal side clearance is 0.20 mm per side, longitudinal clearance 0.25 mm per end and vertical endplay 0.30 mm.
4. Slide two M3 nuts (5.5 mm across flats, 2.4 mm thick) into the outward-facing pockets. Install CR2 and two M3 × 10 DIN 912 screws. The screw seats give 0.60 mm nominal tip clearance and 4.8 nominal thread turns through each nut. Verify that the keeper captures both cards without loading components or bowing the laminate.
5. Close a 2.5 × 100 mm nylon tie through each 3.4 × 1.55 mm saddle tunnel around its intact six-core jacket. Confirm strain reaches the base before any small splice or GH contact and trim the tails. Insert both existing USB leads. For card service, unplug USB, cut the relevant tie, free the pigtail and retract the GH housing before removing the keeper. Replace the cut tie on assembly.

The native check found room for a 7 mm GH withdrawal, 52 mm vertical card extraction and a 44.99 × 9 × 11.5 mm USB plug gauge at each socket. The card motion check sweeps 11 board/component envelopes for each channel after its loose cable is moved clear. Gauge the real USB overmolds, PCB thickness, PETG shrinkage, crimps, printed pockets and service slack on the first article. The earlier scene has no plug-body model for the field PC USB leads. [Reopened assembly and access checks](review/fit.json)

A full geometry comparison at six transfer and microscope poses found 6,344 retained mesh instances per pose with matching shapes and transforms. The new solids have zero unintended common volume in the exact-solid test. Deliberately displacing either card past each of its six limits produced the expected interference. The new rack is 51.3 mm high at the screw heads. A planning load of 5 N applied 32 mm above the desk gives a 160 N·mm overturning moment, or 5.45 N of vertical reaction across the short fixing span. Bench-mount and verify retention under a 10 N cable pull at the intended installation before relying on that attachment. Friction, creep, contact pressure, torque and as-built pull strength require physical checks. [Hardware, desk fixes and controls](review/hardware.json)

## India cost, 22 November 2026

| Cost item | In this assembly | Buying new |
|---|---:|---:|
| PETG, 22.92 g at an existing-stock planning rate of ₹1/g | ₹22.92 | A local print job is priced below |
| 2 M3 × 10 DIN 912 screws, ₹7.50 each | ₹15.00 | ₹75 per 10. [RPI Shop](https://rpishop.in/products/allen-cap-m3) |
| 2 M3 hex nuts, ₹7.50 each | ₹15.00 | ₹75 per 10. [RPI Shop](https://rpishop.in/products/hex-nut-nkl) |
| 2 black nylon 66 cable ties, 2.5 × 100 mm | ₹0.98 | ₹49 per 100. [Electronic Spices](https://electronicspices.com/product/2-5mm-x-100mm-black-color-multi-purpose-self-locking-nylon-66-industrial-grade-cable-tie-pack-of-100pcs) |
| **Consumed print stock and hardware** | **₹53.90** | **₹199 for three hardware packs** |

Four additional M3 × 10 screws for a compatible pre-tapped bench plate would add ₹30 of consumed hardware, bringing the parts allocation to **₹83.90**. The screw pack already contains six. The ₹1/g allocation follows the [project's existing PETG basis](../../objective-reader/COST.md). At the print service's published rate of ₹6/g for stock white or black PETG, the two parts together reach its ₹150 order minimum. That gives **₹349** for pickup printing plus the three hardware packs, or **₹428** including the printer's ₹79 domestic shipping. The hardware shops' delivery, any bench fixture, installation time and independent qualification remain open. A shop can reslice and quote the supplied STLs. The parts allowance is incremental option information, with no credit against the project's [existing stage-reader bill](../../remote-linkage/STAGE-READER-COST.md). [X3D print rate and terms](https://x3dstudios.com/in/about)

## Reproduce

Use Blender 4.5 LTS, Python with CadQuery 2.6.1, NumPy, trimesh and NetworkX, and PrusaSlicer 2.7.2. The slices use 1.75 mm PETG at 1.27 g/cm³, 0.4 mm nozzle, 0.20 mm layers, 3 perimeters, 20% infill and build-plate support.

```sh
p=triAct/design/rotor-reader/compact
sha256sum -c "$p/review/release.sha256"
python3 "$p/parts.py"
blender -b triAct/design/rotor-reader/pair/review/Stage-pair-workstation.blend --python-exit-code 1 -P "$p/native.py"
python3 "$p/hardware_check.py"
blender -b --python-exit-code 1 -P "$p/verify.py"
python3 "$p/slice.py" /path/to/prusa-slicer
blender -b "$p/review/Compact-stage-workstation.blend" --python-exit-code 1 -P "$p/render.py"
```

Run the manifest check on the distributed files before regeneration. Native Blender and STEP containers include exporter metadata, so regenerated container hashes can differ even when the physical mesh and pose comparisons pass.
