"""Exercise the compiled reader against the same two fixture seating limits as the mission."""

import argparse
import csv
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
import time

from workcell.microscope_acceptance.acceptance import sources, save

sources()
from chd_reader_target_native import TargetFixture, witness_geometry
from triAct.rotor_reader.dial import DialReader, require_fresh_dial
from triAct.rotor_reader.fixture import fixture_dial_profile, native_reader
from triAct.rotor_reader.reader import WitnessError

OUT = Path(__file__).resolve().parent / "generated/post-mount/reader-target-fixture"
EVIDENCE = OUT / "native-reader"


def run(report, destination):
    destination.mkdir(exist_ok=True, parents=True)
    geometry = witness_geometry(report)
    fixture = TargetFixture(geometry)
    options = fixture.options("light", "AX06")
    cal = options["profile"]
    previous = 0
    rows = []
    captures = []
    default_rejected = 0
    default_outside = 0
    max_uncal_error = 0.0
    example_rejection = None
    baseline = fixture_dial_profile("AX06")
    with (
        TemporaryDirectory() as temp,
        native_reader(
            temp,
            lambda: angle,
            axis="AX06",
            pod_uid=cal.pod_uid,
            reader_type=DialReader,
            **options,
        ) as reader,
    ):
        for step in range(-260, 261):
            angle = step / 4.0
            pair = []
            for side in (-1, 1):
                fixture.state = side
                challenge = token_hex(16)
                observation = reader.observe(challenge)
                require_fresh_dial(
                    observation,
                    challenge=challenge,
                    calibration=cal,
                    service_epoch=reader.service_epoch,
                    reader_boot=reader.boot,
                    after_sequence=previous,
                    now_ns=time.monotonic_ns(),
                )
                previous = observation["sequence"]
                assert abs(observation["dial_deg"] - angle) <= observation["error_deg"]
                counts = [s["raw"] for s in observation["samples"]]
                assert counts[0:2] * 3 == counts
                try:
                    old = DialReader.estimate(observation["samples"], baseline)
                except WitnessError as exc:
                    default_rejected += 1
                    if example_rejection is None:
                        example_rejection = dict(
                            external_deg=angle, side=side, reason=str(exc)
                        )
                else:
                    err = abs(old["dial_deg"] - angle)
                    max_uncal_error = max(err, max_uncal_error)
                    default_outside += int(err > old["error_deg"])
                pair.append(observation["dial_deg"])
                rows.append(
                    [
                        angle,
                        side,
                        *counts[:2],
                        observation["dial_deg"],
                        observation["error_deg"],
                        previous,
                    ]
                )
                captures.append(observation)
            rows[-1].append(pair[1] - pair[0])
    with (destination / "native-angle-sweep.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "independent simulated angle deg",
                "mechanical end stop",
                "bottom raw",
                "top raw",
                "native registered deg",
                "interval half width deg",
                "bridge sequence",
                "change between stops deg",
            ]
        )
        w.writerows([row if len(row) == 8 else row + [""] for row in rows])
    evidence = destination / "acquisitions.json"
    save(
        evidence,
        dict(
            profile=fixture.profiles["light"],
            registration=fixture.registration,
            acquisitions=captures,
        ),
    )
    worst = max(rows[1::2], key=lambda row: abs(row[-1]))
    summary = dict(
        angles=len(rows) // 2,
        compiled_pty_acquisitions=len(rows),
        raw_hall_samples=6 * len(rows),
        capture_sha256=sha256(evidence.read_bytes()).hexdigest(),
        geometry_input_sha256=sha256(report.read_bytes()).hexdigest(),
        max_error_to_external_deg=max(abs(r[4] - r[0]) for r in rows),
        max_interval_half_width_deg=max(r[5] for r in rows),
        worst_parked_shift_deg=abs(worst[-1]),
        worst_angle_deg=worst[0],
        simulated_truth_outside_registered_interval=0,
        prior_profile_rejections=default_rejected,
        prior_profile_example_rejection=example_rejection,
        prior_profile_accepted_intervals_missing_truth=default_outside,
        prior_profile_max_error_of_accepted_deg=max_uncal_error,
        points_at_or_above_park_window=sum(abs(r[-1]) >= 0.6 for r in rows[1::2]),
    )
    save(destination / "sweep-summary.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report", type=Path, default=EVIDENCE / "matched-journal-grid.json"
    )
    parser.add_argument("--out", type=Path, default=EVIDENCE / "matched-journal-grid")
    args = parser.parse_args()
    run(args.report, args.out)
