"""Propagate each synthetic bench stiffness interval endpoint into the focus guide."""

import json

from joint_mount_chd_capture import run, OUT

if __name__ == "__main__":
    folder = OUT / "metrology"
    fitted = json.loads((folder / "synthetic-validation.json").read_text())
    torsion = [
        k
        for name in ("5000", "13000")
        for k in fitted[name]["torsional_stiffness_nm_rad"]
    ]
    run(torsions=torsion, guides=(100,), output=folder / "stiffness-bound-capture.json")
