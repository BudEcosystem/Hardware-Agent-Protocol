"""Refine close temporal cable envelopes using the native solids and check both grip mouths."""

import json
import cadquery as cq
import numpy as np

from cad import location
from joint_mount_chd_distal_cad import cable
from joint_mount_chd_distal_cable import distal_frame, points, SELECTED
from joint_mount_chd_cable_spans import BASE, CLAMP, JACKET_MM
from joint_mount_chd_swept_stock import DEST, stock
from kit import Layout, transform


def signed_clearance(solid, xyz):
    point = cq.Vector(*xyz)
    v = cq.Vertex.makeVertex(*xyz)
    if solid.isInside(point, 1e-7):
        return 0.0
    return solid.distance(v)


def refine(rows, solid, spacing=1.0):
    low, high, radius = rows[:, 3:6], rows[:, 6:9], rows[:, 9]
    center = (low + high) / 2
    keys = np.rint(center / spacing).astype(int)
    nodes, inverse = np.unique(keys, return_inverse=True, axis=0)
    samples = np.array([signed_clearance(solid, x * spacing) for x in nodes])
    lower = (
        samples[inverse]
        - np.linalg.norm(center - keys * spacing, axis=1)
        - np.linalg.norm(high - low, axis=1) / 2
        - radius
    )
    i = int(lower.argmin())
    return dict(
        queries=len(rows),
        native_probes=len(nodes),
        lower_mm=float(lower[i]),
        first_tick=int(rows[i, 0]),
        last_tick=int(rows[i, 1]),
        slice=int(rows[i, 2]),
    )


def local_mouths(clamp):
    frame = distal_frame()
    arcs = points(frame, 0.0)
    out = {}
    for grip, triplet in [("J3", arcs[0]), ("J4", arcs[-1])]:
        edge = cq.Edge.makeThreePointArc(*(cq.Vector(*v) for v in triplet))
        bend = cq.Solid.sweep(
            cq.Wire.makeCircle(JACKET_MM / 2, edge.startPoint(), edge.tangentAt(0)),
            [],
            edge,
        )
        host = (
            clamp
            if grip == "J3"
            else clamp.moved(location(frame @ transform(roll_z=90 * SELECTED.clock)))
        )
        out[grip] = bend.distance(host)
    return out


def run():
    study = json.loads((DEST / "motion-clearance.json").read_bytes())
    narrow = {}
    with np.load(DEST / "narrow-queries.npz") as queries:
        for group, name, solid in stock():
            key = group + "/" + name
            if key in queries:
                narrow[key] = refine(queries[key], solid)
        assert set(narrow) == set(queries.files) == set(study["narrow_pairs"])
    clamp = cq.importers.importStep(str(CLAMP / "clamp.step")).val()
    mouths = local_mouths(clamp)
    threshold = study["native_refinement_threshold_mm"]
    body_bound = min(
        min(narrow[k[4:]]["lower_mm"], threshold)
        if k[4:] in narrow
        else row["lower_mm"]
        for k, row in study["bounds"].items()
        if k.startswith("arm/")
    )
    fixture_key, fixture = min(
        ((k, v) for k, v in study["bounds"].items() if k.startswith("fixture/")),
        key=lambda item: item[1]["lower_mm"],
    )
    assert set(mouths) == {"J3", "J4"} and min(mouths.values()) > 1
    assert body_bound > 0 and fixture["lower_mm"] > 0
    # Independently reopen the worst screened fixture in its native pose and
    # compare exact jacket-to-solid distance in the reported time window.
    layout = Layout.read(BASE / "layout.json")
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    fixture_name = fixture_key.split("/")[1]
    f = next(
        o
        for o in json.loads((DEST / "fixture-envelopes.json").read_bytes())
        if o["name"] == fixture_name
    )
    h = np.array(f["half"])
    m = np.eye(4)
    m[:3, 3] = f["center"]
    m[:3, :3] = f["axes"]
    assert f["native_kind"] == "mjGEOM_BOX"
    box = cq.Solid.makeBox(*(2 * h), cq.Vector(*-h)).moved(location(m))

    def native_gap(tick, box):
        pose = q[tick]
        T = layout.frames(np.rad2deg(pose))[0][8]
        jacket = cable(distal_frame(), pose[2]).moved(location(T))
        return jacket.distance(box)

    ticks = np.unique(
        np.linspace(fixture["first_tick"], fixture["last_tick"], 3, dtype=int)
    )
    gaps = [native_gap(i, box) for i in ticks]
    assert min(gaps) >= fixture["lower_mm"]
    report = dict(
        samples=study["samples"],
        modes=study["modes"],
        native_refinements=narrow,
        body_excluding_own_grip_arcs_lower_mm=body_bound,
        invariant_grip_mouth_mm=mouths,
        fixture=fixture_name,
        fixture_lower_mm=fixture["lower_mm"],
        fixture_exact_tick=ticks.tolist(),
        fixture_exact_mm=gaps,
    )
    (DEST / "native-clearance.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
