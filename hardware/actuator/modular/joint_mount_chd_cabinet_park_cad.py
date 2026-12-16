"""Place the complete native arm at the measured park endpoint of the dim work order."""

import argparse
import json
import cadquery as cq
from kit import Layout
from joint_mount_chd_cabinet import LANES
from joint_mount_chd_cabinet_cad import feedthrough, installed
from joint_mount_chd_cabinet_guide import DEST
from joint_mount_chd_cabinet_guide_cad import split_guide, wire
from joint_mount_chd_middle_assembly import export
from joint_mount_chd_middle_cad import nearest
from joint_mount_chd_root_cable import BASE
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_swept_stock import stock


def run(name):
    out = DEST / name
    results = out / "indexed-offset-dim"
    rec = json.loads((results / "exposure-park.json").read_bytes())
    live = json.loads((results / "result.json").read_bytes())
    spec = json.loads((out / "installation.json").read_bytes())
    assert rec["state"] == "parked" and rec["operations"][-1] == live["arm_moves"][-1]
    readback = rec["observations"][-1]["joints"]
    assert readback["quality"] == "valid"
    pose = readback["value"]
    layout = Layout.read(BASE / "layout.json")
    rigid, cables = assemble(list(stock()), layout, pose)
    foundation = BASE / "chd-20/foundation"
    rigid += [
        (n, cq.importers.importStep(str(foundation / (n + ".step"))).val())
        for n in ("scalloped-foot", "support-plate")
    ]
    fixed = {f"feed-{i}": wire(y) for i, y in enumerate(LANES, 1)}
    fixed["feedthrough"] = cq.Compound.makeCompound(
        list(installed(feedthrough()).values())
    )
    fixed["bend-support"] = cq.Compound.makeCompound(list(split_guide().values()))
    cfg = spec["mount"]
    h = cfg["stand_height_mm"]
    stand = cq.Solid.makeBox(
        12, 12, h, cq.Vector(cfg["stand_x_mm"] - 6, cfg["stand_y_mm"] - 6, 0)
    )
    native = nearest(stand, rigid)
    moving = min(stand.distance(w) for w in cables.values())
    stationary = min(stand.distance(w) for w in fixed.values())
    assert native["gap_mm"] > 0 and moving > 0 and stationary > 0
    export("parked-arm", rigid, {**cables, **fixed, "stand": stand}, directory=out)
    n = len(cq.importers.importStep(str(out / "parked-arm.step")).val().Solids())
    assert n == 313
    (out / "parked-cad.json").write_text(
        json.dumps(
            dict(
                joint_observation=readback,
                solids=n,
                arm_to_stand=native,
                moving_leads_to_stand_mm=moving,
                nominal_fixed_assembly_to_stand_mm=stationary,
                relaxed_feed_bound_mm=spec["elastic_preflight"]["wire_fixture_bounds"][
                    "camera-stand"
                ]["mm"],
                measured_pose_at_operation=live["arm_moves"][-1]["operation_id"],
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "name",
        choices=("dim-settled-park", "dim-selected-park"),
        nargs="?",
        default="dim-settled-park",
    )
    run(parser.parse_args().name)
