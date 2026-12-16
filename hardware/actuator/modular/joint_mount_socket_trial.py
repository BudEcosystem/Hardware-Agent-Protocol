"""Replay socket deflection inside the sampled motion preflight of a real-agent microscope trial."""

import argparse
import asyncio
from functools import partial
import json
from pathlib import Path
from types import SimpleNamespace

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from assembly_scan.scan_motion.carriage_shaft_trial import trial
from joint_mount_commission import mounted, witness
from joint_mount_motion import BUILD
from joint_mount_retention_hms import cli_choice
from joint_mount_socket_limits import chain
from kit import ROOT
from load_trial import twist
from pickup_rack import HEIGHT, RADIUS, radial, world_point
from rack_autofocus import agent
from stiffness import GEAR_K1_NM_RAD


def flexed_pose(layout, q, parts, station, axial, side, clutch, gravity, *, up=0):
    pose, compliance, gears = chain(layout, q, parts)
    axis = pose[:, :3, 2]
    force = axial * axis + side * np.cross([0, 0, 1], station) + [0, 0, up]
    moment = np.cross(50 * axis, force) + 1000 * clutch * axis
    wrench = np.concatenate((force, moment), axis=1)[:, :, None]
    torque = (gears.transpose(0, 2, 1) @ wrench)[:, :, 0] / 1000
    extra = twist(gravity + torque) - twist(gravity) - torque / GEAR_K1_NM_RAD
    delta = (compliance @ wrench + gears @ extra[:, :, None])[:, :, 0]
    change = Rotation.from_rotvec(delta[:, 3:]).as_matrix()
    return pose[:, :3, 3] + delta[:, :3], change @ pose[:, :3, :3]


