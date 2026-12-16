from dataclasses import replace
import json

import numpy as np
import pytest

from kit import JointInertia, Layout, ROOT
from twin import Twin


def test_builder_edits_do_not_move_an_installed_flange(tmp_path):
    modules = [["joint", 0], ["elbow", 0], ["link", 0]]
    layout = Layout(modules, np.float64(0.25), 70)
    arm = Twin(layout)
    original = arm.layout.identity
    modules[1][1] = 1
    other = replace(layout, modules=modules)
    assert layout.identity == original != other.identity
    for obj, xyz in ((arm, [206, 0, 236]), (Twin(other), [0, 206, 236])):
        np.testing.assert_allclose(
            obj.state([0]).site("tcp").xpos * 1000, xyz, atol=1e-10
        )
        np.testing.assert_allclose(obj.layout.frames([0])[1][:3, 3], xyz, atol=1e-10)
    path = tmp_path / "layout.json"
    path.write_text(json.dumps(layout.to_spec()))
    assert Layout.read(path).identity == original


@pytest.mark.parametrize(
    "modules",
    [
        [],
        [["link", 0]],
        [["joint", 4]],
        [["joint", 1.0]],
        [["joint", True]],
        [["joint", 0]] * 7,
        [["joint", 0]] + [["link", 0]] * 24,
        [["other", 1]],
        ["joint"],
    ],
)
def test_direct_and_disk_enforce_same_arrangement_rules(tmp_path, modules):
    spec = dict(
        revision="TA90-A", modules=modules, payload_kg=0.25, payload_offset_mm=70
    )
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(spec))
    for construct in (lambda: Layout(modules, 0.25, 70), lambda: Layout.read(path)):
        with pytest.raises(ValueError):
            construct()


@pytest.mark.parametrize(
    "mass,offset",
    [(True, 70), (-1, 70), (float("nan"), 70), (0.25, -1), (0.25, float("inf")), (10**500, 70)],
)
def test_invalid_load_scalars_cannot_enter_a_compiled_layout(mass, offset):
    with pytest.raises(ValueError):
        Layout([["joint", 0]], mass, offset)


def test_compilation_preserves_engineering_variant_and_freezes_its_resolved_geometry():
    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-360-ace-rack-f.json")
    rack = layout.harness["anchors_mm"]
    rack[0][0][0] += 1.5
    arm = Twin(layout)
    installed = arm.layout.identity
    anchor = arm.layout.harness["anchors_mm"][0][0][0]
    assert layout.identity == installed and anchor == rack[0][0][0]
    rack[0][0][0] += 10
    assert layout.identity != installed == arm.layout.identity
    assert arm.layout.harness["anchors_mm"][0][0][0] == anchor
    with pytest.raises(TypeError):
        arm.layout.harness["anchors_mm"][0][0][0] += 1
    with pytest.raises(TypeError):
        arm.layout.head["properties"]["mass_kg"] = 11


def test_axis_inertias_detach_from_mutable_builder():
    receipt = JointInertia("J1", 1.0, 0.9, 1.1, "1" * 64)
    rows = [receipt]
    layout = Layout([["joint", np.int64(0)]], 0.25, 70, joint_inertias=rows)
    rows.clear()
    assert layout.joint_inertias == (receipt,)


@pytest.mark.parametrize(
    "ambiguous",
    [
        '{"revision":"TA90-A","modules":[["joint",0]],"modules":[["joint",1]],"payload_kg":0,"payload_offset_mm":0}',
        '{"rigid_tool":{"clock_quarters":0,"clock_quarters":1}}',
    ],
)
def test_manifest_with_duplicate_member_is_rejected(tmp_path, ambiguous):
    path = tmp_path / "ambiguous.json"
    path.write_text(ambiguous)
    with pytest.raises(ValueError, match="duplicate assembly field"):
        Layout.read(path)


@pytest.mark.parametrize("document", ["installation", "scan"])
def test_duplicate_member_with_valid_camera_evidence_is_refused(tmp_path, document):
    from assembly_scan.fixture import Fixture
    from assembly_scan.reader import read

    layout = Layout.read(ROOT / "layouts/spindle.json")
    fixture = Fixture(layout, tmp_path / "fixture")
    folder = fixture.root / "initial"
    path = fixture.installation if document == "installation" else folder / "scan.json"
    payload = path.read_bytes().replace(b"{", b'{"assembly":"different-layout",', 1)
    assert json.loads(payload)["assembly"] == layout.identity
    path.write_bytes(payload)
    if document == "scan":
        (folder / "scan.sig").write_bytes(fixture.camera_key.sign(payload))
    with pytest.raises(ValueError, match="duplicate assembly field"):
        read(layout, folder, fixture.guard.epoch, fixture.installation)


def test_service_change_during_geometry_observation_invalidates_result(
    tmp_path, monkeypatch
):
    import asyncio
    from assembly_scan.fixture import Fixture
    from mcp_trial import run_arm

    layout = Layout.read(ROOT / "layouts/guided-camera/six-axis-360-ace.json")
    fixture = Fixture(layout, tmp_path / "scan")
    original = fixture.guard.require
    change = False

    def require(expected=None):
        if change and expected is not None:
            fixture.open()
        return original(expected)

    monkeypatch.setattr(fixture.guard, "require", require)

    async def exercise(session):
        nonlocal change

        async def call(name, **args):
            msg = (await session.call_tool(name, args)).model_dump(by_alias=True)
            return msg["structuredContent"]

        device = (await call("bhms_find"))["devices"][0]["deviceId"]
        await call("bhms_describe", device_id=device)

        async def read(key):
            return (
                await call("bhms_read", device_id=device, property=key, fresh=True)
            )["observation"]

        geometry = (
            "tool_center",
            "flange_quaternion",
            "optical_sensor_mm",
            "cable_span_twists",
            "bearing_equivalent_load_bound_n",
            "worst_static_holding_nm",
            "load_point_mm",
        )
        for key in geometry:
            assert (await read(key))["quality"] == "valid", key
        change = True
        for key in geometry:
            observation = await read(key)
            assert (
                observation["quality"] == "invalid" and observation["value"] is None
            ), key
        assert (await read("joint_positions"))["value"] == [0] * 6
        change = False
        fixture.close()
        for key in geometry:
            assert (await read(key))["quality"] == "valid", key

    asyncio.run(
        run_arm(
            layout, exercise, assembly_scan=fixture.guard, holding_force_radius_n=0.1
        )
    )
