import json

import numpy as np
import pytest

from joint_mount_chd25_can_spans import WORK, DATA, LAYOUT, path
from joint_mount_chd25_can_span_review import batch_clearance
from joint_mount_chd25_fillet_fit import native
from kit import transform


def test_ports_follow_both_stators_and_length_stays_fixed():
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    design = json.loads((WORK / "full-span-design.json").read_bytes())["rows"]
    for q in ([-65, 65, -65, 65, -65, 0], [20, -30, 5, -44, 24, 2]):
        frames = LAYOUT.frames(q)[0][::2]
        for j, r in enumerate(design):
            xyz, _, length, straight, _, _ = path(j, mounts, np.array([q[j]]), r, 16)
            world = xyz[0] @ frames[j][:3, :3].T + frames[j][:3, 3]
            for k, z, p in ((j, 75, world[0]), (j + 1, 57, world[-1])):
                m = mounts["placements"][k]
                expected = (
                    frames[k]
                    @ transform(z=m["shift_z_mm"], roll_z=m["clock_deg"])
                    @ [0, 90, z, 1]
                )
                np.testing.assert_allclose(p, expected[:3], atol=1e-7)
            assert np.min(straight) > 0 and abs(length[0] - r[0]) < 0.001


def test_impossible_free_length_rejected_before_clearance(tmp_path):
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    design = json.loads((WORK / "full-span-design.json").read_bytes())["rows"]
    design[0][0] = 30
    dc = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    fixture = json.loads((DATA.parent / "fixture-bounds.json").read_bytes())
    with pytest.raises(ValueError, match="cannot maintain its length"):
        batch_clearance(mounts, design, dc, np.zeros((1, 6)), native(tmp_path), fixture)
