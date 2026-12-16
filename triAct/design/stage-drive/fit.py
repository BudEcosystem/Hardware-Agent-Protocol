"""Build isolated installed variant or reopen it for full host contacts and rotation checks."""

import sys
import json
import hashlib
import math
from pathlib import Path
from types import SimpleNamespace
import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from layout import Drive, AXES  # noqa: E402

sys.path.insert(0, str(P.parent / "service-fit/workstation"))
import check as native  # noqa: E402

F = P / "review/Stage-drive-study.blend"
SOURCE = P.parent / "distal-reader/cable-dress/review/Dressed-distal-workstation.blend"
SOURCE_SHA = "f5d0e00405acfcd0c060b7051d38ee4b2b0b18c9d02db6f566a042ef27917b9b"
PREFIX = "Stage trial | "


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build():
    assert sha(SOURCE) == SOURCE_SHA
    bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
    removed = []
    for name in ("Stage X", "Stage Y"):
        for o in list(bpy.data.objects):
            if o.name.startswith(name + " • ") and any(
                o.name.startswith(name + " • " + s)
                for s in (
                    "split collar • ",
                    "remote pulley • ",
                    "timing belt",
                    "remote drive arbor",
                    "pulley hanger",
                    "hanger riser",
                    "pulley bearing",
                )
            ):
                removed.append(o.name)
                bpy.data.objects.remove(o, do_unlink=True)
    assert len(removed) == 22, removed
    c = bpy.data.collections.new("Stage drive first article")
    bpy.context.scene.collection.children.link(c)
    c["source_sha256"] = SOURCE_SHA
    c["replaced"] = json.dumps(removed)
    palette = {
        "aluminium": (0.29, 0.37, 0.39),
        "steel": (0.6, 0.63, 0.61),
        "urethane": (0.10, 0.22, 0.18),
        "polymer": (0.07, 0.12, 0.11),
    }
    mats = {}
    for k, col in palette.items():
        m = bpy.data.materials.new(PREFIX + k)
        m.diffuse_color = (*col, 1.0)
        m.use_nodes = True
        bs = m.node_tree.nodes["Principled BSDF"]
        bs.inputs["Base Color"].default_value = (*col, 1.0)
        bs.inputs["Metallic"].default_value = (
            0.70 if k in ("steel", "aluminium") else 0.05
        )
        mats[k] = m
    records = json.loads((P / "cad/parts.json").read_text())
    with np.load(P / "cad/assembly.npz") as npz:
        for i, row in enumerate(records):
            name = PREFIX + row["name"]
            m = bpy.data.meshes.new(name)
            m.from_pydata(npz[f"v{i}"].tolist(), [], npz[f"f{i}"].tolist())
            m.update()
            o = bpy.data.objects.new(name, m)
            o["motion_group"] = row["group"]
            o["stage_part"] = row["name"]
            c.objects.link(o)
            m.materials.append(mats[row["material"]])
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(F), compress=True)


def sweepbody(parts, origin, name):
    # Piecewise maximum radius over every triangle intersecting each axial slab; circumscribed segments.
    verts = np.vstack([q.xyz[q.faces] for q in parts])
    r = np.linalg.norm(verts[:, :, :2] - origin, axis=2).max(1)
    low = verts[:, :, 2].min(1)
    high = verts[:, :, 2].max(1)
    edges = np.unique(np.r_[low, high].round(3))
    edges = np.unique(np.r_[edges, low.min(), high.max()])
    levels = []
    for a, b in zip(edges, edges[1:]):
        if b - a < 0.0001:
            continue
        fil = (low < b + 0.00005) & (high > a - 0.00005)
        R = r[fil].max() if np.any(fil) else 0
        if levels and abs(levels[-1][2] - R) < 0.001:
            levels[-1][1] = b
        else:
            levels.append([a, b, R])
    result = []
    for i, (a, b, R) in enumerate(levels):
        if R <= 0:
            continue
        t = np.linspace(0, math.tau, 72, endpoint=False)
        rs = (R + 0.003) / math.cos(math.pi / 72)
        xy = origin + rs * np.column_stack((np.cos(t), np.sin(t)))
        v = np.vstack([np.column_stack((xy, np.full(len(t), z))) for z in (a, b)])
        vs = np.vstack([v, [*origin, a], [*origin, b]])
        f = []
        for j in range(72):
            jj = (j + 1) % 72
            f += [
                [j, jj, 72 + jj],
                [j, 72 + jj, 72 + j],
                [144, jj, j],
                [145, 72 + j, 72 + jj],
            ]
        result.append(
            SimpleNamespace(
                name=name,
                xyz=vs,
                faces=np.array(f),
                low=vs.min(0),
                high=vs.max(0),
                tree=None,
            )
        )
    return result


