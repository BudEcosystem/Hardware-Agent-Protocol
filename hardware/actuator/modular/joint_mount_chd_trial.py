"""Live HMS inspection with an explicitly identified CHD simulation profile."""

import argparse
import asyncio
from functools import partial
import json
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial.transform import Rotation
from assembly_scan.scan_motion.carriage_camera_installation import guarded_rack
from assembly_scan.scan_motion.carriage_shaft_trial import BeadTransmission
from joint_mount_chd_bearing_gravity import transverse_compliance
from joint_mount_chd_precision import OUT, matrix
from joint_mount_guide_contact import Guide
from joint_mount_guide_enrollment import DEST, SOURCE, check_installed
from joint_mount_guide_trial import guided_geometry, guides
from joint_mount_retention_hms import cli_choice
from joint_mount_socket_limits import skew
from joint_mount_socket_trial import simulate_contacts
from kit import EXITS, transform
from joint_mount_chd_layout import CandidateLayout, digest
from pickup_trial import run
from rack_autofocus import CameraFirst, after_commissioning
import rack_bead_focus


def candidate_chain(layout, q, parts, *, foundation=(), bearing_stiffness=None, mechanical=None):
    if mechanical is None:
        mechanical = layout.mount_properties["simulated_motor"]
    bearing_k = (
        mechanical["bearing_nm_rad"] if bearing_stiffness is None else bearing_stiffness
    )
    bearing_c = transverse_compliance(bearing_k, layout.axes)
    tip = np.broadcast_to(np.eye(4), (len(q), 4, 4))
    frames = []
    angles = iter(q.T)
    for kind, quarter in layout.modules:
        frame = tip @ transform(roll_z=90 * quarter)
        tip = frame @ EXITS[kind]
        if kind == "joint":
            tip[:, :3, :3] = (
                tip[:, :3, :3]
                @ Rotation.from_rotvec(next(angles)[:, None] * [0, 0, 1]).as_matrix()
            )
        frames.append((kind, frame, tip))
    flange = tip[:, :3, 3]
    C = np.zeros((len(q), 6, 6))
    gears = []

    def transport(at, body):
        X = np.zeros_like(C)
        R = at[:, :3, :3]
        X[:, :3, :3] = X[:, 3:, 3:] = R
        X[:, :3, 3:] = -skew(flange - at[:, :3, 3]) @ R
        return X @ body @ X.transpose(0, 2, 1)

    for datum, compliance in foundation:
        C += transport(np.broadcast_to(datum, tip.shape), compliance)

    for kind, frame, output in frames:
        if kind != "joint":
            C += transport(output, parts[kind])
            continue
        C += transport(frame @ transform(z=132), parts["stator-carrier"])
        C += transport(output, parts["rotor-adapter"])
        lever = flange - frame[:, :3, 3] - mechanical["bearing_z_mm"] * frame[:, :3, 2]
        if bearing_c is not None:
            xy = frame[:, :3, :2]
            lever_columns = np.cross(xy.transpose(0,2,1), lever[:,None,:]).transpose(0,2,1)
            columns = np.concatenate((lever_columns, xy), axis=1)
            C += (columns @ bearing_c[len(gears)] @ columns.transpose(0,2,1)) / 1000
        for i in range(3) if bearing_c is None else (2,):
            axis = frame[:, :3, i]
            v = np.column_stack((np.cross(axis, lever), axis))
            stiffness = bearing_k if i < 2 else mechanical["gear_nm_rad"]
            C += v[:, :, None] * v[:, None, :] / (1000 * stiffness)
            if i == 2:
                gears.append(v)
    return tip, C, np.stack(gears, axis=2)


def candidate_scene(layout, stations):
    xml, groups = guides(layout, stations)
    root = ET.fromstring(xml)
    spec = layout.mount_properties["simulated_motor"]
    for joint in root.findall(".//worldbody//joint"):
        if joint.get("name", "").startswith("axis"):
            joint.set("armature", str(spec["armature_kgm2"]))
    for motor in root.findall("./actuator/motor"):
        cap = spec["drive_effort_cap_nm"]
        motor.set("ctrlrange", f"{-cap} {cap}")
    return ET.tostring(root, encoding="unicode"), groups


