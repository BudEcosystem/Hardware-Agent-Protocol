"""Assemble the CHD variant and socket at the reference focus pose."""

import csv
from hashlib import sha256
import json
import cadquery as cq
import numpy as np
from cad import clock_pin, elbow, link, location
from chd_primitive_placement import placement
from joint_mount_chd_adapter import OUT, build
from kit import EXITS, Layout, ROOT
from seam_service_cad import seated


def run():
    base = OUT.parent
    layout = Layout.read(base / "layout.json")
    episode = base / "dynamic-loads/power/brake-faults/microscope/bead/result.json"
    observed = json.loads(episode.read_bytes())
    assert layout.identity == observed["assembly"]
    pose = next(
        m["target"] for m in observed["arm_moves"] if m["phase"] == "insert focus"
    )
    stock = {"joint/" + n: v[0] for n, v in build().items()}
    for label, shape in [("link", link()), ("elbow", elbow())]:
        stock[label + "/" + label] = shape
        stock[label + "/key"] = clock_pin().moved(location(EXITS[label]))
    stock["seam/screw"], stock["seam/washer"] = sorted(
        seated().Solids(), key=lambda s: s.Volume(), reverse=True
    )
    tool = ROOT / "workcell/direct_access/mechanical/pickup.step"
    stock["tool/socket"] = cq.importers.importStep(str(tool)).val()
    base_views = placement(layout, pose, stock)
    views = {
        "chd-arm": base_views["assembled"],
        "chd-exploded-arm": base_views["exploded"],
    }
    _, tcp = layout.frames(pose)
    arrays = {}
    for k, s in stock.items():
        v, f = s.tessellate(0.08, 0.13)
        arrays[k + " vertices"] = np.array([p.toTuple() for p in v])
        arrays[k + " faces"] = np.array(f)
    np.savez_compressed(OUT / "arm-mesh.npz", **arrays)
    (OUT / "arm-placement.json").write_text(
        json.dumps(views, separators=(",", ":")) + "\n"
    )
    assembly = cq.Assembly(name="CHD-20 pickup with socket")
    for label, key, T in views["chd-arm"]:
        assembly.add(stock[key], name=label, loc=location(np.array(T)))
    path = OUT / "arm.step"
    assembly.export(str(path))
    reloaded = cq.importers.importStep(str(path)).val()
    count = len(reloaded.Solids())
    assert reloaded.isValid() and count == len(views["chd-arm"]) == 231
    with (OUT / "bom.csv").open() as f:
        joint = list(csv.DictReader(f))
    with (OUT / "configured-arm-bom.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Item", "Quantity", "Specification"])
        for r in joint:
            w.writerow([r["Item"], r["Four-axis arm"], r["Specification"]])
        for label, qty, spec in [
            ("Straight link", 2, "130 mm"),
            ("Right angle elbow", 5, "76 x 76 mm"),
            ("Passive clock pin", 7, "One per passive module"),
            ("Seam screw", 40, "Four per intermodule seam"),
            ("Seam washer", 40, "One per seam screw"),
            ("Pickup socket", 1, "Existing machined tool"),
        ]:
            w.writerow([label, qty, spec])
    with (OUT / "configured-arm-bom.csv").open() as f:
        physical = sum(int(r["Quantity"]) for r in csv.DictReader(f))
    assert physical + 4 == count
    (OUT / "arm-readback.json").write_text(
        json.dumps(
            dict(
                source_episode_sha256=sha256(episode.read_bytes()).hexdigest(),
                pose_deg=pose,
                reference_kinematic_layout=layout.identity,
                modules=layout.modules,
                tool_flange_world_mm=tcp.tolist(),
                structural_and_tool_pieces=physical,
                geometric_solids=count,
                arm_step_sha256=sha256(path.read_bytes()).hexdigest(),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
