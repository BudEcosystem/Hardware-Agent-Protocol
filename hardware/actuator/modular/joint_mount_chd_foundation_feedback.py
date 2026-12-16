"""Resolve frame reactions on the sampled-drive stops before the first socket contact."""

import json
import numpy as np

from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import DEST
from joint_mount_chd_foundation_dynamics import (
    FOLDER,
    GROUP,
    RootDynamics,
    groups,
    reactions,
)
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_stop_feedback import powered_run
from joint_mount_chd_trial import candidate_rack, foundation_matrices


def run():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    arm = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    root = RootDynamics(layout)
    rows = []
    for case in ("nominal", "stale-command", "command-expiry"):
        path = DEST / case / "result.json"
        logged = json.loads(path.read_bytes())["integration"]["result"]
        for support, step in [
            ("earlier rigid support", 0.002),
            ("home-registered support", 0.002),
            ("home-registered support", 0.001),
        ]:
            mount = foundation_matrices() if support.startswith("home") else ()
            reg = HomeRegistration(layout, mount) if mount else None
            evidence = {}

            def record(q, v, a, tool):
                assert len(q) > 0
                body = np.array(
                    [root.sample(*state)[0] for state in zip(q, v, a, strict=True)]
                )
                w = tool + body
                findings = {}
                for name, pattern in zip(GROUP, groups(), strict=True):
                    axial, shear = reactions(pattern, w)
                    findings[name] = dict(
                        uplift_n=float(axial.max()),
                        compression_n=float(-axial.min()),
                        shear_n=float(shear.max()),
                        preload_mu_020_n=float(
                            (np.maximum(0, axial) + shear / 0.2).max()
                        ),
                    )
                evidence.update(
                    valid_states=len(q),
                    last_valid_time_s=(len(q) - 1) * step,
                    groups=findings,
                )

            result = powered_run(
                arm,
                logged["start_deg"],
                logged["trigger_velocity_deg_s"],
                logged["settings"],
                step_s=step,
                foundation=mount,
                registration=reg,
                on_trajectory=record,
            )
            if not mount:
                np.testing.assert_array_equal(
                    result["encoder_counts"], logged["encoder_counts"]
                )
                np.testing.assert_allclose(
                    result["axial_margin_mm"],
                    logged["axial_margin_mm"],
                    rtol=0,
                    atol=1e-10,
                )
            assert result["powered_rest"] == (case != "stale-command")
            if result["phase_failure"]:
                assert (
                    abs(
                        result["phase_failure"]["time_s"]
                        - evidence["last_valid_time_s"]
                        - step
                    )
                    < 1e-12
                )
            row = dict(
                case=case,
                step_ms=1000 * step,
                support=support,
                episode_sha256=digest(path),
                powered_rest=result["powered_rest"],
                failure=result["phase_failure"],
                peak_drive_nm=result["peak_drive_nm"],
                peak_lateral_mm=result["peak_lateral_mm"],
                minimum_floor_margin_mm=result["min_floor_margin_mm"],
                **evidence,
            )
            rows.append(row)
            print(
                case,
                support,
                step,
                row["groups"]["frame-bolts"],
                row["failure"],
                flush=True,
            )
    (FOLDER / "feedback-stop-reactions.json").write_text(
        json.dumps(
            dict(elasticity_sha256=digest(FOLDER / "elasticity.json"), runs=rows),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
