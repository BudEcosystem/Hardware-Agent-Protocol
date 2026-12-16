# Tune condenser height and iris from the ruled field

Use `tune_field_optics(run_id, key, reason)` in an installed cassette session with a qualified inert ruled target. The action holds the loader, camera and nine spindle leases, compares a grid of commissioned iris and condenser settings, and returns the last camera preview together with its measurement receipt. It leaves lamp level, focus, specimen position, camera exposure, gain, objective and beam path fixed. [Installed agent](agent_stdio.py) · [Comparison procedure](field_optics.py)

## Commission the field

Use a dry objective with an independently registered barrel and seat. Register the target under its cassette alias, mount it under the closed clip, select the camera path and establish usable focus and illumination. Choose a stationary field with several dark and light ruling edges spanning the image. The station profile must include qualified positions for each iris and condenser mark. Measure the safe joint range on the actual stand, including clearance to the slide, stage and objective at all intermediate condenser positions, repeatability of spindle-to-control coupling and the field settling time. Registration on this target transfers only to its qualified configuration.

The native fixture uses this small grid. The example's numerical values describe the fixture.

```json
{
  "field_optics": {
    "qualification_id": "ruled-field-native",
    "slide_ids": ["ruled-reference"],
    "dry_objective": 10,
    "stationary_windows": {
      "AX01": [-5, 5], "AX02": [-5, 5], "AX03": [-5, 5], "AX04": [-5, 5]
    },
    "iris_settings": ["42", "68"],
    "condenser_settings": ["0", "0.5"],
    "settle_ms": 0
  }
}
```

The instrument can supply a list of qualification records for different targets, objectives and fields. The slide, objective and four stationary pulse windows must identify exactly one record. Overlapping eligible records stop the action before any motion. Both setting lists name the marks in the instrument's AX07 and AX09 profiles. Each list takes two to five distinct entries. The four nonmoving axes must start within the commissioned pulse intervals and both movable axes within the grid bounds. The camera and the independent objective reader must remain associated with that registered target and seat. [Profile validation](field_optics.py)

## Read the result

Each grid point contributes two independent post-flush raw exposures. The measurement combines local dark/light edge modulation and 20–80% transition width on the same native sensor region. The image pattern must also remain registered to the first accepted field throughout the sweep. A usable winner must separate from the other settings and have accepted competitors differing on each individual axis. The controller moves both axes away, returns to the winning setting and captures its two confirmation exposures. The receipt includes motion and exposure operation IDs, sensor hashes, individual quality measurements, repeated scores and the achieved final spindle positions. Confirmed results persist under `optics.target` for review across sessions. [Native score and repeat checks](optical_quality.py)

* **Confirmed** means that a combination reproducibly resolved the ruled target better than the other qualified settings at this camera pose. Keep the returned confirmation image with the source-frame records.
* **Inconclusive** returns both axes to their starting pulse positions and takes two fresh restoration exposures. Inspect the field, focus, clipping and target structure before repeating with a new operation key.
* **Interrupted** records how many moves and exposures completed. A lost optical seat can quarantine the camera exposure. Inspect the current custody, barrel, spindle positions and hardware condition before issuing further motion. Retrying the identical key addresses its prior command.

This measures acquired edge quality at the tested scale. It supplies no direct measurement of pupil fill, numerical aperture, physical condenser height or optimal settings for another specimen.

## Native integration evidence

The replayable test drives the installed console over external stdio MCP. Ten BHMS endpoints expose nine compiled pod cores and the cassette loader through a compiled hub on pseudo-terminals. An independent OR1 optical endpoint reports the seated barrel. A camera SDK fixture generates 160 × 160, 12-bit RGGB frames from the two motor cores’ emitted pulse counters. Its optical model varies blur, contrast and illumination over 20-photosite ruled bars. Each archived frame hash was checked against the original SDK sensor bytes, a separate native position record and the console’s raw array. Seven other spindle counters remained fixed, and the fixture's physical-port selection was zero at every exposure. This is a simulated camera and hardware interface test. Physical optical performance remains a commissioning measurement. [Integration test](test_field_optics.py) · [Source identities and interruption](review/field-optics/native-witnesses.json)

| Iris mark | Condenser mark | Measured score | Median edge width, sensor pixels |
| --- | --- | ---: | ---: |
| 42% | 0 mm | 0.0403 | 4.33 |
| 42% | +0.5 mm | 0.0852 | 4.27 |
| 68% | 0 mm | 0.1197 | 3.23 |
| 68% | +0.5 mm | **0.3855** | **1.48** |

In this fixture the sweep used eight fresh exposures, then two additional exposures confirmed the 68%/+0.5 mm setting. The console remembered the result after its first session finished. A blank target restored the initial 42%/0 mm pose and yielded no selection. Moving the fixture’s ruling seven native photosites after the first condenser move interrupted the scan even though the two exposures at the new pose agreed with each other. Removing the optical seat during a separate exposure quarantined its raw frame, left both spindles at their last settled pose and dropped the motor rail. [Confirmed receipt](review/field-optics/confirmed.json) · [Returned preview](review/field-optics/returned-preview.png) · [Initial raw frame](review/field-optics/initial.raw) · [Selected raw frame](review/field-optics/selected.raw) · [Blank target receipt](review/field-optics/inconclusive.json) · [Shifted reference before](review/field-optics/shift-reference.raw) · [Shifted reference after](review/field-optics/shifted.raw) · [Quarantined raw exposure](review/field-optics/quarantined.raw)

Run the test from the repository root with the console, camera, strict BHMS and MCP dependencies installed. A C compiler and Make build the native controller processes. `TRIACT_FIELD_OPTICS_VIEW` keeps a complete viewable run directory after the console itself finishes the successful session. The optional review export requires a new directory.

```sh
TRIACT_FIELD_OPTICS_VIEW=/tmp/triact-field-optics-view \
TRIACT_FIELD_OPTICS_REVIEW=/tmp/triact-field-optics-evidence \
python -m unittest -v triAct.console.test_field_optics
```


The figure uses the same native display range for the starting exposure and the independent return exposure. Its profile averages adjacent Bayer cells in two central rows. The source images come from the camera fixture. [Raw sensor comparison](review/field-optics/optical-response.png) · [Console results and source-frame controls](review/field-optics/console-comparison.png) · [Regenerate the figure](field_optics_figure.py)
