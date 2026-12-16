# Measuring the J1–J2 CAN cable in park

The selected six-axis assembly has a 1,022 mm moving CAN span between the J1 and J2 grip faces. The CAD route assigns the cable a specific shape at each pose. This trial tests whether the installed cable follows it.

## Park fixture

Use the actual first two grip assemblies and their liners, the specified cable, a rigid fixture or the restrained unpowered arm, three adjustable temporary supports, a scale, and calibrated position measurement equipment. For each grip, use the single-grip STEP and coupon BOM one directory above the selected installation. Set the port positions and axes from the installed STEP at zero joint angles. The park coordinate system has vertical +Z. The first and last rows in the [coordinate sheet](park-fixture-points.csv) are the grip exit faces. Mark material distance on the jacket from the J1 exit before clamping.

1. Measure cable diameter and mass per unit length. Record the cable lot, initial set, jacket clocking, liner and clamping condition. Photograph the natural cable shape before installation.
2. Install the two end grips and leave the intervening cable free. Measure the XYZ coordinates at the 17 marks, including both faces, using the fixture datum. Inspect for contact with nearby parts. Record as-found clearance to the DC harness and frame, minimum inside bend radius, and motion of the cable at both grip faces. Repeat after removing and reclamping.
3. Repeat with temporary supports at material distances 255.5, 511 and 766.5 mm. Set each marked centerline to the specified XYZ. The numerical comparison assumes translation is fixed at these marks with free tangent rotation. Record actual contact length, slip and reaction if instrumented. The hardware footprint and guide forces must be included before changing the installed assembly.
4. Use independent copies of the coordinate sheet for each trial and record metrology uncertainty. A measured displacement is a shape error. Proving clearance requires the jacket surface and the adjacent object at the same pose.

## Cable stiffness coupon

Orient one installed grip with its bore horizontal and the jacket clear of the bench. Use a length of the delivered cable with a marked clock angle. Measure the free overhang from the exit face to the load application point. Use a broad loop at the tip, include its mass in the applied mass and avoid crushing the jacket. Record the unloaded, loaded and unloaded-again tip heights for each row of the [measurement sheet](bench-measurements.csv). Keep settling time consistent and record it, along with visible grip rotation and instrument resolution. Start at the smaller load. Reduce the load if the incremental deflection exceeds one tenth of the overhang. Distinguish slip, residual set and fixture movement from elastic deflection.

For repeatable small deflections, fit incremental compliance Δz/F against the two overhangs using Δz/F = L³/(3EI) + L²/K, where K is effective grip rotational stiffness, F is the added mass in kg times 9.80665 m/s², and L and Δz use metres. Compare both loads and both clock angles, propagate measurement uncertainty, and retain repeat scatter. A nonlinear or poorly resolved response requires measured force–displacement curves. Preserve the cable specimen and photos for comparison with the assembled park fixture.

## Numerical comparison

The solver uses an inextensible, naturally straight, isotropic rod with equal links, two clamped tangent directions and cable mass of 0.103 kg/m. It minimizes discrete bending and gravitational energy with world gravity along −Z. The three EI values of 0.01, 0.05 and 0.25 N·m² are illustrative inputs. Physical EI, initial curvature, hysteresis, twist, friction, contact and dynamic behavior require measurement. The calculations use two initial shapes for each scenario and retain the lower energy converged solution. Each solution is a local static equilibrium.

The [results](park-equilibria.json) report material-point departures, per-link length residuals, stationarity and sensitivity to the two starting shapes. [Centerlines](park-centerlines.csv) contain nominal and solved XYZ in millimetres. Use the mesh comparison to judge numerical sensitivity. These park measurements complement the full-range clearance and motion trials.
