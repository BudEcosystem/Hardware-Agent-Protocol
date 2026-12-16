"""Reconcile native measurements, shop geometry, hand checks and linked sources."""

from pathlib import Path
import hashlib
import json
import re

P = Path(__file__).resolve().parent
R = P / "review"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def doc(name):
    return json.loads((R / f"{name}.json").read_text())


def main():
    native = sha(R / "Clutch-reader-B.blend")
    files = sorted(
        p
        for p in P.rglob("*")
        if p.is_file()
        and not {".ruff_cache", "__pycache__"}.intersection(p.parts)
        and p.name != "release.json"
    )
    for m in re.finditer(r"\]\(([^) #]+)(?:#[^)]+)?\)", (P / "README.md").read_text()):
        link = m.group(1)
        if "://" not in link:
            assert (P / link).is_file() or (P / link).resolve() == R / "release.json", (
                link
            )
    installed = doc("installed")
    assert (
        len(installed["stations"]) == 9
        and installed["exactly_unchanged_physical_instances"] == 6074
    )
    assert installed["rev_A_native_sha256"] == sha(
        P.parent / "review" / "Clutch-reader.blend"
    )
    checks = set()
    hand = []
    for path in sorted(R.glob("*.json")):
        if path.name == "release.json":
            continue
        data = json.loads(path.read_text())
        assert data["native_sha256"] == native, path
        checks.add(path.stem)
        if path.stem.startswith("hand-"):
            for station, modes in data["stations"].items():
                for mode, result in modes.items():
                    assert result["clear"]
                    hand.append((result["gap_mm"], station, mode, data["frame"]))
    assert len(hand) == 90
    assert {
        "continuum",
        "mechanical",
        "depth",
        "installed",
        "tolerance",
        "optics",
        "service",
        "render",
    }.issubset(checks)
    assert doc("render")["png_sha256"] == sha(R / "First-article-B.png")
    assert doc("depth")["minimum_worst_floor_clearance_mm"] > 0.0399
    assert len(doc("optics")["bounded_corner_visual_tests"]) == 40
    assert doc("mechanical")["neutral_standard_fork_vs_high_coarse_datum_hard_contact"]
    assert doc("continuum")["nonmating_cartridge_components_tested"] == 362
    assert (
        doc("continuum")["native_nominal_to_step_tessellation_max_coordinate_error_mm"]
        < 2e-5
    )
    step = json.loads((P / "cad/parts.json").read_text())
    assert step["step_sha256"] == sha(P / "cad/CR01B.step")
    tol = doc("tolerance")
    assert (
        tol["engaged_full_depth_overlap_minimum_mm"] > 0.2849
        and tol["released_dog_separation_minimum_mm"] > 0.4649
    )
    assert tol["minimum_nonworking_root_clearance_at_seated_end_mm"] > 0.0249
    board_release = json.loads((P.parent / "review/release.json").read_text())[
        "external_boards_sha256"
    ]
    ec = P.parents[2] / "electronics/clutch-reader"
    assert {
        "main": sha(ec / "main/pod-clutch.kicad_pcb"),
        "head": sha(ec / "head/clutch-head.kicad_pcb"),
    } == board_release
    result = {
        "revision": "CR01B",
        "native_sha256": native,
        "rev_A_native_sha256": installed["rev_A_native_sha256"],
        "step_sha256": step["step_sha256"],
        "electrical_board_sha256": board_release,
        "receipts": sorted(checks),
        "current_index_sha256": sha(P.parent / "CURRENT.md"),
        "rev_A_release_sha256": sha(P.parent / "review/release.json"),
        "all_hand_tests_passed": len(hand),
        "worst_hand_gap_mm_station_action_frame": min(hand),
        "true_overlap_lower_bound_mm": round(
            tol["engaged_full_depth_overlap_minimum_mm"], 6
        ),
        "released_gap_lower_bound_mm": round(
            tol["released_dog_separation_minimum_mm"], 6
        ),
        "file_sha256": {str(p.relative_to(P)): sha(p) for p in files},
    }
    (R / "release.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    main()
