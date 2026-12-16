"""Exercise a relocated product scene with the project directory concealed. Run via portable.sh."""

import hashlib
import json
import os
from pathlib import Path

import bpy

project = Path(os.environ["TRIACT_HIDDEN_PROJECT"])
assert not (project / "triAct").exists()
scene = bpy.context.scene
assert (
    len([o for o in scene.objects if o.get("cartridge") == "shared rotary drive"]) == 9
)
assert not bpy.data.libraries
unpacked = [
    o.name
    for o in bpy.data.images
    if o.source in ("FILE", "SEQUENCE", "MOVIE", "TILED") and not o.packed_file
]
fonts = [
    f.name
    for f in bpy.data.fonts
    if f.filepath not in ("", "<builtin>") and not f.packed_file
]
assert not unpacked and not fonts
by_label = {m.name.lower(): m.frame for m in scene.timeline_markers}
native = Path(bpy.data.filepath)


def position(label):
    scene.frame_set(by_label[label])
    return dict(
        selector_grip_x=bpy.data.objects["Selector grip"].matrix_world.translation.x,
        lever_tip_world=list(
            bpy.data.objects["Aperture lever tip"].matrix_world.translation
        ),
        condenser_z=bpy.data.objects[
            "Iris drive | condenser Z"
        ].matrix_world.translation.z,
    )


rows = {
    s: position(s)
    for s in (
        "ocular initial",
        "camera narrow",
        "camera open",
        "condenser lowered",
        "condenser raised",
        "condenser return",
    )
}
assert (
    rows["camera narrow"]["selector_grip_x"] - rows["ocular initial"]["selector_grip_x"]
    > 5.90
)
assert (
    max(
        abs(a - b)
        for a, b in zip(
            rows["camera open"]["lever_tip_world"],
            rows["camera narrow"]["lever_tip_world"],
        )
    )
    > 4
)
assert (
    abs(rows["condenser lowered"]["condenser_z"] + 2) < 1e-5
    and abs(rows["condenser raised"]["condenser_z"] - 2) < 1e-5
)
assert abs(rows["condenser return"]["condenser_z"]) < 1e-5
scene.frame_set(by_label["camera open"])
scene.render.resolution_percentage = 12
scene.cycles.samples = 2
dest = native.with_name("isolated.png")
scene.render.filepath = str(dest)
bpy.ops.render.render(write_still=True)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
dest.with_name("Portable-open.json").write_text(
    json.dumps(
        dict(
            native_sha256=sha(native),
            probe_image_sha256=sha(dest),
            probe_frame=scene.frame_current,
            source_repository_hidden=True,
            external_libraries=0,
            unpacked_images=unpacked,
            external_fonts=fonts,
            poses=rows,
        ),
        indent=2,
    )
    + "\n"
)
