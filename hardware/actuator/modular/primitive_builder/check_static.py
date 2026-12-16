"""Cross-check one built pose against MuJoCo inverse statics using the archived joint mass profiles."""

import argparse
import csv
import xml.etree.ElementTree as ET
from pathlib import Path
import mujoco
import numpy as np
from build import HERE, read, save
from compare import leaves


def vec(v):
    return " ".join(str(x) for x in v)


def component(parent, c, mass):
    b = ET.SubElement(parent, "body", pos=vec(c))
    # Inertias have no effect at zero velocity and zero acceleration.
    ET.SubElement(
        b, "inertial", pos="0 0 0", mass=str(mass), diaginertia="0.0001 0.0001 0.0001"
    )


def check(case, result):
    profiles = read(HERE / "stock/joint-reference-masses.json")
    moving = profiles.pop("rotating_parts")
    d = read(result)
    frames = read(case / "frames.json")
    root = ET.Element("mujoco")
    ET.SubElement(root, "option", gravity=vec(d["load"]["gravity_base_m_s2"]))
    world = ET.SubElement(root, "worldbody")
    frame = world
    origin = np.zeros(3)
    parts = leaves(case / "structure.step")
    with (case / "solid-to-piece.csv").open() as f:
        rows = list(csv.DictReader(f))
    for station in frames["stations"]:
        i = station["station"]
        prev, p0 = frame, origin
        if station["primitive"] == "joint":
            T = np.asarray(station["input_mm"])
            origin = T[:3, 3] / 1000
            frame = ET.SubElement(prev, "body", name=f"J{i}", pos=vec(origin - p0))
            ET.SubElement(frame, "joint", type="hinge", axis=vec(T[:3, 2]))
        for row in rows:
            if int(row["station"]) != i:
                continue
            name = row["STEP name"]
            solid = parts[name]
            local = name.split("-", 2)[-1]
            if row["group"] in profiles:
                kg = profiles[row["group"]][local]["mass_kg"]
                rotating = local in moving
            else:
                kg = (
                    solid.Volume()
                    * (
                        2700
                        if row["item"].startswith(
                            ("Right angle elbow", "Straight link")
                        )
                        else 7850
                    )
                    * 1e-9
                )
                rotating = False
            node, datum = (frame, origin) if rotating else (prev, p0)
            component(node, np.array(solid.Center().toTuple()) / 1000 - datum, kg)
    tcp = np.asarray(d["flange_tool_point_base_mm"]) / 1000
    if d["load"]["payload_kg"] > 0:
        component(frame, tcp - origin, d["load"]["payload_kg"])
    model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    external = np.zeros(model.nv)
    moment = (
        np.asarray(frames["flange_mm"])[:3, :3] @ d["load"]["process_couple_flange_nm"]
    )
    mujoco.mj_applyFT(
        model,
        data,
        np.array(d["load"]["process_force_base_n"]),
        moment,
        tcp,
        model.body(frame.get("name")).id,
        external,
    )
    expected = data.qfrc_bias - external
    calculated = np.array([r["total_holding_nm"] for r in d["joints"]])
    err = float(np.max(np.abs(expected - calculated)))
    if err > 1e-6:
        raise ValueError(f"MuJoCo and calculated joint torque differ by {err} N m")
    return dict(
        mujoco_version=mujoco.__version__,
        holding_nm=expected.tolist(),
        maximum_difference_nm=err,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("build", type=Path)
    p.add_argument("static_result", type=Path)
    p.add_argument("report", type=Path)
    args = p.parse_args()
    save(args.report, check(args.build, args.static_result))
