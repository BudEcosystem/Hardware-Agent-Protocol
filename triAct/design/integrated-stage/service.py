"""Reopen the merged assembly and exercise the release's actual eight-station service gauges."""

from pathlib import Path
import importlib.util
import json
import runpy
import shutil
import tempfile

import bpy

HERE = Path(__file__).resolve().parent
STAY = HERE.parent / "service-stay"
REVIEW = HERE / "review"


def independent_script(path, output):
    """Give unmodified legacy inspectors that fix their output pathname a fresh review directory."""
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        working = root / "service-stay"
        working.mkdir()
        (working / "review").mkdir()
        (root / "remote-linkage").symlink_to(HERE.parent / "remote-linkage")
        (working / "verify.py").symlink_to(STAY / "verify.py")
        clone = working / path
        shutil.copyfile(STAY / path, clone)
        runpy.run_path(str(clone), run_name="__main__")
        shutil.copyfile(working / "review" / output, REVIEW / output)


if __name__ == "__main__":
    spec = importlib.util.spec_from_file_location("stay_inspector", STAY / "verify.py")
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    path = Path(bpy.data.filepath)
    frames = {}
    for frame in (350, 1532, 1596, 1660):
        bpy.context.scene.frame_set(frame)
        p, _ = v.c.gather()
        frames[frame] = {
            name: v.poses(p, name, m, frame == 350)
            for name, (_, m) in v.c.stationdata().items()
            if name != "Condenser height"
        }
    (REVIEW / "joint-service.json").write_text(
        json.dumps({"native_sha256": v.sha(path), "frames": frames}, indent=2) + "\n"
    )
    bpy.context.scene.frame_set(350)
    del p
    for script, out in (
        ("stage_y_service.py", "stage-y-removal.json"),
        ("extraction.py", "extract-limits.json"),
        ("tool_access.py", "tool-grip.json"),
    ):
        independent_script(script, out)
