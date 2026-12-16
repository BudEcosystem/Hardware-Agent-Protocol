"""Check the first-article drawing, native SHA, routed board revisions and every independent receipt."""

import hashlib
import json
from pathlib import Path
import re

P = Path(__file__).resolve().parent
R = P / "review"


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


n = R / "Clutch-reader.blend"
sha = digest(n)
rows = {}
for file in R.glob("*.json"):
    if file.stem == "release":
        continue
    j = json.loads(file.read_text())
    assert j["native_sha256"] == sha, file
    rows[file.stem] = j
for key in (
    "installed",
    "clearance",
    "wire-fit",
    "service",
    "dog-return",
    "transfer",
    "pcb-fit",
    "receiving",
    "render",
):
    assert key in rows
assert (
    len(rows["installed"]["stations"]) == 9
    and rows["installed"]["exactly_retained_visible_mesh_instances"] == 5498
)
assert (
    rows["pcb-fit"]["surveyed_pad_or_passive_count"] == 30
    and not rows["pcb-fit"]["unexpected"]
)
assert rows["pcb-fit"]["pcbs_sha256"] == {
    "main": "60206cf44c7df65e3fff5678b01cf1616dcb9ae858245519e8e478ed39a8bf79",
    "head": "cb5dc6b420771b2932170fb86ce80795caae6ba29b448f6c7faba2807f41276b",
}
assert rows["clearance"]["unexpected"] == rows["wire-fit"]["unexpected_contacts"] == {}
assert (
    len(rows["dog-return"]["misaligned_blocked_return_checks"]) == 9
    and len(rows["dog-return"]["aligned_return_lift_checks"]) == 9
)
assert all(
    v["clear"]
    for f in (350, 431, 495, 803, 1211)
    for st in rows[f"hand-{f}"]["stations"].values()
    for v in st.values()
)
assert rows["render"]["png_sha256"] == digest(R / "First-article.png")
for target in re.findall(r"\]\(([^)]+)\)", (P / "README.md").read_text()):
    if "://" not in target and target != "review/release.json":
        assert (P / target).exists(), target
summary = {
    "native_sha256": sha,
    "prior_native_sha256": rows["installed"]["donor_sha256"],
    "electrical_geometry_sha256": rows["pcb-fit"]["electrical_geometry_sha256"],
    "external_boards_sha256": rows["pcb-fit"]["pcbs_sha256"],
    "artifact_sha256": {},
}
for file in sorted(P.rglob("*")):
    if (
        file.is_file()
        and "__pycache__" not in file.parts
        and file.name != "release.json"
    ):
        summary["artifact_sha256"][file.relative_to(P).as_posix()] = digest(file)
(R / "release.json").write_text(json.dumps(summary, indent=2) + "\n")
