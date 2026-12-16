"""Decode the combined CAD camera rendering with the shipped full-frame label decoder."""

from pathlib import Path
import hashlib
import json
import sys
import cv2

HERE = Path(__file__).resolve().parent
IDENTITY = HERE.parents[1] / "loader/identity"
sys.path.insert(0, str(HERE.parents[2]))
from triAct.loader.identity.codes import decode


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    image = HERE / "review/acquisition-through-reader.png"
    native = HERE / "review/Dry-workstation.blend"
    registration = IDENTITY / "review/station-fit.json"
    fit = json.loads(registration.read_text())
    gray = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
    assert gray is not None and list(gray.shape) == fit["shape"]
    result = decode(gray, 8, [0.35, 0.35, 0.65, 0.65], registration=fit["corners_px"])
    expected = json.loads((IDENTITY / "review/labels/tokens.json").read_text())[3][
        "uid"
    ]
    assert result["slide_uid"] == expected and not result["module_errors"]
    report = dict(
        schema="triact.dry-workstation-pixels/1",
        frame=350,
        blend_sha256=sha(native),
        image_sha256=sha(image),
        registration_sha256=sha(registration),
        shape=list(gray.shape),
        decoder=result,
        scope="Nominal geometric CAD image of registered shelf 04 reference glass. Physical sensor pixels, illumination, focus, glass reflections and mark adhesion require bench measurement.",
    )
    (HERE / "review/pixel-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
