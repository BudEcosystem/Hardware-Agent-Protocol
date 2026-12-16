"""Machine the CR01B match-ground fork and retain all frozen housing, sensor, board and cable datums."""

from pathlib import Path
import hashlib
import json
import sys
import numpy as np
import cadquery as cq

P = Path(__file__).resolve().parent
A = P.parent
sys.path[:0] = [str(A), str(A.parent / "service-spindle")]
import parts
import solids as rev_a

JAW_CENTRE = 32.080
THICKNESS = 1.760
WINDOW = 0.320
W_MIN, W_MAX = 1.832, 1.848
T_MIN, T_MAX = 1.755, 1.765
WEAR = 0.017
OFFSET_RANGE = 0.30


def changed_fork(offset=0.010, blade_x=14.705):
    assert abs(offset) <= OFFSET_RANGE and 14.595 <= blade_x <= 14.815
    # Start with A's full fork, remove its arc only and reconstruct the jaw and
    # stem with positive overlap. Changing shoe height never moves the blade.
    cutter = parts.box(-8, 7.6, -8, 8, 30.5, 33.7)
    remainder = rev_a.fork().cut(cutter)
    stem = parts.box(6.8, 9.0, -1.17, 1.17, 31.56, 32.76)
    jaw = parts.arc(
        4.13,
        7.45,
        -68,
        68,
        JAW_CENTRE + offset - THICKNESS / 2,
        JAW_CENTRE + offset + THICKNESS / 2,
    )
    blade = parts.box(blade_x, 14.97, 4.03, 4.37, 28.60, 34.32)
    slit = parts.box(14.45, 16.34, 3.9, 4.5, 31.45 - WINDOW / 2, 31.45 + WINDOW / 2)
    return rev_a.fuse(remainder, stem, jaw, blade).cut(slit).clean()


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build():
    # Additional fork geometry fits the same B-stock. The viable machining
    # range is limited by the other physical interfaces in the staged assembly.
    s = changed_fork()
    assert s.isValid() and len(s.Solids()) == 1
    dest = P / "cad/CR01B.step"
    cq.exporters.export(s, str(dest))
    reload = cq.importers.importStep(str(dest)).val()
    assert (
        reload.isValid()
        and len(reload.Solids()) == 1
        and abs(reload.Volume() - s.Volume()) < 1.0e-5
    )
    mesh = {}
    for key, shift in [
        ("nominal", 0.010),
        ("low", -OFFSET_RANGE),
        ("high", OFFSET_RANGE),
    ]:
        solid = changed_fork(
            shift, 14.595 if key == "low" else 14.815 if key == "high" else 14.705
        )
        assert solid.isValid() and len(solid.Solids()) == 1
        v, f = solid.tessellate(0.008, 0.08)
        mesh[key + "v"] = np.asarray([p.toTuple() for p in v])
        mesh[key + "f"] = np.asarray(f)
    np.savez_compressed(P / "cad/fork.npz", **mesh)
    a = cq.importers.importStep(str(A / "cad/CR01.step")).val()
    local = (
        a.intersect(parts.box(18.8, 28, -8, 8, 27, 35)).Volume()
        - s.intersect(parts.box(18.8, 28, -8, 8, 27, 35)).Volume()
    )
    assert abs(local) < 1.0e-5
    (P / "cad/parts.json").write_text(
        json.dumps(
            {
                "production_part": "CR01B",
                "replaces": "CR01",
                "step_sha256": digest(dest),
                "rev_A_step_sha256": digest(A / "cad/CR01.step"),
                "volume_mm3": s.Volume(),
                "net_volume_change_mm3": s.Volume() - a.Volume(),
                "jaw_center_nominal_z_mm": JAW_CENTRE + 0.010,
                "nominal_jaw_thickness_mm": THICKNESS,
                "nominal_window_mm": WINDOW,
                "nominal_blade_front_x_mm": 14.705,
                "paired_blade_front_dimensional_range_x_mm": [14.595, 14.815],
                "qualified_insertion_from_both_actual_package_tops_mm": [0.880, 0.910],
                "selective_jaw_offset_absolute_limit_mm": OFFSET_RANGE,
                "finish_qualification": "Hold the optical notch at the stated datum. If the host axial datum differs, centre the two new faces by match grinding to the measured high-idler seating position; stamp the measured offset and pair the fork and collar. Finish the leading edge to both mounted sensor tops and verify both local floors.",
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    build()
