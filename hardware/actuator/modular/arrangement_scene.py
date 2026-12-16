"""Build and reopen the three signed-scan arm arrangements in Blender."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Euler

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "workcell")]


def process(out, verify):
    from blender import chain, obj, scene
    from kit import Layout, transform

    path = out / "indexed-assemblies.blend"
    rows = json.loads((out / "seam-replay.json").read_bytes())
    if not verify:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    reopened = []
    for name, row in rows.items():
        layout = replace(
            Layout.read(out / name / "layout.json"), modules=row["measured_modules"]
        )
        assert layout.identity == row["observed"]
        if not verify:
            s = scene(name)
            s["observed_assembly"] = layout.identity
            s["registered_assembly"] = row["registered"]
            s["scan_sha256"] = row["scan_sha256"]
            base = obj(name + " base")
            chain(name, layout, row["joint_deg"], base)
            if name == "misassembled":
                mark = obj(
                    "Unverified nominal flange",
                    base,
                    transform(*row["nominal_flange_mm"]),
                )
                mark.empty_display_size = 18
            continue
        s = bpy.data.scenes[name]
        bpy.context.window.scene = s
        s.frame_set(s.frame_current)
        layer = s.view_layers[0]
        layer.update()
        assert (
            s["observed_assembly"] == row["observed"]
            and s["scan_sha256"] == row["scan_sha256"]
        )
        flange = np.array(s.objects[name + " flange"].evaluated_get(layer.depsgraph).matrix_world)
        np.testing.assert_allclose(
            flange[:3, 3], row["offline_flange_mm"], rtol=0, atol=2e-4
        )
        if name != "misassembled":
            step = json.loads((out / name / "step-readback.json").read_bytes())
            np.testing.assert_allclose(
                flange[:3, :3], step["rotation"], atol=1e-6, rtol=0
            )
        else:
            nominal = np.array(
                s.objects["Unverified nominal flange"].evaluated_get(layer.depsgraph).matrix_world.translation
            )
            np.testing.assert_allclose(nominal, row["nominal_flange_mm"], atol=2e-4)
        mesh_count = sum(o.type == "MESH" for o in s.objects)
        assert mesh_count == 13
        reopened.append(
            dict(
                scene=name,
                meshes=mesh_count,
                assembly=layout.identity,
                flange_mm=flange[:3, 3].tolist(),
            )
        )
    if verify:
        (out / "blender-readback.json").write_text(
            json.dumps(reopened, indent=2) + "\n"
        )
    else:
        bpy.context.window.scene = bpy.data.scenes["original"]
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                view = area.spaces.active.region_3d
                view.view_location = (0, 0, 150)
                view.view_distance = 650
                view.view_rotation = Euler((1.04, 0, 0.55)).to_quaternion()
                area.spaces.active.clip_end = 10000
                area.spaces.active.shading.color_type = "MATERIAL"
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    process(a.campaign.resolve(), a.verify)
