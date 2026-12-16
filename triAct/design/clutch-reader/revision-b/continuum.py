"""Screen the whole ±0.30 mm selectable shoe family over continuous travel."""

from pathlib import Path
import hashlib
import json
import sys

import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent))
import geometry as geometry_a
from fit import Part, gap


def solid_hollow_cylinder():
    # Inscribe the inner polygon; circumscribe the outer cylinder. This closed
    # solid bounds a wider area than the actual ±68 degree working jaw.
    n = 98
    a = np.radians(np.linspace(-68.15, 68.15, n))
    inside, outside = 4.10, 7.49 / np.cos((a[1] - a[0]) / 2)
    bottom = 32.08 - 0.30 - 1.765 / 2 - 0.015
    top = 32.08 + 0.30 + 1.765 / 2 + 2.35 + 0.015
    verts = np.array(
        [
            [r * np.cos(q), r * np.sin(q), z]
            for z, r in [
                (bottom, inside),
                (bottom, outside),
                (top, outside),
                (top, inside),
            ]
            for q in a
        ]
    )
    faces = []
    for s in range(4):
        nxt = (s + 1) % 4
        for i in range(n - 1):
            j = i + 1
            faces.extend(
                [
                    (s * n + i, s * n + j, nxt * n + i),
                    (s * n + j, nxt * n + j, nxt * n + i),
                ]
            )
    for i in (0, n - 1):
        faces.extend([(i, n + i, 2 * n + i), (i, 2 * n + i, 3 * n + i)])
    return Part("full swept shoe volume", verts, np.asarray(faces)), [bottom, top]


def run(directory):
    annulus, z = solid_hollow_cylinder()
    blade_lo = np.array([14.595, 4.20 - 0.355 / 2 - 0.105, 28.60 - 0.015])
    blade_hi = np.array([14.970, 4.20 + 0.355 / 2 + 0.105, 34.32 + 2.35 + 0.015])
    verts = np.array(
        [
            [x, y, z]
            for z in (blade_lo[2], blade_hi[2])
            for y in (blade_lo[1], blade_hi[1])
            for x in (blade_lo[0], blade_hi[0])
        ]
    )
    faces = []
    for i, j, k, last in (
        (0, 1, 3, 2),
        (4, 6, 7, 5),
        (0, 4, 5, 1),
        (2, 3, 7, 6),
        (0, 2, 6, 4),
        (1, 5, 7, 3),
    ):
        faces.extend(((i, j, k), (i, k, last)))
    blade = Part(
        "entire shutter extension swept over full stroke", verts, np.asarray(faces)
    )
    blade_nearest = (999.0, "")
    trial = np.load(P / "cad/fork.npz")
    mesh = np.load(directory / "core.npz")
    nearest = (999.0, "")
    removed = {geometry_a.FORK_NAME, "Spindle | 02 Sliding D dog collar"}
    tested = 0
    extra = None
    for i, k in enumerate(mesh["names"]):
        name = str(k)
        v = mesh["v" + str(i)]
        f = mesh["f" + str(i)]
        if name == geometry_a.FORK_NAME:
            np.testing.assert_array_equal(f, trial["nominalf"])
            extra = float(np.abs(v - trial["nominalv"]).max())
            assert extra < 2.0e-5
        if name in removed:
            continue
        b = Part(name, v, f)
        profiles = (
            (0.28, 0.0, -0.28)
            if name == "Service | 45T bronze idler with fixed dogs"
            else (0.0,)
        )
        for offset in profiles:
            b.move(offset)
            dist = gap(annulus, b)
            blade_dist = gap(blade, b)
            shifted = v + np.asarray([0.0, 0.0, offset])
            assert not np.any(
                np.all((shifted >= blade_lo) & (shifted <= blade_hi), axis=1)
            ), name
            assert blade_dist > 0.001, (name, blade_dist)
            blade_nearest = min(blade_nearest, (blade_dist, name))
            test_z = v[:, 2] + offset
            radial = np.hypot(v[:, 0], v[:, 1])
            # FCL supplies the boundary distance; independently rule out a
            # wholly embedded component even if its skin misses the annulus skin.
            assert not np.any(
                (np.abs(np.degrees(np.arctan2(v[:, 1], v[:, 0]))) <= 68.15)
                & (radial >= 4.10)
                & (radial <= 7.49)
                & (test_z >= z[0])
                & (test_z <= z[1])
            ), name
            assert dist > 0.001, (name, dist)
            nearest = min(nearest, (dist, name))
        tested += 1
    assert extra is not None
    native = P / "review/Clutch-reader-B.blend"
    result = {
        "native_sha256": hashlib.sha256(native.read_bytes()).hexdigest(),
        "covered_radii_mm": [4.10, 7.49],
        "covered_z_mm": z,
        "continuous_jaw_center_offsets_mm": [-0.30, 0.30],
        "continuous_lift_mm": [-0.015, 2.365],
        "static_shoe_sector_deg": [-68.15, 68.15],
        "nonmating_cartridge_components_tested": tested,
        "nearest_mm": nearest[0],
        "nearest_name": nearest[1],
        "revised_vane_sweep_bounds_mm": [blade_lo.tolist(), blade_hi.tolist()],
        "minimum_revised_vane_edge_sweep_to_nominal_fixed_parts_mm": blade_nearest[0],
        "closest_fixed_part_to_edge_sweep": blade_nearest[1],
        "gear_checked_at_z_offsets_mm": [-0.28, 0.0, 0.28],
        "native_nominal_to_step_tessellation_max_coordinate_error_mm": extra,
        "exactly_equal_native_and_shop_mesh_triangle_indices": True,
        "excluded_mating_shapes": sorted(removed),
    }
    (P / "review/continuum.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
