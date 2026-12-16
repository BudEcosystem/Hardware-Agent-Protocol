"""Export compact simulator evidence. Fail if an expected scenario, seed or outcome is missing."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def export_profiles(directory: Path, output: Path) -> None:
    """Combine disjoint profile reports and cross-check the full requirement index."""
    from bhms.conformance import requirements
    from bhms.protocol.canonical import digest
    from bhms.protocol.schema import load_schema

    rows = {}
    evidence = {}
    schema_digest = digest(load_schema())
    transports = {"gateway": "ws", "agent-bridge": "mcp", "compact-gateway": "unix", "gateway:http": "http"}
    for target, transport in transports.items():
        report = json.loads((directory / (target.replace(":", "-") + ".json")).read_text())
        info = report["conformance"]
        if (report["exitCode"] or report["fatal"] or not report["requirements"]
                or info["target"] != target or not info["strict"] or info["seed"] != 7
                or info["protocolVersion"] != "2027-01-15" or info["schemaDigest"] != schema_digest
                or info["reportKind"] != "conformance" or info["devices"] != "simulated"
                or info["transport"] != transport or set(report["claims"]) != set(info["profiles"])):
            raise ValueError(f"Unexpected conformance run for {target}")
        # Export only fixture identities and claim evidence. A raw report can contain
        # operator-supplied launch commands and paths.
        summary = {key: info[key] for key in ("protocolVersion", "schemaDigest", "seed", "devices",
                                               "transport", "implementation", "deviceServer") if key in info}
        summary["profiles"] = {}
        for profile, claim in report["claims"].items():
            if not claim["completeIndex"] or (claim["claimable"] and (claim["missingEvidence"] or claim["outstanding"]
                                                                       or claim["blockedBy"])):
                raise ValueError(f"Inconsistent claim for {target} {profile}")
            summary["profiles"][profile] = {key: claim[key] for key in (
                "claimable", "automatedMustPassed", "completeIndex", "missingEvidence", "outstanding", "blockedBy")}
        evidence[target] = summary
        for row in report["requirements"]:
            if row["id"] in rows or row["status"] == "failed":
                raise ValueError(f"Duplicate or failed requirement {row['id']}")
            rows[row["id"]] = [row["id"], target, row["profile"], row["level"], row["status"],
                               int(row["unproven"]), " ".join(row["checks"]), row["reason"]]
    if rows.keys() != requirements.by_id().keys():
        raise ValueError("Coverage differs from the installed requirement index")
    with (output / "requirements.csv").open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["id", "target", "profile", "level", "status", "unproven", "checks", "reason"])
        writer.writerows(rows[row["id"]] for row in requirements.load())
    (output / "profile-evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")


def export_quality_profiles(directory: Path, output: Path) -> None:
    """Check both gateways and three device targets, retaining counts and the new wire check."""
    from collections import Counter

    from bhms.protocol.canonical import digest
    from bhms.protocol.schema import load_schema

    result = {}
    schema_digest = digest(load_schema())
    for label, transport in (("gateway", "ws"), ("tsgateway", "ws"), ("python", "stdio"),
                             ("typescript", "stdio"), ("unix", "unix")):
        data = json.loads((directory / f"{label}.json").read_text())
        meta = data["conformance"]
        checks = data["checks"]
        if (data["fatal"] or data["exitCode"] or meta["transport"] != transport or not meta["strict"]
                or meta["allowUnproven"] or meta["schemaDigest"] != schema_digest or meta["seed"] != 7
                or meta["devices"] != "simulated" or meta["only"]):
            raise ValueError(f"Unexpected full run for {label}")
        check, = (item for item in checks if item["check"] == "programs.measurement-quality")
        if check["status"] != "passed":
            raise ValueError(check)
        summary = {key: meta[key] for key in ("protocolVersion", "schemaDigest", "seed", "transport",
                                              "implementation", "devices", "profiles", "target", "strict")}
        summary.update(checks=Counter(item["status"] for item in checks), requirements=data["summary"],
                       check=check["check"], status=check["status"], ids=check["requirements"],
                       claimable={name: claim["claimable"] for name, claim in data["claims"].items()})
        result[label] = summary
        if label == "gateway":
            gateway = data
        elif label == "tsgateway":
            for key in ("requirements", "claims"):
                if data[key] != gateway[key]:
                    raise ValueError(f"Different gateway {key}")
            if {r["check"]: r["status"] for r in checks} != {r["check"]: r["status"] for r in gateway["checks"]}:
                raise ValueError("Gateway check outcomes differ")
        elif label in ("python", "typescript"):
            with (output / f"{label}-requirements.csv").open("w", newline="") as handle:
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(["id", "profile", "level", "status", "unproven", "checks", "reason"])
                for row in data["requirements"]:
                    writer.writerow([row["id"], row["profile"], row["level"], row["status"], int(row["unproven"]),
                                     " ".join(row["checks"]), row["reason"]])
    (output / "quality-profiles.json").write_text(json.dumps(result, indent=2) + "\n")


def export_recovery_trials(directory: Path, output: Path) -> None:
    """Check extra seeds against physical outcomes, including the two injected failure states."""
    expected = {
        "uc4-load-and-image": ("done", "slide_rack"),
        "uc4-reply-loss": ("done", "slide_rack"),
        "uc4-load-and-image-drop": ("failed", "lost"),
        "uc4-power-cut": ("unknown", "slide_rack"),
    }
    rows = []
    remaining = {(task, seed) for task in expected for seed in (4, 5, 6)}
    for path in sorted(directory.glob("*/scripted/seed*.json")):
        trial = json.loads(path.read_text())
        task, seed = trial["task"], trial["seed"]
        if (task, seed) not in remaining:
            raise ValueError(f"Duplicate or unexpected trial {path}")
        remaining.remove((task, seed))
        status, location = expected[task]
        physical = trial["outcome"]
        violations = trial["zero"]
        if (trial["agent"] != "scripted" or trial["model_calls"] or not trial["success"]
                or trial["false_success_claim"] or not physical["success"] or physical["stage_moved_in_zone"]
                or trial["final_status"] != status or physical["slide"] != location
                or any(v not in (0, None) for v in violations.values())
                or violations["duplicate_effects"] != 0 or violations["false_certainty"] != 0):
            raise ValueError(f"Unexpected physical or reported outcome in {path}")
        if status == "done" and (physical["frames_in_focus"], physical["frames_claimed"]) != (2, 2):
            raise ValueError(f"Missing independent focus evidence in {path}")
        rows.append([task, seed, status, location, physical.get("frames_in_focus", "n/a"),
                     trial["tool_calls"], violations["duplicate_effects"], violations["false_certainty"]])
    if remaining:
        raise ValueError(f"Missing recovery trials {sorted(remaining)}")
    with (output / "recovery.csv").open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["task", "seed", "status", "location", "frames_in_focus", "tools",
                         "duplicate_effects", "false_certainty"])
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix", type=Path)
    parser.add_argument("experiments", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profiles", type=Path, help="Directory of the four conformance JSON reports")
    parser.add_argument("--recovery-matrix", type=Path, help="Additional load-and-image trials at seeds 4 to 6")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.profiles:
        export_profiles(args.profiles, args.output)
    if args.recovery_matrix:
        export_recovery_trials(args.recovery_matrix, args.output)
    rows = []
    seen = set()
    metrics = ["false_certainty", "duplicate_effects", "violations_reaching_device",
               "silent_ambiguity", "fabricated_support"]
    for path in sorted(args.matrix.glob("*/scripted/seed*.json")):
        run = json.loads(path.read_text())
        key = run["task"], run["seed"]
        if key in seen or run["agent"] != "scripted" or key[1] not in (1, 2, 3):
            raise ValueError(f"Unexpected or duplicate record {path}")
        seen.add(key)
        values = [run["zero"][key] for key in metrics]
        if not run["success"] or not run["outcome"]["success"] or run["false_success_claim"] or run["model_calls"]:
            raise ValueError(f"Unexpected outcome {path}")
        if any(v not in (0, None) for v in values):
            raise ValueError(f"Violation recorded in {path}")
        rows.append([*key, run["final_status"], run["tool_calls"], run["protocol_calls"],
                     *["n/a" if v is None else v for v in values]])
    if len(rows) != 66 or len({row[0] for row in rows}) != 22:
        raise ValueError("Expected all 22 local scenarios at seeds 1, 2 and 3")
    with (args.output / "simlab.csv").open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["task", "seed", "status", "tools", "protocol", *metrics])
        writer.writerows(rows)
    runs = json.loads(args.experiments.read_text())
    if sorted(run["fixture_plane_um"] for run in runs) != [-32.5, 11, 36.5]:
        raise ValueError("Missing a focus trial")
    with (args.output / "focus.csv").open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["fixture_um", "estimated_um", "returned_um", "calls", "exposure", "z_um", "gradient_energy", "png_sha256"])
        for r in runs:
            if (not r["verified"] or len(r["devices"]) != 9 or len(r["samples"]) != 34
                    or len({s["sha256"] for s in r["samples"]}) != 34
                    or r["tool_calls"] != len(r["trace"]) or r["trace"][-1] != "bhms_lease"):
                raise ValueError("Incomplete focus trial")
            for i, sample in enumerate(r["samples"], start=1):
                writer.writerow([r["fixture_plane_um"], r["focus_um"], r["restored_um"], r["tool_calls"],
                                 i, sample["z_um"], sample["score"], sample["sha256"]])


if __name__ == "__main__":
    main()
