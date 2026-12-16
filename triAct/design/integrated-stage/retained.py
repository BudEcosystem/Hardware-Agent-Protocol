"""Compare unchanged physical instances, reactions, AX09 and optical sight paths on reopening."""

from collections import defaultdict
import importlib.util
import json
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
D = HERE.parent
sys.path.insert(0, str(D / "distal-reader"))


def module(name, p):
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


w = module("retained_sight", D / "distal-reader/check.py")
c = w.native


def inventory(parts, excluded):
    rows = defaultdict(list)
    for p in parts:
        if p.name not in excluded:
            rows[(p.instance_root or "Stand", p.name, p.local)].append(p.matrix.copy())
    return rows


def run():
    source = Path(bpy.data.filepath)
    group = bpy.data.collections["Stage drive first article"]
    replaced = set(json.loads(group["replaced"]))
    incoming = {o.name for o in group.objects if o.type == "MESH"}
    assert (len(replaced), len(incoming)) == (22, 76)
    donor = D / "service-stay/review/Stay-workstation.blend"
    bpy.ops.wm.open_mainfile(filepath=str(donor))
    frames = (350, 431, 495, 803, 1211)
    tables = {}
    for f in frames:
        bpy.context.scene.frame_set(f)
        parts, _ = c.gather()
        tables[f] = inventory(parts, replaced)
    orig_st = c.stationdata()
    studio = c.studio()
    del parts
    bpy.ops.wm.open_mainfile(filepath=str(source))
    deps = c.physical_deps()
    assert set(orig_st) == set(c.stationdata())
    assert all(
        np.array_equal(m, c.stationdata()[s][1]) for s, (_, m) in orig_st.items()
    )
    assert studio == c.studio()
    rows = {}
    for f in frames + (1532, 1596, 1660):
        bpy.context.scene.frame_set(f)
        parts, _ = c.gather()
        hi = np.array([p.high for p in parts])
        lo = np.array([p.low for p in parts])
        result = {}
        if f in frames:
            ref = tables[f]
            test = inventory(parts, incoming)
            assert set(test) == set(ref), (
                ref.keys() - test.keys(),
                test.keys() - ref.keys(),
            )
            highest = 0.0
            differing = set()
            for tag, previous in ref.items():
                now = list(test[tag])
                for a in previous:
                    i, d = min(
                        enumerate(float(np.max(abs(a - b))) for b in now),
                        key=lambda item: item[1],
                    )
                    now.pop(i)
                    if d:
                        differing.add(tag[:2])
                    highest = max(highest, d)
                assert not now, tag
            assert highest <= 0.00005, (f, highest, differing)
            result.update(
                {
                    "identical_local_mesh_instances": sum(map(len, ref.values())),
                    "world_matrix_max_abs_residual": highest,
                    "non_bit_identical_transforms": sorted(differing),
                    "unchanged_AX09_mesh_instances": sum(
                        len(stuff)
                        for tag, stuff in ref.items()
                        if tag[0] == "Condenser height"
                    ),
                    "unchanged_reader_loom_solids": sum(
                        len(stuff)
                        for tag, stuff in ref.items()
                        if tag[1].startswith("Reader loom |")
                    ),
                }
            )
        marks = {}
        for st, data in w.SOURCES.items():
            for tag in data["ids"]:
                o = bpy.data.objects[w.build.PRE + st + " | Tag " + str(tag)]
                pts = np.array([o.matrix_world @ v.co for v in o.data.vertices[:4]])
                vol = w.frustum(np.asarray(data["eye"]), pts)
                hits = [
                    (parts[i].instance_root or "Stand", parts[i].name)
                    for i in w.broad(vol, lo, hi)
                    if c.solid_hit(vol, parts[i])
                ]
                assert not hits, (f, st, tag, hits)
                marks[str(tag)] = {"reader": st, "whole_quiet_zone_blockers": hits}
        result["quiet_zones"] = marks
        rows[f] = result
    out = {
        "native_sha256": c.sha(source),
        "joint_donor_sha256": c.sha(donor),
        "removed_stage_proxies": sorted(replaced),
        "included_real_stage_meshes": len(incoming),
        "station_matrices_unchanged": sorted(orig_st),
        "camera_and_light_matrices_unchanged": len(studio),
        "external_dependencies": deps,
        "frames": rows,
    }
    (HERE / "review/retained.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    run()
