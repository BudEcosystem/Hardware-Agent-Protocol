"""Inspect the straight and radial fastener service paths in the CHD arm CAD."""

import json
import cadquery as cq
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from kit import ROOT
from seam_service_cad import inspect


def run():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    files = {
        "joint": OUT / "joint.step",
        **{k: ROOT / "generated" / (k + ".step") for k in ("link", "elbow")},
    }
    solids = {k: cq.importers.importStep(str(p)).val() for k, p in files.items()}
    report = inspect(layout, solids)
    report["fixture_sha256"] = []
    report["step_inputs"] = {k: digest(v) for k, v in files.items()}
    (OUT / "simulation/service.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["passed"], len(report["stations"]), flush=True)


if __name__ == "__main__":
    run()
