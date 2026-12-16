# Full-terminal PM15S cartridge

The PM15S-020 can keep all four straight terminals in this cartridge. The smallest modeled clearance between the motor package and the rotating, lifting clutch is **0.839 mm nominal** and **0.419 mm after opposing dimensional allowances**. The previous fit study found a clash with full terminals and 0.134 mm nominal clearance with shortened terminals. The new study retains the 15.50 mm gear centres and the evaluated geometry of 46 housing, cable-port, reaction-stay, cup and handwheel meshes. The external thumb cap gains a service screw. [Two-page review drawing](review/cartridge-review.pdf) · [Editable Blender assembly](review/PM15S-cartridge.blend) · [Saved-file verification](review/cartridge-check.json) · [Original vendor fit study](../motor-fit/README.md)

![Open cartridge with stock motor, four guided leads, optical board, metal spindle, reduction gear and orange manual selector](review/cartridge-open.png)

## Dimensions and operation

All dimensions are in millimetres. Z increases toward the handwheel. The output spindle is at (0, 0) and the motor centre at (−15.50, 0). The motor face is at Z29.35, 0.35 above the earlier seat. Keep the original −8° terminal clocking. The supplier drawing specifies the Ø15 can, Ø1.50 shaft, 20 ±0.2 ear centres, 0.42 square pins and 2 maximum terminal projection. The order-specific shaft length, terminal moulding and joint positions require measurement. The 5 V, 30 Ω winding is the mechanical study's reference. [MinebeaMitsumi PM15S-020 outline and reference curves](https://product.minebeamitsumi.com/en/product/category/rotary/steppingmotor/pm/parts/download/__icsFiles/afieldfile/2026/06/11/2_download_01_2.pdf#page=1)

