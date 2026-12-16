from dataclasses import replace
import json
import numpy as np
import pytest
from kit import Layout, ROOT, POST_MOUNT
from seam_inventory import structural_inventory
from seam_service_trial import assess
from twin import Twin
from workcell.direct_access.pickup_rack import fixture_scene

FOLDER = ROOT / "generated/post-mount"


def test_manifest_identifies_the_changed_mass_and_build(tmp_path):
    layout = Layout.read(FOLDER / "layout.json")
    previous = Layout.read(ROOT / "layouts/pickup-rack.json")
    spec = layout.to_spec()
    assert spec.pop("joint_mount") == POST_MOUNT and spec == previous.to_spec()
    assert layout.identity != previous.identity
    path = tmp_path / "new.json"
    path.write_text(json.dumps(layout.to_spec()))
    assert Layout.read(path).identity == layout.identity
    with pytest.raises(ValueError):
        replace(layout, joint_mount="unregistered")
    with pytest.raises(ValueError, match="folded pickup"):
        fixture_scene(replace(layout, payload_offset_mm=layout.payload_offset_mm + 5))


def test_mujoco_and_configured_bom_use_the_same_mount():
    layout = Layout.read(FOLDER / "layout.json")
    twin = Twin(layout)
    expected = layout.mount_properties
    masses = {
        k: sum(p["mass_kg"] for p in expected[k].values()) for k in ("fixed", "moving")
    }
    for i, (kind, _) in enumerate(layout.modules):
        if kind == "joint":
            assert twin.model.body(f"joint{i}").mass[0] == pytest.approx(
                masses["fixed"] + expected["remaining_joint_allowance_kg"]
            )
            assert twin.model.body(f"output{i}").mass[0] == pytest.approx(
                masses["moving"]
            )
    inventory = {k: qty for k, qty, *_ in structural_inventory(layout)}
    assert (
        inventory["Male-ended standoff"] == inventory["Rear standoff screw"] == 16
        and "Standoff screws" not in inventory
    )
    np.testing.assert_allclose(
        twin.state([0] * 4).site("tcp").xpos,
        Twin(replace(layout, joint_mount=None)).state([0] * 4).site("tcp").xpos,
        atol=1e-10,
    )


def test_old_geometry_and_commissioning_cannot_release_new_mount():
    layout = Layout.read(FOLDER / "layout.json")
    report = json.loads((FOLDER / "service.json").read_text())
    assert assess(report, layout, layout.identity, [0] * 4, [])["proceed"]
    previous = json.loads(
        (ROOT / "generated/seam-service/pickup-rack.json").read_text()
    )
    review = assess(previous, layout, layout.identity, [0] * 4, [])
    assert (
        not review["proceed"]
        and not review["checks"]["assembly"]
        and not review["checks"]["components"]
    )
