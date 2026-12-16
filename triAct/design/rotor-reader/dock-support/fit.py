"""True receiver-bearing fit, inspected output and an editable neutral survey-use assembly."""

import json
import math
import sys
from pathlib import Path

import cadquery as cq

from gauge import tooling, sha

P = Path(__file__).resolve().parent
DONOR = P.parent / "transfer-dock"
sys.path.insert(0, str(DONOR))
import solids as donor  # noqa: E402


def run():
    own = tooling()
    datum = (-89.30, 19.57, 160.675)
    fixed = {name: s for name, (g, _, s) in donor.parts().items() if g == "receiver"}
    bush = next(s for name, s in fixed.items() if name.startswith("FD10"))
    checked = cq.importers.importStep(
        str(next((DONOR / "cad").glob("P43-FD10-*.step")))
    ).val()
    assert abs(checked.Volume() - bush.Volume()) < 1e-5
    gaps = {}
    assembly = cq.Assembly(name="Removable_survey_setup")
    for name, shape in fixed.items():
        assembly.add(shape, name=name, color=cq.Color(0.54, 0.58, 0.60))
    for a in (0, 45, -45, -90):
        placed = {
            n: s.rotate((0, 0, 0), (0, 0, 1), a).translate(datum)
            for n, s in own.items()
            if n != "SG03-bench-master"
        }
        closest = sorted(
            (placed["SG01-fork"].distance(s), n) for n, s in fixed.items()
        )[0]
        assert closest[0] > 0.19, (a, closest)
        assert abs(placed["SG02-ground-pin"].distance(bush) - 0.019) < 0.00003
        for amount, hit in ((0.018, False), (0.021, True)):
            sample = placed["SG02-ground-pin"].translate((amount, 0, 0))
            assert (sample.intersect(bush).Volume() > 1e-7) == hit
        gaps[a] = dict(
            min_fork_to_any_receiver_solid_mm=closest[0],
            closest=closest[1],
            nominal_pin_radial_mm=0.019,
            clear_perturbation_mm=0.018,
            binding_perturbation_mm=0.021,
        )
        if a == 0:
            for n, s in placed.items():
                assembly.add(
                    s,
                    name=n,
                    color=cq.Color(0.09, 0.49, 0.48)
                    if n == "SG01-fork"
                    else cq.Color(0.76, 0.63, 0.36),
                )
    out = P / "cad/Survey-use.step"
    assembly.save(str(out))
    assert len(cq.importers.importStep(str(out)).val().Solids()) == len(fixed) + 4
    d = 3.992
    force = 20
    span = 10.2
    E = 200000
    strip_inertia = 1.15 * 4**3 / 12
    strong = force * 68**3 / (3 * E * (3.8 * 19.5**3 / 12))
    remaining = 0.009 - strong
    rq = force * 20**3 / (3 * E * strip_inertia)
    calc = dict(
        assumed_force_N=force,
        assumed_steel_E_N_per_mm2=E,
        arm_ideal_strong_axis_um=strong * 1000,
        rest_of_structure_remaining_um=remaining * 1000,
        hypothetical_4x1p15_steel_strip_20mm_free_span_inplane_um=rq * 1000,
        hypothetical_max_unsupported_steel_span_with_ideal_root_mm=(
            3 * E * strip_inertia * remaining / force
        )
        ** (1 / 3),
        nominal_20N_bush_projected_pressure_MPa=force / (d * 3.75),
        assumed_central_line_load_pin_bending_MPa=(force * span / 4)
        * 32
        / (math.pi * d**3),
        conservative_pin_annular_double_shear_MPa=force
        / (2 * math.pi * (d**2 - 2**2) / 4),
        pin_linear_deflection_um=force
        * span**3
        / (48 * E * (math.pi * d**4 / 64))
        * 1000,
    )
    (P / "review/interface.json").write_text(
        json.dumps(
            dict(gaps=gaps, calculation=calc, survey_use_step_sha256=sha(out)), indent=2
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
