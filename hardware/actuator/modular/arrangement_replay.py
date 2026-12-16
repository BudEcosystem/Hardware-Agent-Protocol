"""Reconstruct these test assemblies offline from all signed seam photographs."""

import argparse
from dataclasses import replace
import json
from pathlib import Path

import cv2
import numpy as np

from assembly_scan.reader import digest, installation, observe, read
from kit import Layout, unique_fields


def replay(path):
    receipt = json.loads((path / "receipt.json").read_bytes())
    layout = Layout.read(path / "layout.json")
    assert receipt["assembly"] == layout.identity
    install = path / "scan/installation.json"
    inventory, chain, enrollment, key = installation(layout, install)
    folder = path / "scan/initial"
    payload = (folder / "scan.json").read_bytes()
    key.verify((folder / "scan.sig").read_bytes(), payload)
    scan = json.loads(payload, object_pairs_hook=unique_fields)
    assert scan["assembly"] == layout.identity
    assert (
        set(scan["frames"]) == set(scan["sha256"])
        and len(scan["frames"]) == len(chain) - 1
    )
    proof = receipt["installation"]
    binding = proof if proof["admitted"] else proof["mismatch"]
    assert binding["epoch"] == scan["epoch"] and binding["scan_sha256"] == digest(
        payload
    )
    edges = {}
    for name in scan["frames"]:
        assert Path(name).name == name and name.endswith(".png")
        data = (folder / name).read_bytes()
        assert digest(data) == scan["sha256"][name]
        u, v, q = observe(
            cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        )
        assert (u, v) not in edges
        edges[(u, v)] = q
    ordered = list(zip(chain, chain[1:]))
    assert set(edges) == set(ordered) and edges[ordered[-1]] == 0
    modules = [(inventory[v][0], edges[(u, v)]) for u, v in ordered[:-1]]
    actual = replace(layout, modules=modules)
    assert proof["admitted"] == (layout.identity == actual.identity)
    q = [receipt["settled_deg"]]
    measured = actual.frames(q)[1][:3, 3]
    planned = layout.frames(q)[1][:3, 3]
    if proof["admitted"]:
        np.testing.assert_allclose(measured, receipt["final_mm"], atol=1e-7, rtol=0)
        assert receipt["operation"]["state"] == "completed"
        if receipt.get("service_cycle"):
            cycle = receipt["service_cycle"]
            assert (
                cycle["opened"]["quality"] == "invalid"
                and cycle["opened"]["value"] is None
            )
            assert cycle["new_epoch"] != scan["epoch"]
            read(
                layout,
                path / "scan/refitted",
                cycle["new_epoch"],
                install,
                expected_release=enrollment,
            )
            np.testing.assert_allclose(
                cycle["restored"]["value"], measured, atol=1e-7, rtol=0
            )
    else:
        assert (
            receipt["operation"]["state"] == "failed"
            and receipt["operation"]["effect"] == "none"
        )
    reported = receipt["final_mm"]
    return dict(
        scan_sha256=digest(payload),
        installation_sha256=enrollment,
        seams=len(edges),
        registered=layout.identity,
        observed=actual.identity,
        measured_modules=modules,
        joint_deg=q,
        offline_flange_mm=measured.tolist(),
        nominal_flange_mm=planned.tolist(),
        nominal_discrepancy_mm=float(np.linalg.norm(measured - planned)),
        fresh_pose=reported,
        reported_error_mm=None
        if reported is None
        else float(np.linalg.norm(measured - reported)),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    a = p.parse_args()
    result = {
        name: replay(a.campaign / name)
        for name in ("original", "reclocked", "misassembled")
    }
    (a.campaign / "seam-replay.json").write_text(json.dumps(result, indent=2) + "\n")
