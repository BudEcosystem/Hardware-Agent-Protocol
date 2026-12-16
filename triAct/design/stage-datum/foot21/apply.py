"""Swap two solid datablocks in place. The independently enrolled target stays exactly put."""

import bpy, numpy as np
from pathlib import Path
import sys

P = Path(__file__).resolve().parent


def apply():
    target = bpy.data.objects["XY datum | Calibrated ID 21"]
    assert target.get("datum_group") == "fixed" and np.allclose(
        np.asarray(target.matrix_world), np.eye(4)
    )
    with np.load(P / "replacement.npz") as arr:
        for short, key in [
            ("standoff", "surveyed standoff"),
            ("bondline", "structural bondline"),
        ]:
            obj = bpy.data.objects["XY datum | Fixed 21 " + key]
            assert obj.get("datum_group") == "fixed" and np.allclose(
                np.asarray(obj.matrix_world), np.eye(4)
            )
            old = obj.data
            new = bpy.data.meshes.new(obj.name + " / rear foot revision")
            new.from_pydata(arr[short + "v"].tolist(), [], arr[short + "f"].tolist())
            new.update()
            for material in old.materials:
                new.materials.append(material)
            obj.data = new
            if old.users == 0:
                bpy.data.meshes.remove(old)
            obj["datum_foot_revision"] = "XY21B"
    return target


if __name__ == "__main__":
    apply()
    if "--" in sys.argv:
        dst = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
        if dst == Path(bpy.data.filepath).resolve():
            raise ValueError("Use a sibling native output.")
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(dst), compress=True)
