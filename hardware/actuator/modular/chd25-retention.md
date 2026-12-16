# Six-axis output holding and dial torque measurement

The fitted CHD-25 arm has a 0.209 kg pickup, six CAN grips, eight DC clamps, five moving CAN spans and fifteen DC spans. This study reuses the six recorded microscope missions in the build ZIP. It evaluates 7,420 intermediate and endpoint geometry samples and 486 settled observations across 4,177 distinct joint poses. It determines output torque at zero speed for a specified gravity direction and tool wrench.

| Base orientation | J1 | J2 | J3 | J4 | J5 | J6 |
|---|---:|---:|---:|---:|---:|---:|
| Upright | 3.03 | 21.17 | 16.35 | 14.37 | 5.90 | 1.00 |
| Gravity along base −X | 34.96 | 55.97 | 30.94 | 15.79 | 6.13 | 1.00 |
| Worst gravity direction per joint | 44.14 | 80.69 | 36.92 | 25.76 | 9.73 | 1.00 |

Table values are N·m at the joint output with a 10 N force in any direction and a spindle couple up to ±1 N·m. The two external loads vary independently. Each cell is the worst observed configuration for that joint. The 1 N·m case is an assumption for comparing installations. The 0 and 0.25 N·m cases and the source operation for each maximum are in [the axis results](axis-holding.csv).

The existing drive software uses half the 126 N·m continuous catalog torque as a static budget. At 10 N and ±1 N·m the modeled worst-azimuth shoulder load reaches this 63 N·m budget at 44.11° of base tilt from upright. At zero spindle torque the crossing is 45.67°. This sweep changes gravity direction at the recorded joint coordinates. An actual wall-mounted workcell needs its own reaches, fixture arrangement, foundation loads, clearances and trajectories. [Tilt plot](mount-tilt.pdf) · [Tilt results](mount-tilt.json)

## Recalculate for a measured load

Run from this directory with Python and NumPy. Substitute the measured tool-axis torque bound in N·m, the force limit in N and the maximum installation tilt from upright in degrees.

```sh
python3 chd25_mount_tilt.py --tilt 20 --force 10 --couple 0.25
```

For each pose and axis, the reaction to gravity is the negative dot product of the installed gravity vector with the derivative of mass first moment with respect to joint angle. The force contribution uses the translational Jacobian at the pickup work point. The axial couple projects the spindle axis onto each joint axis. The solver chooses the worst admissible force, either direction of tool twist and the worst mount azimuth in the tilt cone. The NPZ stores these three coefficients before maximization. Pose angles are in degrees, positions and Jacobians use metres, and derivatives are per radian. The row index maps to the first recorded occurrence in [the pose index](pose-index.csv). [Independent numerical checks](verification.json)

## Physical release work

1. Use the [manual fixture](dial-torque-fixture/README.md) to measure torque at the coupled station in both directions. Record the approved jam load limit separately. A normal breakaway test supplies one operating load case.
2. Obtain supplier evidence for power-off holding, disable timing, backlash and temperature derating on the purchased drive revision. Confirm each proposed retainer's output-side torque in each direction on a restrained bench at relevant temperatures.
3. Characterize omitted loads from cable tails, elastic bending, friction, microscope interaction, tolerances and other payloads. Re-evaluate the complete operating range and uncertainty before sizing a brake.
4. Measure loaded stop travel, time to brake engagement, restart inhibition and holding drift on the assembled system. This analysis predicts static demand only. Brake energy, emergency stopping, grip friction, structure capacity and physical accuracy require separate evidence.

The mounting study adds no device-specific interface to HMS.

## Reproduce the calculation

From this directory in the extracted full arm build, use the simulator's pinned Python environment to run the command below. For the electrical-only ZIP, add `--bundle /path/to/extracted-simulator` with the companion simulator ZIP unpacked there. The replay rebuilds the gravity gradients and tool Jacobians from the preserved missions, checks the physical input hashes and compares the coefficients at all 4,177 poses. The model and network can be offline.

```sh
../../six-axis-runtime/.venv/bin/python -I chd25_replay_holding.py
```
