"""Measure how independent encoder resolution affects the six-spindle acceptance decision."""

import csv
import gzip
import json
from pathlib import Path
import tempfile


from inertia_fit import OUT, estimate
from inertia_gain import witness


def quantize(source, destination, step, offset):
    with gzip.open(source, "rt") as raw, gzip.open(destination, "wt") as output:
        reader = csv.DictReader(raw)
        writer = csv.DictWriter(output, fieldnames=reader.fieldnames)
        writer.writeheader()
        for row in reader:
            q = float(row["angle_deg"])
            row["angle_deg"] = format(round((q + offset) / step) * step - offset, ".9f")
            writer.writerow(row)


def simulate(job):
    row, bits, phase = job
    cal = json.loads((OUT / "calibration.json").read_text())
    force_cal = json.loads((OUT / "force-calibration.json").read_text())
    step = 360 / 2**bits
    # Worst-case sum of the source encoder error and the added digitizer error.
    cal["encoder_lsb_deg"] += step
    with tempfile.TemporaryDirectory() as folder:
        raw, force = [
            Path(folder) / name for name in ("samples.csv.gz", "force.csv.gz")
        ]
        for src, dest in ((row["source"], raw), (row["force_samples"], force)):
            quantize(OUT / src, dest, step, step * phase)
        try:
            fit = estimate(raw, cal)
            check = witness(force, cal, force_cal, fit)
            result = dict(
                decision=check["decision"], interval_kgm2=fit["interval_kgm2"]
            )
        except ValueError as exc:
            result = dict(decision="invalid", reason=str(exc))
    return dict(
        serial=row["serial"],
        bits=bits,
        added_lsb_deg=step,
        phase_fraction=phase,
        **result,
    )


def main():
    from concurrent.futures import ProcessPoolExecutor
    from collections import Counter

    all_rows = json.loads((OUT / "force-witness.json").read_text())["specimens"]
    jobs = [
        (r, b, phase)
        for r in all_rows
        for b in ((12, 16, 18, 20, 22) if r["serial"].startswith("SIM-J") else (18,))
        for phase in (0, 0.5)
    ]
    with ProcessPoolExecutor(3) as pool:
        rows = list(pool.map(simulate, jobs))
    counts = {
        b: dict(
            Counter(
                v["decision"]
                for v in rows
                if v["bits"] == b and v["serial"].startswith("SIM-J")
            )
        )
        for b in (12, 16, 18, 20, 22)
    }
    assert counts[12].get("in-range", 0) == 0
    controls = [v for v in rows if v["serial"].startswith("CONTROL-")]
    assert len(controls) == 12 and all(v["decision"] != "in-range" for v in controls)
    (OUT / "encoder-resolution.json").write_text(
        json.dumps(
            dict(
                cases=rows,
                decisions=counts,
                controls_at_18_bits=dict(Counter(v["decision"] for v in controls)),
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    print(counts)


if __name__ == "__main__":
    main()