def simulate_contacts(
    base, records, fault, *, guide_for=None, elastic_chain=None, focus_force_n=None
):
    from hashlib import sha256

    fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    for part, digest in fe["step_sha256"].items():
        if (
            sha256((ROOT / "generated" / f"{part}.step").read_bytes()).hexdigest()
            != digest
        ):
            raise ValueError(
                "pickup stiffness evidence differs from installed geometry"
            )
    parts = {k: np.array(v[-1]["compliance"]) for k, v in fe["parts"].items()}

    class ElasticRack(base):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            from joint_mount_chd_workcell_mount import INSTALLATION
            self.guide_for = guide_for
            self.workcell_mount = INSTALLATION.get()
            if self.workcell_mount is not None:
                self.workcell_mount.configure(self)
            self.pending = None
            angles = np.array([0.0, 45.0])
            basis = np.column_stack(
                (np.cos(np.radians(angles)), np.sin(np.radians(angles)))
            )
            self.gravity_wrist = np.linalg.solve(
                basis, [-self.state([0, 0, 0, a]).qfrc_bias[-1] for a in angles]
            )

        def holding_demands(self, static, cable_reaction):
            if self.workcell_mount is not None:
                return self.workcell_mount.demands(self, static, cable_reaction)
            return super().holding_demands(static, cable_reaction)

        def screen(self, d, static):
            super().screen(d, static)
            if self.workcell_mount is not None:
                self.check_holding_demands(self.holding_demands(static, 0.0))
            if self.pending is None:
                return
            # Screen an extra 2 mm around the normal 2 mm near-contact test.
            for mouth, arbor in self.mouth_pairs:
                horizon = 0.019 if guide_for else 0.004
                distance = mujoco.mj_geomDistance(
                    self.model, d, int(mouth), int(arbor), horizon + 0.0001, None
                )
                if distance <= horizon:
                    name = self.model.geom(int(arbor)).name.removesuffix("-arbor")
                    self.pending.setdefault(
                        (name, self.driving.get() != name), []
                    ).append((d.qpos.copy(), d.ctrl.copy()))

        def move(self, *args, **kwargs):
            self.pending = {}
            try:
                result = super().move(*args, **kwargs)
                for (station, flats), values in self.pending.items():
                    sample, drive = map(np.asarray, zip(*values))
                    angle = self.stations[station]
                    axis = radial(angle)
                    gravity = np.zeros_like(sample)
                    gravity[:, -1] = (
                        np.cos(sample[:, -1]) * self.gravity_wrist[0]
                        + np.sin(sample[:, -1]) * self.gravity_wrist[1]
                    )
                    if self.workcell_mount is not None:
                        gravity = self.workcell_mount.gravity_torques(self, sample)
                    for i in (0, len(sample) // 2, -1):
                        np.testing.assert_allclose(
                            gravity[i],
                            -self.state(np.degrees(sample[i])).qfrc_bias,
                            atol=1e-10,
                            rtol=0,
                        )
                    axial, side = (0, 10) if fault and station == "focus" else (10, 1)
                    up = 0
                    guide_receipt = {}
                    if focus_force_n is not None and station == "focus":
                        axial, side, up = focus_force_n
                        guide_receipt["local_process_force_n"] = list(focus_force_n)
                    if guide_for:
                        from pickup_guide_geometry import ENTRY
                        from joint_mount_guide_contact import inlet_samples, solve

                        pose, compliance, gears = (elastic_chain or chain)(
                            self.layout, sample, parts
                        )
                        # A retracted lateral index can pass near the arbor while the
                        # journal remains behind the guide. Check capture on approach.
                        approaching = (
                            pose[:, :3, 3] + 50 * pose[:, :3, 2]
                        ) @ axis - RADIUS >= ENTRY - 1
                        if not approaching.any():
                            continue
                        pose, compliance, gears, gravity, sample, drive = (
                            v[approaching]
                            for v in (pose, compliance, gears, gravity, sample, drive)
                        )
                        travel = (pose[-1, :3, 3] - pose[0, :3, 3]) @ axis
                        slide = (
                            int(np.sign(travel)) if flats and abs(travel) > 1e-5 else 0
                        )
                        spin = (
                            0 if flats else int(np.sign(sample[-1, -1] - sample[0, -1]))
                        )

                        guide = self.guide_for(station)

                        def evaluate(free_only):
                            return solve(
                                pose,
                                compliance,
                                gears,
                                gravity,
                                axis,
                                [axial, side, up],
                                0.004,
                                guide,
                                slide=slide,
                                spin=spin,
                                nonlinear_reference_gear=elastic_chain is None,
                                free_only=free_only,
                            )

                        # Check the freely loaded journal at the lip before
                        # solving wall contact further inside a missed guide.
                        free = evaluate(True)
                        entry = inlet_samples(free["free_nose_mm"])
                        margins = free["free_capture_margin_mm"]
                        capture = float(min(margins[entry])) if entry.any() else None
                        if capture is not None and capture < 0:
                            records.append(
                                dict(
                                    station=station,
                                    samples=len(sample),
                                    entry_samples=int(entry.sum()),
                                    free_capture_margin_mm=capture,
                                    admitted=False,
                                    reason="missed guide inlet",
                                    **guide_receipt,
                                )
                            )
                            raise ValueError(
                                f"station guide inlet misses the free journal at {station} ({capture:.3f} mm margin)"
                            )
                        try:
                            result_guide = evaluate(False)
                        except ValueError as exc:
                            records.append(
                                dict(
                                    station=station,
                                    samples=len(sample),
                                    entry_samples=int(entry.sum()),
                                    free_capture_margin_mm=capture,
                                    admitted=False,
                                    reason="guide model unresolved",
                                    **guide_receipt,
                                    detail=str(exc),
                                )
                            )
                            raise
                        near = result_guide["nose"] >= -20
                        rload = np.linalg.norm(result_guide["radial_n"], axis=1)
                        guide_receipt.update(
                            guide_samples=len(near),
                            entry_samples=int(entry.sum()),
                            free_capture_margin_mm=capture,
                            peak_radial_n=float(max(rload)),
                            peak_axial_drag_n=float(max(abs(result_guide["axial_n"]))),
                            peak_drag_nm=float(
                                max(abs(result_guide["drag_nmm"])) / 1000
                            ),
                        )
                        if "contact_radial_n" in result_guide:
                            per_site = np.linalg.norm(
                                result_guide["contact_radial_n"], axis=2
                            )
                            guide_receipt["two_loaded_sites_samples"] = int(
                                np.sum(per_site.min(axis=1) > 0.001)
                            )
                            guide_receipt["peak_individual_radial_n"] = float(
                                per_site.max()
                            )
                            guide_receipt["equilibrium_residual_n"] = float(
                                result_guide["residual_n"].max()
                            )
                        required = np.abs(
                            drive - result_guide["external_joint_nm"]
                        ).max(axis=0)
                        guide_receipt["loaded_motor_peak_nm"] = required.tolist()
                        if guide.radial_force_ceiling_n is not None:
                            guide_receipt["radial_force_ceiling_n"] = (
                                guide.radial_force_ceiling_n
                            )
                            if (
                                guide_receipt["peak_radial_n"]
                                > guide.radial_force_ceiling_n
                            ):
                                records.append(
                                    dict(
                                        **guide_receipt,
                                        station=station,
                                        admitted=False,
                                        reason="guide force outside characterized range",
                                    )
                                )
                                raise ValueError(
                                    f"predicted guide reaction at {station} is {max(rload):.3f} N, above the configured {guide.radial_force_ceiling_n:g} N guide ceiling"
                                )
                        if np.any(required > self.model.actuator_ctrlrange[:, 1]):
                            records.append(
                                dict(
                                    **guide_receipt,
                                    station=station,
                                    admitted=False,
                                    reason="drive effort limit",
                                )
                            )
                            raise ValueError(
                                "loaded guide motion exceeds modeled drive effort"
                            )
                        if not near.any():
                            continue
                        origin, rot = result_guide["x"][near], result_guide["R"][near]
                    else:
                        origin, rot = flexed_pose(
                            self.layout,
                            sample,
                            parts,
                            axis,
                            axial,
                            side,
                            0.004,
                            gravity,
                            up=up,
                        )
                    tilted = rot[:, :, 2]
                    err = np.maximum.reduce(
                        [
                            np.linalg.norm(
                                np.cross(
                                    world_point(angle, RADIUS - s, HEIGHT) - origin,
                                    tilted,
                                ),
                                axis=1,
                            )
                            for s in (0, 18)
                        ]
                    )
                    tilt = np.degrees(
                        np.arctan2(
                            np.linalg.norm(np.cross(tilted, axis), axis=1),
                            tilted @ axis,
                        )
                    )
                    # Compare local X against the rack's zero-roll seated tool frame.
                    # Signed clock uses the actual tilted frame projected onto the arbor plane.
                    from pickup_rack import target

                    _, zero = self.layout.frames(target(angle, seated=True, roll=0))
                    clock = np.degrees(
                        np.arctan2(
                            rot[:, :, 0] @ zero[:3, 1], rot[:, :, 0] @ zero[:3, 0]
                        )
                    )
                    phase = np.abs((clock - self.arbor_roll[station] + 90) % 180 - 90)
                    combined = err + 2.5 * np.radians(phase)
                    refused = (err > 0.25) | (tilt > 0.25)
                    if flats:
                        refused |= (phase > 2) | (combined > 0.28)
                    row = dict(
                        **guide_receipt,
                        station=station,
                        axial_n=axial,
                        side_n=side,
                        clutch_nm=0.004,
                        samples=len(sample),
                        max_lateral_mm=float(max(err)),
                        max_tilt_deg=float(max(tilt)),
                        flats_checked=flats,
                        max_phase_deg=float(max(phase)) if flats else None,
                        max_combined_mm=float(max(combined)) if flats else None,
                        admitted=not bool(refused.any()),
                    )
                    records.append(row)
                    if refused.any():
                        raise ValueError(
                            f"loaded pickup alignment at {station} exceeds fixture tolerance ({max(err):.3f} mm lateral, {max(tilt):.3f} deg tilt)"
                        )
                return result
            finally:
                self.pending = None

    return ElasticRack


async def run(out, fault, model):
    baseline = BUILD / "depth-check/commissioning"
    mesh = BUILD / "scanner-route/scene.npz"
    batch = baseline / "acquisition"
    records = []
    out.mkdir(parents=True, exist_ok=False)
    rail = out / "rail-contact.json"
    witness(rail, batch)
    args = SimpleNamespace(
        layout=BUILD / "layout.json",
        mesh=mesh,
        batch=batch,
        pin=(baseline / "enrollment-pin.txt").read_text().strip(),
        route=batch / "routing.json",
        rail_contact=rail,
        output=out / "microscope",
        slide="holdout",
        specimen="ring",
        model=model,
        drag_scale=1,
        missing_pin=None,
        stream_turns=True,
        jam=None,
        revisit=False,
        live=False,
    )

    def held(result, rig, captures):
        failed = [op for op in result["arm_moves"] if op["state"] != "completed"]
        return (
            len(failed) == 1
            and failed[0]["phase"] == "insert focus"
            and failed[0]["lease"]
            and "loaded pickup alignment" in str(failed[0]["error"])
            and failed[0] == result["arm_moves"][-1]
            and records[-1]["admitted"] is False
            and result["answer"]["outcome"] == "unresolved"
            and not any(b["knob"] == "focus" for b in result["motion_bursts"])
        )

    try:
        ok = await trial(
            args,
            mounted=mounted(mesh, baseline),
            inspection_agent=partial(agent, decision=cli_choice),
            rack_adapter=lambda base: simulate_contacts(base, records, fault),
            inspection_criteria=held if fault else None,
        )
    finally:
        (out / "socket-observations.json").write_text(
            json.dumps(records, indent=2) + "\n"
        )
    return ok


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--focus-side-load", action="store_true")
    p.add_argument("--model", default="claude-sonnet-5-5")
    a = p.parse_args()
    raise SystemExit(0 if asyncio.run(run(a.out, a.focus_side_load, a.model)) else 1)
