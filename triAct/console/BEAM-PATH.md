# Verify the AX08 camera selector

Call `verify_beam_path(run_id, key, reason)` from an installed cassette session with a loaded, registered ruled target, a seated dry objective and a qualified optical field. The action opens the camera path, measures the ocular detent, and returns to the camera detent. Each visit supplies two independently flushed native exposures. A completed check returns the final preview and raw evidence for all six exposures. [Implementation](beam_path.py)

This check measures light reaching the **camera**. A selector that leaves a dim image at the camera can pass a measured splitter qualification. A selector that diverts virtually all light can pass a measured near-dark qualification. The eyepiece branch has no detector in this study. The sensor ratio describes the particular target, field, exposure and camera response.

## Commissioning

1. Register the AX08 camera and ocular detents, dry objective and slide aliases. Qualify each finite detent-to-detent move, both motion directions and settling time. The controller must start at one of the two marks and reach the other within its commissioned pulse window and single-move limit.
2. With fixed camera mode, sensor geometry, gain and exposure, acquire independent dark frames at the operating temperature. Retain their originals under the installation's calibration ID. Compute an offset and bound its uncertainty in native counts for every Bayer phase in row-major order, or one value for monochrome. Allow read noise and dark drift. Check sensor linearity over the range used.
3. With the actual ruled target, measure a stable, resolved camera image before and after selector travel. Independently characterize ocular/camera signal ratios and repeatability in the same field. The configured interval applies to each native phase's median and 99th percentile. Choose an interval wholly in the accepted near-dark band or wholly above it for a transmitting splitter. Keep the chosen field, lamp, iris, condenser, stage and focus inside their measured operating intervals.
4. Add the resulting `beam_path_check` record to the installed profile. A list may contain multiple records. The installed slide, seated objective and seven stationary spindle intervals must select exactly one record. The console binds the settings to the installed profile fingerprint, camera identity, native format, resolution, exposure and gain.

This is the **native fixture's** transmitting-splitter record. Replace the values with installation measurements.

```json
{
  "beam_path_check": {
    "qualification_id": "calibrated-splitter",
    "dark_calibration_id": "fixture-shutter-dark-12bit",
    "camera_id": "opaque/Test_2", "serial": "GEMKO-TEST-0001",
    "width": 160, "height": 160, "resolution_index": 0,
    "valid_bits": 12, "fourcc": "RGGB", "exposure_us": 9876, "gain_pct": 106,
    "black_counts": [64, 68, 65, 66], "dark_uncertainty_counts": 3,
    "slide_ids": ["ruled-reference"], "dry_objective": 10, "settle_ms": 75,
    "stationary_windows": {
      "AX01": [-3, 3], "AX02": [-3, 3], "AX03": [-3, 3], "AX04": [-3, 3],
      "AX06": [-3, 3], "AX07": [-3, 3], "AX09": [-3, 3]
    },
    "min_camera_signal_fraction": 0.18, "near_dark_ratio": 0.03,
    "max_repeat_fraction": 0.025, "max_return_fraction": 0.05,
    "ocular_ratio_range": [0.16, 0.24]
  }
}
```

## Read the evidence

The ratio bounds use the dimmest and brightest repeated measurements at the two camera visits and the ocular visit, including a worst-case offset error. Camera repeat and return tolerances use fractions of the dark-corrected camera signal. The 99th-percentile check can detect localized leakage that the field median misses. Analysis uses the central native area, up to 512 × 512 photosites. Very small leaks, vignetting outside the ROI, optical power at the eyepiece and absolute radiant flux require other measurements.

The two bright camera visits must resolve the same repeated ruling pattern. A transmitting ocular detent must also resolve that pattern. Missing light at both positions, a failed bright return, unchanged brightness despite selector movement, missing splitter residual, bright unstructured scatter, clipping and out-of-band response each leave the check inconclusive. The computed result includes the final spindle detent even when a usable camera image could not be verified. Only confirmation persists as an observation under `optics.beam_path`. [External MCP action](agent_stdio.py) · [Integration test](test_beam_path.py)

Every exposure carries its camera operation ID, original pixel SHA-256, registered selector pulse position, stationary stage and cassette record, and independent optical-barrel observations bracketing acquisition. The browser evidence drawer shows moves, samples, classification and interruptions. Stop, barrel unseat or changed custody interrupts further travel. Read the current hardware state before a new action. An interrupted selector might remain at the ocular detent. Reusing the same command key addresses the original command. The normal stage-reference and field-optics workflows continue to require the camera detent.

## Native evidence

The full strict BHMS rack ran compiled pod, hub and loader processes on pseudo-terminals. A separate optical reader challenged the barrel. The SDK fixture generated 160 × 160 12-bit RGGB raw pixels from the motor core’s independently read AX08 STEP count. The tests compared sensor bytes with both the camera SHA-256 and the run’s original array. Eight unrelated spindle counters stayed fixed and no motor port was powered during the six exposures. No physical optical train was tested.

| Native challenge | Observed outcome |
| --- | --- |
| Selector with 20% residual camera image | All four dark-corrected median bounds fall between 19.7% and 20.3%. The expected bright camera image returned. [Receipt](review/beam-path/splitter/receipt.json) |
| Selector with 0.3% residual | All four median intervals fall within 0.15–0.50%, inside the commissioned 0–2.5% band. [Receipt](review/beam-path/dark/receipt.json) |
| Stuck optical selector, blocked port, failed bright return, absent expected residual, flat scatter and partial bright leak | Each fault produced an inconclusive result. A separate barrel unseat during the ocular exposure quarantined its raw image. Loss of the loaded-glass contact during another challenge quarantined that exposure with its pre-exposure custody record. [Fault evidence](review/beam-path/splitter/faults.json) · [Custody quarantine](review/beam-path/custody/quarantine.json) |
| Stop at the ocular detent | The output remained at 16 emitted pulses with no selected motor supply. The operator's stop prevented an automatic return. [Stop evidence](review/beam-path/dark/stop.json) |

The splitter evidence includes the first camera exposure, its ocular partner, and the second camera return as original SDK bytes in little-endian uint16 containers, 12 valid LSBs. [Initial camera](review/beam-path/splitter/camera_initial.raw) · [Ocular](review/beam-path/splitter/ocular_challenge.raw) · [Camera return](review/beam-path/splitter/camera_return.raw) · [Returned preview](review/beam-path/splitter/returned.png)

Run from the repository root with the console, strict BHMS, camera and MCP dependencies installed. To retain new evidence, point `TRIACT_SELECTOR_REVIEW` at a new directory.

```sh
TRIACT_SELECTOR_REVIEW=/tmp/triact-selector-evidence \
python -m unittest -v triAct.console.test_beam_path
```
