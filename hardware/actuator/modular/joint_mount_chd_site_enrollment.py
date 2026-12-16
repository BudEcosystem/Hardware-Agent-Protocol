"""Bind marked-site trials to the original camera shutters, stage and model release."""

from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from joint_mount_chd_force_live import model_digest
from joint_mount_chd_strip_audit import DEST as STRIP, ROOT, burst_for, read
from joint_mount_chd_readout_review import METER_PIN
from joint_mount_chd_layout import digest
from joint_mount_chd_tilt_bench import write_json
from bead_volume import FIELDS

DEST = STRIP / "marked-site"
MANIFEST = DEST / "enrollment.json"


REPLAY_MODEL_DIGEST = ContextVar("marked_site_replay_model_digest", default=None)


def frozen():
    candidates = {}
    for short, field, case, index, xy in [
        ("unmarked", "zeiss-fw040", None, None, None),
        ("fw040", "zeiss-fw040", "strip-readout-zeiss-fw040", 2, [33, 15]),
        ("blank", "zeiss-fw040", "strip-readout-zeiss-fw040", 2, [7, 36]),
        ("lls7", "zeiss-lls7", "measured-position-zeiss-lls7", 5, [15, 28]),
    ]:
        mark = None
        source = None
        if case:
            folder = ROOT / case
            old = read(folder / "result.json")
            fid = old["answer"]["focus_samples"][index]["frame_ids"][-1]
            burst, _ = burst_for(folder, old, fid)
            dials = old["transmission"]["exposure_dials"][fid]
            mark = dict(xy=xy, stage_deg=[dials["stage_x"], dials["stage_y"]])
            source = dict(case=case, frame_id=fid, png_sha256=burst[-1]["sha256"])
        candidates["site-focus-" + short] = dict(
            field=field, mark=mark, reference=source
        )
    original = STRIP / "meter-enrollment.json"
    assert digest(original) == METER_PIN
    controllers = read(original)["controller_sha256"] | {
        "joint_mount_chd_site_focus.py": digest(
            Path(__file__).with_name("joint_mount_chd_site_focus.py")
        )
    }
    for n, h in controllers.items():
        assert digest(Path(__file__).parent / n) == h
    return dict(
        cases=candidates,
        controllers=controllers,
        model=REPLAY_MODEL_DIGEST.get() or model_digest(),
        reference_mechanics=digest(
            ROOT / "field-transfer-zeiss-fs000-axes/mechanics.json"
        ),
        inputs={
            f: {n: digest(FIELDS[f].folder / n) for n in ("source.json", "volume.npz")}
            for f in ("zeiss-lls7", "zeiss-fw040")
        },
        acceptance=read(original)["acceptance"],
        denominator="Four first attempts, each reported. Marked trials supply only prior lateral coordinates and stage registration.",
    )


def verified():
    path = DEST / "enrollment.sha256"
    if digest(MANIFEST) != path.read_text().strip():
        raise ValueError("enrollment changed")
    spec = read(MANIFEST)
    assert {k: v for k, v in spec.items() if k != "time"} == frozen()
    return spec


if __name__ == "__main__":
    DEST.mkdir(exist_ok=True)
    if MANIFEST.exists():
        raise FileExistsError(MANIFEST)
    write_json(MANIFEST, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
    (DEST / "enrollment.sha256").write_text(digest(MANIFEST) + "\n")
