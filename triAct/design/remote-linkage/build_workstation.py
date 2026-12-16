"""Compose the three distinct fitted mechanisms onto the original workstation layout."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import bpy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DONOR = HERE.parent / "service-fit/workstation/review/Low-play-workstation.blend"
REVIEW = HERE / "review"
SCENE = REVIEW / "Linked-workstation.blend"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from loom import apply as route_looms
from tour import bake, bake_height


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(name, filename):
    path = HERE / filename
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    assert (
        sha(DONOR) == "3e69ef27b3c9818fdbbb6e72e043ee4ac7dbea959a39ec32e94a562188f65a50"
    )
    bpy.ops.wm.open_mainfile(filepath=str(DONOR))
    scene = bpy.context.scene
    scene.frame_set(350)
    route_looms()
    beam = load("mounted_beam", "beam/patch.py")
    beam.apply()
    iris = load("mounted_iris", "iris/build.py")
    iris.apply()
    condenser = load("mounted_condenser", "condenser/apply.py")
    condenser.apply()
    evidence = REVIEW / "Optical-tour.json"
    recorded = json.loads(evidence.read_text())
    keys = bake(iris, beam, recorded, scene)
    keys["condenser_tour"] = bake_height(iris, condenser, recorded, scene)
    keys["animation_end"] = scene.frame_end
    scene.collection["Retrofit review"] = (
        "Mounted iris, photo selector and condenser reaction clamp"
    )
    scene.collection["Linkage donor SHA256"] = sha(DONOR)
    scene.collection["Optical tour SHA256"] = sha(evidence)
    inputs = [
        HERE / name
        for name in (
            "build_workstation.py",
            "tour.py",
            "loom.py",
            "beam/patch.py",
            "beam/pod_motion.py",
            "beam/cad/parts.npz",
            "beam/cad/parts.json",
            "iris/build.py",
            "iris/cad/parts.zip",
            "iris/sheath.json",
            "iris/height_path.py",
            "condenser/apply.py",
        )
    ]
    inputs += sorted((HERE / "condenser/cad").glob("*.stl"))
    inputs += [HERE.parent / name for name in ("beam_geometry.py", "iris_geometry.py")]
    source_files = {str(p.relative_to(HERE.parent)): sha(p) for p in inputs}
    scene.collection["Fitted geometry source hashes"] = json.dumps(
        source_files, sort_keys=True
    )
    scene.render.filepath = "//Linked-workstation.png"
    bpy.ops.file.pack_all()
    bpy.data.orphans_purge(do_linked_ids=False, do_recursive=True)
    assert len(bpy.data.libraries) == 0
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(SCENE), compress=True)
    (REVIEW / "Timeline.json").write_text(
        json.dumps(
            {
                "native_sha256": sha(SCENE),
                "camera_evidence_sha256": sha(evidence),
                "source_files_sha256": source_files,
                **keys,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
