"""Exercise the assembled CAD-derived twins and their BHMS endpoint."""

import asyncio
from dataclasses import replace
from itertools import product
import json
import math
import tempfile
from threading import Event
from unittest.mock import patch
from pathlib import Path
from xml.etree import ElementTree as ET

import mujoco
import numpy as np
from bhms.client import Client
from bhms.protocol.errors import BhmsError

from device import server_for
from kit import CONTINUOUS_NM, ROOT, Layout
from twin import DT, GENERATED, Twin, build


def test_target(layout):
    return [6, -7, 10, 8, -9, 15] if layout.axes == 6 else [25, -18, 21][: layout.axes]


def sweep(layout):
    twin = Twin(layout)
    torque, clearance, accepted, rejected = 0.0, 0.1, 0, {}
    static = twin.state([0] * layout.axes)
    grid = (-10, 0, 10) if layout.axes == 6 else (-60, -30, 0, 30, 60)
    mount_moment = 0.0
    bearing = {"axial_n": 0.0, "radial_n": 0.0, "tilt_nm": 0.0}
    outputs = [
        twin.model.body(f"output{i}").id for i, (part, _) in enumerate(layout.modules) if part == "joint"
    ]
    for pose in product(grid, repeat=layout.axes):
        d = twin.state(pose)
        _, flange = layout.frames(pose)
        np.testing.assert_allclose(d.site("tcp").xpos, flange[:3, 3] * 0.001, atol=1e-8)
        np.testing.assert_allclose(d.site("tcp").xmat.reshape(3, 3), flange[:3, :3], atol=1e-8)
        try:
            twin.screen(d, static)
        except ValueError as exc:
            rejected[str(exc)] = rejected.get(str(exc), 0) + 1
            continue
        torque = max(torque, max(abs(d.qfrc_bias)))
        clearance = min(clearance, twin.clearance(d))
        # Gravity moment about the fixed base, including payload, frame and mass allowances.
        weight = twin.model.body_subtreemass[0] * twin.model.opt.gravity
        mount_moment = max(mount_moment, np.linalg.norm(np.cross(d.subtree_com[0], weight)))
        for j, body in enumerate(outputs):
            axis = d.xmat[body].reshape(3, 3)[:, 2]
            # Catalog bearing offset is 17 mm behind the commercial output face, at module Z150.
            bearing_center = d.xpos[body] + axis * 0.133
            force = twin.model.body_subtreemass[body] * twin.model.opt.gravity
            moment = np.cross(d.subtree_com[body] - bearing_center, force)
            axis_moment = np.dot(moment, axis)
            np.testing.assert_allclose(axis_moment, -d.qfrc_bias[j], atol=1e-8)
            axial = np.dot(force, axis)
            bearing["axial_n"] = max(bearing["axial_n"], abs(axial))
            bearing["radial_n"] = max(bearing["radial_n"], np.linalg.norm(force - axial * axis))
            bearing["tilt_nm"] = max(bearing["tilt_nm"], np.linalg.norm(moment - axis_moment * axis))
        accepted += 1
    assert accepted
    q0 = [0.0] * layout.axes
    target = test_target(layout)
    moved = twin.move(q0, target)
    angles = np.degrees(moved.qpos)
    np.testing.assert_allclose(angles, target, atol=0.1)
    returned = twin.move(angles, q0)
    np.testing.assert_allclose(returned.qpos, 0, atol=math.radians(0.1))
    jac = np.zeros((3, layout.axes))
    angular = np.zeros_like(jac)
    mujoco.mj_jacSite(twin.model, moved, jac, angular, twin.model.site("tcp").id)
    rank = int(np.linalg.matrix_rank(jac, tol=1e-7))
    cut = twin.cut(target, 10.0)
    assert cut["min_clearance_mm"] >= 3 and cut["final_speed_deg_s"] < 0.1, cut
    return {
        "assembly_digest": layout.identity,
        "axes": layout.axes,
        "flange_translation_rank_at_target": rank,
        "flange_pose_rank_at_target": int(np.linalg.matrix_rank(np.vstack([jac, angular]), tol=1e-7)),
        "assembled_mass_kg": float(twin.model.body_subtreemass[0]),
        "max_static_bearing_load": bearing,
        "grid_degrees_per_axis": grid,
        "max_base_gravity_moment_nm": mount_moment,
        "grid_accepted": accepted,
        "grid_rejected": rejected,
        "accepted_max_static_torque_nm": torque,
        "accepted_min_clearance_mm_capped_at_100": 1000 * clearance,
        "target_deg": target,
        "reached_deg": angles.tolist(),
        "tool_face_mm": (1000 * moved.site("tcp").xpos).tolist(),
        "moving_power_cut": cut,
    }


