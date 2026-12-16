"""Replay the enrolled microscope fields against source coordinates and signed motion."""

import argparse
import asyncio
import json
import math
from hashlib import sha256

import numpy as np
from bead_volume import CENTER, FIELDS, SCALE
from joint_mount_chd_axis_readout import evaluate, replay_focus
from joint_mount_chd_bearing_audit import ROOT
from joint_mount_chd_force_live import model_digest
from joint_mount_chd_layout import digest
from joint_mount_chd_optical_window import DEST
from joint_mount_chd_tilt_bench import OUT, write_json
from ollama_decision import receipt

FOLDER = DEST / "field-transfer"
PIN = "24df071b22ac144d4647f923bcd0d737a9840fab7449dcf77252ede10f43a876"


def read(path):
    return json.loads(path.read_bytes())


def enrollment():
    path = FOLDER / "enrollment.json"
    data = read(path)
    assert (
        digest(path) == PIN
        and digest(OUT / "clock-screen.json") == data["clock_sha256"]
    )
    for name, expected in data["controller_sha256"].items():
        assert digest(OUT.parents[4] / name) == expected
    return data


async def replay_case(case):
    enrolled = enrollment()
    spec = next(c for c in enrolled["cases"] if c["name"] == case)
    folder = ROOT / case
    result = read(folder / "result.json")
    checkpoint = model_digest()
    assert checkpoint == enrolled["checkpoint"]
    model = FIELDS[spec["field"]]
    source = read(model.folder / "source.json")
    assert (
        digest(model.folder / "source.json")
        == enrolled["sources"][spec["field"]]["source_sha256"]
    )
    assert result["transmission"]["field"] == spec["field"]
    xyz = np.asarray(source["reference_center_xyz"])
    expected = {}
    # The final shutter of each coarse focus burst and all real localization
    # requests form separate strata. A frame can be evaluated only once.
    for row in result["answer"]["focus_samples"]:
        if row["stage"] == "survey":
            expected[row["frame_ids"][-1]] = "survey"
    for row in result["trace"]:
        if "visual_measurement" in row:
            expected[row["frame_id"]] = "localization"
    refs = replay_focus(result)
    rows = []
    for fid, stage in expected.items():
        blob = (folder / "frames" / (fid + ".png")).read_bytes()
        pose = result["transmission"]["exposure_dials"][fid]
        truth = (
            CENTER
            + xyz[:2]
            - np.asarray(model.home[:2])
            - SCALE[:2] * [pose["stage_x"], pose["stage_y"]]
        ).tolist()
        f = next(
            f
            for c in result["calls"]
            if c["name"] == "stream_frames"
            for f in c["result"]
            if f["frame_id"] == fid
        )
        assert f["sha256"] == sha256(blob).hexdigest()
        measured = await evaluate(blob, truth)
        measured["scores"]["focus-checked"] = measured["scores"][
            "conditional" if fid in refs else "ruler"
        ]
        rows.append(
            dict(
                frame_id=fid,
                stage=stage,
                raw_sha256=f["sha256"],
                truth_xy=truth,
                reference=refs.get(fid),
                **measured
            )
        )
    assert checkpoint == model_digest()
    write_json(
        FOLDER / (case + ".json"),
        dict(
            enrollment=PIN,
            case=case,
            checkpoint=checkpoint,
            result_sha256=digest(folder / "result.json"),
            rows=rows,
        ),
    )


