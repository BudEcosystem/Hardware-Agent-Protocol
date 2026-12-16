# Do these dark marks move with the glass?

Moving a slide while observing the image helps distinguish marks associated with the glass from marks that stay fixed in the optical field. The external agent applies that test to textured optical witness glass. It reports native image coordinates and how each mark behaved. Identifying the material or the particular contaminated optical element requires other observations. [Nikon ECLIPSE Si instructions, chapter 5](https://brandlab.coopersurgical.com/m/1654d597484cbe16/original/Nikon-Eclipse-SI-Instruction-Manual.pdf) · [Measured field movement](review/spot-inspection/field-motion.png)

## Run an inspection

Use a commissioned dry objective, camera port, lit field, parked loader, and qualified stage travel with a clear return path. The study needs sufficient stationary background texture and isolated compact dark marks. The installed camera and stage must both provide original exposure and pose evidence. For a cassette survey, start with the enrolled glasses in their shelves, stage empty, and a working independent label reader. Select a probe budget that is qualified for this slide, objective and stage, expected to move the texture several native pixels while the same field remains visible. The example budget of 20 pulses belongs to the simulated stand.

```sh
python -m triAct.console.spot_inspection --cassette --max-probe-pulses 20
```

The agent reads the current inventory and visits the occupied shelves. It reads the mark on each seated glass without a pre-supplied target UID. The optical identity and each acquired frame must agree on slide custody. After inspection, the agent checks the full inventory and expected revision before visiting the next shelf. A repeated UID stops attribution. A challenged field whose motion cannot be resolved stays on stage for inspection. [Cassette workflow](spot_cassette.py) · [Original six-slide results](review/spot-inspection/cassette.json)

Omit `--cassette` to work on a glass already held by the stage. Use `--slots 2 5` to visit a subset, `--box X Y WIDTH HEIGHT` to select an image area, and `--minimum-drop` to set the minimum local dark contrast as a fraction of full camera range. The default is 0.12. Without a box, the client inspects up to 512 × 512 native photosites at the center. Pass the original `--run-id` and arguments after losing the client connection. Use a distinct `--inspection-id` for a fresh intended experiment in the same session. [Reference MCP client](spot_inspection.py) · [Command recovery](SESSION-RECOVERY.md)

## How the agent decides

1. It captures the same field twice. A contrast threshold on local background-corrected cell averages identifies compact marks. If there are no repeatable candidates in that rectangle, it skips the motor challenge. A clipped or dark first image can trigger one bounded change of integration time. The camera restores its default after each trial, and the agent keeps the rejected image with its reason. A field that still fails the image check remains inconclusive.
2. It chooses the available X or Y direction with adequate commissioned travel. The relative move is conditional on the pose and custody from the most recent exposure. The console checks the source pose after acquiring its leases and polls the eight stationary axes, objective reader and slide custody during the move. The fitted moving drive checks its own clutch locally. An observed change during travel requests a stop and leaves the distance uncertain. A guarded stationary handwheel retains its release event even if it returns to the same count between polls. [Manual handback and polling limits](HANDWHEEL.md)
3. It takes two exposures at the displaced position, returns to the observed starting spindle counts and reacquires the original field. In each comparison, two or more separate background areas must agree on image displacement. A patch containing any detected mark is excluded from this calculation. The image must move by at least six native pixels during the challenge and return within 1.2 pixels. When both displaced images agree that travel was too small and the return is verified, the agent can try the other stage knob once. It compares a fresh starting field, optics, custody and all nine spindle positions to the preceding return before moving. Repeated texture, an unverified return or insufficient background detail leaves the result inconclusive.
4. It matches each stable mark against both hypotheses on both displaced frames. Both potential locations must stay inside the measured region. Competing identities, edge loss or disappearance remain unresolved. It saves point annotations on the original frame and records the slide identity and source evidence in instrument memory. [Image processing](spot_vision.py)

Coordinates refer to stored native photosites. The result applies to the selected field, contrast, mark size and illumination. The operator or agent can choose another rectangle or a new field for another inspection.

## Use the source pixels in another agent

Call `capture` or `capture_stage_reference`. Give its `sensor.frame_id`, `sensor.sha256` and a zero-based `x,y,width,height` to `inspect_specimen_region`. It reads accepted installed-camera exposures during a run or after it finishes. Any native rectangle up to 1024 × 1024 may be read, including odd coordinates. Each response carries the original frame size, camera exposure, Bayer phase at the new origin, source and crop hashes, and a lossless PNG. Right-shift each PNG value by `png_left_shift` to recover the exact ADC count. Hash the contiguous decoded samples in little-endian row order to match `counts_sha256_le`. Frames that were quarantined at capture are ineligible.

To mark a finding in a live run, call `annotate_specimen` with the completed capture key, frame ID, pixel digest, public reason and one to 64 points. Each point has `x`, `y` and a `label`. The annotation belongs to its original exposure and records agent authorship. In the console, open the image inspector to read native counts, download the original region, and toggle the annotations on the selected frame. [Annotated camera view](review/specimen-region/annotated-inspector.png)

The same run can cite that annotation in `remember_observation`. A later session can recover its points and source digest. A stage command can likewise cite its reference exposure via the optional `from_frame_key` on `drive_pod` for AX03/AX04. [MCP tools](agent_stdio.py) · [Native pixel checks](specimen_region.py)

## Reproduce the simulated result

In the single-glass trial, five independent 384 × 384 RAW12 exposures located three marks. At +20 AX03 pulses, six independent patches measured a shift of about −12.36 columns and +3.44 rows. The two moving marks matched the optical plant’s glass features. The third stayed fixed in camera coordinates. The drive reported five encoder edges at the displaced pose and zero again at return. A separate slipping-linkage trial returned an inconclusive result, and a subsequent reference to the displaced frame was refused after the spindle returned. [Inspection](review/spot-inspection/inspection.json) · [Independent plant readback](review/spot-inspection/optical-plant.json) · [Fault and no-motion cases](review/spot-inspection/faults.json)

In a separate exposure trial 140,224 of 147,456 photosites saturated at 10 ms. At 5 ms the agent classified all three marks, then a separate capture confirmed the default was 10 ms again. An X-only slipping-linkage trial switched to Y, confirmed the same two glass-moving marks and one image-fixed mark, and returned both spindles to their starting counts. [Exposure trial](review/spot-inspection/exposure.json) · [Default camera readback](review/spot-inspection/restored.json) · [Two-axis trial](review/spot-inspection/recovered-axis.json)

The six-glass trial made 12 custody transitions and ended with every glass back in its original shelf and the stage empty. It confirmed six glass-moving marks and one image-fixed mark at the same place on all six fields. The fixture assigned the optical labels in reverse order relative to its material list, and gave successive glasses different numbers of marks. The client received only instrument observations. Replaying the same plan produced no additional acquisitions or transfers. This evidence uses compiled controllers, contact fixtures and simulated camera sources. Physical performance on a Gemko remains unmeasured. [Cassette archive](review/spot-inspection/cassette-session.zip) · [Integration test](test_spot_cassette.py)

```sh
unzip triAct/console/review/spot-inspection/session.zip -d /tmp/spot-review
python -m triAct.console.spot_review /tmp/spot-review/RUN_ID \
  triAct/console/review/spot-inspection/inspection.json --figure /tmp/spot-review.png
python -m unittest triAct.console.test_specimen_region triAct.console.test_spot_inspection triAct.console.test_spot_cassette
```

Use the extracted directory name for `RUN_ID`. The replay reopens the original photosites and recomputes the five-frame result. To check all six slides, extract the cassette archive and pass its run directory and cassette.json to the same command without the figure option. This also decodes each optical label twice, verifies every return and checks the annotations against the corresponding field. [Single-glass run archive](review/spot-inspection/session.zip)
