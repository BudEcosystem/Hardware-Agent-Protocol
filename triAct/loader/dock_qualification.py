"""Build the independent native-jig records used for the fixture exchange envelope."""

from argparse import ArgumentParser
import hashlib
import json
import math
from pathlib import Path
import subprocess
import runpy
import io
from zipfile import ZipFile
import tempfile

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "review/exchange/gauge.json"


def file_digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make():
    inputs = [
        (r * math.cos(math.radians(a)), r * math.sin(math.radians(a)), 0)
        for r in (0.0, 0.22, 0.445, 0.465, 0.515, 0.56)
        for a in range(0, 360, 45)
    ]
    inputs += [(0.0, 0.0, inj) for inj in (1, 2, 4)]
    with tempfile.TemporaryDirectory() as tmp:
        program = Path(tmp) / "dock-gauge"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I" + str(HERE),
                str(HERE / "dock_gauge.c"),
                "-o",
                str(program),
            ],
            check=True,
        )
        logs = subprocess.run(
            [str(program)],
            input="".join(f"{x:.12f} {y:.12f} {fault}\n" for x, y, fault in inputs),
            text=True,
            capture_output=True,
            check=True,
        ).stdout
    rows = []
    for i, (request, line) in enumerate(zip(inputs, logs.splitlines(), strict=True)):
        x, y, inj, state, masks, sx, sy, path, rs, rm = line.split()
        x, y, sx, sy = map(float, (x, y, sx, sy))
        inj, state, masks, path, rs, rm = map(int, (inj, state, masks, path, rs, rm))
        assert math.dist((x, y), request[:2]) < 1e-8
        held = (state, masks) == (3, 2)
        true_radius = math.hypot(x, y)
        assert held == (true_radius < 0.45 and not inj)
        if held:
            assert (rs, rm) == (1, 1) and path & 1 and math.hypot(sx, sy) <= 0.04
        elif inj == 2:
            assert (state, masks) == (4, 0)
        elif inj == 4:
            assert (state, masks) == (4, 3)
        # Independent, bounded gauge transform is applied only here. It is never
        # fed into the pin, OEM drive, agent or native receiver model.
        ex = 0.002 * math.sin(i + 0.8)
        ey = 0.002 * math.cos(i * 0.7)
        rows.append(
            dict(
                x_mm=x,
                y_mm=y,
                injection=inj,
                locked=held,
                retained_code=masks,
                retracted=bool(masks & 1),
                return_code=rm,
                state=state,
                gauge_uncertainty_mm=0.005,
                seated_xy_mm=[sx + ex, sy + ey] if held else None,
            )
        )
    design = HERE.parent / "design/rotor-reader/transfer-dock/geometry.py"
    budget = runpy.run_path(str(design))["mechanical_budget"]()
    assert (
        budget["capture_radius_mm"] == 0.45 and budget["seated_radial_error_mm"] == 0.04
    )
    assert (
        budget["min_free_hard_end_entry_mm"] > 0
        and budget["min_free_hard_long_entry_mm"] > 0
        and 0
        < budget["jaw_pad_compression_min_max_mm"][0]
        < budget["jaw_pad_compression_min_max_mm"][1]
        < 0.8
    )
    return dict(
        schema="triact.loader.dock-jig/1",
        design_limits=budget,
        design_sha256=file_digest(design),
        source="fixture",
        units="mm",
        deterministic_fixture=True,
        physical_rail_or_contact_test=False,
        model_sha256=file_digest(HERE / "dock_fixture.h"),
        jig_sha256=file_digest(HERE / "dock_gauge.c"),
        records=rows,
    )


def load():
    j = json.loads(EVIDENCE.read_text())
    if (j["source"], j["model_sha256"], j["jig_sha256"]) != (
        "fixture",
        file_digest(HERE / "dock_fixture.h"),
        file_digest(HERE / "dock_gauge.c"),
    ):
        raise ValueError(
            "The independently executed dock fixture and qualification files disagree."
        )
    if j["design_sha256"] != file_digest(
        HERE.parent / "design/rotor-reader/transfer-dock/geometry.py"
    ):
        raise ValueError(
            "The first-article locating dimensions changed; repeat the docking jig and clearance review."
        )
    return j


def replay():
    folder = EVIDENCE.parent
    receipt = json.loads((folder / "stage-dock.json").read_text())
    commission = json.loads((folder / "commission.json").read_text())
    pin = hashlib.sha256((folder / "commission.json").read_bytes()).hexdigest()
    assert pin == receipt["registration"]["receipt_sha256"]
    gauge = load()
    assert commission["held_out_gauge_records"] == gauge["records"]
    assert commission["design_sha256"] == gauge["design_sha256"]
    assert commission["design_limits"] == gauge["design_limits"]
    assert receipt["source"] == commission["source"] == "fixture"
    samples = []
    with ZipFile(folder / "dock-camera-originals.zip") as outer:
        for op in receipt["load_return"]:
            assert op["dock_sha256"] == pin and op["rail_off"] and op["reported_landed"]
            for original in op["dock_observations"]:
                sample = original["sample_sha256"]
                raw = outer.read(sample + ".zip")
                assert hashlib.sha256(raw).hexdigest() == sample
                with ZipFile(io.BytesIO(raw)) as inner:
                    assert set(inner.namelist()) == {
                        "measurement.json",
                        "first.jpg",
                        "second.jpg",
                    }
                    facts = json.loads(inner.read("measurement.json"))
                    assert all(
                        facts[k] == v
                        for k, v in original.items()
                        if k not in ("sample_sha256", "operation_id")
                    )
                    for frame in original["exposures"]:
                        assert (
                            hashlib.sha256(inner.read(frame["file"])).hexdigest()
                            == frame["sha256"]
                        )
                samples.append(sample)
        assert len(set(samples)) == 6 and len(outer.namelist()) == 6
    print(
        "Two transfer operations, six observed poses, twelve original stage photographs verified."
    )


if __name__ == "__main__":
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--record", action="store_true")
    ap.add_argument(
        "--review",
        action="store_true",
        help="Validate the saved two-transfer optical evidence as well as the independent native jig.",
    )
    a = ap.parse_args()
    data = make()
    if a.record:
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text(json.dumps(data, indent=2) + "\n")
    else:
        assert load() == data, "The archived independent jig results do not reproduce."
    print(len(data["records"]), "cases verified")
    if a.review:
        replay()