def foundation_matrices():
    folder = OUT / "foundation"
    report = json.loads((folder / "elasticity.json").read_bytes())
    matrices = []
    for name, z in (("scalloped-foot", 0), ("support-plate", -10)):
        body = report["parts"][name]
        if digest(folder / (name + ".step")) != body["sha256"]:
            raise ValueError("foundation mesh differs from the installation CAD")
        matrices.append((transform(z=z), np.array(body["meshes"][-1]["compliance"])))
    return matrices


def candidate_rack(
    layout,
    mesh,
    batch,
    records,
    runs=None,
    *,
    foundation=(),
    registration=None,
    bearing_stiffness=None,
    focus_guide_stiffness=100,
    focus_guide_compliance=None,
    focus_force_n=None,
    focus_guide_force_ceiling=None,
):
    # The four socket guides sit inside the transmission radius by design and
    # have their own solid envelopes and engagement checks. Verify this is the
    # same remote transmission and parked scanner before using its radial bound.
    if check_installed(batch) != 32 or any(
        (batch / name).read_bytes() != (SOURCE / name).read_bytes()
        for name in ("fixture.json", "portal.json")
    ):
        raise ValueError("remote installation differs from the guarded fixture")
    base = guarded_rack(mesh, SOURCE, parked_batch=batch)
    spec = layout.mount_properties["simulated_motor"]
    adapters = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}

    def chain(layout, q, passives):
        state = candidate_chain(
            layout,
            q,
            {**passives, **adapters},
            foundation=foundation,
            bearing_stiffness=bearing_stiffness,
        )
        return registration.correct(q, *state) if registration is not None else state

    class Candidate(guided_geometry(base, candidate_scene)):
        def __init__(self, *args, **kwargs):
            self.max_tilt = np.zeros(4)
            self.peak_motor = np.zeros(4)
            super().__init__(*args, **kwargs)
            if not np.allclose(self.model.dof_armature, spec["armature_kgm2"]):
                raise ValueError("compiled armature differs")
            if runs is not None:
                runs.append(self)

        def check_bearings(self, static):
            # Static sizing screen, with a 10 N ball at both ends of tool contact.
            ids = self.output_ids
            z = static.xmat[ids].reshape(-1, 3, 3)[:, :, 2]
            centers = static.xpos[ids] + spec["bearing_z_mm"] * 0.001 * z
            moment = np.cross(static.subtree_com[ids] - centers, self.output_weights)
            site = static.site("tcp")
            tips = (
                site.xpos + np.array([[0.025], [0.05]]) * site.xmat.reshape(3, 3)[:, 2]
            )
            tilt = np.linalg.norm(
                moment - z * (moment * z).sum(1)[:, None], axis=1
            ) + 10 * np.linalg.norm(tips[:, None, :] - centers, axis=2).max(0)
            self.max_tilt = np.maximum(self.max_tilt, tilt)
            if (
                max(tilt) > spec["test_tilt_limit_nm"]
                or max(np.linalg.norm(self.output_weights, axis=1)) + 10
                > spec["test_static_force_limit_n"]
            ):
                raise ValueError(
                    "CHD bench bearing load exceeds the assumed fixture envelope"
                )

        def screen(self, d, static):
            super().screen(d, static)
            self.peak_motor = np.maximum(self.peak_motor, np.abs(d.ctrl))

    return simulate_contacts(
        Candidate,
        records,
        True,
        elastic_chain=chain,
        focus_force_n=focus_force_n,
        guide_for=lambda station: Guide(
            radial_force_ceiling_n=(
                focus_guide_force_ceiling if station == "focus" else None
            ),
            stiffness_n_mm=focus_guide_stiffness if station == "focus" else 100,
            compliance_yz_mm_n=focus_guide_compliance if station == "focus" else None,
            friction=0.30,
            radial_gap_mm=0.06,
            center_yz_mm=(0.05, 0),
        ),
    )