def dial_trial(spindle, resistance):
    # External instrument fixture. Its shaft has independent inertia, friction and readback.
    xml, _ = build(spindle)
    root = ET.fromstring(xml)
    dial = ET.SubElement(root.find("worldbody"), "body", name="dial", pos="0 0 .25")
    ET.SubElement(
        dial,
        "joint",
        name="dial_axis",
        axis="0 0 1",
        frictionloss=str(resistance),
        armature=".0002",
        solimpfriction=".99999 .99999 .001",
        solreffriction=".004 1",
    )
    ET.SubElement(dial, "geom", type="cylinder", size=".025 .01", mass=".1", contype="0", conaffinity="0")
    model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
    d = mujoco.MjData(model)
    target = math.radians(30)
    for n in range(1500):
        # Compliant instrument cup, limited to an assumed 0.4 N·m.
        u = min(n * DT / 2.0, 1.0)
        angle = target * (3 * u * u - 2 * u * u * u)
        speed = target * (6 * u - 6 * u * u) / 2.0
        d.ctrl[0] = np.clip(
            180 * (angle - d.qpos[0]) + 45 * (speed - d.qvel[0]), -CONTINUOUS_NM, CONTINUOUS_NM
        )
        coupling = np.clip(4 * (d.qpos[0] - d.qpos[1]) + 0.025 * (d.qvel[0] - d.qvel[1]), -0.4, 0.4)
        d.qfrc_applied[:] = [-coupling, coupling]
        mujoco.mj_step(model, d)
    return {
        "fixture_resistance_nm": resistance,
        "output_deg": math.degrees(d.qpos[0]),
        "independent_dial_deg": math.degrees(d.qpos[1]),
    }


async def stop_in_flight(client, device_id, lease, args):
    """Interpose at the first physics step so the stop always races a running dispatch."""
    entered, release = Event(), Event()
    move = Twin.move

    def at_first_step(twin, initial, target, interrupted, **motion_options):
        entered.set()
        if not release.wait(4):
            raise RuntimeError("wire stop was never issued")
        return move(twin, initial, target, interrupted, **motion_options)

    before = (await client.properties_read(device_id, "joint_positions", fresh=True)).observation.value
    with patch.object(Twin, "move", at_first_step):
        try:
            op = (
                await client.actions_invoke(
                    device_id, "move_to", args, lease_id=lease, operation_key="interrupt", wait_ms=0
                )
            ).operation
            assert await asyncio.to_thread(entered.wait, 3)
            # The worker only touches a private model. The stop callback invalidates its result.
            stopping = asyncio.create_task(client.stop("interrupt simulation", device_ids=[device_id]))
            # Wait for the handler's abort flag, independent of the stop RPC completion order.
            for _ in range(200):
                info = (await client.operations_get(op.operation_id)).operation
                if info.cancel.state != "none" or info.settled:
                    break
                await asyncio.sleep(0.005)
            release.set()
            await stopping
        finally:
            release.set()
    ended = (await client.operations_wait(op.operation_id, 3000)).operation
    assert ended.state == "canceled", ended
    after = (await client.properties_read(device_id, "joint_positions", fresh=True)).observation.value
    np.testing.assert_array_equal(before, after)
    return ended.state


