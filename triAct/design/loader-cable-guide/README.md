# Removable rear guide for the six-slide loader

The guide saves **18.0 mm of width and 41.0 mm of depth** with both plugs seated. A single open shoe establishes a shallow reverse bend behind the microscope. The jacket stays on the bench. The cable lifts out of the shoe, so either plug can be withdrawn without feeding a connector through a clip.

[Editable complete workstation](review/Guided-field-workstation.blend) · [Assembled overview](review/overview.png) · [Shoe detail](review/lift-out-detail.png) · [True-scale plan comparison](review/route-comparison.png) · [Printable shoe in mm](print/rear-radius-shoe.stl)

| Complete bench geometry | Original | Guided |
|---|---:|---:|
| Both plugs seated, W × D × H | 1,007.63 × 528.13 × 342.80 mm | 989.65 × 487.15 × 342.80 mm |
| Operating footprint | 0.5322 m² | 0.4821 m² |
| Both 16 mm service pulls, W × D | 1,007.65 × 544.15 mm | 1,005.65 × 487.15 mm |

The seated footprint is 9.4% smaller. During disconnect the left hairpin moves up to 16 mm farther left. Reserve that width even when the instrument normally operates with the leads seated. These dimensions exclude operator access, wall clearance and doors. The [geometry report](review/fit.json) compares the saved solids at the same seated inspection frame and checks the service trajectories separately.

## Installation on the actual bench

Print the 60.87 × 28.12 × 8.70 mm shoe flat on its base. A 0.4 mm nozzle and 0.2 mm layers produced a connected manifold, 43-layer support-free toolpath. Inspect the trough for burrs and clean its base. Apply a trimmed 0.05 mm piece of differential removable tape, higher-tack face against the print and removable face against a clean dry bench. Test adhesion and removability on the actual surfaces before relying on it. [Native slice](review/slice.json) · [3M 9415PC](https://www.3m.com/3M/en_US/p/d/b40070350/)

One centered PETG shoe print uses **1.614 m of 1.75 mm filament (4.93 g)**, with zero support extrusion. PrusaSlicer estimates **32 min 28 s** of printer time. The mass assumes 1.27 g/cm³ PETG. Tape and operator time are separate. [G-code consumption and machine settings](review/print-consumption.json)

Face the open trough upwards. The midpoint of its cable groove is 354.0 mm right of and 108.84 mm rearward from the loader inlet center when viewed from the operator. The wide base flange faces the rear. Shape the free left hairpin and two lead-ins against the plan, then lay the jacket into the groove. The unrestrained hairpin can slide sideways over a clean desk. A wall or another clamp against the left side consumes its withdrawal allowance. Lift the cable upward to free it, then peel the tape to reposition the shoe.

The original LAPP UNITRONIC 0031322 is retained with a 7.3 mm nominal jacket. Its exposed gland-to-gland length is 1,459.26 mm, and the original conductor budget including terminations remains 1.60 m. The ends retain the original Binder 06-a interfaces. The 109.50 mm inside-radius criterion applies to occasional flex. [Original cord and terminations](../loader-umbilical/README.md) · [LAPP manufacturer data](https://products.lappgroup.com/online-catalogue/data-communication-systems/low-frequency-data-transmission-cables/low-capacitance/unitronic-li2ycy-tp.html?type=1664268841)

## Checked clearances

| Check on the guided assembly | Result |
|---|---:|
| Conservative inside bend radius throughout independent 0–16 mm pulls | ≥112.80 mm |
| Exposed length on 25 paired pull positions | 1,459.25990 mm throughout |
| Shortest straight entry beyond hub / loader gland during service | 22.5 / 9.3 mm |
| Jacket to host, including loader motion | ≥6.42 mm, coarse-focus loom |
| Shoe to host | ≥1.75 mm, coarse-focus loom |
| Jacket to 22 mm HD44 service envelope | ≥28.01 mm |
| Jacket and shoe to full objective turret sweep | ≥187.60 mm |
| Vertical jacket extraction at the shoe | 14 mm, including the central thumb recess |
| Label camera at 4×, 10× and 40× | 0 changed pixels in each 2,688 × 1,536 RGB frame |

Each pull reduces a straight entry. The floating U translates left by half the sum of the pulls, returning precisely that total length in its two adjacent limbs. The supported reach and central reverse bend stay fixed. The checker bounds the entire service family, compares the real seals and straight plug projections, and tests the changing radius through all vertical blends. A counterexample with the rear reach moved 4 mm toward the stand overlaps the coarse-focus branch by 0.38 mm. The only original visible solid with revised geometry is the external LAPP jacket. The actual optical frames were regenerated and compared pixel-for-pixel. [Complete fit](review/fit.json) · [Camera comparison](review/label-pixels.json) · [Original field workstation](../field-workstation/README.md)

The trough leaves the cable loose. The 14 mm test sweeps the local jacket section vertically through the printed mouth. It does not predict cable stiffness, hand forces, friction or bench adhesion. Allow the cable to settle, measure its minimum loaded bend and the gap to the actual coarse-focus loom, and repeat both individual and simultaneous withdrawals. The tightest modeled radius exceeds the manufacturer's criterion by 3.30 mm. The shoe's 1.75 mm clearance to the existing loom is the sensitive installation datum. Cable and printer tolerances, adhesive life and connector cycling need physical verification.

## Reproduction

Run from the repository root with Blender 4.5 LTS, Python with NumPy, matplotlib and Pillow, and PrusaSlicer. The label frames may be written to a temporary directory.

~~~sh
D=triAct/design/loader-cable-guide
B="$D/review/Guided-field-workstation.blend"
blender -b --python-exit-code 1 -P "$D/build.py"
blender -b "$B" --python-exit-code 1 -P "$D/check.py"
blender -b "$B" --python-exit-code 1 -P "$D/render.py"
mkdir -p /tmp/triact-guided-labels
blender -b "$B" --python-exit-code 1 -P triAct/design/field-workstation/render.py -- --view label --out /tmp/triact-guided-labels
python3 "$D/pixels.py" /tmp/triact-guided-labels
python3 "$D/plan.py"
python3 "$D/slice.py" prusa-slicer
python3 "$D/print_cost.py" prusa-slicer guide
~~~
