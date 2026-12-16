from dataclasses import replace

import numpy as np
import pytest

from bearing_trial import body_loads, directions
from device import server_for
from kit import Layout, ROOT
from twin import BEARING_EQUIVALENT_N, Twin


@pytest.mark.parametrize("links", [0, 1, 2])
def test_vertical_rearrangement_checks_side_load_with_zero_axis_torque(links):
    layout = Layout((("joint", 0),) + (("link", 0),) * links, 0.25, 70.0)
    arm = Twin(layout, holding_force_radius_n=450)
    assert arm.pose_holding_demands([0])[0] == 0
    member = body_loads(arm, [0], np.array([[450, 0, 0]]))[0, 0, 3]
    if links == 2:
        assert member > BEARING_EQUIVALENT_N
        with pytest.raises(
            ValueError, match="J1 exceeds the output bearing sizing envelope"
        ):
            server_for(layout, holding_force_radius_n=450)
    else:
        assert member < BEARING_EQUIVALENT_N
        server_for(layout, holding_force_radius_n=450)


@pytest.mark.parametrize("clock", range(4))
def test_bearing_bounds_cover_oblique_tool_loads_on_each_axis(clock):
    gauge = Layout.read(ROOT / "index_gauge/six-axis.json")
    layout = replace(gauge, rigid_tool=replace(gauge.rigid_tool, clock_quarters=clock))
    pose = [18, -31, 12, -55, 37, 19]
    for radius in (0, 38):
        arm = Twin(layout, tool_force_n=(16, -14, 21), holding_force_radius_n=radius)
        bounds = np.array(arm.bearing_load_bounds(arm.state(pose))).T
        samples = body_loads(arm, pose, radius * directions())
        assert np.all(samples <= bounds[:, None, :] + 1e-8)
        if radius == 0:
            np.testing.assert_allclose(samples[:, 0], bounds, atol=1e-8)


def test_good_endpoints_do_not_admit_bearing_overload_inside_sweep():
    layout = Layout.read(ROOT / "index_gauge/spindle.json")
    arm = Twin(layout, tool_force_n=(70, 0, -908), holding_force_radius_n=10)
    for q in (-60, 60):
        arm.screen(arm.held_state([q]), arm.state([q]))
    assert body_loads(arm, [0], np.array([[4, 0, -9]]))[0, 0, 3] > BEARING_EQUIVALENT_N
    holding = {}
    with pytest.raises(
        ValueError, match="J1 exceeds the output bearing sizing envelope"
    ):
        arm.move([-60], [60], holding_record=holding)
    assert holding == {}


def test_selector_refuses_an_unloaded_solution_when_the_bearing_is_overloaded():
    from select_layout import choose

    layout = Layout.read(ROOT / "layouts/six-axis.json")
    home = [0.0] * 6
    tip = Twin(layout).state(home).site("tcp")
    import mujoco

    quat = np.empty(4)
    mujoco.mju_mat2Quat(quat, tip.xmat.ravel())
    args = (layout, [], (tip.xpos * 1000).tolist(), quat.tolist(), home, 0.25, 0.05)
    report = choose(*args, tool_force_n=[0, 1, 0], holding_force_radius_n=1)
    assert report["round_trip_completed"] and report["holding_force_radius_n"] == 1
    assert report["tool_force_n"] == [0, 1, 0]
    assert report["max_static_holding_nm_at_endpoints"] <= 14
    with pytest.raises(ValueError, match="output bearing sizing envelope"):
        choose(*args, holding_force_radius_n=5000)


def test_clearance_pruning_preserves_capped_ties_planes_and_penetration():
    import mujoco
    from carrier_clearance_trial import exhaustive
    from motor_harness import ClearancePairs

    xml = """<mujoco><worldbody>
      <geom name="ground" type="plane" size="1 1 .1"/>
      <geom name="ball" type="sphere" size=".1" pos="30 0 .05"/>
      <geom name="overlap" type="sphere" size=".1" pos="30.05 0 .05"/>
      <geom name="far-a" type="sphere" size=".1" pos="90 0 2"/>
      <geom name="far-b" type="sphere" size=".1" pos="100 0 2"/>
    </worldbody></mujoco>"""
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    for pairs in ([(1, 3), (3, 4)], [(0, 1)], [(3, 4), (0, 1), (1, 2)], []):
        query = ClearancePairs(model, pairs)
        for prior in (np.inf, 250.0, 0.0, -52.0, -500.0):
            assert query.nearest(model, data, 0.25, prior) == exhaustive(
                model, data, pairs, 0.25, prior
            )
