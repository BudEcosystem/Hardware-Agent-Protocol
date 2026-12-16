"""Verify work-order receipts, shutter pixels and independently replay the load angles."""

import argparse
from datetime import datetime

from joint_mount_chd_reference_trial import ROOT, OUT, FILE, read, digest, write_json
from joint_mount_chd_seat_trial import MANIFEST
from joint_mount_chd_reversal_audit import check
from bead_volume import BeadCamera, SCALE
import numpy as np
from rack_bead_focus import replay


def verify(name, *, root=ROOT):
    folder = root / name
    live = read(folder / "result.json")
    manifest = MANIFEST if name.startswith("grid-seat-") else FILE
    if name.startswith(("rate100-", "rate250-", "native-rate", "offset-", "indexed-offset-")):
        from joint_mount_chd_reference_audit import rate_enrollment

        manifest, _ = rate_enrollment(name)
    before = datetime.fromisoformat(read(manifest)["time"])
    assert digest(manifest) == read(folder / "reference-transport.json")["enrollment"]
    assert all(
        datetime.fromisoformat(x["reply"]["created_at"]) > before for x in live["trace"]
    )
    assert replay(folder, live) == read(folder / "replay.json")
    check(name, root=root, fixed_route=False, layout_path=ROOT.parent / "layout.json")
    receipt = read(folder / "audit.json")
    camera = BeadCamera(field=live["transmission"]["field"])
    specimen = live.get("specimen_check")
    xyz = np.asarray(camera.spec.home) + SCALE * np.array(
        [live["final_dials"][k] for k in ("stage_x", "stage_y", "focus")]
    )
    truth = read(camera.spec.folder / "source.json")["reference_center_xyz"]
    if specimen is not None:
        np.testing.assert_allclose(specimen["observed_xyz"], xyz, atol=1e-10, rtol=0)
        np.testing.assert_allclose(
            specimen["error_um"], (xyz - truth) * camera.spacing_um, atol=1e-10, rtol=0
        )
        assert specimen["crop_sha256"] == camera.spec.sha
    if live["passed"]:
        assert specimen is not None
        assert (
            np.linalg.norm((xyz - truth)[:2]) <= 1.5 and abs(xyz[2] - truth[2]) <= 1.25
        )
    final = live["arm_moves"][-1]
    turns = [c for c in live["calls"] if c["name"] == "turn_knob"]
    if final["state"] == "failed":
        assert final["error"]["mayHaveActed"] is False and final["effect"] == "none"
        assert "error" in turns[-1]["result"] and all(
            "error" not in t["result"] for t in turns[:-1]
        )
        assert live["answer"]["outcome"] == "unresolved"
        readings = [c["result"] for c in live["calls"] if c["name"] == "read_dials"]
        assert readings[-1] == live["final_dials"]
        values = dict.fromkeys(live["final_dials"], 0.0)
        for turn in turns[:-1]:
            values[turn["args"]["knob"]] = turn["result"]["dial_deg"]
        assert values == readings[-1]
    return dict(
        replay=receipt,
        manifest=digest(manifest),
        passed=live["passed"],
        terminal_position_error_um=((xyz - truth) * camera.spacing_um).tolist(),
        final_phase=final["phase"],
        final_state=final["state"],
        frames=len(live["transmission"]["exposure_dials"]),
        sha256={p.name: digest(p) for p in sorted(folder.glob("*.json"))},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case")
    name = cli.parse_args().case
    write_json(OUT / (name + "-audit.json"), verify(name))
