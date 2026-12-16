"""Replay the selected six-joint move and link the real-model choice to its HMS receipt."""

import json
import numpy as np
from joint_mount_chd25_layout import OUT, Fitted25
from joint_mount_chd25_mcp import FittedPlant, plan_reach
from ollama_decision import receipt


def audit():
    live = json.loads((OUT / "reclocked-mcp.json").read_bytes())
    r = live["reroute"]
    assert r == json.loads((OUT / "reclocked-reroute.json").read_bytes())
    layout = Fitted25.read(OUT / "selected-clocks.json")
    plant = FittedPlant(layout)
    routes = plan_reach(layout, np.asarray(r["start_deg"]))
    assert r["routes"] == dict(B=routes[1], C=routes[0])
    for t in r["provider"]:
        assert t["result_id"] == receipt(t["reply"])["result_id"]
        obs = json.loads(t["prompt"][t["prompt"].index("{") :])
        assert obs == dict(
            assembly=layout.identity,
            prior_refusal=live["bearing_limited_reach"]["error"]["message"],
            routes=r["routes"],
        )
    decision = json.loads(r["provider"][-1]["reply"]["message"]["content"])["action"]
    assert decision == r["action"] == "C"
    target = r["routes"][decision]["pose_deg"]
    op = live["loaded_move"]
    assert (
        op["leaseId"]
        and op["state"] == "completed"
        and op["arguments"]
        == dict(configuration=layout.identity, target=target, synchronized=True)
    )
    finish = plant.move(r["start_deg"], target, sensor_tracking=True)
    q = np.degrees(finish.qpos)
    np.testing.assert_allclose(q, op["result"], atol=1e-8, rtol=0)
    assert live["remaining_angles_deg"] == op["result"]
    actual = 1000 * plant.load_point(finish)
    _, f = layout.frames(q.tolist())
    np.testing.assert_allclose(
        actual, f[:3, 3] + f[:3, :3] @ layout.work_point_mm, atol=1e-6
    )
    for failed in (
        live["original_settling_refusal"],
        live["bearing_limited_reach"],
        r["shortened_refusal"],
        live["challenge"],
    ):
        assert (
            failed["state"] == "failed"
            and failed["effect"] == "none"
            and failed["error"]["mayHaveActed"] is False
        )
        assert (
            failed["leaseId"]
            and failed["arguments"]["configuration"] == layout.identity
        )
    out = dict(
        assembly=layout.identity,
        model_calls=len(r["provider"]),
        model=r["provider"][-1]["reply"]["model"],
        selected=decision,
        operation_id=op["operationId"],
        endpoint_mm=actual.tolist(),
        horizontal_reach_mm=float(np.linalg.norm(actual[:2])),
        accepted_move_ticks=plant.ticks,
        max_drive_nm=plant.effort,
        max_static_holding_bound_nm=plant.holding,
        max_bearing_tilt_bound_nm=plant.moment,
        max_bearing_force_bound_n=plant.force,
    )
    (OUT / "route-audit.json").write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    audit()
