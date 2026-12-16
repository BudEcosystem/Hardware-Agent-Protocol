"""Validate the reopened merged study against both native source assemblies."""

from pathlib import Path
import hashlib
import json
import sys
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / "stage-datum"))
import check as stage
from continuous import collide


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run():
    s = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = s
    s.frame_set(350)
    target = P / "review/Complete-workstation.blend"
    assert Path(bpy.data.filepath).resolve() == target.resolve()
    assert s["rotor_native_sha256"] == sha(P / "review/Rotor-workstation.blend")
    assert s["stage_datum_native_sha256"] == sha(
        P.parent / "stage-datum/review/Stage-datum-workstation.blend"
    )
    digest = sha(target)
    # Compare the two retained input hashes and the intended structural contacts.
    source = json.loads((P.parent / "stage-datum/review/geometry.json").read_text())
    r = json.loads((P / "review/combined-stage.json").read_text())
    tm = json.loads((P / "review/combined-stage-timeline.json").read_text())
    assert r["native_sha256"] == tm["native_sha256"] == digest
    feet = {
        (
            f"XY datum | Fixed {k} structural bondline",
            "Mechanical stage • monolithic plate",
        )
        for k in [11, 21, 37, 42]
    }
    assert {tuple(x) for x in r["fixed_against_host"]} == feet, r["fixed_against_host"]
    assert not r["continuous_sweep_unexpected"] and not r["fixed_against_moving"]
    assert set((v["part"], v["host"]) for v in r["moving_against_host"]) == set(
        (v["part"], v["host"]) for v in source["moving_against_host"]
    )
    assert all(not xs for xs in r["viewing_volume_intrusions"].values()) and all(
        not xs for row in tm["frames"] for xs in row["intersections"].values()
    )
    objs = stage.objects()
    # Every mechanical stage attachment and the specimen stack translate past
    # all NEW independent rotor electrical apparatus, including the branches.
    fixtures = [
        o for o in objs if o.n.startswith(("Rotor |", "Rotor rack |", "Rotor field |"))
    ]
    moving = [
        h
        for h in objs
        if stage.coupling(h.n) != "fixed"
        or h.g == "moving"
        or h.n.startswith(
            (
                "Glass slide",
                "Stage holder •",
                "Slide register •",
                "Stage register •",
                "Clip servo •",
                "Slide retainer",
                "Coverslip",
                "Paper accession label",
            )
        )
    ]
    hits = []
    for ob in moving:
        for fixed in fixtures:
            dx = 0 if stage.coupling(ob.n) == "y" else 9
            pair = collide(ob, fixed, dx, 7)
            if pair is not None:
                hits.append([ob.n, fixed.n, pair])
    assert not hits, hits
    assert (
        not bpy.data.libraries
        and len([o for o in s.objects if o.get("rotor_field_channel")]) == 9
    )
    data = dict(
        native_sha256=digest,
        rotor_sha256=s["rotor_native_sha256"],
        stage_sha256=s["stage_datum_native_sha256"],
        correction_sha256=s["fixed21_correction_sha256"],
        external_blend_libraries=[],
        rotor_circuits=9,
        stage_continuous_XY_halfwidth_mm=[9, 7],
        translation_parts_sorted=sorted(o.n for o in moving),
        new_rotor_apparatus_in_test_region=len(fixtures),
        stage_sweep_vs_new_rotor_hardware=hits,
        structural_contacts=sorted(feet),
        retained_rail_mates=r["moving_against_host"],
        optical_target_count=6,
        full_viewposes=[row["frame"] for row in tm["frames"]],
        notes="mm, continuous nominal triangle-on-triangle + rectangular translations. Y carriage moves in Y only. Prior full donor kinematics, print and bench tolerances require separate qualification.",
    )
    (P / "review/integration.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    run()
