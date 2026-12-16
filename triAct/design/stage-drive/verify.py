"""Reopen the delivered STEP, compare its solids, and bind every engineering receipt."""

import hashlib
import json
from pathlib import Path
import cadquery as cq
import numpy as np

P = Path(__file__).resolve().parent


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    cad = P / "cad"
    review = P / "review"
    step = cad / "Stage-drive-first-article.step"
    native = review / "Stage-drive-study.blend"
    shapes = cq.importers.importStep(str(step)).val().Solids()
    parts = json.loads((cad / "parts.json").read_text())
    assert len(shapes) == len(parts) == 76
    actual = np.sort([s.Volume() for s in shapes])
    expected = np.sort([p["volume_mm3"] for p in parts])
    assert np.abs(actual - expected).max() < 0.01 and all(s.isValid() for s in shapes)
    hashes = (digest(step), digest(native))
    for f in ("host-fit", "motion", "running-clearances", "hand-access"):
        d = json.loads((review / (f + ".json")).read_text())
        if f != "hand-access":
            assert d.get("step_sha256", d.get("STEP_sha256")) == hashes[0], f
        if f != "motion":
            assert d["native_sha256"] == hashes[1], f
        if "pass_all" in d:
            assert d["pass_all"], f
        if f == "hand-access":
            assert len(d["stations"]) == 9 and all(
                v["clear"] for row in d["stations"].values() for v in row.values()
            )
    datums = json.loads((review / "installed-datums.json").read_text())
    assert datums["native_sha256"] == hashes[1]
    assert len(datums["axes"]) == 2
    out = dict(
        reopened_step_solids=len(shapes),
        all_valid=True,
        max_reimported_solid_volume_difference_mm3=float(
            np.abs(actual - expected).max()
        ),
        scope="Engineering first article; donor geometry and public release unchanged.",
        files={
            str(f.relative_to(P)): digest(f)
            for f in sorted(list(cad.glob("*")) + list(review.glob("*")))
            if f.is_file() and f.name != "checksums.json"
        },
    )
    (review / "checksums.json").write_text(json.dumps(out, indent=2) + "\n")
    print("STEP valid", len(shapes), "native", hashes[1], "STEP", hashes[0])


if __name__ == "__main__":
    main()
