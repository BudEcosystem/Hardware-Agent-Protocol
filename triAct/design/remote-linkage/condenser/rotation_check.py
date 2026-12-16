"""Read the installed AX09 pinion, spindle, host grip and every stationary station from the native."""

import importlib.util
import json
from pathlib import Path
import sys
from collections import Counter
import bpy
import numpy as np
from mathutils import Matrix
import math

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "service-fit/workstation"))
import check as station  # noqa: E402

spec = importlib.util.spec_from_file_location("cond_rotation", HERE / "apply.py")
model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(model)
C = "Condenser height"


def id_of(p):
    return p.instance_root, p.name, p.local


def classify(p):
    if p.instance_root == C:
        if p.name in model.motion_model().MOTOR:
            return "17T motor"
        if (
            p.name in model.motion_model().OUT
            or p.name.startswith(("Handwheel •", "Sensor • code strip"))
            or p.group == "Cup"
        ):
            return "45T output"
    if p.instance_root is None and p.name in (
        "Condenser height • 16 mm grip",
        "Condenser • pinion shaft",
    ):
        return "stand grip and shaft"
    return "stationary"


def main(path):
    assert bpy.data.objects[C].get("local_link_drive")
    model.pose(0)
    base, _ = station.gather()
    st = bpy.data.objects[C].matrix_world.copy()
    base_map = {}
    for part in base:
        if part.instance_root or classify(part) == "stand grip and shaft":
            base_map.setdefault(id_of(part), []).append(part)
    counts = Counter(classify(p) for v in base_map.values() for p in v)
    results = []
    assert (
        counts["17T motor"] == 3
        and counts["45T output"] >= 51
        and counts["stand grip and shaft"] == 2
    ), counts
    for pulses in (-200, -27, 0, 57, 200, 0):
        degrees = pulses * 0.85
        theta = math.radians(degrees)
        model.pose(degrees)
        parts, _ = station.gather()
        output = st @ Matrix.Rotation(theta, 4, "Z") @ st.inverted()
        pinion = (
            st
            @ Matrix.Translation((-15.5, 0, 0))
            @ Matrix.Rotation(-theta * 45 / 17, 4, "Z")
            @ Matrix.Translation((15.5, 0, 0))
            @ st.inverted()
        )
        mapping = {
            "stationary": np.eye(4),
            "45T output": np.array(output),
            "stand grip and shaft": np.array(output),
            "17T motor": np.array(pinion),
        }
        errors = {k: 0.0 for k in mapping}
        observed = Counter()
        for p in parts:
            k = id_of(p)
            if k not in base_map:
                continue
            cls = classify(p)
            errs = []
            for src in base_map[k]:
                t = mapping[cls]
                xyz = src.xyz @ t[:3, :3].T + t[:3, 3]
                errs.append(float(np.max(np.abs(xyz - p.xyz))))
            errors[cls] = max(errors[cls], min(errs))
            observed[cls] += 1
        assert observed == counts and max(errors.values()) < 0.00015, (
            observed,
            counts,
            errors,
        )
        results.append(
            {
                "commanded_pulses_from_neutral": pulses,
                "output_degrees": degrees,
                "input_pinion_degrees": -degrees * 45 / 17,
                "profile_height_mm": pulses * 0.01,
                "maximum_absolute_evaluated_vertex_error_mm": errors,
            }
        )
    path.write_text(
        json.dumps(
            {
                "native_sha256": station.sha(Path(bpy.data.filepath)),
                "checked_mesh_instances": counts,
                "trials": results,
                "scope": "Every mesh of the nine installed stations and both factory condenser knob-drive elements compared at measured vertices. The 0.85 degree / 0.01 mm pulse relationship is the simulated stand profile. Actual pinion advance, knob slip and backlash require instrument calibration.",
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main(
        Path(sys.argv[sys.argv.index("--") + 1])
        if "--" in sys.argv
        else HERE / "review/rotation.json"
    )
