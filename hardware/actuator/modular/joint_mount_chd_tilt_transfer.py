"""Use a measured-coordinate transverse tensor in the gravity and loaded socket models."""

import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json
from functools import partial

import numpy as np

from joint_mount_chd_force_direction import inputs, screen_insertion
from joint_mount_chd_force_envelope import blind_directions, sample, score
from joint_mount_chd_force_live import MODEL, model_digest, parameters
from joint_mount_chd_tilt_bench import OUT, matrix, write_json
from joint_mount_chd_trial import exercise
from joint_mount_chd_bearing_audit import ROOT as LIVE, audit
from joint_mount_chd_layout import digest


def profiles():
    results = json.loads((OUT / "synthetic-validation.json").read_text())["cases"]
    yield "isotropic reference", np.tile(125000 * np.eye(2), (4, 1, 1))
    for name in ("stiff", "weak-diagonal"):
        bounds = results[name]["blocks"]["A-cold"]["compliance_bounds_urad_nm"]
        mean = matrix(results[name]["blocks"]["A-cold"]["nominal_compliance_urad_nm"])
        for mode, C in (
            ("nominal", mean),
            ("axis-only", np.diag(np.diag(mean))),
            ("clocked 90", mean[::-1, ::-1] * [[1, -1], [-1, 1]]),
            *((f"corner {i}", matrix(v)) for i, v in enumerate(product(*bounds))),
        ):
            K = np.tile(125000.0 * np.eye(2), (4, 1, 1))
            K[0] = np.linalg.inv(C * 1e-6)
            yield name + " " + mode, K


def calculate(job):
    label, K = job
    guide, force, _ = parameters()
    cases = []
    for op, q, state, _ in inputs(K):
        for direction in (1, -1):
            result = screen_insertion(
                "focus",
                q,
                *state,
                guide_compliance=guide,
                local_force_n=np.array(force) * direction,
            )
            cases.append(dict(operation=op, force_sign=direction, **result))
    return dict(name=label, root_stiffness_nm_rad=K[0].tolist(), cases=cases)


def repeat_profiles():
    baseline = dict(profiles())
    for key in ("stiff nominal", "weak-diagonal nominal", "weak-diagonal axis-only"):
        K = baseline[key].copy()
        K[:] = K[0]
        yield key + " all four", K
    yield "weak-diagonal nominal root only", baseline["weak-diagonal nominal"]


def repeat_screen():
    guide, force, _ = parameters()
    directions = [("service", np.asarray(force) / 10), *blind_directions()]
    jobs = [
        (K.tolist(), name, directions[i::4], (10,))
        for name, K in repeat_profiles()
        for i in range(4)
    ]
    with ProcessPoolExecutor(max_workers=4) as pool:
        rows = sum(pool.map(partial(sample, override=guide), jobs), [])
    stats = {
        key: score([r for r in rows if r["group"] == key])
        for key, _ in repeat_profiles()
    }
    write_json(
        OUT / "repeat-joint-screen.json",
        dict(
            worksheet_campaign_sha256=digest(OUT / "synthetic-validation.json"),
            summary=stats,
            cases=rows,
        ),
    )


