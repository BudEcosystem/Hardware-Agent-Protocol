"""Apply only the shared rack replacement to the sealed, fully populated XY instrument."""

from pathlib import Path
import hashlib
import re
import bpy
import numpy as np

P = Path(__file__).resolve().parent
DONOR = P.parent / "pair/review/Stage-pair-workstation.blend"
OUT = P / "review/Compact-stage-workstation.blend"
SHA = "60ee0020c28669b9aa1c72b0c3bff1ebb67a0cbffbd3ffa771f49a1dc2c7194d"
OLD = re.compile(
    r"^Rotor rack \| (bottom deck|retained isolation foot|card edge support|formed card lip (?:lower|upper))(?:\.\d{3})?$"
)
PREFIX = "Two-card rack | "


def digest(p):
    with Path(p).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def build(expected_sha=SHA, output=OUT):
    assert digest(bpy.data.filepath) == expected_sha
    old = [ob for ob in bpy.data.objects if OLD.fullmatch(ob.name)]
    assert len(old) == 43, len(old)
    template = bpy.data.objects["Rotor rack | bottom deck"]
    group = template.users_collection[0]
    mat = template.active_material
    metal = bpy.data.objects["Rotor rack | AX03 Micro-B host socket"].active_material
    strap = bpy.data.objects["Rotor field | AX03 six-core sensor cable"].active_material
    for ob in old:
        bpy.data.objects.remove(ob, do_unlink=True)
    meshes = np.load(P / "cad/meshes.npz")
    for name in sorted(k[:-1] for k in meshes if k.endswith("v")):
        m = bpy.data.meshes.new(name)
        m.from_pydata(meshes[name + "v"], [], meshes[name + "f"])
        m.update()
        obj = bpy.data.objects.new(PREFIX + name, m)
        group.objects.link(obj)
        m.materials.append(
            mat if name.startswith("CR") else strap if name.startswith("tie") else metal
        )
    group.name = "Rotor references | fixed two-card service rack"
    sc = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = sc
    sc.frame_set(350)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(output), compress=True)


if __name__ == "__main__":
    build()
