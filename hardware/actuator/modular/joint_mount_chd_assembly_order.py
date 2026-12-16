"""Bind the indexed primitive order and output clocks to the manufactured STEP occurrences."""

from hashlib import sha256
import csv
import json
from pathlib import Path

import cadquery as cq
import numpy as np
from scipy.spatial import cKDTree
from cad import clock_pin
from joint_mount_chd_installed_fasteners import BASE, OUT, parts
from kit import EXITS, Layout, transform

M = Path(__file__).resolve().parent


def vertices(s):
    return np.array([v.Center().toTuple() for v in s.Vertices()])


def separation(a, b):
    return float(max(cKDTree(a).query(b)[0].max(), cKDTree(b).query(a)[0].max()))


def run():
    path = OUT / "installed-arm.step"
    hardware = parts(path)
    layout = Layout.read(BASE / "layout.json")
    audit = json.loads((OUT / "assembly-audit.json").read_bytes())
    pose = audit["pose_deg"]
    committed = layout.frames(pose)[0]
    neutral = layout.frames([0] * 4)[0]
    stock = {
        k: p
        for k, p in [
            ("joint", BASE / "chd-20/stator-carrier.step"),
            ("link", M / "generated/link.step"),
            ("elbow", M / "generated/elbow.step"),
            ("hub", BASE / "chd-20/rotor-adapter.step"),
        ]
    }
    clouds = {
        k: vertices(
            parts(p)[k][0]
            if k in ("link", "elbow")
            else cq.importers.importStep(str(p)).val()
        )
        for k, p in stock.items()
    }
    clouds["key"] = vertices(clock_pin())
    coords = []
    rows = []
    j = 0

    def check(name, T, local):
        actual = vertices(hardware[name][0])
        predicted = local @ T[:3, :3].T + T[:3, 3]
        error = separation(actual, predicted)
        if error > 1e-5:
            raise ValueError(f"{name} differs from the assembly order by {error} mm")
        return error

    for i, ((kind, clock), T, Z) in enumerate(
        zip(layout.modules, committed, neutral, strict=True), 1
    ):
        stem = f"{i:02}-{kind}-"
        angle = pose[j] if kind == "joint" else 0
        move = transform(roll_z=angle)
        face = T @ EXITS[kind] @ move
        body = stem + ("stator-carrier" if kind == "joint" else kind)
        errors = {body: check(body, T, clouds[kind])}
        if kind == "joint":
            j += 1
            hub = stem + "rotor-adapter"
            errors[hub] = check(hub, T @ move, clouds["hub"])
        key = stem + ("joint-key" if kind == "joint" else "key")
        errors[key] = check(key, face, clouds["key"])
        wrong = face @ transform(roll_z=90)
        bad = separation(
            vertices(hardware[key][0]), clouds["key"] @ wrong[:3, :3].T + wrong[:3, 3]
        )
        assert bad > 40
        rows.append(
            dict(
                position=i,
                part=kind,
                input_clock_deg=clock * 90,
                drive=f"J{j}" if kind == "joint" else "",
                actuator="NA-CHD-20-100" if kind == "joint" else "",
                enrolled_rotation_deg=angle,
                upstream="Root foot" if i == 1 else f"Position {i - 1}",
                input_attachment="4 x M6 x 20 with washers at keyed foot"
                if i == 1
                else "4 x flanged M6 x 20 with washers at keyed seam",
                output_attachment="4 x M6 x 12 pickup screws"
                if i == 11
                else f"Position {i + 1}",
            )
        )
        coords.append(
            dict(
                position=i,
                input_at_zero=Z.tolist(),
                input_at_focus=T.tolist(),
                output_at_focus=face.tolist(),
                cad_vertex_set_error_mm=errors,
                wrong_quarter_turn_key_error_mm=bad,
            )
        )
    with (OUT / "primitive-order.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    srcs = [BASE / "layout.json", path, *stock.values()]
    data = dict(
        length_unit="mm",
        matrices="Right-handed, column-vector transforms from local to installation coordinates. Translation is in column four.",
        layout_identity=layout.identity,
        profile="NA-CHD-20-100 with installed HELU 25469 harness",
        pose_deg=pose,
        order=rows,
        frames=coords,
        sources={
            str(p.relative_to(M)): sha256(p.read_bytes()).hexdigest() for p in srcs
        },
    )
    (OUT / "arrangement.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    run()
