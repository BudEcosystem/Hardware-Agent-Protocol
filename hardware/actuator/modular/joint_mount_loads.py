"""Resolve gravity and bounded tool loads into post demands at the tested microscope commands."""

import argparse
import json
from pathlib import Path
import numpy as np
from kit import Layout
from seam_service_loads import shares, ANGLES
from twin import Twin


def study(folder):
    layout = Layout.read(folder / "layout.json")
    twin = Twin(layout)
    radius = 0.068
    xy = np.column_stack(
        (radius * np.cos(ANGLES), radius * np.sin(ANGLES), np.zeros(4))
    )
    basis = np.vstack((np.zeros(3), np.eye(3), np.zeros((3, 3))))
    couples = np.vstack((np.zeros((4, 3)), np.eye(3)))
    rows = []
    max_force = 10.0
    props = layout.mount_properties["fixed"]
    for case in ("holdout", "recorded-bead"):
        run = json.loads((folder / case / "result.json").read_text())
        if not run["passed"] or run["assembly"] != layout.identity:
            raise ValueError("wrong benchmark")
        max_moment = max(
            abs(r["peak_limiter_nm"])
            for r in run["transmission"]["shafts"]["axes"].values()
        )
        for move in run["arm_moves"]:
            q = move["target"]
            data = twin.state(q)
            for i, (k, _) in enumerate(layout.modules):
                if k != "joint":
                    continue
                body = twin.model.body(f"joint{i}").id
                rot = data.xmat[body].reshape(3, 3)
                origin = data.xpos[body]
                submass = twin.model.body_subtreemass[body]
                # The local rear plate and all four rear fasteners sit on the
                # base side of either cut. The posts lie upstream of the top cut.
                for end, z in (("rear", 0.010), ("upper", 0.107)):
                    center = origin + rot[:, 2] * z
                    mass = submass
                    first_moment = submass * (data.subtree_com[body] - center)
                    for name, p in props.items():
                        if name.startswith("rear-") or (
                            end == "upper" and name.startswith("post-")
                        ):
                            mass -= p["mass_kg"]
                            first_moment -= p["mass_kg"] * (
                                origin + rot @ p["center_m"] - center
                            )
                    loads = (mass * twin.model.opt.gravity + basis) @ rot
                    moments = (
                        np.cross(first_moment, twin.model.opt.gravity)
                        + np.cross(twin.load_point(data) - center, basis)
                        + couples
                    ) @ rot
                    bolt = shares(loads, moments, radius_m=radius)
                    np.testing.assert_allclose(bolt.sum(axis=1), loads, atol=1e-9)
                    np.testing.assert_allclose(
                        np.cross(xy, bolt).sum(axis=1), moments, atol=1e-9
                    )
                    for station, nominal in enumerate(bolt[0], 1):
                        f = (bolt[1:4, station - 1] - nominal).T
                        m = (bolt[4:, station - 1] - nominal).T
                        delta = max_force * np.linalg.norm(
                            f[2]
                        ) + max_moment * np.linalg.norm(m[2])
                        rows.append(
                            dict(
                                case=case,
                                move=move["operation_id"],
                                phase=move["phase"],
                                q_deg=q,
                                module=i + 1,
                                end=end,
                                station=station,
                                max_tool_moment_nm=max_moment,
                                separation_n=float(max(0, nominal[2] + delta)),
                                compression_n=float(max(0, -nominal[2] + delta)),
                                shear_bound_n=float(
                                    np.linalg.norm(nominal[:2])
                                    + max_force * np.linalg.norm(f[:2], 2)
                                    + max_moment * np.linalg.norm(m[:2], 2)
                                ),
                            )
                        )
    worst = {
        end: {
            n: max((r for r in rows if r["end"] == end), key=lambda r: r[n])
            for n in ("separation_n", "compression_n", "shear_bound_n")
        }
        for end in ("rear", "upper")
    }
    (folder / "post-loads.json").write_text(
        json.dumps(
            dict(
                commanded_poses=sum(
                    len(
                        json.loads((folder / c / "result.json").read_text())[
                            "arm_moves"
                        ]
                    )
                    for c in ("holdout", "recorded-bead")
                ),
                station_checks=len(rows),
                tool_force_radius_n=max_force,
                worst=worst,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    study(p.parse_args().out)
