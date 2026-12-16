"""Propagate residual play through the recorded inspection and replay all five insertions."""

from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json

import numpy as np

from joint_mount_chd_foundation_dynamics import FOLDER, RUN, GuideLoads
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_reversal import JointPlay
from joint_mount_chd_trial import candidate_chain
from joint_mount_guide_contact import Guide, inlet_samples, solve
from pickup_dimensions import HEIGHT, RADIUS
from pickup_guide_geometry import ENTRY
from pickup_rack import radial

DEST = OUT / "simulation/13000/reversal"
TRACE = FOLDER / "motion-load-traces.npz"
WIDTHS = (0, 0.25, 0.5, 1, 2, 4, 8, 12)


def insertion(
    layout,
    loads,
    name,
    q,
    *,
    bearing_stiffness=None,
    guide_stiffness=100,
    guide_compliance=None,
):
    """Resolve guide reactions and measure socket line error in station coordinates."""
    state = insertion_state(layout, loads, name, q, bearing_stiffness)
    return screen_insertion(
        name,
        q,
        *state,
        guide_stiffness=guide_stiffness,
        guide_compliance=guide_compliance,
    )


def insertion_state(layout, loads, name, q, bearing_stiffness):
    axis = radial(loads.stations[name])
    pose, C, J = candidate_chain(
        layout,
        q,
        loads.parts,
        foundation=loads.mount,
        bearing_stiffness=bearing_stiffness,
    )
    pose, C, J = loads.registration.correct(q, pose, C, J)
    return axis, pose, C, J


def screen_insertion(
    name,
    q,
    axis,
    pose,
    C,
    J,
    *,
    guide_stiffness=100,
    guide_compliance=None,
    local_force_n=None,
):
    z = pose[:, :3, 2]
    origin = RADIUS * axis + [0, 0, HEIGHT]
    rigid_nose = (pose[:, :3, 3] - origin + 50 * z) @ axis
    keep = rigid_nose >= ENTRY - 1

    if local_force_n is None:
        local_force_n = [0, 10, 0] if name == "focus" else [10, 1, 0]

    def equilibrium(free_only):
        return solve(
            pose[keep],
            C[keep],
            J[keep],
            np.zeros((sum(keep), 4)),
            axis,
            local_force_n,
            0.004,
            Guide(
                stiffness_n_mm=guide_stiffness,
                compliance_yz_mm_n=guide_compliance,
                radial_gap_mm=0.06,
                friction=0.30,
                center_yz_mm=(0.05, 0),
            ),
            slide=1,
            nonlinear_reference_gear=False,
            free_only=free_only,
        )

    free = equilibrium(True)
    nose = free["free_nose_mm"]
    crossing = np.flatnonzero(np.diff(nose >= ENTRY))
    if len(crossing) != 1:
        raise ValueError("free approach must cross one guide inlet")
    inlet = inlet_samples(nose)
    margin = float(free["free_capture_margin_mm"][inlet].min())
    if margin < 0:
        return dict(
            samples=len(q),
            inlet_margin_mm=margin,
            capture_pass=False,
            radial_and_tilt_pass=None,
        )
    try:
        g = equilibrium(False)
    except ValueError as exc:
        if not str(exc).startswith("guide equilibrium did not converge"):
            raise
        return dict(
            samples=len(q),
            inlet_margin_mm=margin,
            capture_pass=True,
            radial_and_tilt_pass=None,
            unresolved=str(exc),
        )
    engaged = g["nose"] >= -20
    lat = float(g["lateral_mm"][engaged].max())
    tilt = float(g["tilt_deg"][engaged].max())
    full_indices = np.flatnonzero(keep)[engaged]
    i = int(full_indices[g["lateral_mm"][engaged].argmax()])
    return dict(
        samples=len(q),
        **(
            dict(
                peak_guide_radial_n=float(np.linalg.norm(g["radial_n"], axis=1).max()),
                peak_individual_radial_n=float(
                    np.linalg.norm(g["contact_radial_n"], axis=2).max()
                ),
                two_loaded_sites_samples=int(
                    np.sum(
                        np.linalg.norm(g["contact_radial_n"], axis=2).min(axis=1)
                        > 0.001
                    )
                ),
                max_residual_n=float(g["residual_n"].max()),
            )
            if guide_compliance is not None
            else {}
        ),
        guide_samples=int(keep.sum()),
        inlet_margin_mm=margin,
        max_lateral_mm=lat,
        max_tilt_deg=tilt,
        worst_lateral_tick=i,
        output_at_worst_deg=np.rad2deg(q[i]).tolist(),
        rigid_tip_line_error_at_seat_mm=float(
            np.linalg.norm(np.cross(origin - pose[-1, :3, 3], z[-1]))
        ),
        capture_pass=margin >= 0,
        radial_and_tilt_pass=lat <= 0.25 and tilt <= 0.25,
    )


