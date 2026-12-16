"""Sample the six-axis workspace and simulate return trips to separated working poses."""

import json
from collections import Counter

import matplotlib.pyplot as plt
import numpy as np

from kit import LIMIT_DEG, ROOT, Layout
from twin import GENERATED, Twin


def main():
    layout = Layout.read(ROOT / "layouts/six-axis.json")
    twin = Twin(layout)
    home = np.zeros(layout.axes)
    static = twin.state(home)
    start_mm = static.site("tcp").xpos.copy() * 1000
    rng = np.random.default_rng(20261201)
    feasible, blocked, reasons = [], [], Counter()
    for q in rng.uniform(-LIMIT_DEG, LIMIT_DEG, (2048, layout.axes)):
        d = twin.state(q)
        xyz = d.site("tcp").xpos.copy() * 1000
        try:
            twin.screen(d, static)
        except ValueError as exc:
            reasons[str(exc)] += 1
            blocked.append(xyz)
        else:
            feasible.append((q, xyz, float(max(abs(d.qfrc_bias)))))
    if not feasible:
        raise RuntimeError("no feasible endpoints")
    positions = np.array([xyz for _, xyz, _ in feasible])
    trips = []
    # Test real interpolations, in successively separated regions. A feasible endpoint alone says
    # nothing about the path from home. Retain every rejected traversal that we tried.
    anchors = [start_mm]
    refused_paths = []
    tried = set()
    for _ in range(3):
        ranked = np.argsort(np.min([np.linalg.norm(positions - a, axis=1) for a in anchors], axis=0))[::-1]
        for ix in ranked:
            if int(ix) in tried:
                continue
            tried.add(int(ix))
            q, xyz, torque = feasible[ix]
            try:
                arrived = twin.move(home, q)
                returned = twin.move(np.degrees(arrived.qpos), home)
            except ValueError as exc:
                refused_paths.append({"angles_deg": q.tolist(), "reason": str(exc)})
                continue
            np.testing.assert_allclose(np.degrees(returned.qpos), home, atol=0.1)
            measured = arrived.site("tcp").xpos.copy() * 1000
            anchors.append(measured)
            trips.append(
                {
                    "angles_deg": q.tolist(),
                    "flange_mm": measured.tolist(),
                    "home_displacement_mm": float(np.linalg.norm(measured - start_mm)),
                    "peak_axis_static_nm_at_target": torque,
                }
            )
            break
    assert len(trips) == 3
    xy = np.array(blocked)
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.6), layout="constrained")
    for axis, abscissa in zip(axes, (0, 1)):
        axis.scatter(xy[:, abscissa], xy[:, 2], s=3, color="#c6c9cb", label="Refused sampled pose")
        axis.scatter(
            positions[:, abscissa], positions[:, 2], s=8, color="#13776e", label="Accepted sampled pose"
        )
        pts = np.array(anchors[1:])
        axis.scatter(
            pts[:, abscissa],
            pts[:, 2],
            s=65,
            marker="*",
            color="#bb650d",
            label="Simulated round trip",
            zorder=4,
        )
        axis.set(xlabel=("X", "Y")[abscissa] + " (mm)", ylabel="Z (mm)", aspect="equal")
        axis.grid(alpha=0.18)
    axes[0].legend(fontsize=8, loc="lower left")
    fig.suptitle("Six-axis flange positions under gravity · 250 g terminal load")
    fig.savefig(GENERATED / "workspace.png", dpi=160)
    plt.close(fig)
    stats = {
        "seed": 20261201,
        "joint_sampling": "independent uniform ±65 degrees",
        "sampled": len(blocked) + len(feasible),
        "accepted_endpoints": len(feasible),
        "refusals": dict(reasons),
        "round_trips": trips,
        "refused_paths": refused_paths,
    }
    (GENERATED / "workspace.json").write_text(json.dumps(stats, indent=2) + "\n")
    print("Accepted endpoints:", len(feasible), "of", stats["sampled"], "round trips:", len(trips))


if __name__ == "__main__":
    main()
