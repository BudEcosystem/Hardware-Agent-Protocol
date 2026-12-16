"""Check installed stage-pair hand, ocular and sight lines; bound every added part away from transported glass."""

from pathlib import Path
import hashlib
import json
import sys
import tempfile

import bpy
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent))
import combined_access as check

sys.path.insert(0, str(P.parents[1]))
from slide_path import animation, hierarchy, local_mesh, subpaths


def specimen(scene):
    scene.frame_set(1)
    slide = bpy.data.objects["Specimen slide on stage"]
    keys, _ = animation(slide)
    frames = sorted(set(keys[:, 0]) | {keys[-1, -1]})
    assert frames[0] == 1 and frames[-1] == 312
    paths = subpaths(slide, frames)[:, :, 1:]
    held = []
    shells = []
    source = {}
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        obj = inst.object
        raw = obj.original
        if obj.type not in ("MESH", "CURVE", "FONT") or obj.hide_render:
            continue
        carried = slide in hierarchy(raw)
        added = raw.name.startswith(
            ("Rotor |", "Rotor rack |", "Rotor field |", "XY datum |")
        ) or any(
            raw.get(k)
            for k in (
                "rotor_part",
                "rotor_bezel_relief",
                "rotor_shell_bore",
                "datum_group",
            )
        )
        if not carried and not added:
            continue
        v, f = local_mesh(obj, source)
        if not len(f):
            continue
        m = np.asarray(inst.matrix_world)
        v = v @ m[:3, :3].T + m[:3, 3]
        if carried:
            held.append((raw.name, v))
        else:
            shells.append((raw.name, v.min(0), v.max(0)))
    assert (
        len(held) >= 3
        and any("AX03 six-core" in name for name, _, _ in shells)
        and any(
            "fixed 21" in name.lower() or "fixed-21" in name.lower()
            for name, _, _ in shells
        )
    )
    xyz = np.vstack([v for _, v in held])
    low = xyz.min(0)
    high = xyz.max(0)
    closest, gap = None, np.inf
    for name, a, b in shells:
        for i, span in enumerate(paths):
            lo = low + span.min(0)
            hi = high + span.max(0)
            d = float(np.linalg.norm(np.maximum(0, np.maximum(a - hi, lo - b))))
            if d < gap:
                closest, gap = (name, frames[i], frames[i + 1]), d
    assert gap > 0, closest
    return dict(
        frames=[1, 312],
        bounded_cubic_segments=len(paths),
        carried_parts=[n for n, _ in held],
        installed_witness_obstacle_instances=len(shells),
        minimum_bounding_box_gap_mm=gap,
        nearest=closest,
    )


def run():
    sc = bpy.context.scene
    with tempfile.TemporaryDirectory() as tmp:
        hand = check.pad_tests([350], Path(tmp))[0]
    eye = check.eye_test(sc, 350)
    optical = check.old_readers(sc, [350])[0]
    carried = specimen(sc)
    assert (
        all(v["clear"] for st in hand["stations"].values() for v in st.values())
        and len(hand["stations"]) == 9
    )
    assert all(v["conservative_gap_mm"] > 0 for v in eye["eyes"].values())
    assert (
        not any(optical["complete_optical_quiet_zone_blockers"].values())
        and not optical["seated_specimen_label_camera"]["occluders"]
    )
    out = dict(
        native_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
        operator_reference_frame=350,
        hand=hand,
        ocular=eye,
        specimen=carried,
        reader_optics=optical,
        passed=True,
    )
    (P / "review/access.json").write_text(
        json.dumps(out, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    run()
