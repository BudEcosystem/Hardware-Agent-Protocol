# Stock motor fit study

The R4 rotary cartridge can accommodate the PM15S-020 barrel and mounting ears with a replacement internal floor/seat, two local service-bezel bores and a revised pinion. **The full +2 mm terminal envelope collides with the releasing clutch.** The separate editable variant represents four shortened or formed terminals with a maximum +0.85 mm radial projection. Its closest insulated lead has only **0.134 mm nominal clearance** to the swept clutch. A motor with proven prewired terminations or a revised lead exit is needed for a dependable build. The exterior and the motor-to-spindle center distance follow the reviewed R4. [Dimensioned review](review/motor-fit-review.pdf) · [Editable Blender study](review/PM15S-fit.blend) · [Geometry and slicer results](review/fit-check.json)

## Drawing, datums and fastening

Use the 5 V/30 Ω winding for the electrical example. The manufacturer's single-page catalog gives a Ø15 × 12 mm motor, Ø1.50 mm shaft with −0.01/+0 mm tolerance, Ø6 mm pilot, 23 mm flange, open 2.3 mm slots with R1.15 roots on 20 ±0.2 mm centers, and four □0.42 terminals spanning 6 mm. It shows separate torque curves for constant-voltage L293D drive at 5 V/30 Ω and 12 V/100 Ω. The current-per-phase field is blank. Terminal axial location, molding contour and rear-cap radius in the variant are bounding estimates read from the illustration. Request the order-specific drawing, especially the variable shaft projection and actual pin/wire geometry. [Motor dimensions and reference torque data, PDF p. 1 / printed p. 21](https://product.minebeamitsumi.com/en/product/category/rotary/steppingmotor/pm/parts/download/__icsFiles/afieldfile/2026/06/11/2_download_01_2.pdf#page=1) · [Manufacturer's outline image](https://product.minebeamitsumi.com/en/product/category/rotary/steppingmotor/pm/parts/data/__icsFiles/afieldfile/2026/06/11/file_07_8.gif)

All dimensions are in millimetres. The spindle is at (0, 0). The motor axis is at (−15.5, 0), with the shaft pointed toward decreasing Z. The flange seats at Z 29.00. The terminal radial direction is −8° from +X and the ear axis is perpendicular. The study uses 4.50 mm shaft projection from the front mounting face. For 100% shaft coverage of this pinion and 0.30 mm minimum tip-to-floor clearance, the **actual** projection must be 3.55–7.35 mm from that face. Confirm the shaft datum and both ends of the supplier's ±0.5 mm dimension. The trial gear has Ø1.53 bore and 17 teeth at module 0.5, engaged with the inherited 45T idler. Lowering the pinion to Z 25.45–28.25 leaves 2.25 mm of the 2.8 mm face engaged. In production test a reamed metal pinion with a qualified shaft fit, axial retention and joint torque. The printed coupon tests dimensions only. [Trial pinion](review/17T-pinion-fit-coupon.stl)

The replacement floor is Ø46.60 with an Ø17.78 lower bearing pass-through and a clearance notch for the original stationary stay. The raised seat has an Ø6.20 pilot opening and two Ø2.20 through-holes. The flange is held by two M2×10 socket screws and two captive M2 nuts recessed into the underside of the floor. Reuse the two rear service-screw stations on R21.7 at 30° and 150°. In the variant their bezel bores are Ø1.80, with two 1.05 mm spacers, M1.6×6 shanks and nuts at the top face. Assemble the mount, two motor screws and conductors on the open cartridge before installing the upper bearing spider, outer shell and handwheel. A Ø3 mm straight driver cannot reach both screws after closing the pod. The seat's 0.47 mm local gear-clearance shelf is a print trial. Test layer bond, nut access, actual thread engagement, screw torque and bearing alignment. [Printable floor/seat](review/motor-seat.stl)

## What passed

- The assembled motor and seat clear the retained R4 object surfaces in the reference pose. Each of the four Ø0.47 proposed leads meets its own motor terminal. The leads end in a wiring bay reserved for the active electronics. A PCB, solder fillets, retention, actual cable insulation, connector and crimp tooling still need a stack-up.
- At 0.80 mm release lift the unmodified projection intersects the real lifting-flange mesh on terminals 2, 3 and 4. One intersection lies at (−6.649, −0.022, 34.396). The formed-terminal candidate clears a cylinder enclosing the rotating clutch parts throughout their full 2.35 mm lift. The fork and stem also clear at 25 axial placements. A tolerance, thermal or solder allowance can consume the 0.134 mm nominal margin.
- At 97 angular phases over one tooth cycle, the modeled gears have a minimum XY flank separation of 0.058 mm and a maximum nearest-flank separation of 0.062 mm. Physical backlash, pressure contact after rotation under load and available knob torque remain unmeasured.
- PrusaSlicer 2.7.2 accepted each exported STL as one manifold solid. The supported seat used a 0.4 mm nozzle and 0.15 mm nominal layers, and the pinion coupon used a 0.25 mm nozzle and 0.10 mm layers. Both produced extrusion throughout their toolpaths. Check the 1.53 mm bore with pin gauges and remove supports from the raised pilot face before judging fit. [Verification report](review/fit-check.json)

## Reproduce

From this directory, use Blender 4.5 LTS and PrusaSlicer. The sampler reads the saved variant. The drawing uses system Python with Matplotlib, NumPy and SciPy.

```sh
blender -b --python-exit-code 1 -P build.py -- --source ../review/TriAct.blend --out review
blender -b review/PM15S-fit.blend --python-exit-code 1 -P verify.py -- --out review --slicer prusa-slicer
python3 drawing.py
```