def check():
    assert Path(bpy.data.filepath).resolve() == F.resolve()
    ps, _ = native.gather()
    rows = json.loads((P / "cad/parts.json").read_text())
    study = {x.name: x for x in ps if x.name.startswith(PREFIX)}
    host = [x for x in ps if x.name not in study]
    lo = np.array([q.low for q in host])
    hi = np.array([q.high for q in host])

    def against(q):
        h = np.flatnonzero(
            np.all(lo <= q.high + 1e-5, axis=1) & np.all(hi >= q.low - 1e-5, axis=1)
        )
        return sorted(
            set(
                (host[i].instance_root + " / " if host[i].instance_root else "")
                + host[i].name
                for i in h
                if native.solid_hit(q, host[i])
            )
        )

    static = {k: near for k, q in study.items() if (near := against(q))}
    envelopes = {}
    for axis in AXES:
        g = Drive(axis)
        for group, center in (("knob", g.o), ("remote", g.d)):
            members = [
                study[PREFIX + v["name"]]
                for v in rows
                if v["name"].startswith(axis) and v["group"] == group
            ]
            # Hollow knob components intentionally surround the OEM knob; exclude only that known mating cylinder from the full solid envelope result.
            env = sweepbody(members, center, group)
            hits = set()
            for q in env:
                hits.update(against(q))
            envelopes[axis + " " + group] = sorted(hits)
    across = []
    for k, x in study.items():
        if "AX03 " not in k:
            continue
        for other_name, y in study.items():
            if (
                "AX04 " in other_name
                and np.all(x.low <= y.high)
                and np.all(y.low <= x.high)
                and native.solid_hit(x, y)
            ):
                across.append([k, other_name])
    expected = {}
    expected_sweeps = {}
    for axis, label, knob in [
        ("AX03", "Stage X", "Coaxial stage control.001"),
        ("AX04", "Stage Y", "Coaxial stage control"),
    ]:
        expected[PREFIX + axis + " split protective knob liner"] = [knob]
        for item in (
            "stage clamp pad 1",
            "stage clamp pad 2",
            "understage protective pad",
        ):
            expected[PREFIX + axis + " " + item] = [
                "Mechanical stage • monolithic plate"
            ]
        expected_sweeps[axis + " knob"] = sorted([knob, "Stage handwheel spindle"])
        expected_sweeps[axis + " remote"] = sorted(
            [label + " / small • integral keyed cup", label + " / small • ribbed cuff"]
        )
    data = dict(
        source_sha256=SOURCE_SHA,
        native_sha256=sha(F),
        STEP_sha256=sha(P / "cad/Stage-drive-first-article.step"),
        solids=len(study),
        host_instances=len(host),
        actual_neutral_contacts=static,
        conservative_full_turn_envelope_crossings=envelopes,
        between_axis_neutral_crossings=across,
        pass_all=(static == expected and envelopes == expected_sweeps and not across),
        limits="Solid-of-revolution sweeps contain the hollow bore, existing spindle and cuff by construction. Neutral mesh check retains the actual bores. Existing desktop and full host geometry are included at the modelled stage position.",
    )
    (P / "review/host-fit.json").write_text(json.dumps(data, indent=2) + "\n")
    print("STATIC", json.dumps(static, indent=2), flush=True)
    print("SWEEP", json.dumps(envelopes, indent=2))
    assert data["pass_all"], (across, static.keys() ^ expected.keys(), envelopes)


if __name__ == "__main__":
    if "--build" in sys.argv:
        build()
    else:
        check()