def sweep(width):
    layout = CandidateLayout.read(DEST.parent / "layout.json")
    motion = json.loads((FOLDER / "dynamic-reactions.json").read_bytes())
    episode = json.loads((RUN / "result.json").read_bytes())
    loads = GuideLoads(layout, episode["station_angles_deg"], [])
    motion_rows = sorted(
        (r for r in motion["records"] if r["model"] == "recorded motion"),
        key=lambda r: r["case"]["operation"],
    )
    with np.load(TRACE) as f:
        allq = f["q_rad"]
    sections = []
    chunks = []
    total = 0
    for row, command in zip(motion_rows, episode["arm_moves"], strict=True):
        a, n = row["offset"], row["samples"]
        assert row["phase"] == command["phase"]
        chunks.append(allq[a : a + n])
        if row["phase"].startswith("insert "):
            sections.append(
                (
                    row["case"]["operation"],
                    row["phase"].split()[1],
                    slice(total, total + n),
                )
            )
        total += n
    commanded = np.concatenate(chunks)
    assert max(abs(commanded[0])) < 1e-12
    # The play operator is axis-separable. Three full time evolutions give all
    # 16 corner combinations plus a centered home calibration without resets.
    histories = {}
    for flank in [0, -1, 1] if width else [0]:
        model = JointPlay([width] * 4, [flank] * 4)
        x = np.zeros_like(commanded)
        previous = np.zeros(4)
        for i, state in enumerate(commanded):
            previous = x[i] = model.follow(state, previous)
        histories[flank] = x
    rows = []
    flanks = [(0,) * 4]
    if width:
        flanks.extend(product((-1, 1), repeat=4))
    for flank in flanks:
        for op, name, s in sections:
            q = np.column_stack([histories[sign][s, j] for j, sign in enumerate(flank)])
            result = insertion(layout, loads, name, q)
            rows.append(dict(operation=op, knob=name, home_flank=flank, **result))
    print(
        width,
        len(rows),
        min(r["inlet_margin_mm"] for r in rows),
        max(r["max_lateral_mm"] for r in rows if "max_lateral_mm" in r),
        flush=True,
    )
    return dict(width_arcmin=width, recorded_samples=total, cases=rows)


def run():
    DEST.mkdir(parents=True, exist_ok=True)
    motion = json.loads((FOLDER / "dynamic-reactions.json").read_bytes())
    assert motion["trace_sha256"] == digest(TRACE) and motion[
        "episode_sha256"
    ] == digest(RUN / "result.json")
    with ProcessPoolExecutor(max_workers=3) as pool:
        groups = list(pool.map(sweep, WIDTHS))
    contacts = json.loads((RUN / "mechanics.json").read_bytes())["contacts"]
    moves = json.loads((RUN / "result.json").read_bytes())["arm_moves"]
    recorded = (
        i
        for i, move in enumerate(moves)
        if move["phase"].split()[0] in {"insert", "turn", "withdraw"}
    )
    references = dict(zip(recorded, contacts, strict=True))
    for r in groups[0]["cases"]:
        reference = references[r["operation"]]
        assert reference["station"] == r["knob"]
        np.testing.assert_allclose(
            [r["inlet_margin_mm"], r["max_lateral_mm"], r["max_tilt_deg"]],
            [
                reference["free_capture_margin_mm"],
                reference["max_lateral_mm"],
                reference["max_tilt_deg"],
            ],
            atol=1e-8,
            rtol=0,
        )
    (DEST / "sweep.json").write_text(
        json.dumps(
            dict(
                trace_sha256=motion["trace_sha256"],
                episode_sha256=motion["episode_sha256"],
                contact_sha256=digest(RUN / "mechanics.json"),
                groups=groups,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