async def exercise(
    gear,
    folder,
    model,
    *,
    signed=False,
    foundation=False,
    home_registration=False,
    reversal_arcmin=None,
    home_flank=(0, 0, 0, 0),
    expect_reversal_refusal=False,
    takeup_arcmin=None,
    encoder_feedback=False,
    paired_feedback=False,
    field="reverse-focus",
    visual_center=False,
    local_focus=False,
    bearing_gravity=None,
    focus_guide_stiffness=100,
    focus_guide_compliance=None,
    focus_force_n=None,
    focus_guide_force_ceiling=None,
    provider="claude-code",
    refine_visual_spot=False,
    stage_prompt=False,
    image_inspection_type=None,
    decision_prompt_builder=None,
):
    encoder_feedback = encoder_feedback or paired_feedback
    if bearing_gravity is not None and np.ndim(bearing_gravity) > 0:
        bearing_gravity = np.asarray(bearing_gravity, dtype=float).tolist()
    path = OUT / "simulation" / str(gear) / "layout.json"
    layout = CandidateLayout.read(path)
    folder.mkdir(parents=True, exist_ok=False)
    guard = None
    pin = None
    mesh = OUT.parent / "scanner-route/scene.npz"
    batch = DEST / "acquisition"
    if signed:
        from assembly_scan.scan_motion.carriage_camera_release import (
            ScannerCommissioning,
        )
        from joint_mount_chd_commission import COMM, MESH, setup
        from joint_mount_commission import witness

        installed = setup()
        mesh = MESH
        batch = COMM / "acquisition"
        pin = (COMM / "enrollment-pin.txt").read_text().strip()
        rail = folder / "rail-contact.json"
        witness(rail, batch)
        guard = ScannerCommissioning(
            layout,
            mesh,
            batch,
            pin,
            json.loads((batch / "fixture.json").read_bytes())["stations"],
            rail_contact=rail,
            mounted=installed,
        )
        guard.require()
    records = []
    runs = []
    spec = layout.mount_properties["simulated_motor"]
    from joint_mount_chd_foundation_registration import HomeRegistration

    mount = foundation_matrices() if foundation or home_registration else ()
    registration = HomeRegistration(layout, mount) if home_registration else None
    if bearing_gravity is not None:
        from joint_mount_chd_bearing_gravity import BearingRegistration

        if not home_registration:
            raise ValueError(
                "the bearing gravity study requires a measured home registration"
            )
        registration = BearingRegistration(layout, mount, bearing_gravity)
    rack = candidate_rack(
        layout,
        mesh,
        batch,
        records,
        runs,
        foundation=mount,
        registration=registration,
        bearing_stiffness=bearing_gravity,
        focus_guide_stiffness=focus_guide_stiffness,
        focus_guide_compliance=focus_guide_compliance,
        focus_force_n=focus_force_n,
        focus_guide_force_ceiling=focus_guide_force_ceiling,
    )

    operator = CameraFirst
    reversal_history = []
    if reversal_arcmin is not None:
        from joint_mount_chd_reversal import JointPlay, ReversalOperator, reversal_rack

        play = JointPlay(reversal_arcmin, home_flank)
        calibration = (
            JointPlay(takeup_arcmin, home_flank) if takeup_arcmin is not None else None
        )
        rack = reversal_rack(
            rack,
            play,
            reversal_history,
            calibration,
            encoder_feedback=encoder_feedback,
            paired_feedback=paired_feedback,
        )
        operator = ReversalOperator

    def criteria(result, rig, captures):
        if expect_reversal_refusal:
            last = result["arm_moves"][-1]
            return (
                result["assembly"] == layout.identity
                and result["answer"]["outcome"] == "unresolved"
                and last["state"] == "failed"
                and last["effect"] == "none"
                and not last["error"]["mayHaveActed"]
                and reversal_history[-1]["operation_id"] == last["operation_id"]
                and not reversal_history[-1]["accepted"]
                and all(v == 0 for v in rig.dials().values())
            )
        if result["assembly"] != layout.identity or not records:
            return False
        if gear == 13000:
            return all(r["admitted"] for r in records) and rack_bead_focus.grade(
                result, rig, captures
            )
        last = result["arm_moves"][-1]
        return (
            result["answer"]["outcome"] == "unresolved"
            and last["phase"] == "insert focus"
            and last["state"] == "failed"
            and last["error"]["mayHaveActed"] is False
            and last["effect"] == "none"
            and all(value == 0 for value in rig.dials().values())
            and records[-1].get("reason") == "missed guide inlet"
        )

    args = SimpleNamespace(
        output=folder,
        layout=path,
        slide="holdout",
        stream_turns=True,
        jam=None,
        live=False,
        revisit=False,
        model=model,
    )

    def optics(*args, **kwargs):
        rig = BeadTransmission(
            *args,
            field=field,
            drag_scale=4,
            missing_pin=None,
            route_file=batch / "routing.json",
            **kwargs,
        )
        return after_commissioning(rig, guard) if guard else rig

    decision = cli_choice
    if provider == "ollama":
        from ollama_decision import decide

        decision = partial(decide, record_identity=True)
    options = dict(prompt_builder=rack_bead_focus.stage_decision_prompt) if stage_prompt else {}
    if decision_prompt_builder is not None:
        options["prompt_builder"] = decision_prompt_builder
    inspection = partial(rack_bead_focus.Inspection, **options)
    if visual_center:
        from joint_mount_chd_visual import ImageInspection, local_locate, locate

        inspection = partial(
            image_inspection_type or ImageInspection,
            folder=folder,
            local_focus=local_focus,
            localizer=(
                partial(local_locate, coarse=refine_visual_spot)
                if provider == "ollama"
                else locate
            ),
            native_refinement=refine_visual_spot,
            **options,
        )
    try:
        return await run(
            args,
            layout_reader=CandidateLayout.read,
            assembly_scan=guard,
            rig_factory=optics,
            rack_factory=rack,
            operator_type=operator,
            motion_verifier=rack_bead_focus.replay,
            inspection_agent=partial(
                rack_bead_focus.agent, decision=decision, inspection=inspection
            ),
            inspection_criteria=criteria,
        )
    finally:
        props = dict(
            assembly=layout.identity,
            profile_sha256=digest(path.parent / "profile.json"),
            assumptions=(
                spec
                if bearing_gravity is None
                else {**spec, "bearing_nm_rad": bearing_gravity}
            ),
            reference_installation_for_parked_obstacles=digest(
                batch / "enrollment.json"
            ),
            scanner_enrollment_pin=pin,
            contacts=records,
        )
        if reversal_arcmin is not None:
            props["reversal"] = dict(
                full_width_arcmin=reversal_arcmin,
                calibrated_takeup_arcmin=takeup_arcmin,
                encoder_feedback=encoder_feedback,
                paired_feedback=paired_feedback,
                home_flank=home_flank,
                history=reversal_history,
                final_output_deg=np.rad2deg(play.output).tolist(),
            )
        if mount:
            props["support_elasticity_sha256"] = digest(
                OUT / "foundation/elasticity.json"
            )
            props["support_condition"] = (
                "Four clamped corner bosses, stationary guides, gravity registered at each pose"
            )
        if registration is not None:
            props["support_condition"] = (
                "Four clamped corner bosses, stationary guides, foundation gravity registered at home only"
            )
            props["max_flange_gravity_shift_mm_during_contact_screen"] = (
                registration.max_flange_shift_mm
            )
        if focus_force_n is not None:
            props["focus_local_process_force_n"] = list(focus_force_n)
        if focus_guide_force_ceiling is not None:
            props["focus_guide_force_ceiling_n"] = focus_guide_force_ceiling
        if bearing_gravity is not None:
            if focus_guide_compliance is None:
                props["focus_guide_stiffness_n_mm"] = focus_guide_stiffness
            else:
                props["focus_guide_compliance_yz_mm_n"] = list(focus_guide_compliance)
            props["bearing_gravity"] = dict(
                stiffness_nm_rad=bearing_gravity,
                home_absolute_flange_twist_mm_rad=registration.home_deflection.tolist(),
                max_home_registered_bearing_shift_mm=registration.max_bearing_shift_mm,
                registration="one rigid base transform at the measured zero-angle flange",
                applied_to="guide entry and loaded socket screening",
            )
            props[
                "support_condition"
            ] += "; rotating subtrees tilt all four bearings under self-weight"
        if runs:
            twin = runs[0]
            props.update(
                total_mass_kg=float(twin.model.body_mass.sum()),
                armature_kgm2=twin.model.dof_armature.tolist(),
                simulated_torque_peak_nm=twin.peak_motor.tolist(),
                static_bearing_tilt_bound_nm=twin.max_tilt.tolist(),
                minimum_guide_obstacle_gap_mm_capped_at_5=twin.minimum_other_mm,
            )
        (folder / "mechanics.json").write_text(json.dumps(props, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("gear", type=int, choices=(5000, 13000))
    p.add_argument(
        "--field",
        choices=("reverse-focus", "liu-row-8", "liu-row-17", "zeiss-lls7", "dim"),
        default="reverse-focus",
    )
    p.add_argument(
        "--visual-center",
        action="store_true",
        help="Locate the bead in camera pixels with a multimodal model for XY motion",
    )
    p.add_argument(
        "--local-focus",
        action="store_true",
        help="Refine around the coarse visual survey before widening the focus bracket",
    )
    p.add_argument(
        "--bearing-gravity",
        type=float,
        metavar="NM_PER_RAD",
        help="Model the specified bearing tilt stiffness under self-weight and process/guide loads",
    )
    p.add_argument("--root-bearing-compliance", type=float, nargs=3, metavar=("XX","XY","YY"),
                   help="Root-only housing tilt compliance in microradians per N·m. Other bearings use --bearing-gravity.")
    p.add_argument(
        "--focus-guide-stiffness",
        type=float,
        default=100,
        metavar="N_PER_MM",
        help="Installed radial support of the focus guide in the bearing gravity study",
    )
    p.add_argument(
        "--focus-guide-compliance",
        type=float,
        nargs=3,
        metavar=("YY", "YZ", "ZZ"),
        help="Installed symmetric focus guide compliance in mm/N along station tangent and vertical",
    )
    p.add_argument(
        "--focus-force",
        type=float,
        nargs=3,
        metavar=("AXIAL", "TANGENT", "UP"),
        help="Simulated focus force in stationary local axes, bounded by the 10 N sizing envelope",
    )
    p.add_argument(
        "--focus-guide-force-ceiling",
        type=float,
        metavar="N",
        help="Refuse a predicted focus guide reaction above this configured test ceiling",
    )
    p.add_argument(
        "--refine-visual-spot",
        action="store_true",
        help="Verify a coarse local model position against a native-pixel spot fit",
    )
    p.add_argument("--stage-prompt", action="store_true", help="Describe only the current acquisition stage to the model")
    p.add_argument("--name", default="live-bead")
    p.add_argument(
        "--provider", choices=("claude-code", "ollama"), default="claude-code"
    )
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument("--signed", action="store_true")
    p.add_argument(
        "--foundation",
        action="store_true",
        help="Include the installed foot and support plate elasticity",
    )
    p.add_argument(
        "--home-registration",
        action="store_true",
        help="Register the foundation gravity transform once at zero joint angles",
    )
    p.add_argument(
        "--reversal-arcmin",
        type=float,
        nargs="+",
        help="full width for all joints or four widths in assembly order",
    )
    p.add_argument("--home-flank", nargs=4, type=float, default=[0, 0, 0, 0])
    p.add_argument(
        "--takeup-arcmin",
        type=float,
        nargs="+",
        help="one or four calibration estimates in arcminutes",
    )
    p.add_argument("--encoder-feedback", action="store_true")
    p.add_argument("--paired-feedback", action="store_true")
    p.add_argument("--expect-reversal-refusal", action="store_true")
    a = p.parse_args()
    if a.bearing_gravity is not None and (
        not a.home_registration
        or not np.isfinite(a.bearing_gravity)
        or a.bearing_gravity <= 0
    ):
        p.error(
            "--bearing-gravity requires positive finite stiffness and --home-registration"
        )
    if a.focus_guide_stiffness != 100 and (
        a.bearing_gravity is None
        or not np.isfinite(a.focus_guide_stiffness)
        or a.focus_guide_stiffness <= 0
    ):
        p.error(
            "a changed focus guide stiffness requires --bearing-gravity and a positive finite value"
        )
    if a.refine_visual_spot and (not a.visual_center or a.provider != "ollama"):
        p.error("--refine-visual-spot requires an Ollama visual-center trial")
    if a.focus_force is not None and (
        not np.isfinite(a.focus_force).all()
        or np.linalg.norm(a.focus_force) > 10 + 1e-10
    ):
        p.error("focus force must be a finite vector within the 10 N sizing envelope")
    try:
        Guide(radial_force_ceiling_n=a.focus_guide_force_ceiling)
    except ValueError as exc:
        p.error(str(exc))
    if a.focus_guide_compliance is not None:
        if a.bearing_gravity is None or a.focus_guide_stiffness != 100:
            p.error(
                "choose a focus compliance matrix with --bearing-gravity and no scalar override"
            )
        try:
            Guide(compliance_yz_mm_n=a.focus_guide_compliance)
        except ValueError as exc:
            p.error(str(exc))
    if a.local_focus and not a.visual_center:
        p.error("--local-focus requires --visual-center")
    for option in ("reversal_arcmin", "takeup_arcmin"):
        value = getattr(a, option)
        if value is None:
            continue
        if len(value) not in (1, 4) or not np.all(np.isfinite(value)) or min(value) < 0:
            p.error(f"{option} requires one or four finite, nonnegative widths")
        if len(value) == 1:
            setattr(a, option, value[0])
    if (a.encoder_feedback or a.paired_feedback) and a.takeup_arcmin is None:
        p.error("load feedback requires an initial take-up calibration")
    if (
        a.expect_reversal_refusal or a.takeup_arcmin is not None
    ) and a.reversal_arcmin is None:
        p.error("reversal refusal requires a modeled clearance")
    bearing = a.bearing_gravity
    if a.root_bearing_compliance is not None:
        from joint_mount_chd_guide_tensor import matrix as transverse_matrix
        compliance = transverse_matrix(a.root_bearing_compliance) * 1e-6
        if bearing is None or not np.isfinite(compliance).all() or np.linalg.eigvalsh(compliance).min() <= 0:
            p.error("root compliance requires a positive definite tensor and --bearing-gravity")
        layout = CandidateLayout.read(OUT/"simulation"/str(a.gear)/"layout.json")
        bearing = np.tile(bearing*np.eye(2), (layout.axes,1,1))
        bearing[0] = np.linalg.inv(compliance)
    raise SystemExit(
        0
        if asyncio.run(
            exercise(
                a.gear,
                OUT / "simulation" / str(a.gear) / a.name,
                a.model,
                signed=a.signed,
                foundation=a.foundation,
                home_registration=a.home_registration,
                reversal_arcmin=a.reversal_arcmin,
                home_flank=a.home_flank,
                expect_reversal_refusal=a.expect_reversal_refusal,
                takeup_arcmin=a.takeup_arcmin,
                encoder_feedback=a.encoder_feedback,
                paired_feedback=a.paired_feedback,
                field=a.field,
                visual_center=a.visual_center,
                local_focus=a.local_focus,
                bearing_gravity=bearing,
                focus_guide_stiffness=a.focus_guide_stiffness,
                focus_guide_compliance=a.focus_guide_compliance,
                provider=a.provider,
                refine_visual_spot=a.refine_visual_spot,
                stage_prompt=a.stage_prompt,
                focus_force_n=a.focus_force,
                focus_guide_force_ceiling=a.focus_guide_force_ceiling,
            )
        )
        else 1
    )