def summarize():
    protocol = enrollment()
    ids = set()

    def verify(row):
        proof = receipt(row["reply"])
        assert (
            proof["result_id"] == row["result_id"]
            and proof["resolved_models"] == ["qwen2.5vl:3b"]
            and proof["result_id"] not in ids
        )
        ids.add(proof["result_id"])

    episodes = []
    scores = {}
    for case in protocol["cases"]:
        name = case["name"]
        folder = ROOT / name
        result = read(folder / "result.json")
        mechanics = read(folder / "mechanics.json")
        r = read(FOLDER / (name + ".json"))
        assert r["enrollment"] == PIN and r["result_sha256"] == digest(
            folder / "result.json"
        )
        assert result["installation_evidence"]["admitted"]
        source = read(FIELDS[case["field"]].folder / "source.json")
        camera = read(folder / "replay.json")
        dial = result["final_dials"]
        field = FIELDS[case["field"]]
        error = (
            np.asarray(field.home)
            + SCALE * [dial[k] for k in ("stage_x", "stage_y", "focus")]
            - source["reference_center_xyz"]
        )
        np.testing.assert_allclose(
            error, result["specimen_check"]["error_voxels"], atol=1e-10, rtol=0
        )
        clock = read(OUT / "clock-screen.json")
        np.testing.assert_allclose(
            mechanics["bearing_gravity"]["stiffness_nm_rad"],
            clock["setting_housing_stiffness_nm_rad"][clock["selected_best"]],
            rtol=1e-12,
        )
        assert all(m["lease"] for m in result["arm_moves"])
        for t in result["trace"]:
            verify(t)
        for row in r["rows"]:
            for t in (row["ruler"], *row["axis_readings"]):
                verify(t)
            for method in ("ruler", "focus-checked"):
                d = scores.setdefault(row["stage"], {}).setdefault(method, {})
                status = row["scores"][method]["status"]
                d[status] = d.get(status, 0) + 1
        audit = read(folder / "bearing-audit.json")
        for f, h in audit["source_sha256"].items():
            assert digest(folder / f) == h
        attested = (folder / "tensor-profile.json").exists()
        if attested:
            proof = read(folder / "tensor-profile.json")
            assert (
                proof["audit_sha256"] == digest(folder / "bearing-audit.json")
                and proof["confirm_axes"] == case["confirm_axes"]
                and proof["local_model_sha256"] == protocol["checkpoint"]
            )
        else:
            # Original post-run audit assumed every terminal limitation passed.
            # The raw typed reply, exposures and independent grade were archived.
            assert name == "field-transfer-liu-row-13-axes" and not result["passed"]
            assert result["answer"]["outcome"] == "exposure_limited"
            assert not result["exposure_limit_evidence"]["sufficient"]
        states = [t for t in result["trace"] if "visual_measurement" in t]
        last_fit = (
            states[-1].get("native_spot_fit", {}).get("reason") if states else None
        )
        actions = [
            t for t in result["trace"] if t.get("action") in ("stage_x", "stage_y")
        ]
        xy = []
        for t in actions:
            observation = json.loads(t["prompt"][t["prompt"].index("{") :])
            sample = next(
                row for row in r["rows"] if row["frame_id"] == observation["frame_id"]
            )
            xy.append(
                dict(
                    frame_id=sample["frame_id"],
                    axis=t["action"],
                    model_observation_error_px=math.dist(
                        observation["center"], sample["truth_xy"]
                    ),
                )
            )
        if result["passed"]:
            assert np.linalg.norm(error[:2]) <= 1.5 and abs(error[2]) <= 1.25
            assert read(folder / "visual-audit.json")["passed"]
        episodes.append(
            dict(
                **case,
                outcome=result["answer"]["outcome"],
                reason=result["answer"]["reason"],
                last_fit=last_fit,
                operations=len(result["arm_moves"]),
                frames=len(camera["frames"]),
                moving_frames=camera["during_motion"],
                live_calls=len(result["trace"]),
                axis_calls=sum("axis" in t for t in result["trace"]),
                source_error_xyz=error.tolist(),
                passed=result["passed"],
                run_checkpoint_attested=attested,
                guide_peak_n=audit["max_guide_radial_n"],
                xy_actions=xy,
                audit_sha256=digest(folder / "bearing-audit.json"),
                replay_sha256=digest(FOLDER / (name + ".json"))
            )
        )
    write_json(
        FOLDER / "campaign.json",
        dict(
            enrollment_sha256=PIN,
            episodes=episodes,
            real_provider_calls=len(ids),
            frame_scores=scores,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case")
    args = parser.parse_args()
    if args.case:
        asyncio.run(replay_case(args.case))
    else:
        summarize()
