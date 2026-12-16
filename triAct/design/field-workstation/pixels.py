"""Decode the rendered seated slide at each dry index using the field decoder."""

import argparse, sys, hashlib, json
from pathlib import Path
import cv2

HERE = Path(__file__).resolve().parent
identity = HERE.parents[1] / "loader/identity"
sys.path.insert(0, str(HERE.parents[2]))
from triAct.loader.identity.codes import decode

sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
p = argparse.ArgumentParser()
p.add_argument("--out", type=Path, default=HERE / "review")
p.add_argument("--model", type=Path, default=HERE / "review/Field-workstation.blend")
a = p.parse_args()
fit = json.loads((identity / "review/station-fit.json").read_text())
uid = json.loads((identity / "review/labels/tokens.json").read_text())[3]["uid"]
out = {}
for objective in ("4x", "10x", "40x"):
    fn = a.out / ("label-" + objective + ".png")
    gray = cv2.imread(str(fn), cv2.IMREAD_GRAYSCALE)
    assert list(gray.shape) == fit["shape"]
    r = decode(gray, 8, [0.35, 0.35, 0.65, 0.65], registration=fit["corners_px"])
    assert r["slide_uid"] == uid and not r["module_errors"], r
    out[objective] = {"pixels_sha256": sha(fn), "result": r}
j = {
    "model_sha256": sha(a.model),
    "frame": 350,
    "camera": "Camera | Slide label",
    "stored_registration_sha256": sha(identity / "review/station-fit.json"),
    "all_three": out,
    "physical_sensor_or_bench_fixture": False,
    "pass": True,
}
(a.out / "seated-pixels.json").write_text(json.dumps(j, indent=2) + "\n")
print(j)
