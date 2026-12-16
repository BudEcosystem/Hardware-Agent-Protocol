"""Package a tested six-axis runtime with four post-stroke reader fault trials and PCB evidence."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from chd_arm_runtime_pack import MODULAR, stage, unpack_qualified_bundle

CASES = ("top-nack", "bottom-nack", "frozen-top", "idle-head-missing", "healthy")
CHECKOUT = MODULAR / "workcell/reader_checkout"
ELECTRICAL = MODULAR / "generated/post-mount/electrical-build"


def package(runtime, results, before, before_runtime, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temporary:
        work = Path(temporary).resolve()
        root = work / "reader-checkout"
        tested = root / "six-axis-runtime"
        stage(tested)
        supplied = (runtime / "SHA256SUMS.txt").read_bytes()
        if supplied != (tested / "SHA256SUMS.txt").read_bytes():
            # Rebuild a previous qualification from the exact already published sources.
            archived = MODULAR / "generated/post-mount/review/TriAct-reader-checkout.zip"
            unpack_qualified_bundle(archived, work / "published", prefix="reader-checkout/")
            qualified = work / "published/reader-checkout/six-axis-runtime"
            if supplied != (qualified / "SHA256SUMS.txt").read_bytes():
                raise ValueError("Supplied runtime differs from both staged and qualified sources")
            shutil.rmtree(tested)
            shutil.copytree(qualified, tested)
        source_digest = sha256(supplied).hexdigest()
        for line in (tested / "SHA256SUMS.txt").read_text().splitlines():
            digest, path = line.split("  ", 1)
            if sha256((runtime / path).read_bytes()).hexdigest() != digest:
                raise ValueError(f"Tested runtime changed: {path}")
        dest = root / "six-axis-runtime-results"
        dest.mkdir()
        summary = []
        for case in CASES:
            capture = results / case
            review = (
                "runtime-review.json" if case == "healthy" else "reader-review.json"
            )
            evidence = json.loads((capture / review).read_bytes())
            script = "run.py" if case == "healthy" else "reader_faults.py"
            proc = subprocess.run(
                [sys.executable, str(tested / script), "verify", str(capture)],
                check=True,
                capture_output=True,
                text=True,
                env=offline_environment(),
            )
            verified = json.loads(proc.stdout)
            if case == "healthy":
                assert verified["benchmark_pass"] and evidence["benchmark_pass"]
                assert verified["system"] == verified["agent"] == "verified"
            else:
                assert all(evidence[k] == v for k, v in verified.items())
                assert (
                    verified["case"] == case
                    and verified["agent"] == verified["system"] == "hold"
                )
            assert evidence["installed_model"]["digest"]
            observed = json.loads((capture / "mission.json").read_bytes())
            assert evidence["installed_model"]["name"] == observed["model"]
            for decision in observed["decisions"]:
                encoded = json.dumps(
                    decision["reply"], sort_keys=True, separators=(",", ":")
                ).encode()
                assert decision["result_id"] == sha256(encoded).hexdigest()
            if case != "healthy":
                moves = observed["moves"]
                assert (
                    len({m["id"] for m in moves})
                    == len({m["lease"] for m in moves})
                    == len(moves)
                )
            assert (
                verified["mission_sha256"]
                == sha256((capture / "mission.json").read_bytes()).hexdigest()
            )
            summary.append(dict(verified, installed_model=evidence["installed_model"]))
            folder = dest / case
            folder.mkdir()
            for name in [
                "mission.json",
                review,
                *(["bridge-fault.json"] if case != "healthy" else []),
            ]:
                shutil.copyfile(capture / name, folder / name)
            for photo in capture.glob("*.png"):
                shutil.copyfile(photo, folder / photo.name)
        if len({row["installed_model"]["digest"] for row in summary}) != 1:
            raise ValueError("Cases used different model weights")
        old = json.loads((before / "mission.json").read_bytes())
        fault = json.loads((before / "bridge-fault.json").read_bytes())
        reference = json.loads(
            (
                MODULAR
                / "generated/post-mount/runtime-qualification/qualification.json"
            ).read_bytes()
        )
        baseline_index = (before_runtime / "SHA256SUMS.txt").read_bytes()
        if sha256(baseline_index).hexdigest() != reference["runtime_sha256_manifest"]:
            raise ValueError(
                "Prior runtime differs from the archived six-case campaign"
            )
        for line in baseline_index.decode().splitlines():
            digest, name = line.split("  ", 1)
            if sha256((before_runtime / name).read_bytes()).hexdigest() != digest:
                raise ValueError(f"Changed prior runtime file: {name}")
        assert old["disposition"] == "interrupted" and "agent_disposition" not in old
        assert (
            fault["case"] == "top-nack"
            and fault["reply"]["error"]["code"] == "sensor-io"
        )
        assert (
            old["moves"][-1]["label"] == "turn"
            and old["moves"][-1]["state"] == "completed"
        )
        assert (
            len(old["moves"]) == summary[0]["leased_moves"]
            and old["model"] == summary[0]["model"]
        )
        prior = dest / "previous-top-nack"
        prior.mkdir()
        for item in [
            before / "mission.json",
            before / "bridge-fault.json",
            *before.glob("*.png"),
        ]:
            shutil.copyfile(item, prior / item.name)
        before_summary = dict(
            disposition=old["disposition"],
            leased_moves=len(old["moves"]),
            mission_sha256=sha256((before / "mission.json").read_bytes()).hexdigest(),
            runtime_sha256_manifest=reference["runtime_sha256_manifest"],
        )
        controls = []
        for modification in ("stale-reply", "lost-image", "false-verification"):
            capture = work / modification
            shutil.copytree(dest / "top-nack", capture)
            if modification == "lost-image":
                sorted(capture.glob("*.png"))[0].write_bytes(b"")
            else:
                file = capture / (
                    "bridge-fault.json"
                    if modification == "stale-reply"
                    else "mission.json"
                )
                data = json.loads(file.read_bytes())
                if modification == "stale-reply":
                    data["reply"]["challenge"] = data["previous_challenge"]
                else:
                    data["disposition"] = "verified"
                file.write_text(json.dumps(data))
            rejected = subprocess.run(
                [
                    sys.executable,
                    str(tested / "reader_faults.py"),
                    "verify",
                    str(capture),
                ],
                capture_output=True,
                text=True,
                env=offline_environment(),
            )
            if rejected.returncode == 0 or "AssertionError" not in rejected.stderr:
                raise ValueError(
                    f"Offline verifier failed negative control: {modification}"
                )
            controls.append(modification)
        (dest / "qualification.json").write_text(
            json.dumps(
                dict(
                    runtime_sha256_manifest=source_digest,
                    cases=summary,
                    rejected_controls=controls,
                    prior_top_nack=before_summary,
                ),
                indent=2,
            )
            + "\n"
        )
        e = root / "electrical"
        for name in [
            "reader-first-article.csv",
            *(
                f"reader-firmware/{n}"
                for n in (
                    "bridge.c",
                    "CMakeLists.txt",
                    "bridge.h",
                    "pico.c",
                    "rotor-bridge-rp2040.uf2",
                    "rotor-bridge-rp2040.bin",
                )
            ),
            *(f"{b}/{b}.d356" for b in ("reader-panel", "rotor-head", "rotor-bridge")),
        ]:
            target = e / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ELECTRICAL / name, target)
        folder = root / "board-test"
        folder.mkdir()
        for name in [
            "board_check.py",
            "fixture_hal.c",
            "fixture_hal.h",
            "rebuild_pico.py",
        ]:
            shutil.copyfile(CHECKOUT / name, folder / name)
        subprocess.run(
            [
                sys.executable,
                str(folder / "board_check.py"),
                str(e),
                str(dest / "board-result.json"),
            ],
            check=True,
        )
        shutil.copyfile(CHECKOUT / "README.md", root / "README.md")
        subprocess.run(
            [
                sys.executable,
                str(folder / "rebuild_pico.py"),
                str(e / "reader-firmware"),
                str(dest / "firmware-rebuild.json"),
            ],
            check=True,
        )
        zpath = work / "release.zip"
        with ZipFile(zpath, "w", ZIP_DEFLATED) as z:
            hashes = []
            for file in sorted(p for p in root.rglob("*") if p.is_file()):
                name = file.relative_to(work).as_posix()
                data = file.read_bytes()
                z.writestr(name, data)
                hashes.append(sha256(data).hexdigest() + "  " + name + "\n")
            z.writestr("reader-checkout/SHA256SUMS.txt", "".join(hashes))
        unpack_qualified_bundle(zpath, work / "readback", prefix="reader-checkout/")
        zpath.replace(out)
        print(f"Verified {len(summary)} captures and {len(hashes)} files")


def offline_environment():
    import os

    return dict(os.environ, PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("runtime", "captures", "previous_top_nack", "previous_runtime", "zip"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    package(
        a.runtime.resolve(),
        a.captures.resolve(),
        a.previous_top_nack.resolve(),
        a.previous_runtime.resolve(),
        a.zip.resolve(),
    )
