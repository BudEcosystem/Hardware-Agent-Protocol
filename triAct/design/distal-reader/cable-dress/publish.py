"""Compact display copy and hash manifest, produced after the image and engineering checks."""

import hashlib
import json
from pathlib import Path
from PIL import Image

P = Path(__file__).resolve().parent / "review"
N = P / "Dressed-distal-workstation.blend"


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


digest = sha(N)
files = [
    "fit.json",
    "EXT-service.json",
    "insulation.json",
    "routing.json",
    "donor.json",
    "Ocular-access.json",
    "Hand-access.json",
    "Operator-render.json",
]
for f in files:
    assert json.loads((P / f).read_text())["native_sha256"] == digest, f
image = N.with_suffix(".png")
assert json.loads((P / "Operator-render.json").read_text())["image_sha256"] == sha(
    image
)
with Image.open(image) as im:
    im.thumbnail((1440, 864), Image.Resampling.LANCZOS)
    im.convert("RGB").save(P / "Workstation.webp", quality=84, method=6)
(P / "checksums.json").write_text(
    json.dumps(
        {
            f: sha(P / f)
            for f in [
                N.name,
                image.name,
                "Workstation.webp",
                *files,
                "../cad/slice.json",
                *[
                    f"../cad/{part}.{ext}"
                    for part in ("desk-crossing-saddle", "lamp-crossing-saddle")
                    for ext in ("stl", "step", "npz")
                ],
                "../comparison/Dressed-before-raise.blend",
                "../comparison/EXT-before.json",
                "../comparison/previous-recipe.tar.gz",
                "../comparison/checksums-before.json",
            ]
        },
        indent=2,
    )
    + "\n"
)
