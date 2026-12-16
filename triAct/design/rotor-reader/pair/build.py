"""Build the two fitted stage rotor readers on the verified common nine-drive workstation."""

from pathlib import Path
import hashlib
import re

import bpy

P = Path(__file__).resolve().parent
D = P.parents[1]
SOURCE = P.parent / "review/Complete-workstation.blend"
BASE = D / "clutch-reader/revision-b/review/Clutch-reader-B.blend"
OUTPUT = P / "review/Stage-pair-workstation.blend"
FULL_SHA = "985c05507ffaf28dd347f5671d39446508bc7d772adb25ee7415d5beafc1600d"
BASE_SHA = "995348ab5eaea5185fc68911031d71a9babe6d564ee5c4cc3376dfeb72920419"
STAGE = {"Stage X", "Stage Y"}
TAGS = {"AX03", "AX04"}
STATIONS = (
    "Focus • fine",
    "Focus • coarse",
    "Stage X",
    "Stage Y",
    "Nosepiece index",
    "Illumination level",
    "Aperture iris",
    "Optical path selector",
    "Condenser height",
)
ORIGINAL = (
    "CL | two-hole stationary jacket",
    "LP | Cartridge | Seat with four-way lead comb",
    "LP | Housing • undercut service bezel",
    "LP | Selected winding / variable shaft",
    "Stationary stay | two-hole jacket",
)
RACK = re.compile(r"^Rotor (?:rack|field) \| (AX0[1-9]) ")


def digest(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def descendants(c):
    reached = set()
    stack = [c]
    while stack:
        c = stack.pop()
        if c in reached:
            continue
        reached.add(c)
        stack.extend(c.children)
        stack.extend(o.instance_collection for o in c.objects if o.instance_collection)
    return reached


def build():
    assert digest(BASE) == BASE_SHA and digest(bpy.data.filepath) == FULL_SHA
    scene = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(350)
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    bpy.data.orphans_purge(do_recursive=True)
    stations = {
        o.name: o for o in scene.objects if o.get("cartridge") == "shared rotary drive"
    }
    assert set(stations) == set(STATIONS)
    installed = {st: descendants(o.instance_collection) for st, o in stations.items()}
    upgraded = set.union(*(installed[k] for k in STAGE))
    regular = set.union(*(installed[k] for k in set(STATIONS) - STAGE))
    # The shared unmodified cuff may occur on either motor. Only the housing and motor input
    # membership is split; each installed positive drive and its animation stays attached.
    for obj in list(bpy.data.objects):
        match = RACK.match(obj.name)
        if match and match.group(1) not in TAGS:
            bpy.data.objects.remove(obj, do_unlink=True)
        elif obj.name.startswith("Rotor | "):
            membership = set(obj.users_collection)
            assert not membership & (upgraded & regular), obj.name
            for c in membership - upgraded:
                c.objects.unlink(obj)
    changed = {k: bpy.data.objects[k] for k in ORIGINAL}
    with bpy.data.libraries.load(str(BASE), link=False) as (src, dst):
        assert set(ORIGINAL) <= set(src.objects)
        dst.objects = list(ORIGINAL)
    for name, standard in zip(ORIGINAL, dst.objects):
        current = changed[name]
        original_members = list(current.users_collection)
        assert (
            standard.parent is None
            and not standard.modifiers
            and standard.animation_data is None
        )
        assert not set(original_members) & (regular & upgraded)
        assert set(original_members) & regular, name
        for col in original_members:
            if col in regular:
                col.objects.unlink(current)
                col.objects.link(standard)
        if current.users_collection:
            current.name = "AX03 AX04 | " + name
        else:
            bpy.data.objects.remove(current, do_unlink=True)
        standard.name = name
    bpy.data.orphans_purge(do_recursive=True)
    assert all(
        RACK.match(o.name).group(1) in TAGS
        for o in bpy.data.objects
        if RACK.match(o.name)
    )
    assert all(
        set(o.users_collection) <= upgraded and o.users_collection
        for o in bpy.data.objects
        if o.name.startswith("Rotor | ")
    )
    # Blender can retain an append-source Library ID solely for its weak reuse mapping.
    # A real linked datablock must fail. Remove the inert record after checking all ID types.
    for lib in list(bpy.data.libraries):
        linked = [
            (p.identifier, dat.name)
            for p in bpy.data.bl_rna.properties
            if p.type == "COLLECTION"
            for dat in getattr(bpy.data, p.identifier)
            if isinstance(dat, bpy.types.ID) and dat.library == lib
        ]
        assert not linked, (lib.filepath, linked)
        bpy.data.libraries.remove(lib)
    assert len(bpy.data.scenes) == 1 and not len(bpy.data.libraries), (
        [s.name for s in bpy.data.scenes],
        [L.filepath for L in bpy.data.libraries],
    )
    scene["installed_rotor_readers"] = "AX03 Stage X and AX04 Stage Y"
    scene["stage_pair_complete_source_sha256"] = FULL_SHA
    scene["standard_seven_drive_source_sha256"] = BASE_SHA
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT), compress=True)


if __name__ == "__main__":
    build()
