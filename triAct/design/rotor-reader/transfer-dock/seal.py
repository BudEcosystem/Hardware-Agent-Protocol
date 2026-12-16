"""Bind the reviewed native, machined solids, drawings and complete geometry receipts."""

from pathlib import Path
import hashlib, json, re

P = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def seal():
    review = P / "review"
    native = sha(review / "Transfer-dock.blend")
    assert native == "29c5e7a9fb0f1f93e0c37e65b9613b0109e6e39bada6bca63ed67b8f5907a073"
    fit = json.loads((review / "fit.json").read_text())
    slots = json.loads((review / "six-slots.json").read_text())
    assert set(range(1, 313)) <= set(fit["frames"])
    assert len(slots["docking"]) == 24 and all(not q["hard_penetration"] for q in slots["docking"])
    assert all(
        not q["nominal_coplanar_faces"]
        for q in slots["docking"]
        if q["registration"] == "positively_seated_neighbors"
    )
    assert all(
        json.loads((review / n).read_text())["native_sha256"] == native
        for n in ("fit.json", "quick-fit.json", "glass.json", "contact.json", "six-slots.json")
    )
    drawings = json.loads((review / "step-check.json").read_text())["checked"]
    assert (
        all(sha(P / n) == r["sha256"] and r["solid_count"] == 1 for n, r in drawings.items())
        and len(drawings) == 38
    )
    for link in re.findall(r"\]\(([^)]+)\)", (P / "README.md").read_text()):
        if "://" not in link:
            assert (P / link).exists(), link
    files = sorted(
        q
        for q in P.rglob("*")
        if q.is_file() and "__pycache__" not in q.parts and q.name != "release.json"
    )
    result = dict(
        native_sha256=native,
        parent_native_sha256="60ee0020c28669b9aa1c72b0c3bff1ebb67a0cbffbd3ffa771f49a1dc2c7194d",
        verified_cases=len(fit["frames"]),
        shop_solid_count=len(drawings),
        independent_hardware_authorized=False,
        files={str(f.relative_to(P)): sha(f) for f in files},
    )
    (review / "release.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    seal()
