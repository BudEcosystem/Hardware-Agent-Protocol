"""Install the common reaction joint in a copy of the cable-dressed workstation."""

from pathlib import Path
import importlib.util
import sys
import bpy

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent / "remote-linkage/condenser/apply.py"
sp = importlib.util.spec_from_file_location("cond_stay_parts", MODULE)
donor = importlib.util.module_from_spec(sp)
sp.loader.exec_module(donor)
JACKET = "Stationary stay | two-hole jacket"
FORK = "Stationary stay | S1 integral long fork"
KEY = "Stationary stay | S2 keyed deck nutplate"
SCREWS = ("Stationary stay | left M2x8", "Stationary stay | right M2x8")
NEW = (JACKET, FORK, KEY, *SCREWS)
OLD = (
    "Housing • warm pearl jacket",
    "Stay • body key",
    "Stay • cross tie",
    "Stay • slotted rail -1",
    "Stay • slotted rail 1",
)
BASE = HERE.parent / "distal-reader/cable-dress/review/Dressed-distal-workstation.blend"
NATIVE = HERE / "review/Stay-workstation.blend"


def apply():
    if FORK in bpy.data.objects:
        assert all(n in bpy.data.objects for n in NEW)
        return
    old = [bpy.data.objects["LP | " + n] for n in OLD]
    common = set(old[0].users_collection)
    assert len(common) == 3 and all(set(o.users_collection) == common for o in old)
    group = next(g for g in common if g.name.startswith("Service cartridge"))
    shell = bpy.data.objects["CL | two-hole stationary jacket"].copy()
    shell.name = JACKET
    group.objects.link(shell)
    # Reuse the proven AX09 through-jacket geometry and M2 fastener shapes.
    metal = old[-1].data.materials[0]
    new = [shell]
    for file, n in (("S1-long-fork", FORK), ("S2-keyed-nutplate", KEY)):
        saved = donor.HERE
        donor.HERE = HERE
        try:
            new.append(donor.from_stl(file, n, group, metal))
        finally:
            donor.HERE = saved
    for src, name in zip(
        ("Condenser | left saddle screw M2", "Condenser | right saddle screw M2"),
        SCREWS,
    ):
        screw = bpy.data.objects[src].copy()
        screw.name = name
        group.objects.link(screw)
        new.append(screw)
    for item in new:
        item["service_fit_part"] = item.name
        item["assembly_group"] = "Mount"
        for g in common - {group}:
            g.objects.link(item)
    for item in old:
        for g in common:
            g.objects.unlink(item)
    bpy.context.view_layer.update()


if __name__ == "__main__":
    apply()
    out = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else NATIVE
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(out.resolve()), compress=True)