| Interface | Geometry in this assembly |
| --- | --- |
| Motor and leads | Ø6.20 pilot opening, two M2×10 screws and captive nuts. Each untrimmed pin has a 1.02 × 1.56 × 1.04 solder-and-insulation envelope. Four Ø0.53 leads pass through independent Ø0.92 holes in the seat. Establish the real bend radius, strain relief and termination dimensions on a sample winding. |
| Motor pinion | 17 teeth, module 0.5, Ø1.53 trial bore, Ø5.80 split hub, 0.22 slit. A transverse M1.2×0.25 pinch screw spans the jaws. The example uses a 3.50 under-head length and Ø2.00 × 0.54 low head. A 6.50 ±0.50 straight shaft can cover at least 1.80 of the hub. The calculated acceptable projection from the motor face is 5.88–7.70. Confirm the actual ordered shaft before using the clamp geometry. |
| Driven idler | The 45T idler and three fixed dogs form one printable trial part. The dog outer radius is 5.60. At 97 nominal tooth phases, the nearest modeled flank separation was 0.058–0.062 and axial mesh overlap was 2.25. The tooth gap requires measured backlash and tighter manufacturing control than the packaging allowances below. |
| Sliding collar | One collar incorporates the three mating dogs, a stepped lower shoulder and the 4.78-radius lift lip. The waist radius is 3.90. A Ø6 shaft milled to a flat 2.32 from its centre mates to the 3.18-radius bore and its 2.50 flat. Opposing D faces and dog flanks transmit hand or motor torque in either direction. |
| Release linkage | The fork inner radius is 4.13. Its nominal running clearance is 0.23, and it captures 0.65 of the lift lip radially. The nominal axial clearances above and below the fork total 0.44. At a 2.35 selector stroke, 1.15 of released dog separation remains before allowances. Deducting the full 0.44 play and 0.20 stop/dog allowance leaves 0.51. Release under unloaded, aligned conditions. Return to an aligned dog phase to engage. |
| Thumb cap | Its two rear cheeks guide the fork tongue. A radial M1.2×0.25 screw with 3.00 under-head length clamps the cap to the fork. The modeled 0.95 pilot represents the pre-tap hole. The service-side face and a Ø1.96 straight driver clear the stationary escutcheon at both travel endpoints. |
| Optical head | Two 2.50 × 2.00 × 0.80 VCNT2020 package envelopes face a 24-period track at R7.00 and −69.375° / −50.625°. Track top Z38.54, package face Z39.04, board underside Z39.84 and top Z40.64. The encoder wheel is Ø14.60. The editable carrier spans R5.12–17.60 and −83° to −36°, with two Ø1.82 bores at R14.90 and −72° / −48°. Two M1.6×4 screws fasten it to integral seat bosses. Verify the detector spots, copper layout, cable route and signal discrimination on a physical head. [Optical interface](../../electronics/rotary-pod/README.md) · [Vishay VCNT2020 package and optical data](https://www.vishay.com/docs/80362/vcnt2020.pdf) |

## Clearance evidence

The verifier reads the saved Blender assembly. For each triangle on a rotating part, it bounds the radius and Z coordinates swept over a full revolution. For the sliding collar it also includes every lift position. Triangle bounds can understate the true free space. Both adverse radial and axial offsets are applied simultaneously. The values below are lower bounds against the new motor, terminal, harness and mounting geometry, with intended fastener and drive contacts checked separately. [Per-part results and source hashes](review/cartridge-check.json)

| Moving member | Limiting counterpart | Nominal mm | Remaining mm |
| --- | --- | ---: | ---: |
| Sliding collar and dogs | Insulated lead 4 | 0.839 | 0.419 |
| 45T idler and fixed dogs | Motor flange | 0.550 | 0.170 |
| 17T pinion, clamp hub and pinch screw | Motor pilot | 0.600 | 0.220 |
| Encoder wheel and track | Reflective sensor face | 0.500 | 0.120 |
| Handwheel and hub | Motor can | 4.391 | 3.981 |

The allocation for rigid surfaces is 0.30 radial and 0.38 axial. It reserves 0.10/0.12 for positioning, 0.12/0.14 for component or joint envelope, and 0.08/0.12 for rotating profile, runout or stops. Each wire gets another 0.12 in each direction, giving 0.42/0.50. These are proposed inspection limits. The supplier drawing leaves some terminal details unspecified, and an unrestrained lead can move farther than the wire allowance.

Separate mesh checks cover 49 fork placements, an enlarged gauge covering the entire case passage, 61 relative handwheel phases with the idler detached, and bidirectional obstruction controls. The engaged dog flanks catch at test offsets of ±12°, and the shaft flat catches at ±15° at three lift positions. Those test angles establish engagement and do not measure backlash. The bore/flat sliding clearance is 0.18. A 0.12 combined finished-fit allowance leaves 0.06. Finish and gauge these surfaces together. [Clutch and terminal detail](review/clutch-detail.png)

## Fit kit and assembly

PrusaSlicer 2.7.2 reported one manifold solid for each of the nine STLs, and every generated layer contained extrusion. The saved report includes each STL's SHA-256, layer count, solid volume and slicer settings. Fit the support faces and chase the small holes with the appropriate gauges and tools. The printed pinion and clamp are trial geometry. Full-service use requires a metal clamping pinion, tapped and dimensioned fork, finished shaft and verified materials for the dog flanks. [Slicer results](review/cartridge-check.json)

| Fit-trial parts | Export |
| --- | --- |
| Floor, motor pilot, cable comb and head bosses | [Motor seat](review/motor-seat-comb.stl) |
| Pinion, split hub and shaft-fit trial | [17T pinion coupon](review/pinion-fit-gauge.stl) |
| Driven gear and fixed dogs | [45T idler](review/idler-with-dogs.stl) |
| Collar and shaft-matching coupon | [Sliding dog collar](review/dog-collar.stl) · [D mandrel](review/d-mandrel.stl) |
| Selector linkage | [One-piece fork](review/selector-fork.stl) · [Thumb cap](review/thumb-cap.stl) |
| Stock can, ears, pilot and four insulated-joint envelopes | [Terminal package dummy](review/terminal-envelope-gauge.stl) |
| Optical carrier and two package envelopes | [Dual-head gauge](review/dual-head-envelope-gauge.stl) |

1. Start with the floor outside the jacket. Insert the captive motor nuts. Hold the pinion and loose clamp 1.25 below its running position, slide it inward from −X and raise it into the seat relief. The saved-file check sampled 112 insertion positions.
2. Lower the motor shaft through the pilot into the loose clamp. The check sampled 33 axial motor positions. Seat the flange, secure both M2×10 screws, set the gear height to Z25.45–28.25 and tighten the pinch screw from the open −X side. A Ø1.94 driver clears the seat and assembled motor. Measure clamp slip torque and shaft runout before loading the clutch.
3. Thread the four leads through the comb before soldering. Keep each insulated joint within its modeled envelope. The motor surrogate registers in the same pilot and ear stations for the cable and collar trial.
4. Install the driven idler, D shaft and collar in their engaged phase. Fit the fork from the inside and the removable thumb cap from the outside with its tapped fastener. Verify hand rotation with the idler stationary at full release. Check both flanks and the return-to-alignment motion before fitting the upper bearing support, handwheel and housing.
5. Seat the dual-head gauge or carrier on its bosses. Measure the actual track-to-face spacing through a full turn and scope both channels in each direction. The existing shallow clearances require measured end float, print or machining variation, and repeatability through repeated assembly.

Physical acceptance remains open for the real supplier terminal/shaft envelope, printer bias and wall strength, cable deflection and solder life, screw retention, under-load tooth and clutch behavior, manual-release force and position holding, and optical pulse quality. Slicing and rigid-body simulations do not establish these values.

## Rebuild

Run from this directory with Blender 4.5 LTS, PrusaSlicer and a system Python environment with Matplotlib.

```sh
blender -b --python-exit-code 1 -P build.py -- --out review
blender -b review/PM15S-cartridge.blend --python-exit-code 1 -P verify.py -- --out review --slicer prusa-slicer
blender -b review/PM15S-cartridge.blend --python-exit-code 1 -P render.py -- --out review/cartridge-open.png
blender -b review/PM15S-cartridge.blend --python-exit-code 1 -P render.py -- --detail --out review/clutch-detail.png
python3 drawing.py
```

## Cost of nine service cartridges

The current assembly uses a bronze 45-tooth idler, matched bearing bridges and an integral drive shaft. Its nine drives account for **₹68,750–₹1,99,200**, or **₹7,639–₹22,133 per drive in a batch of nine**. This includes ₹31,500–₹60,300 in basic parts and prints, ₹36,350–₹1,36,200 in precision shop service and ₹900–₹2,700 in additional material. Hub, loader and general assembly appear separately in the workbook. [Build workbook](../../electronics/TriAct-build-cost-INR.xlsx) · [Complete retrofit estimate](../../electronics/README.md)

The earlier gear and spindle design assumed a near-net 45-tooth blank. The table below gives its starting allowance. The current design adds 1–3 shared hours and 12–25 minutes per set for the bronze gear, plus 2.5–5 shared hours and 87–186 minutes per set for the revised spindle, bearing supports and inspection. Rows 131–139 give each operation. The 18 MR126ZZ bearings draw on the original mechanical-parts allowance. Exact steel and bronze stock, bearing purchase, heat treatment, yield and motor configuration still require supplier quotes.

| Machining assumption for one batch of nine | Lower | Higher |
|---|---:|---:|
| Shared process setup, workholding and first article | 3 h | 12 h |
| Per set, finish pinion bore, split and thread / D-spindle / selector fork / mating dogs / inspection | 25 / 8 / 6 / 12 / 10 min | 51 / 24 / 27 / 54 / 24 min |
| Additional shared setup for pinion tooth cutting | 3 h | 6 h |
| Additional cutting time per 17-tooth pinion | 9 min | 21 min |
| All machine and inspection hours | 16.50 h | 48.15 h |
| Assumed blended shop rate | ₹1,000/h | ₹1,500/h |
| Shared incremental cutters, taps, gauge and fixture consumables | ₹1,500 | ₹4,500 |
| **Incremental shop cost** | **₹18,000** | **₹76,725** |

These are process estimates for one batch, pending drawing review by a supplier. The lower case assumes a shop already equipped for module 0.5 teeth, suitable conductive or machinable stock, and near-net 45-tooth parts. If a vendor supplies suitable 17-tooth blanks with tooth cutting already paid for in the materials line, zero both tooth-cutting inputs. This gives **₹13,650–₹63,000** of incremental shop time and consumables. The upper case provides for more setup, fixturing, dog machining and first-article inspection. A nominally matching 17-tooth catalogue gear can still be unsuitable. Mädler 26101700 has a 2 mm bore and 2 mm tooth width. The design calls for a 1.53 mm trial bore and 2.8 mm face. The 0.22 mm clamping slit also needs a thin saw or a verified fine-wire process. The 45-tooth Mädler 21104500 has enough stock to finish the idler, but a nine-piece imported order can use much of the mechanical-material allowance. Confirm local blank and cutter availability for the whole batch. A bespoke hob, broach, heat treatment, rejected batches and formal durability qualification can exceed the allowances. [17-tooth gear dimensions](https://www.maedler.de/Article/26101700) · [45-tooth gear blank](https://www.maedler.de/Article/21104500) · [Cartridge drawing](review/cartridge-review.pdf)

IIT (ISM) Dhanbad lists industrial CNC turning or milling at ₹1,500/h and wire EDM at ₹1,000/h. NITK lists industrial micromachining rates of ₹1,020/h for turning, ₹1,080/h for milling or drilling and ₹1,140/h for EDM, plus applicable GST and consumables. These rates anchor the model. Actual cycle time, minimum order, materials and tolerances need a vendor quote for this geometry. [IIT (ISM) workshop order](https://www.iitism.ac.in/storage/Offficeorders/officeorder67d01b34d10b11741691700.pdf) · [NITK industry service charges](https://crf.nitk.ac.in/Micromachining.html)
