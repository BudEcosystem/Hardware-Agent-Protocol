"""Inspect reopened exact evaluated new solids against source surfaces and continuous receiver XY sweep."""

from pathlib import Path
import hashlib, itertools, json, sys
from types import SimpleNamespace as S
import numpy as np
import bpy
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path[:0] = [str(P.parents[1]), str(P.parents[1] / "stage-datum")]
from slide_path import local_mesh
from continuous import collide


def inside(n, ss):
    return any(x in n for x in ss)


def world(o, mat, cache):
    v, f = local_mesh(o, cache)
    if not len(f):
        return None
    v = v @ mat[:3, :3].T + mat[:3, 3]
    return S(
        n=o.original.name,
        v=v,
        f=f,
        lo=v.min(0),
        hi=v.max(0),
        g=o.original.get("dock_group"),
        bvh=None,
    )


def touched(a, b):
    if (a.lo > b.hi + 1e-5).any() or (a.hi < b.lo - 1e-5).any():
        return False
    for k in (a, b):
        if k.bvh is None:
            k.bvh = BVHTree.FromPolygons(k.v, k.f, all_triangles=True)
    return bool(a.bvh.overlap(b.bvh))


def note(hist, p, fr):
    if p not in hist and "Glass slide" in p:
        print("first", fr, p, flush=True)
    row = hist.setdefault(p, [])
    if row and row[-1][-1] + 1 == fr:
        row[-1][-1] = fr
    else:
        row.append([fr, fr])


def run():
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    hist = {}
    extra = {}
    internal = {}
    record = {}
    scan = {}
    frames = list(range(1, 313)) + [314, 320, 350, 1830, 1845, 1860, 1890, 1930, 1950]
    if "--quick" in sys.argv:
        frames = [
            1,
            27,
            130,
            135,
            146,
            164,
            188,
            196,
            282,
            292,
            295,
            298,
            312,
            350,
            1845,
            1860,
            1950,
        ]
    frames.sort()
    batch = None
    if "--batch" in sys.argv:
        batch = int(sys.argv[sys.argv.index("--batch") + 1])
        frames = [fr for fr in frames if (fr - 1) // 80 == batch or (fr > 312 and batch == 3)]
    digest = hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest()
    cache = {}
    for fr in frames:
        s.frame_set(fr)
        host = []
        new = []
        fingers = []
        for i in bpy.context.evaluated_depsgraph_get().object_instances:
            o = i.object
            n = o.original.name
            if o.type not in ("MESH", "CURVE", "FONT") or o.hide_render:
                continue
            m = np.array(i.matrix_world)
            v = np.array(o.bound_box) @ m[:3, :3].T + m[:3, 3]
            if (v.min(0) > [65, 48, 230]).any() or (v.max(0) < [-310, -176, 133]).any():
                continue
            # Animated shape keys and original spring motors must use this frame.
            active = o.data.shape_keys if o.type == "MESH" else None
            obj = world(o, m, {} if active or o.original.animation_data else cache)
            if obj is None:
                continue
            if obj.g:
                new.append(obj)
            else:
                host.append(obj)
            if n in ("Glass slide", "Slide register • short edge", "Slide register • long edge"):
                fingers.append(obj)
        specimen = next((a for a in host if a.n == "Glass slide"), None)
        if specimen is not None and fr <= 312:
            for b in host:
                if b == specimen or b.n.startswith(
                    (
                        "Frosted slide label",
                        "Coverslip",
                        "Microscope specimen",
                        "Stained",
                        "Specimen tissue",
                    )
                ):
                    continue
                if touched(specimen, b):
                    note(extra, b.n, fr)
        for a in new:
            for b in host:
                if touched(a, b):
                    note(hist, a.n + " <> " + b.n, fr)
        if fr in (1, 350, 1845, 1860, 1950):
            for j, a in enumerate(new):
                for b in new[j + 1 :]:
                    if touched(a, b):
                        note(internal, " <> ".join(sorted((a.n, b.n))), fr)
            group = {o.n: o for o in new}
            margins = {}
            for j in (1, 2):
                pin = group["Dock | FD08 spring tip " + str(j)]
                land = group["Dock | FD11 isolated target land " + str(j)]
                margins[f"coded_contact_{j}_gap_z_mm"] = float(pin.lo[2] - land.hi[2])
                margins[f"coded_contact_{j}_center_xy_distance_mm"] = float(
                    np.linalg.norm(((pin.hi + pin.lo - land.hi - land.lo) / 2)[:2])
                )
            pin = group["Dock | FD06 ground plunger and retained pickup tail"]
            margins["plunger_tip_z_mm"] = float(pin.lo[2])
            margins["journal_overlap_straight_mm"] = float(
                max(0, 162.55 - max(158.80, pin.lo[2] + 1.50))
            )
            if fr in (1, 1860):
                assert (
                    abs(margins["coded_contact_1_gap_z_mm"]) < 0.002
                    and margins["coded_contact_1_center_xy_distance_mm"] < 0.002
                    and margins["journal_overlap_straight_mm"] > 2.6
                ), margins
            if fr == 1950:
                assert (
                    margins["coded_contact_1_gap_z_mm"] > 4.4
                    and margins["coded_contact_1_center_xy_distance_mm"] > 5.9
                ), margins
            record[fr] = margins
        if fr == 350:
            for a in new:
                if a.g != "receiver":
                    continue
                for b in host + new:
                    if b.g in ("near", "far", "heel", "receiver") or b.n.startswith(
                        (
                            "Stage X vernier",
                            "Vernier graduation",
                            "Stage register •",
                            "Slide register •",
                            "Stage holder •",
                            "XY datum | Rail end",
                            "XY datum | Calibrated ID",
                            "Clip servo •",
                        )
                    ):
                        continue
                    if b.g or b.n != "Stage Y carriage":
                        dx, dy = 9.0, 7.0
                    else:
                        dx, dy = 9.0, 0.0
                    w = collide(a, b, dx, dy)
                    if w is not None:
                        scan[a.n + " <> " + b.n] = w
        if fr % 40 == 0:
            print(fr, len(hist), flush=True)
    payload = dict(
        native_sha256=digest,
        frames=frames,
        host_contacts=hist,
        glass_against_original=extra,
        dock_internal_contacts=internal,
        registered_seat_case_mm=record,
        full_18x14_mm_retracted_receiver_sweep_contact=scan,
    )
    path = "quick-fit.json" if "--quick" in sys.argv else "fit.json"
    result_path = (
        Path("/tmp") / f"triact-dock-part-{batch}.json"
        if batch is not None
        else P / "review" / path
    )
    result_path.write_text(json.dumps(payload, indent=2) + "\n")
    print("ENDED", len(hist), list(scan), flush=True)


run()
