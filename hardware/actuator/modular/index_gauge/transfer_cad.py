"""Fit the same nine-part flag to a six-axis chain using another indexed tool clock."""

import json
from dataclasses import replace
from pathlib import Path
import cadquery as cq
import numpy as np
from cad import AL, STEEL, at_elbow_exit, clock_pin, elbow, export_layout, joint
from kit import ROOT, Layout, transform

HERE = Path(__file__).resolve().parent
CAD = HERE / "cad"
pose = [6.0, -7.0, 10.0, 8.0, -9.0, 15.0]
layout = Layout.read(HERE / "spindle.json")
layout = replace(
    layout,
    modules=Layout.read(ROOT / "layouts/six-axis.json").modules,
    rigid_tool=replace(layout.rigid_tool, clock_quarters=1),
)
(HERE / "six-axis.json").write_text(json.dumps(layout.to_spec(), indent=2) + "\n")
parts = {
    "joint": joint(),
    "elbow": {"elbow": (elbow(), AL), "elbow-key": (at_elbow_exit(clock_pin()), STEEL)},
}
parts["joint"]["joint-key"] = (clock_pin().translate((0, 0, 160)), STEEL)
path = CAD / "six-axis-flag.step"
export_layout(
    layout,
    parts,
    pose,
    path,
    terminal=cq.Assembly.load(str(CAD / "installed-flag.step")),
)
restored = cq.Assembly.load(str(path))
moving = next(child for child in restored.children if child.name == "Rigid-tool")
# Use the reopened part's global transform and compare it to the two independent FK sites.
pt = cq.Vertex.makeVertex(*layout.rigid_tool.work_point_mm).moved(moving.loc).Center()
expected = layout.frames(pose)[1] @ [*layout.work_point_mm, 1]
assert np.linalg.norm(np.array(pt.toTuple()) - expected[:3]) < 1e-6
(CAD / "six-axis-step.json").write_text(
    json.dumps(
        dict(
            assembly=layout.identity,
            installed_modules=len(layout.modules),
            tool_parts=len(moving.children),
            pose_deg=pose,
            point_mm=pt.toTuple(),
        ),
        indent=2,
    )
    + "\n"
)
