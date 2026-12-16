"""Reproduce the immediate-schedule guide refusal and recheck its two limiting samples."""

import numpy as np
from joint_mount_chd_reference_replay import (
    ROOT,
    CandidateLayout,
    candidate_scene,
    read,
    Twin,
    output_angles,
)
from joint_mount_chd_reference_audit import transport
from joint_mount_chd_reference_trial import OUT as REPORTS, write_json
from joint_mount_chd_trial import candidate_chain, foundation_matrices, matrix, OUT
from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_guide_contact import Guide, solve
from pickup_rack import radial, RADIUS
from pickup_guide_geometry import ENTRY


def inspect():
    folder = ROOT / "bus-immediate-ac155"
    mechanics = read(folder / "mechanics.json")
    live = read(folder / "result.json")
    layout = CandidateLayout.read(ROOT.parent / "layout.json")
    xml, geometries = candidate_scene(layout, live["station_angles_deg"])

    class Replay(Twin):
        def build_scene(self, layout):
            return xml, geometries

        def screen(self, data, static):
            pass

    twin = Replay(layout)
    twin.reference_transport, _ = transport(folder)
    reversal = mechanics["reversal"]
    history = reversal["history"][-1]
    assert (
        live["arm_moves"][-1]["phase"] == "insert stage_x" and not history["accepted"]
    )
    previous = np.array(history["initial_output_deg"])
    half = np.asarray(reversal["full_width_arcmin"]) / 120
    datum = half * np.array(reversal["home_flank"])
    for seg in history["segments"]:
        trace = []
        twin.move(
            seg["initial_upstream_deg"],
            seg["target_upstream_deg"],
            samples=trace,
            sensor_tracking=True,
        )
        q = output_angles(np.array([q for q, _ in trace]), previous, datum, half)
        previous = q[-1]
        np.testing.assert_allclose(previous, seg["output_deg"], atol=1e-7, rtol=0)
    q = np.deg2rad(q)
    parts = {
        k: np.array(v[-1]["compliance"])
        for k, v in read(OUT.parents[1] / "stiffness.json")["parts"].items()
    }
    parts.update({p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")})
    mount = foundation_matrices()
    stiffness = mechanics["bearing_gravity"]["stiffness_nm_rad"]
    registration = BearingRegistration(layout, mount, stiffness)
    pose, C, J = registration.correct(
        q,
        *candidate_chain(
            layout, q, parts, foundation=mount, bearing_stiffness=stiffness
        )
    )
    axis = radial(live["station_angles_deg"]["stage_x"])
    approaching = np.flatnonzero(
        (pose[:, :3, 3] + 50 * pose[:, :3, 2]) @ axis - RADIUS >= ENTRY - 1
    )

    def evaluate(indices, paired=False):
        guide = Guide(
            stiffness_n_mm=100,
            friction=0.3,
            radial_gap_mm=0.06,
            center_yz_mm=(0.05, 0),
            compliance_yz_mm_n=(0.01, 0, 0.01) if paired else None,
        )
        # The fitted model has zero gravity torque on the first three shafts and
        # uses linear gear stiffness here. The wrist bias cancels from incremental compliance.
        return solve(
            pose[indices],
            C[indices],
            J[indices],
            np.zeros((len(indices), 4)),
            axis,
            [10, 1, 0],
            0.004,
            guide,
            nonlinear_reference_gear=False,
        )

    witnesses = []

    def isolate(indices):
        try:
            evaluate(indices)
        except ValueError as exc:
            if not str(exc).startswith("guide equilibrium did not converge"):
                raise
            if len(indices) > 1:
                for chunk in np.array_split(indices, 2):
                    isolate(chunk)
                return
            both = evaluate(indices, paired=True)
            witnesses.append(
                dict(
                    travel_sample=int(indices[0]),
                    q_deg=np.rad2deg(q[indices[0]]).tolist(),
                    single_contact_error=str(exc),
                    paired_residual_n=float(np.max(abs(both["residual_n"]))),
                    paired_site_forces_n=both["contact_radial_n"][0].tolist(),
                    lateral_mm=float(both["lateral_mm"][0]),
                )
            )

    isolate(approaching)
    assert len(witnesses) == 2 and any(
        w["single_contact_error"] == history["reason"] for w in witnesses
    )
    for w in witnesses:
        assert w["paired_residual_n"] < 2e-7 and all(
            np.linalg.norm(x) > 0.1 for x in w["paired_site_forces_n"]
        )
    return dict(
        operation=history["operation_id"],
        approach_samples=len(approaching),
        witnesses=witnesses,
    )


if __name__ == "__main__":
    write_json(REPORTS / "guide-witness.json", inspect())