async def wire(layout):
    with tempfile.TemporaryDirectory() as temp:
        server = server_for(layout, Path(temp) / "state")
        url = "unix:" + str(Path(temp) / "arm.sock")
        await server.listen(url)
        try:
            async with await Client.connect(url, strict=True) as client:
                (device,) = (await client.devices_list()).devices
                desc = (await client.devices_describe(device.device_id)).description
                args = {"configuration": layout.identity, "target": test_target(layout)}

                async def invoke(key, arguments, lease=None):
                    result = await client.actions_invoke(
                        device.device_id,
                        "move_to",
                        arguments,
                        operation_key=key,
                        lease_id=lease,
                        wait_ms=10000,
                        description_digest=desc.digest,
                    )
                    return result.operation

                refused = {}
                try:
                    await invoke("missing-lease", args)
                    raise AssertionError("unleased command admitted")
                except BhmsError as exc:
                    refused["no_lease"] = exc.bhms_code
                lease = (await client.leases_acquire(desc.resources, 60000)).lease.lease_id
                for label, bad in (
                    ("stale_assembly", {**args, "configuration": "0" * 64}),
                    ("wrong_dof", {**args, "target": [0.0] * (layout.axes + 1)}),
                ):
                    try:
                        await invoke(label, bad, lease)
                        raise AssertionError("incompatible command admitted")
                    except BhmsError as exc:
                        refused[label] = exc.bhms_code
                op = await invoke("position", args, lease)
                assert op.state == "completed", op
                obs = (
                    await client.properties_read(device.device_id, "joint_positions", fresh=True)
                ).observation
                np.testing.assert_allclose(obs.value, args["target"], atol=0.1)
                assert obs.evidence == "simulated"
                assert (await invoke("position", args, lease)).operation_id == op.operation_id
                cartesian = {}
                if layout.axes == 6:
                    pos = (
                        await client.properties_read(device.device_id, "tool_center", fresh=True)
                    ).observation.value
                    quat = (
                        await client.properties_read(device.device_id, "flange_quaternion", fresh=True)
                    ).observation.value
                    for k in range(6):
                        dest, orient = np.array(pos), np.array(quat)
                        if k < 3:
                            dest[k] += 2.0
                        else:
                            spin = np.zeros(4)
                            spin[0] = math.cos(math.radians(0.5))
                            spin[k - 2] = math.sin(math.radians(0.5))
                            mujoco.mju_mulQuat(orient, spin, np.array(quat))
                        cart_args = {
                            "configuration": layout.identity,
                            "position_mm": dest.tolist(),
                            "quaternion_wxyz": orient.tolist(),
                        }
                        answer = (
                            await client.actions_invoke(
                                device.device_id,
                                "move_flange",
                                cart_args,
                                operation_key=f"cart-{k}",
                                lease_id=lease,
                                wait_ms=10000,
                            )
                        ).operation
                        assert answer.state == "completed", answer
                        tcp = (
                            await client.properties_read(device.device_id, "tool_center", fresh=True)
                        ).observation.value
                        actual = (
                            await client.properties_read(device.device_id, "flange_quaternion", fresh=True)
                        ).observation.value
                        pos_err = float(np.linalg.norm(dest - tcp))
                        angle_err = math.degrees(2 * math.acos(min(1.0, abs(np.dot(orient, actual)))))
                        assert pos_err < 0.25 and angle_err < 0.1, (pos_err, angle_err)
                        cartesian["xyzXYZ"[k]] = {
                            "position_error_mm": pos_err,
                            "orientation_error_deg": angle_err,
                        }
                    bad = {**cart_args, "position_mm": [5000.0, 0.0, 0.0]}
                    failed = (
                        await client.actions_invoke(
                            device.device_id,
                            "move_flange",
                            bad,
                            operation_key="unreachable",
                            lease_id=lease,
                            wait_ms=10000,
                        )
                    ).operation
                    assert failed.state == "failed" and failed.effect == "none"
                    after = (
                        await client.properties_read(device.device_id, "tool_center", fresh=True)
                    ).observation.value
                    np.testing.assert_array_equal(after, tcp)
                    refused["unreachable_pose"] = failed.error.bhms_code
                stopped = await stop_in_flight(
                    client, device.device_id, lease, {**args, "target": [0.0] * layout.axes}
                )
                return {
                    "version": client.version,
                    "state": op.state,
                    "observation": obs.evidence,
                    "replayed_same_operation": True,
                    "interrupted_operation": stopped,
                    "refusals": refused,
                    "cartesian_axes": cartesian,
                }
        finally:
            await server.close()


def main():
    report = {"mujoco": mujoco.__version__, "layouts": {}}
    for name in ("spindle", "planar", "spatial", "six-axis"):
        path = ROOT / "layouts" / (name + ".json")
        layout = Layout.read(path)
        row = sweep(layout)
        row["wire"] = asyncio.run(wire(layout))
        report["layouts"][path.stem] = row
    ranks = [
        report["layouts"][n]["flange_translation_rank_at_target"] for n in ("spindle", "planar", "spatial")
    ]
    assert ranks == [0, 2, 3], ranks
    assert report["layouts"]["six-axis"]["flange_pose_rank_at_target"] == 6
    spatial = Layout.read(ROOT / "layouts/spatial.json")
    old = list(spatial.modules)
    old[3] = ("elbow", 1)
    for name, candidate in (
        ("elbow_clocked_out", replace(spatial, modules=tuple(old))),
        ("overload", replace(spatial, payload_kg=20.0)),
    ):
        twin = Twin(candidate)
        d = twin.state([0.0] * candidate.axes)
        # Test the load at a configuration with a gravity moment on the pitch axis.
        if name == "overload":
            d = twin.state([0.0, 35.0, 20.0])
        try:
            twin.screen(d, twin.state([0.0] * candidate.axes))
            raise AssertionError(f"{name} was accepted")
        except ValueError as exc:
            assert "gravity" in str(exc)
            report[name] = {"refused": str(exc), "gravity_nm": d.qfrc_bias.tolist()}
    spindle = Layout.read(ROOT / "layouts/spindle.json")
    heavy_spindle = Twin(replace(spindle, payload_kg=500))
    upright = heavy_spindle.state([0])
    np.testing.assert_allclose(upright.qfrc_bias, 0, atol=1e-8)
    try:
        heavy_spindle.screen(upright, heavy_spindle.state([0]))
        raise AssertionError("vertical spindle bearing overload was accepted")
    except ValueError as exc:
        assert "bearing" in str(exc)
        report["vertical_spindle_overload"] = {"refused": str(exc), "payload_kg": 500, "gravity_nm": 0}
    dial = [dial_trial(spindle, r) for r in (0.06, 1.0)]
    assert abs(30 - dial[0]["independent_dial_deg"]) < 2 and abs(dial[1]["independent_dial_deg"]) < 2, dial
    assert all(abs(30 - v["output_deg"]) < 1 for v in dial)
    report["dial_trials"] = dial
    # Negative control for the brake trial: the same pitch assembly loses its holding torque.
    free = Twin(spatial).cut(test_target(spatial), 10.0, brake_available=False)
    assert free["max_drift_deg"] > 5 * report["layouts"]["spatial"]["moving_power_cut"]["max_drift_deg"]
    report["spatial_brake_unavailable"] = free
    (GENERATED / "verification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
