import numpy as np
import pytest

from joint_mount_chd_parked_native import compare, match


def textures():
    rng = np.random.default_rng(1119)
    return {k: (rng.normal(100, 18, (48, 48)), 1.05) for k in ("a", "b", "c")}


@pytest.mark.parametrize("dx,dy", [(1, -1), (-1, 0), (0, 0)])
def test_native_shift_gain_and_dark_offset(dx, dy):
    refs = textures()
    frame = np.roll(refs["a"][0], shift=(-dy, -dx), axis=(0, 1)) * 1.05 + 1.5
    found = match(frame, refs, "a")
    assert found["matches"] and found["fits"]["a"]["shift"] == [dx, dy]
    assert found["fits"]["a"]["rms_dn"] < 1e-10


def test_native_gate_rejects_ambiguity_and_local_corruption():
    refs = textures()
    a = refs["a"][0]
    assert not match(a, refs, "b")["matches"]
    assert not match(a, dict(refs, d=(a.copy(), 1.05)), "a")["matches"]
    dirty = a.copy()
    dirty[4:24, 4:24] += 6
    assert not match(dirty, refs, "a")["matches"]
    with pytest.raises(ValueError, match="flat"):
        compare(a, np.ones((48, 48)))
