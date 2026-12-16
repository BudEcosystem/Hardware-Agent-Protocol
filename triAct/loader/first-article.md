# Independent first-article exchange measurements

A fixture engineer can use the offline checker to compare independent gauge traces to the released locator geometry. It requires both insertion directions and eight fault injections. Use a displacement gauge rigidly referenced to the loader, a calibrated lateral load gauge and a separate recorder for the actual receiver, tail, park, clip, power and extension signals. It opens local record files only. The repository contains synthetic examples and no measured hardware article.

```sh
python -m triAct.loader.dock_article /path/to/measurement/manifest.json --source hardware
python -m unittest triAct.loader.test_dock_article
```

Use the manifest schema `triact.loader.dock-article/1`. Record the article, stand, loader and cassette IDs, stage reader and mount IDs, the dimensional and force gauge IDs, calibrated gauge center in millimetres, radial gauge uncertainty and the specified lateral test force. The current example requires at least 20 N and at most 0.009 mm gauge uncertainty. Bind the exact `design_sha256`, stage calibration, independent interlock definition and fitted setup by SHA-256. Attach the original dimensional calibration certificate, force calibration certificate and interlock drawings as local files with their SHA-256. The runnable example gives the exact field names. [Example manifests and CSV generator](test_dock_article.py)

Each trace in `traces` has `kind`, `file` and `sha256`. Its CSV contains the following columns.

| Quantity | CSV columns |
| --- | --- |
| Independent instrumentation | `gauge_uid`, `force_gauge_uid`, `time_ms` (strictly increasing), `x_mm`, `y_mm`, `lateral_load_n` |
| Test state | `phase`, `challenge`, `exchange_request`, `power_ok`, `sampler_alive` |
| Direct contacts and outputs | `retracted`, `seated`, `focus_clear`, `clip_open`, `clip_closed`, `xy_power`, `ext_power`, `extending` |

At each of eight azimuths around the receiver, record one load and one return with initial gauge offset between 0.43 and 0.45 mm including its uncertainty. For `load` record `free, held, load_insert, parked_held, clear`; for `return` record `free, held, return_grip, return_pull, parked_held, clear`. Use `challenge=none` for these phases. Peak lateral test force must reach the specified level while the receiver and XY inhibition are observed. All retained gauge readings including their radial uncertainty must stay within 0.040 mm. The checker looks for eight separate inhibited exchange requests at an outside approach, lost receiver, lost park, jammed pin, contradictory contacts, invalid clip, lost power and missing sampler.

The result reports the greatest sampled seated offset including gauge uncertainty and the smallest recorded peak force. An engineer still needs to examine raw source provenance, calibration, direction and duration of applied load, circuit independence, behavior between samples, stopping time, representative glass and actual transfer clearance. A passing report cannot enable any installed physical transfer. [Assessment implementation](dock_article.py) · [Guarded loader operation](stage-dock.md)
