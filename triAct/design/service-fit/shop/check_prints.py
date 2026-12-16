"""Repair the coplanar motor-deck tessellation and check each supplied fit-print STL."""

import argparse
import hashlib
from pathlib import Path
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory

import numpy as np
import trimesh


def hash_file(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def deck(source, path):
    mesh = trimesh.load(source, force="mesh", process=False)
    input_hash = hash_file(source)
    v0 = mesh.volume
    bounds = mesh.bounds.copy()
    mesh.merge_vertices(digits_vertex=4)
    mesh.update_faces(mesh.nondegenerate_faces() & mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    edges, counts = np.unique(mesh.edges_sorted, axis=0, return_counts=True)
    border = edges[counts == 1]
    assert len(border) == 3 and max(counts) == 2
    corners = np.unique(border)
    assert len(corners) == 3
    A, C = border[
        np.argmax(
            np.linalg.norm(
                mesh.vertices[border[:, 0]] - mesh.vertices[border[:, 1]], axis=1
            )
        )
    ]
    B = next(v for v in corners if v not in (A, C))
    a, b, c = mesh.vertices[[A, B, C]]
    perpendicular = float(
        np.linalg.norm(np.cross(c - a, b - a)) / np.linalg.norm(c - a)
    )
    assert perpendicular < 0.0001 and np.dot(b - a, c - b) > 0
    # Split the existing long edge at the intermediate native vertex. No cap or remesh.
    j = next(i for i, tri in enumerate(mesh.faces) if A in tri and C in tri)
    tri = list(mesh.faces[j])
    a_i = tri.index(A)
    if tri[(a_i + 1) % 3] != C:
        A, C = C, A
    V = next(v for v in tri if v not in (A, C))
    faces = mesh.faces.tolist()
    faces[j] = [A, B, V]
    faces.append([B, C, V])
    mesh.faces = np.array(faces)
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.body_count == 1
    assert np.max(abs(mesh.bounds - bounds)) < 0.0001 and abs(mesh.volume - v0) < 0.001
    mesh.export(path)
    return dict(
        source_stl_sha256=input_hash,
        weld_rounding_mm=0.0001,
        boundary_edges_after_weld=3,
        split_long_edge_deviation_mm=perpendicular,
        volume_change_mm3=float(mesh.volume - v0),
        resulting_stl_sha256=hash_file(path),
    )


def main():
    a = argparse.ArgumentParser()
    a.add_argument("native", type=Path)
    a.add_argument("slicer", type=Path)
    args = a.parse_args()
    d = args.native.absolute()
    index = json.loads((d / "native-index.json").read_text())
    checks = {}
    deck_key = "E03-current-piloted-motor-deck"
    placed = d / (deck_key + ".stl")
    raw = d / "raw" / placed.name
    expected = index["parts"][deck_key]["stl_sha256"]
    if hash_file(placed) == expected:
        raw.parent.mkdir(exist_ok=True)
        raw.write_bytes(placed.read_bytes())
    if not raw.is_file() or hash_file(raw) != expected:
        raise ValueError("Run export_native.py first to supply the active motor deck")
    repairs = deck(raw, placed)

    def check(k):
        p = d / (k + ".stl")
        data = subprocess.check_output(
            [args.slicer, "--info", p], text=True, stderr=subprocess.STDOUT
        )
        items = dict(
            line.split(" = ", 1) for line in data.splitlines() if " = " in line
        )
        assert (
            items["manifold"].strip() == "yes" and int(items["number_of_parts"]) == 1
        ), (k, items)
        rec = dict(
            manifold=True,
            bodies=1,
            volume_mm3=float(items["volume"]),
            sha256=hash_file(p),
        )
        # Thin seal should be cut to nominal thickness. The reaction metal profiles,
        # keeper and pull tongue are contour/metalwork references only.
        if k.startswith(("R01", "R02", "R03", "E06")) or k.endswith(
            ("-keeper", "-tongue")
        ):
            rec["use"] = "reference only"
            return k, rec
        with TemporaryDirectory() as tmp:
            code = Path(tmp) / "check.gcode"
            cmd = [
                str(args.slicer),
                "--export-gcode",
                "--no-binary-gcode",
                "--nozzle-diameter",
                "0.4",
                "--layer-height",
                "0.2",
                "--first-layer-height",
                "0.2",
                "--perimeters",
                "3",
                "--skirts",
                "0",
                "--fill-pattern",
                "rectilinear",
                "--fill-density",
                "100%" if ("cuff" in k or "shoe" in k) else "35%",
                "--support-material",
                "--support-material-threshold",
                "45",
                "--threads",
                "1",
                "--output",
                str(code),
                str(p),
            ]
            result = subprocess.run(cmd, text=True, capture_output=True)
            assert result.returncode == 0, (k, result.stderr, result.stdout[-600:])
            program = code.read_text()
            layers = program.split(";LAYER_CHANGE\n")[1:]
            assert layers and all(
                re.search(r"^G1 .*\b[XY][-\d.]+.*\bE[\d.]+", line, re.M)
                for line in layers
            ), (k, "missing extrusion")
            top = float(re.search(r"^;Z:([\d.]+)", layers[-1], re.M)[1])
            assert abs(top - index["parts"][k]["bed_xyz_mm"][2]) <= 0.101, (k, top)
            rec.update(
                use="fit print",
                layers=len(layers),
                height_mm=top,
                sliced_volume_cm3=float(
                    re.search(r"^; filament used \[cm3\] = ([\d.]+)", program, re.M)[1]
                ),
                estimated_print_time=re.search(
                    r"^; estimated printing time \(normal mode\) = ([^\n]+)",
                    program,
                    re.M,
                )[1],
            )
        return k, rec

    with ThreadPoolExecutor(max_workers=min(3, os.cpu_count() or 1)) as pool:
        checks = dict(pool.map(check, sorted(index["parts"])))
    (d / "print-check.json").write_text(
        json.dumps(
            dict(
                source=index["source_sha256"],
                slicer="PrusaSlicer 2.7.2",
                profile="0.4 mm nozzle; 0.20 mm layer; 3 perimeters; supports at 45 degrees; 100% cuff/shoe, 35% other trial articles. Uncalibrated fit-print toolpaths.",
                motor_deck_topology=repairs,
                parts=checks,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
