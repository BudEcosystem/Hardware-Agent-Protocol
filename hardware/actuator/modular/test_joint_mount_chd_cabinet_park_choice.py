"""Verify rest-target selection and rejection of a mismatched installed route."""

from copy import deepcopy
import pytest
from joint_mount_chd_cabinet_holdout import RegisteredMount, INSTALLATION, compiled
from joint_mount_chd_cabinet_park_choice import screen
from joint_mount_chd_cabinet_park_check import check


@pytest.fixture(scope="module")
def installed():
    m = RegisteredMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35,
    )
    token = INSTALLATION.set(m)
    try:
        model = compiled(m)
        yield model, screen(model, 35)
    finally:
        INSTALLATION.reset(token)


def test_rest_plan_and_achieved_target(installed):
    m, plan = installed
    row = plan["selected"]
    live = dict(
        station_angles_deg={"light": 35},
        arm_moves=[dict(target=row["pose_deg"], operation_id="test")],
    )
    report = check(m, plan, live)
    assert report["checked_azimuths"] == 1401
    assert (
        0 < row["azimuth_deg"] < 35
        and row["total_squared_nm2"] < 0.7 * plan["candidates"][0]["total_squared_nm2"]
    )
    for bad in ("stale pose", "edited torque"):
        other = deepcopy(plan)
        if bad == "stale pose":
            other["selected"] = other["candidates"][0]
        else:
            other["candidates"][1]["rest_torque_nm"][1] += 0.01
        with pytest.raises(AssertionError):
            check(m, other, live)
