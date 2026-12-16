"""Reopen the two full installations and check unchanged members, service solids and desk contacts."""

import json
import sys
import itertools
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import bpy
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from native import DONOR, OUT, SHA, OLD, PREFIX, digest  # noqa: E402

sys.path.insert(0, str(P.parent / "pair"))
import verify as donor_verifier  # noqa: E402
from slide_path import local_mesh  # noqa: E402


def record(name, v, f):
    v = np.asarray(v, dtype=float)
    f = np.asarray(f, dtype=int)
    return SimpleNamespace(name=name, v=v, f=f, lo=v.min(0), hi=v.max(0), tree=None)


def box(name, lo, hi):
    v = np.array(list(itertools.product(*zip(lo, hi))))
    f = [
        [0, 1, 3],
        [0, 3, 2],
        [4, 6, 7],
        [4, 7, 5],
        [0, 4, 5],
        [0, 5, 1],
        [2, 3, 7],
        [2, 7, 6],
        [0, 2, 6],
        [0, 6, 4],
        [1, 5, 7],
        [1, 7, 3],
    ]
    return record(name, v, f)


def tree(o):
    if o.tree is None:
        o.tree = BVHTree.FromPolygons(o.v, o.f, all_triangles=True)
    return o.tree


def hits(a, b):
    if np.any(a.hi < b.lo - 1e-6) or np.any(b.hi < a.lo - 1e-6):
        return False
    if tree(a).overlap(tree(b)):
        return True
    # Positive containment when one complete body falls between opposing faces.
    for u, w in ((a, b), (b, a)):
        p = u.v[0]
        q, n, idx, d = tree(w).find_nearest(p)
        if idx is not None and d > 1e-5 and np.dot(p - np.asarray(q), n) < -1.0e-6:
            return True
    return False


def fabrication_meshes():
    """Compare the fabrication solids' tessellations with all eight saved native parts."""
    report = {}
    with np.load(P / "cad/meshes.npz") as source:
        for label in (k[:-1] for k in source if k.endswith("v")):
            ob = bpy.data.objects[PREFIX + label]
            assert np.array_equal(np.asarray(ob.matrix_world), np.eye(4))
            coords = np.empty(len(ob.data.vertices) * 3, dtype=np.float32)
            ob.data.vertices.foreach_get("co", coords)
            assert np.array_equal(
                coords.reshape(-1, 3), source[label + "v"].astype(np.float32)
            )
            assert all(len(poly.vertices) == 3 for poly in ob.data.polygons)
            indices = np.empty(len(ob.data.loops), dtype=np.int32)
            ob.data.loops.foreach_get("vertex_index", indices)
            assert np.array_equal(indices.reshape(-1, 3), source[label + "f"])
            entry = {"matched_triangles": len(ob.data.polygons)}
            if label.startswith("CR"):
                entry["step_sha256"] = digest(P / "cad" / (label + ".step"))
            report[label] = entry
    assert len(report) == 8
    return report


def capture():
    arr = []
    cache = {}
    for i in bpy.context.evaluated_depsgraph_get().object_instances:
        o = i.object
        if o.type not in ("MESH", "FONT", "CURVE") or o.hide_render:
            continue
        m = np.asarray(i.matrix_world)
        bb = np.asarray(o.bound_box) @ m[:3, :3].T + m[:3, 3]
        if np.any(bb.max(0) < [328, 197, -1]) or np.any(bb.min(0) > [493, 253, 116]):
            continue
        if o.name.startswith("Studio") or o.name in (
            "Desk",
            "Ground",
            "Infinite ground",
        ):
            continue
        v, f = local_mesh(o, cache)
        if len(f):
            arr.append(record(o.original.name, v @ m[:3, :3].T + m[:3, 3], f))
    return arr


