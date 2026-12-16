"""Populate real KiCad land positions and the four Rev-D passives; authored schematic remains authoritative."""

from pathlib import Path
import hashlib
import json
import numpy as np

P = Path(__file__).resolve().parent
SOURCE = P.parents[1] / "electronics/clutch-reader/review/geometry.json"


def slab(a, b):
    a, b = np.array(a), np.array(b)
    v = np.array([[b[j] if i >> j & 1 else a[j] for j in range(3)] for i in range(8)])
    f = np.array(
        [
            [0, 3, 1],
            [0, 2, 3],
            [4, 5, 7],
            [4, 7, 6],
            [0, 1, 5],
            [0, 5, 4],
            [2, 6, 7],
            [2, 7, 3],
            [0, 4, 6],
            [0, 6, 2],
            [1, 3, 7],
            [1, 7, 5],
        ]
    )
    return v, f


def disk_z(x, y, z, r):
    t = np.arange(48) * 2 * np.pi / 48
    xy = np.column_stack((x + r * np.cos(t), y + r * np.sin(t)))
    v = np.vstack(
        (
            np.column_stack((xy, np.full(48, z - 0.035))),
            np.column_stack((xy, np.full(48, z))),
        )
    )
    f = []
    for i in range(48):
        j = (i + 1) % 48
        f.extend(([i, j, 48 + j], [i, 48 + j, 48 + i]))
    for i in range(1, 47):
        f.extend(([0, i + 1, i], [48, 48 + i, 49 + i]))
    return v, np.array(f)


def install():
    import bpy
    from native import make_obj, mat

    raw = SOURCE.read_bytes()
    j = json.loads(raw)
    gs = list(
        bpy.data.objects[
            "LP | Cartridge | Seat with four-way lead comb"
        ].users_collection
    )
    assert np.allclose(j["head"]["substrate_min_mm"], [13.2, 1.9, 27.7])
    assert np.allclose(
        [s["optic_mm"] for s in j["head"]["sensors"]],
        [[15.24, 4.2, 31.45], [15.24, 4.2, 33.8]],
    )
    out = []
    for k, key in (("main", "j5_and_passive_pads"), ("head", "pads")):
        for p in j[k][key]:
            x, y, z = p["world_center_mm"]
            u, v = p["board_xy_size_mm"]
            ref = p["ref"]
            if k == "head":
                surf = 13.2 if p["layer"] == "B.Cu" else 14.0
                hi = surf if p["layer"] == "B.Cu" else surf + 0.035
                shape = slab(
                    [hi - 0.035, y - u / 2, z - v / 2], [hi, y + u / 2, z + v / 2]
                )
            elif p["shape"] == "round":
                shape = disk_z(x, y, z, u / 2)
            else:
                shape = slab(
                    [x - u / 2, y - v / 2, z - 0.035], [x + u / 2, y + v / 2, z]
                )
            name = (
                f"CR | Pad {p['pin']} {k}"
                if ref in ("J1", "J5")
                else f"CR | {k} {ref} pad {p['pin']}"
            )
            o = make_obj(name, *shape, mat("nickel gold", (0.63, 0.45, 0.17), 0.73), gs)
            o["electrical_assembly"] = k
            o["land_ref"] = ref
            o["land_net"] = p["net"]
            out.append(o)
    for r in j["main"]["added_bodies"]:
        ctr = np.array(r["world_center_mm"])
        size = np.array(r["nominal_xyz_mm"])
        o = make_obj(
            "CR | Rev D " + r["ref"],
            *slab(ctr - size / 2, ctr + size / 2),
            mat("0603 body", (0.18, 0.19, 0.18), 0.36),
            gs,
        )
        o["electrical_assembly"] = "main"
        o["body_height_envelope_mm"] = r["clearance_reserve_height_mm"]
        out.append(o)
    for o in out:
        o["source_electrical_geometry_sha256"] = hashlib.sha256(raw).hexdigest()
    return out
