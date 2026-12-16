"""Bare elbow convergence and six-axis compliance at the loaded HMS pose."""

import argparse
import hashlib
import json

import numpy as np

from stiffness import ROOT, layout_baseline, solve

DEST = ROOT / "generated/guided-elbow"


def main(remesh):
    path = DEST / "body.step"
    meshes = DEST / "stiffness.json"
    if remesh:
        rows = [solve("elbow", h, path) for h in (6.0, 4.0, 3.0, 2.4)]
        meshes.write_text(json.dumps(rows, indent=2) + "\n")
    rows = json.loads(meshes.read_text())
    stock = json.loads((ROOT / "generated/stiffness.json").read_text())["parts"]
    q = json.loads((DEST / "motion.json").read_text())["360"]["hms"]["observed_deg"]
    new = layout_baseline(
        ROOT / "layouts/guided-camera/six-axis-360.json",
        {"link": stock["link"], "elbow": rows},
        q,
    )
    old = layout_baseline(ROOT / "layouts/six-axis.json", stock, q)
    diagonal = np.array([np.diag(r["compliance"]) for r in rows])
    delta = 100 * abs(diagonal[-1] - diagonal[-2]) / diagonal[-1]
    assert max(delta) < 5
    result = dict(
        body_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        last_diagonal_change_percent=delta.tolist(),
        stock_elbow_kg=json.loads((ROOT / "generated/inertias.json").read_text())[
            "elbow"
        ]["mass_kg"],
        guided_elbow_kg=json.loads((DEST / "fit.json").read_text())[
            "installed_mass_without_key_kg"
        ],
        guided_arm=new,
        stock_arm=old,
    )
    (DEST / "structural-comparison.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remesh", action="store_true")
    main(parser.parse_args().remesh)
