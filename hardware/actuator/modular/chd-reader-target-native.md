# Six-axis microscope with a modeled magnetic dial target

This bench campaign sends simulated cube-field angles to four native reader processes through pseudo-terminals. The processes execute the compiled bridge protocol, including three bottom/top sample pairs per challenge. The host applies the existing registered periodic correction, die disagreement check and interval estimator. A live local Qwen3 4B agent selects microscope actions and judges the resulting measurements through HMS. The two bridge status bytes are set to the healthy fixture value. Magnetic diagnostics, board noise and physical transport timing require bench measurements.

## Fixture registration

A simulated reference supplies 72 external-angle and raw-register pairs over one revolution in the centered seating condition. Each die has its own 72-knot periodic correction in raw-count space. A separate angular grid at the two mechanical extremes sets the simulated registration allowances. The native bridge sweep then compares its reported intervals with 521 external setpoints from −65° to +65° in 0.25° increments. Each registered profile is marked as fixture evidence. Actual hardware requires an independently enrolled physical gauge record.

The initial magnetic calculation used the arithmetic mean of two die angles. The actual reader centers the enclosing interval formed from both registered dies, including their individual calibration and quantization allowances. This difference affected the design. At **0.030 mm** maximum diametral journal clearance, ten of 384 fit configurations had at least one apparent parked movement at or above 0.6°. The compiled bridge reproduced **0.6342°** at a stationary 17° in the worst configuration.

The revised matched journal allows **0.015–0.020 mm** diametral clearance, measured on both interchangeable spindles. On the same grid, all **200,064** paired comparisons were below 0.6°. The largest was **0.5556°** at a stationary 4.25°. The native bridge repeated that result across both mechanical stops. These figures use the selected offsets, three cube sizes and a separate centered calibration for each geometry. The model requires further checks of clearance and friction at operating temperature, sensor noise, actual magnetization, wear and head reseating. Its 0.0444° modeled margin is small.

## Evidence

- [Compiled-bridge traces and live microscope comparison](native-reader-results.pdf)
- [Initial fit grid](registered-fit-grid.json) and [its limiting native sweep](registered-fit-grid/sweep-summary.json)
- [Matched fit grid](matched-journal-grid.json) and [its limiting native sweep](matched-journal-grid/sweep-summary.json)
- [Four reviewed agent missions](live-missions.json) and [initial analog geometry used for the first pair](initial-geometry.json)

The full arm ZIP contains the PNGs, arm operations, model replies, raw reader words and target angles in the six-axis CAN installation's `motion-selected/native-target` directory. Both the small control and focus spindles use the same journal and cube stack. The mission uses one adverse seating geometry on all four dials for comparison. Each run measures light, both stage axes and focus, then switches the seating condition at park. In the fault case the light target shifts an additional 5° relative to its knob. The independent review compares the parked stage and focus with the reference bead coordinates using recorded simulated shaft angles. The agent receives the camera and registered dial measurements.

## Reproduce from the HMS checkout

Use the CHD microscope numerical environment, a C compiler and make, the local Ollama model, and the recorded bead dataset. From `hardware/actuator/modular`, these commands regenerate the revised fit grid and its limiting native sweep.

```sh
E=generated/post-mount/reader-target-fixture/native-reader
D=generated/post-mount/chd-25/power-dress
R="$D/can-grip-trial/motion-selected"
python chd_reader_target_domain.py
python chd_reader_target_checkout.py --report "$E/matched-journal-grid.json" --out "$E/matched-journal-grid"
python joint_mount_chd25_four_knob_trial.py --field original --target-geometry "$E/matched-journal-grid.json" --rounded-dress "$D/rounded-routes/installed-selection.json" --can-design "$R/full-span-design.json" --out "$R/native-target/matched-healthy"
python joint_mount_chd25_four_knob_trial.py --field original --park-reader-slip light --target-geometry "$E/matched-journal-grid.json" --rounded-dress "$D/rounded-routes/installed-selection.json" --can-design "$R/full-span-design.json" --out "$R/native-target/matched-slip"
python chd_reader_target_campaign.py
```

Use fresh capture directories for new trials. The campaign review expects the two initial captures under `control` and `slipped`. Reproduce them with the saved `initial-geometry.json`. The normalized magnetic response and the bench calibration are simulations; angle coverage on physical hardware is still pending.
