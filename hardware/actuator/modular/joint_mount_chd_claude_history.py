"""Reconstruct archived Claude image-guided work orders without modifying their acquisition files."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from joint_mount_chd_claude_trial import MODEL, acceptance, read
from joint_mount_chd_visual_audit import ROOT, audit


def replay_history(output):
    index = read(ROOT / "acceptance.json")
    rows = []
    seen = set()
    with TemporaryDirectory() as scratch:
        root = Path(scratch) / "visual-transfer"
        root.mkdir()
        (root.parent / "layout.json").symlink_to(ROOT.parent / "layout.json")
        for case in index["cases"]:
            name = case["case"]
            source = ROOT / name
            folder = root / name
            folder.mkdir()
            for p in source.iterdir():
                if p.name not in ("visual-audit.json", "audit.json"):
                    (folder / p.name).symlink_to(p)
            for f in (
                "result.json",
                "mechanics.json",
                "replay.json",
                "visual-audit.json",
                "audit.json",
            ):
                assert (
                    acceptance.digest(source / f)
                    == index["artifact_sha256"][name + "/" + f]
                )
            live = read(source / "result.json")
            ids = [r["result_id"] for r in live["trace"]]
            assert len(set(ids)) == len(ids) and seen.isdisjoint(ids)
            seen.update(ids)
            assert live["model"] == MODEL and all(
                r["provider"] == "claude-code" and r["resolved_models"] == [MODEL]
                for r in live["trace"]
            )
            audit(name, root=root)
            reviewed = read(folder / "visual-audit.json")
            original = read(source / "visual-audit.json")
            for key in (
                "case",
                "model",
                "outcome",
                "visual_observations",
                "image_derived_corrections",
                "frames",
                "leased_operations",
                "final_xy_error_px",
                "final_z_error_sections",
            ):
                assert reviewed[key] == original[key]
            assert reviewed["passed"] and live["installation_evidence"]["admitted"]
            assert all(c["acknowledged"] for c in reviewed["image_derived_corrections"])
            rows.append(
                dict(
                    case=name,
                    outcome=reviewed["outcome"],
                    frames=reviewed["frames"],
                    leased_operations=reviewed["leased_operations"],
                    action_decisions=reviewed["action_decisions"],
                    image_readings=len(reviewed["visual_observations"]),
                    result_sha256=acceptance.digest(source / "result.json"),
                )
            )
    result = dict(
        scope="Offline replay of earlier, full-stroke CHD-20 inspections",
        model=MODEL,
        cases=rows,
        distinct_recorded_replies=len(seen),
        enrollment_sha256=acceptance.digest(ROOT / "acceptance.json"),
    )
    acceptance.save(output, result)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    replay_history(cli.parse_args().output)
