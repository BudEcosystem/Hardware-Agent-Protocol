# Parked microscope dial verification

The work order uses a six-axis CHD-25 arm with the combined DC and CAN harness model. A live local Qwen model selects actions and judges the final measurements. The controller computes the requested strokes, focus fit, and final measurement checks. The camera samples a recorded fluorescent bead volume with simulated gain and read noise. HMS carries leased arm moves, dial reads and streamed camera bursts. Rod geometry, joint mechanics, optics and native bridge signals in this trial are simulated.

The slipped case rotates the simulated illumination reader's common magnetic target relative to the knob by five degrees after the arm has parked. The camera still sees the original light setting. Each Hall die receives new register values through the native bridge. Both respond to a shifted target, so their agreement alone cannot establish that the dial setting was retained. This fault injection exercises the target-to-knob interface on the reader PCB assembly.

The last intentional stroke on each dial sets its stationary reference. After parking, a delta with magnitude at or above 0.6° on any dial holds the mission. The window comes from the existing workcell idle-axis check. Qualify it against the assembled reader, target and actual microscope. The reference also retains drift accumulated while a different knob is in use. A correction applied to the same knob establishes a new reference.

Open the [paired image and angle comparison](park-reader-results.pdf), [full measurement comparison](comparison.json), and [bench record](bench-target-retention.csv). The arm archive includes both mission logs, the actual captured PNGs, native register readings, motion records and model response receipts. The comparison reconstructs the former acceptance condition on these same records. It checks each die's raw pre/post rotation separately and compares the camera metrics against the saved native pixels.

## First-article target retention

1. On the restrained, unpowered arm or an isolated knob fixture, provide an external angular reference on the knob shaft and separate registration marks on the magnet carrier and shaft. Record the datum, target gap, instrument resolution and uncertainty. Capture both dies at a fixed angle and measure stationary repeat scatter.
2. Under the validated workcell operating procedure, move the dial, withdraw and park. Independently measure the shaft before and after withdrawal, record both die readings and capture the corresponding image metric. For illumination and focus record spot signal, and for the stage record bead position. Preserve the timestamped captures.
3. On a dedicated restrained test fixture with an adjustable target carrier, hold the shaft fixed and apply a known angular offset to the carrier. Verify that both dies report the offset, the external shaft reference stays fixed, and the completed work order enters hold. Re-establish the target registration before testing another axis. Record any play in the target or its mount.

## Reproduction

From the modular checkout, run the following commands for separate fresh output directories. The independent paired-review script expects the two case names shown below. Use the numerical environment for the CHD microscope trial with its MuJoCo, OpenCV, native bridge, HMS, dataset and local Ollama model dependencies.

```sh
D=generated/post-mount/chd-25/power-dress
R="$D/can-grip-trial/motion-selected"
python joint_mount_chd25_four_knob_trial.py --field original --rounded-dress "$D/rounded-routes/installed-selection.json" --can-design "$R/full-span-design.json" --out "$R/park-reader/control"
python joint_mount_chd25_four_knob_trial.py --field original --rounded-dress "$D/rounded-routes/installed-selection.json" --can-design "$R/full-span-design.json" --park-reader-slip light --out "$R/park-reader/slipped"
python joint_mount_chd25_can_park_readers.py
```
