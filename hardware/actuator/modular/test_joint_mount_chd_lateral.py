import asyncio
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from joint_mount_chd_fine_return import FineReturnInspection
from joint_mount_chd_lateral import RegisteredXYInspection, compare, patch
from rack_bead_focus import Inconclusive


def spot(x=22.4, y=20.7, background=15, level=1350):
    yy, xx = np.indices((48, 48))
    f = np.rint(background + level * np.exp(-((xx - x) ** 2 / 10 + (yy - y) ** 2 / 4)))
    stream = BytesIO()
    Image.fromarray(f.astype(np.uint16)).save(stream, format="PNG")
    return stream.getvalue()


def test_template_invariance_and_qualified_lateral_mark():
    donors = [
        patch(spot(background=3, level=700), [22.4, 20.7]),
        patch(spot(background=46), [22.4, 20.7]),
    ]
    rows, reason = compare([spot(24, 23)] * 3, donors, [24, 23])
    assert reason is None and min(rows[0]["donor_correlation"]) > 0.99
    assert (
        compare([spot(24, 23)] * 3, donors, [21, 23])[1]
        == "live spot differs from donor registration or image"
    )
    assert (
        compare([spot(24, 23), spot(25.3, 23), spot(24, 23)], donors, [24, 23])[1]
        == "registered spot moved during stationary shutters"
    )
    assert (
        compare([spot(24, 23)] * 3, [-d for d in donors], [24, 23])[1]
        == "live spot differs from donor registration or image"
    )
    with pytest.raises(Inconclusive, match="crosses detector"):
        patch(spot(), [5, 6])


@pytest.mark.parametrize(
    "factor,should_hold,count", [(1, False, 2), (0, False, 1), (-1, True, 1)]
)
def test_stage_return_uses_downstream_read_and_refuses_unmeasured_reversal(
    monkeypatch, factor, should_hold, count
):
    ins = object.__new__(RegisteredXYInspection)
    ins.dials = dict(stage_x=0, stage_y=0, focus=0, light=0)
    ins.last = dict(frame_id="before")
    ins.corrections = []
    ins.limit = 64
    commands = []

    async def drive(self, axis, command):
        commands.append(command)
        self.dials[axis] = command - 1.3 * factor
        self.last = {"frame_id": str(len(commands))}
        return [self.last]

    async def verify(_):
        pass

    ins.verify_pose = verify
    monkeypatch.setattr(FineReturnInspection, "turn", drive)
    if should_hold:
        with pytest.raises(Inconclusive, match="same-direction"):
            asyncio.run(ins.turn("stage_x", 20))
    else:
        asyncio.run(ins.turn("stage_x", 20))
        assert ins.dials["stage_x"] == pytest.approx(20)
    assert len(commands) == count