def run(
    donor=DONOR,
    native=OUT,
    source_hash=SHA,
    frames=(350, 431, 803, 1532, 1596, 1660),
    out=P / "review/fit.json",
):
    assert digest(donor) == source_hash
    donor_verifier.open_stage(donor)
    orig = {}
    for frame in frames:
        source = donor_verifier.collect(frame, "pair")
        orig[frame] = {k: v for k, v in source.items() if not OLD.fullmatch(k[1])}
    sc = donor_verifier.open_stage(native)
    report = {}
    checks = {}
    for frame in orig:
        seen = donor_verifier.collect(frame, "pair")
        seen = {k: v for k, v in seen.items() if not k[1].startswith(PREFIX)}
        report[frame] = donor_verifier.compare(orig[frame], seen, frame)
        obs = capture()
        new = [o for o in obs if o.name.startswith(PREFIX)]
        host = [o for o in obs if not o.name.startswith(PREFIX)]
        crossing = [(a.name, b.name) for a in new for b in host if hits(a, b)]
        expected = {
            (PREFIX + "CR1_base", "Rotor rack | " + tag + " 60 mm bus bridge PCB")
            for tag in ("AX03", "AX04")
        }
        expected |= {
            (
                PREFIX + "tie_" + str(i),
                "Rotor field | " + tag + " six-core sensor cable",
            )
            for i, tag in enumerate(("AX03", "AX04"), 1)
        }
        unexpected = set(crossing) - expected
        checks[frame] = dict(host_contacts=crossing, unexpected=sorted(unexpected))
        assert not unexpected, (frame, unexpected)
    sc.frame_set(350)
    obs = capture()
    stationary = [
        p
        for p in obs
        if p.name.startswith(PREFIX + "CR1") or not p.name.startswith(PREFIX)
    ]

    def selected(p, tag):
        stem = "Rotor rack | " + tag + " "
        return p.name.startswith(stem) and any(
            p.name[len(stem) :].startswith(t)
            for t in ("60 mm", "Pico ", "Micro-B", "RP2040", "I2C", "mated GH")
        )

    service = {}
    for i, tag in enumerate(("AX03", "AX04")):
        y = 219 + i * 14
        stem = "Rotor rack | " + tag + " "
        card = [p for p in stationary if selected(p, tag)]
        assert len(card) == 11, len(card)
        static = [
            p
            for p in stationary
            if not selected(p, tag) and not p.name.startswith(stem)
        ]
        # Individual body envelopes (all source board bodies cuboids). Retract GH and its dressed pigtails first.
        swept = []
        for c in card:
            s = box("vertical lift " + c.name, c.lo + [0, 0, 0.02], c.hi + [0, 0, 52])
            swept.extend((s.name, p.name) for p in static if hits(s, p))
        assert not swept, (tag, swept)
        tail = next(p for p in obs if p.name == stem + "six-position cord housing")
        gh = box("GH side withdrawal", tail.lo - [7, 0, 0], tail.hi)
        usb = box(
            "host plug fitting gauge",
            [438.51, y - 2 + 4.94 - 4.5, 26.25],
            [483.5, y - 2 + 4.94 + 4.5, 37.75],
        )

        def interference(s):
            return [p.name for p in obs if not p.name.startswith(stem) and hits(s, p)]

        assert not interference(gh), (tag, interference(gh))
        assert not interference(usb), (tag, interference(usb))
        service[tag] = dict(
            card_bodies=len(card),
            continuous_upward_lift_mm=52,
            upward_blockers=swept,
            GH_retraction_mm=7,
            GH_blockers=interference(gh),
            USB_test_envelope_mm=[44.99, 9, 11.5],
            USB_blockers=interference(usb),
        )
    for i, y in enumerate((211, 240), 1):
        tool = box("vertical driver", [407.5, y - 2, 51.32], [411.5, y + 2, 91.32])
        blocks = [p.name for p in obs if hits(tool, p)]
        assert not blocks, blocks
    desk_service = {}
    for x, y in itertools.product((340, 438.5), (210.8, 240.2)):
        removable = []
        for size, low, high in ((2.9, 3.22, 7.0), (2.0, 7.0, 54.0)):
            tool = box(
                "desk screw clearance",
                [x - size, y - size, low],
                [x + size, y + size, high],
            )
            blocks = [p.name for p in obs if hits(tool, p)]
            permitted = [PREFIX + "tie_2"] if (x, y, low) == (340, 240.2, 7.0) else []
            assert blocks == permitted, (x, y, low, blocks)
            removable.extend(blocks)
        desk_service[f"{x},{y}"] = removable
    circuits = donor_verifier.circuits(sc)
    # The parent circuit check's seven empty slots described its former nine-card deck.
    # Tie physical capacity to the exact-solid edge-capture test for this replacement.
    slots = len(json.loads((P / "review/hardware.json").read_text())["card_capture"])
    assert slots == len(service) == circuits["global_branch_count"]
    circuits["installed_card_lanes"] = slots
    circuits["unpopulated_card_lanes"] = slots - len(service)
    doc = dict(
        donor_sha256=source_hash,
        native_sha256=digest(native),
        fabrication_meshes=fabrication_meshes(),
        retained_instances_at_frames=report,
        removed_original_rack_parts=43,
        static_contact_checks=checks,
        service=service,
        driver_per_screw="4 × 4 mm gauge over 40 mm straight above both socket heads",
        desk_fixing_service=dict(
            approach="5.8 × 5.8 mm head gauge from z3.22 to 7 and 4 × 4 mm tool above through z54.",
            remove_before_access=desk_service,
        ),
        circuits=circuits,
        scope="Nominal native geometry, disconnection and supported cable excursions require a physical fit test. Commercial USB plug overmold dimensions are an incoming inspection.",
    )
    out.write_text(json.dumps(doc, indent=2) + "\n")


if __name__ == "__main__":
    run()
