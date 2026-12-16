"""Hash the complete saved package and ensure every evidence file describes the same native."""

from pathlib import Path
import hashlib
import json
import re

from PIL import Image

HERE = Path(__file__).resolve().parent
R = HERE / "review"


def sha(file):
    with file.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


native = R / "Workstation.blend"
digest = sha(native)
rows = {}
for f in sorted(R.glob("*.json")):
    if f.name == "release.json":
        continue
    item = json.loads(f.read_text())
    assert digest == item.get("native_sha256", item.get("sha256")), f
    rows[f.stem] = item
assert len(rows) == 19
for name, stem, wh in (
    ("Operator-render", "Workstation", (2080, 1248)),
    ("Stage-detail", "Stage-detail", (1680, 1120)),
):
    png = R / (stem + ".png")
    assert rows[name]["image_sha256"] == sha(png)
    with Image.open(png) as im:
        assert im.size == wh and im.mode == "RGB"
        if stem == "Workstation":
            im.save(png.with_suffix(".webp"), quality=88, method=6)
hand = [rows[f"hand-{f}"] for f in (350, 431, 495, 803, 1211, 1532, 1596, 1660)]
hand_probes = [v for f in hand for r in f["stations"].values() for v in r.values()]
assert len(hand_probes) == 144 and all(v["clear"] for v in hand_probes)
assert len(rows["tool-grip"]["station_and_screw"]) == 8
joint_grips = [
    v for r in rows["tool-grip"]["station_and_screw"].values() for v in r.values()
]
assert sum(v is not None for v in joint_grips) == 15
assert not rows["stage-y-removal"]["reported_contacts"]
assert len(rows["retained"]["frames"]) == 8
for f in rows["retained"]["frames"].values():
    assert len(f["quiet_zones"]) == 8 and not any(
        mark["whole_quiet_zone_blockers"] for mark in f["quiet_zones"].values()
    )
    if "world_matrix_max_abs_residual" in f:
        assert f["world_matrix_max_abs_residual"] == 0.0
assert not rows["actuation"]["stage_slide_UID_native_sight"][
    "full_label_cone_occluders"
]
for k in ("stage-fit", "stage-motion"):
    assert rows[k]["native_sha256"] == digest
assert (
    rows["stage-fit"]["pass_all"]
    and rows["stage-motion"]["saved_animation"]["native_frames_evaluated"] == 193
)
readme = (HERE / "README.md").read_text()
for target in re.findall(r"\]\(([^)]+)\)", readme):
    if target != "review/release.json":
        assert (HERE / target).exists(), target
files = [
    p
    for p in HERE.rglob("*")
    if p.is_file() and "__pycache__" not in p.parts and p.name != "release.json"
]
source = rows["stage-fit"]
release = {
    "native_sha256": digest,
    "donor_sha256": {
        "dressed": source["source_sha256"],
        "stage_native": source["stage_donor_sha256"],
        "stay_native": source["stationary_donor_sha256"],
        "stage_STEP": source["STEP_sha256"],
    },
    "physical_composition": {
        "retained_host_instances": source["host_instances"],
        "new_stage_meshes": source["solids"],
        "stationary_joint_mesh_instances": source["stationary_joint_instances"][
            "parts"
        ],
    },
    "hashes": {p.relative_to(HERE).as_posix(): sha(p) for p in sorted(files)},
    "exercised_release": {
        "wheel_and_clutch_probes": len(hand_probes),
        "clear_pad_approaches": sum(v["clear"] for v in hand_probes),
        "minimum_pad_clearance_mm": min(v["gap_mm"] for v in hand_probes),
        "clear_two_finger_T1_approaches": sum(v is not None for v in joint_grips),
        "distal_mark_views": 64,
        "slide_UID_view": rows["actuation"]["stage_slide_UID_native_sight"],
        "saved_stage_frames_checked": 193,
    },
}
(R / "release.json").write_text(json.dumps(release, indent=2) + "\n")
