# Compare two marked gauge slides

An external MCP client can give the Gemko a two-slide measurement goal. It searches the cassette by reading the physical glass labels, tries the requested dry lenses in order, measures the two etched rings against the ruling on each glass, and returns both glasses to their source shelves. A client can also call the measurement tool on its own within a longer experiment. [Reference client](gauge_experiment.py) · [Raw image analysis](gauge_vision.py)

## Run a comparison

Configure the installed console with the registered nine axes, specimen camera, six-slot loader and independent slide and barrel readers. Start in the qualified slide-exchange pose with the cassette enrolled, stage empty and a known dry lens and selector detent. Each enrolled gauge has two isolated dark annuli and a row of baseline-connected divisions in the same field. Set the fitted specimen camera exposure and qualify the positions at which this target can be seen. [Installed setup and custody](OPERATING.md#connect-an-installed-instrument)

Add the gauges to the installed profile. Each UID must be the mark on the glass. Enter the division length and **one-standard-uncertainty** value from the applicable calibration for that particular ruling. Keep the document identifying that scale with the instrument. The example values below belong to the native fixture.

```json
"gauge_standards": [
  {"slide_uid":"X42T5N9A","certificate":"fixture gauge X42T5N9A","division_um":10.0,"division_uncertainty_um":0.025},
  {"slide_uid":"81F2VS6P","certificate":"fixture gauge 81F2VS6P","division_um":10.0,"division_uncertainty_um":0.025}
]
```

With the installed console running on the local host, this command asks for a comparison with standard uncertainty of at most 1 µm per slide. It tries 40× first, then 10× if the first field fails the criterion.

```sh
python -m triAct.console.gauge_experiment X42T5N9A 81F2VS6P \
  --objectives 40 10 --max-uncertainty-um 1 --url http://127.0.0.1:8765
```

The client prints the run ID as soon as it connects. To resume in the same live console session, use the same arguments and add `--run-id RUN_ID`. Each intended action has a stable command key. Repeating the same plan in that session retrieves the original motion and exposure receipts. The browser shows the stated reason for each action, buttons for all three source frames per field, and the measured centers on accepted images.

For custom agents, call `find_and_load_slide` or `read_slide_identity`, select the objective and camera port, then call `measure_gauge` with that observation’s `identity_key`. The MCP response includes the latest source image. The receipt carries the label images, registered scale, objective and seat epoch, all nine spindle readings in the saved sidecars, custody revision, camera settings and three original exposure hashes. A shelf alias on its own cannot identify the scale. A receipt from before a return or reloading of the same glass is stale for a new measurement.

## What the measurement means

Each native frame is checked independently. The analyzer works on the central area of up to 512 × 512 photosites. It corrects the illumination field per monochrome or Bayer phase, locates the annular edges and fits the center of each ring. It measures the pitch and direction of the adjacent ruling from resolved graduations. The result is the **component of ring separation along the observed ruling**, in micrometres. The shape, direction, centers and pitch must agree across three fresh exposures. A cropped pair, competing ruling, ambiguous mark or inadequate signal yields an inconclusive observation. A changed stage or barrel witness during exposure withholds the affected frame and records it in quarantine.

The standard-uncertainty estimate includes image fit, repeatability of the mean, and the scale certificate. These three model terms are returned separately. Physical qualification must also address local optical distortion, temperature and whether the stated division applies in the measured field. Uniformly missing alternate graduations can mimic a different pitch. Establish which marks count as one division when qualifying the glass. For two accepted slides the comparison reports the second spacing minus the first and a conservative upper bound on the standard uncertainty from those two models. It adds the two uncertainties because their correlation may be unknown.

## Native controller exercise

The client searched two independently labeled pieces of glass, tried both lenses, reacquired each field, and returned the stage empty at revision 6. The fixture couples the generated optical scene to the physical-material handoff and native turret motion. Its target spacings are 50.00 µm and 61.50 µm. At 40×, both images lost part of the reference. At 10×, the measurements were **50.00 ± 0.29 µm** and **61.50 ± 0.31 µm**. The recovered difference was **+11.50 µm**, with modeled standard uncertainty bounded by **0.60 µm**. No motor rail was selected during specimen acquisition. The same-key replay, including from the separate command-line process, produced no additional camera exposures or transfers. A separate fixture moved a stage contact during exposure and verified that the original raw image went into quarantine. A physical Gemko measurement is still pending. [Camera comparison](review/gauge-comparison/frames.png) · [Run result](review/gauge-comparison/comparison.json) · [Replayable session](review/gauge-comparison/session.zip) · [Contact fault](review/gauge-comparison/quarantine.json)

A separate check used a real 4,320 × 3,240 microscope photograph by RIT RAJARSHI. It resolved 16 graduation strokes at 69.06 image pixels per division. That glass has detached strokes and no ring pair, so the paired-ring measurement correctly declined to report a physical distance. [Photograph, attribution and measured graduations](review/gauge-real/README.md)

To replay the saved run locally, extract the session ZIP into an empty directory and point the console at it.

```sh
unzip triAct/console/review/gauge-comparison/session.zip -d /tmp/gauge-review
python -m triAct.console --empty --data /tmp/gauge-review
```
