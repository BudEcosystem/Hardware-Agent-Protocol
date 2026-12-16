"""Screen CAN free-length sensitivity and record the swept cable envelope in the base frame."""

import json
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_can_spans import WORK, DATA, campaign, path, LAYOUT, separated
from joint_mount_chd25_can_span_review import batch_clearance
from joint_mount_chd25_fillet_fit import native


def run():
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    design = np.array(json.loads((WORK / "full-span-design.json").read_bytes())["rows"])
    dc = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    fixture = json.loads((DATA.parent / "fixture-bounds.json").read_bytes())
    poses, _ = campaign()
    allq = np.unique(poses, axis=0)
    q = allq[separated(allq, 60)]
    results = []
    # One span at a time plus common shortening or lengthening. This is an input
    # sensitivity study; installing guides determines the physical shape.
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        for index in [*range(5), None]:
            for delta in (-5, 5):
                altered = design.copy()
                if index is None:
                    altered[:, 0] += delta
                else:
                    altered[index, 0] += delta
                h, _, c, _, _ = batch_clearance(mounts, altered, dc, q, fn, fixture)
                results.append(
                    dict(
                        changed_span=index + 1 if index is not None else "all",
                        delta_mm=delta,
                        min_can_cable_lower_mm=float(c.min()),
                        min_hardware_lower_mm=float(h.min()),
                    )
                )
    lower = np.full(3, np.inf)
    upper = -lower.copy()
    radial = 0
    for i in range(0, len(allq), 48):
        qs = allq[i : i + 48]
        f = np.array([LAYOUT.frames(x)[0][::2] for x in qs])
        for j, r in enumerate(design):
            pts, _, _, _, _, cover = path(j, mounts, qs[:, j], r, 36)
            world = pts @ f[:, j, :3, :3].transpose(0, 2, 1) + f[:, j, None, :3, 3]
            base = (world - f[:, 0, None, :3, 3]) @ f[:, 0, :3, :3]
            pad = cover + 4.75
            lower = np.minimum(lower, (base.min(1) - pad[:, None]).min(0))
            upper = np.maximum(upper, (base.max(1) + pad[:, None]).max(0))
            radial = max(
                radial,
                float((np.linalg.norm(base[:, :, :2], axis=-1).max(1) + pad).max()),
            )
    (WORK / "free-length-sensitivity.json").write_text(
        json.dumps(
            dict(
                screened_poses=len(q),
                cases=results,
                swept_distinct_poses=len(allq),
                base_frame_envelope_mm=[lower.tolist(), upper.tolist()],
                base_radial_upper_mm=radial,
                scope="Prescribed moving CAN curves only. Bounds include jacket and half-sample cover. Installation errors, uncontrolled sag and continuous inter-sample motion require measurement.",
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