async def live(
    label,
    name,
    *,
    reported_status=False,
    camera_fault=None,
    field="zeiss-lls7",
    confirm_axes=False,
):
    from joint_mount_chd_inference_interval import (
        IntervalInspection,
        audit as interval_audit,
        reported_state_prompt,
    )
    from rack_bead_focus import stage_decision_prompt

    fit_hash = digest(OUT / "synthetic-validation.json")
    if label == "selected clock all four":
        clock = json.loads((OUT / "clock-screen.json").read_text())
        assert clock["worksheet_campaign_sha256"] == fit_hash
        K = np.array(clock["setting_housing_stiffness_nm_rad"][clock["selected_best"]])
    else:
        K = dict([*profiles(), *repeat_profiles()])[label]
    guide, force, _ = parameters()
    if label.endswith("all four"):
        sweep = json.loads((OUT / "repeat-joint-screen.json").read_text())
        # Compare all four modules under the same limiting direction for the weak set.
        limiting = max(
            (
                r
                for r in sweep["cases"]
                if r["group"] == "weak-diagonal nominal all four"
                and "peak_guide_radial_n" in r
            ),
            key=lambda r: r["peak_guide_radial_n"],
        )
        force = limiting["force_n"]
    folder = LIVE / name
    width = json.loads(
        (OUT.parents[1] / "metrology/synthetic-validation.json").read_text()
    )["13000"]["reversal_width_arcmin"][1]
    from joint_mount_chd_visual import ImageInspection

    inspection_type = partial(ImageInspection, confirm_axes=confirm_axes)
    if camera_fault:
        inspection_type = partial(
            IntervalInspection,
            stimulus=camera_fault,
            initial_status=False,
            confirm_axes=confirm_axes,
        )
    checkpoint = model_digest()
    await exercise(
        13000,
        folder,
        MODEL,
        signed=True,
        home_registration=True,
        reversal_arcmin=width,
        home_flank=(1, 1, 1, 1),
        takeup_arcmin=2,
        paired_feedback=True,
        visual_center=True,
        local_focus=True,
        field=field,
        bearing_gravity=K,
        focus_guide_compliance=guide,
        focus_force_n=force,
        focus_guide_force_ceiling=20,
        provider="ollama",
        refine_visual_spot=True,
        stage_prompt=True,
        image_inspection_type=inspection_type,
        decision_prompt_builder=(
            partial(reported_state_prompt, other_stages=stage_decision_prompt)
            if reported_status
            else None
        ),
    )
    if camera_fault:
        interval_audit(folder, camera_fault, checkpoint)
        report_name = "interval-audit.json"
    else:
        audit(name, expected_field=field)
        report_name = "bearing-audit.json"
    assert checkpoint == model_digest() and fit_hash == digest(
        OUT / "synthetic-validation.json"
    )
    mechanics = json.loads((folder / "mechanics.json").read_text())
    np.testing.assert_allclose(mechanics["bearing_gravity"]["stiffness_nm_rad"], K)
    write_json(
        folder / "tensor-profile.json",
        dict(
            profile=label,
            field=field,
            confirm_axes=confirm_axes,
            explicit_status_prompt=reported_status,
            worksheet_campaign_sha256=fit_hash,
            local_model_sha256=checkpoint,
            camera_fault=camera_fault,
            audit_sha256=digest(folder / report_name),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--repeat", action="store_true")
    modes.add_argument(
        "--live",
        choices=[
            "stiff nominal",
            "weak-diagonal nominal",
            "weak-diagonal nominal all four",
            "stiff nominal all four",
            "selected clock all four",
        ],
    )
    parser.add_argument("--name")
    parser.add_argument(
        "--confirm-axes",
        action="store_true",
        help="Read two projection charts on a numeric ruler disagreement",
    )
    parser.add_argument(
        "--field",
        default="zeiss-lls7",
        choices=("zeiss-lls7", "liu-row-8", "liu-row-17", "zeiss-fs000", "zeiss-fs100", "liu-row-13"),
    )
    parser.add_argument(
        "--camera-fault",
        nargs="?",
        const="camera-fault",
        choices=("camera-fault", "survey-fault"),
        help="Disconnect the simulated camera during localization or coarse survey selection",
    )
    parser.add_argument(
        "--reported-status",
        action="store_true",
        help="State the observed instrument status before the first model decision",
    )
    a = parser.parse_args()
    if a.live:
        if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
            parser.error("a new run needs a directory name without separators")
        asyncio.run(
            live(
                a.live,
                a.name,
                reported_status=a.reported_status,
                camera_fault=a.camera_fault,
                field=a.field,
                confirm_axes=a.confirm_axes,
            )
        )
    elif a.repeat:
        repeat_screen()
    else:
        with ProcessPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(calculate, profiles()))
        write_json(
            OUT / "socket-transfer.json",
            dict(
                worksheet_campaign_sha256=digest(OUT / "synthetic-validation.json"),
                profiles=results,
            ),
        )
