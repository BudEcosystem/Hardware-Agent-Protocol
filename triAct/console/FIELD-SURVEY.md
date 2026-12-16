# Inspect and revisit selected fields on a dry slide

An agent can choose where to inspect in stage millimetres, compare what it sees at each position, and return to a feature it selects from the images. The saved run starts with the slide in shelf 1 and the X drive released, turned by hand and re-engaged in the native fixture. The agent locates the carriage with its separate camera before exchanging the slide. The optics and contact signals in this run are simulated. [Agent client](field_survey.py) · [Native fixture](test_field_survey.py) · [Image and mechanism calibration](../design/rotor-reader/survey/README.md)

## From shelf to shelf

| Visit | Measured X, Y (mm) | Repeatable dark marks | Strongest contrast drop |
|---|---|---:|---:|
| Field 1 | −1.194, +0.010 | 1 | 30.7% |
| Field 2 | −0.095, +0.947 | 2 | 54.5% |
| Field 3 | +1.106, +0.070 | 0 | — |
| Return to field 2 | +0.007, +0.948 | 2 | 54.5% |

Each position has a 0.204 mm radial uncertainty bound. The client found the best fine focus at +40 pulses and verified the transfer park at zero after each visit. It chose field 2 because its strongest dark mark gave the largest repeatable contrast drop as a fraction of the camera's full digital range. The stage departed by at least 1.078 mm after accounting for both position uncertainties. On return, the background and both marks shifted 50 image pixels in X. Matching the surrounding texture made it possible to identify both marks again. The loader returned the slide to its registered shelf and the custody revision advanced from 0 to 2. Repeating the same client request issued no additional movement. [Survey and original-frame identities](review/field-survey/survey.json) · [Replay measurements](review/field-survey/replay.json)

![Measured field positions, repeatable marks and links to the source exposures](review/field-survey/fields.png)

## Run with a registered instrument

Start the instrument console and its installed endpoints. Enroll the carriage camera, X and Y motor-angle readers, stage travel, a dry objective, the fine-focus corridor and its independent park. A shelf exchange additionally requires a qualified stage lock, retraction witness, local drive interlocks and retained cassette custody. The qualified exchange path in this release is the compiled fixture. The corresponding physical retrofit is a first article awaiting fit and qualification. [Installed operation](OPERATING.md) · [Stage registration](STAGE-DATUM.md) · [Dock controller tests](../loader/review/exchange/stage-dock.json)

```sh
python -m triAct.console.field_survey \
  --slot 1 --field -1.2 0 --field 0 0.9 --field 1.2 0 \
  --tolerance-mm 0.35 --minimum-drop 0.12
```

Omit `--slot` when starting with registered dry glass already seated under the clip. Supply `--box X Y WIDTH HEIGHT` to restrict the analysis to a region 192–1024 pixels wide and high within the delivered camera frame. The shelf number addresses a registered inventory position. The experiment records its custody alias. A separately enrolled label reader can identify a marked slide using `find_and_load_slide`. To resume an interrupted client, pass the original `--run-id` and the same arguments. Use `--survey-id` for a new experiment within an existing session. [MCP commands](agent_stdio.py)

Each visit retains two separately acquired, focused specimen exposures plus before-and-after carriage photographs. The analysis verifies the original files, camera identity, settings, slide custody and common physical field. Background patches spread across the image establish the return displacement independently of the dark marks. When a large enough displacement leaves both candidate positions visible, the analysis tests whether each mark followed the glass or stayed fixed in the camera. An ambiguous match or unreadable texture yields an unresolved result. In the fixture the three nominal fields cover 3.146 mm². The actual Gemko’s relay, usable field size, mechanical bounds and optical resolution require measurements. [Image analysis](field_review.py) · [Camera-fixed, flat and periodic controls](test_field_review.py) · [Optical sampling assumptions](../design/rotor-reader/survey/README.md)

## Replay the acquisition

Extract [the session](review/field-survey/session.zip) into an empty directory. It contains the events, native specimen arrays, and the stage-camera originals associated with the waypoints, specimen exposures and exchanges. The [companion archive](review/field-survey/focus-carriage.zip) expands into the same directory and adds the carriage photographs taken during fine focus. The following command recomputes the four field reviews, including raw pixel and carriage-archive checks. The first exposure from the return visit is also available as a preview. [Return exposure](review/field-survey/return-field.png)

```sh
python -m triAct.console.field_review /path/to/extracted/20261121T190639Z-d6b164a2
```

## Verify a strongest mark in the last field

The deterministic decision test decodes the eight original specimen arrays and their paired carriage observations from the recorded session. It presents the three measured fields to the deployed selection routine in clean, weak, strong order. The routine must select field 3 and request a distinct departure. The original acquisition also contains a physical departure and an independently imaged revisit of that strong field. Only the decision input order changes in this replay. The default native integration still executes the complete primary shelf-to-shelf survey.

```sh
python -m unittest triAct.console.test_field_survey.RecordedFieldDecision
TRIACT_SHUFFLED_FULL=1 python -m unittest triAct.console.test_field_survey.FieldSurvey.test_last_field_wins_after_moving_marks_to_another_location
```

The full native run on 22 November completed in 173.616 s with the strong mark moved to the last field. The three visits found zero, one and two marks. The client selected field 3, left it, reacquired the same feature from new exposures, returned the glass to its shelf and finished with all motor outputs off. The test also replayed the saved field evidence before releasing its temporary run directory. An earlier run on a busy host exceeded the 2,000 ms optical witness window and stopped. The passing run used the same freshness guard. [Full-run verification](review/field-survey/shuffled-native.json) · [Fixture and assertions](test_field_survey.py)
