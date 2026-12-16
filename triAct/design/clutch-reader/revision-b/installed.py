"""Compare the native B assembly to its untouched A donor, including all nine station placement matrices."""

from collections import Counter
import hashlib
import json
import sys
from pathlib import Path
import bpy
import numpy as np

P = Path(__file__).resolve().parent
A = P.parent
D = A.parent
sys.path[:0] = [str(A), str(D / "service-fit/workstation")]
import check as c
import geometry as g


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def open_installed(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    scene = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(350)
    return c.gather()[0]


def unchanged(parts):
    return Counter(
        (p.instance_root, p.name, p.local, p.matrix.astype("<f4").tobytes())
        for p in parts
        if p.name != g.FORK_NAME
    )


def run(scratch):
    path = Path(bpy.data.filepath)
    a = A / "review/Clutch-reader.blend"
    parts_a = open_installed(a)
    reference = unchanged(parts_a)
    original = {p.instance_root: p.local for p in parts_a if p.name == g.FORK_NAME}
    del parts_a
    parts_b = open_installed(path)
    actual = unchanged(parts_b)
    assert actual == reference
    roots = c.stations()
    proof = {}
    for n, root in roots.items():
        mat = np.asarray(
            root.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world
        )
        members = [p for p in parts_b if p.instance_root == n]
        changed = next(p for p in members if p.name == g.FORK_NAME)
        assert changed.local != original[n]
        probe = np.array(
            [
                ((p.xyz - mat[:3, 3]) @ mat[:3, :3]).mean(0)
                for p in members
                if p.name.endswith("GP1S396HCPSF")
            ]
        )
        assert len(probe) == 2
        proof[n] = {"fork_mesh_sha256": changed.local, "station_matrix": mat.tolist()}
        if n == "Focus • fine":
            arr = {}
            for i, p in enumerate(members):
                arr["v" + str(i)] = (p.xyz - mat[:3, 3]) @ mat[:3, :3]
                arr["f" + str(i)] = p.faces
            np.savez_compressed(
                scratch / "core.npz", names=[p.name for p in members], **arr
            )
    assert (
        len(proof) == 9 and len(set(r["fork_mesh_sha256"] for r in proof.values())) == 1
    )
    c.physical_deps()
    out = {
        "native_sha256": sha(path),
        "rev_A_native_sha256": sha(a),
        "stations": proof,
        "exactly_unchanged_physical_instances": sum(reference.values()),
        "changed_installed_fork_instances": 9,
        "external_runtime_libraries_and_files": [],
    }
    (P / "review/installed.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    run(Path(sys.argv[sys.argv.index("--") + 1]))
