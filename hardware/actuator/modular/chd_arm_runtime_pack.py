"""Stage the executable CHD-25 workcell using the repository's original import and data paths."""

from pathlib import Path
import argparse
import shutil
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

MODULAR = Path(__file__).resolve().parent
ROOT = MODULAR.parents[2]
SUITE = MODULAR / "workcell/six_axis_runtime"


def stage(destination):
    destination.mkdir(parents=True, exist_ok=False)
    assets = {ROOT / line for line in (SUITE / "assets.txt").read_text().splitlines()}
    for directory in ("sdk/python/src/bhms", "simlab/src/simlab"):
        assets.update(
            p
            for p in (ROOT / directory).rglob("*")
            if p.is_file() and p.suffix in (".py", ".json", ".xml", ".tmpl")
        )
    files = {p.relative_to(ROOT): p for p in assets}
    files.update(
        {
            Path("run.py"): SUITE / "run.py",
            Path("reader_faults.py"): SUITE / "reader_faults.py",
            Path("README.md"): SUITE / "README.md",
            Path("requirements.txt"): MODULAR
            / "workcell/microscope_acceptance/requirements.txt",
        }
    )
    hashes = []
    for name, src in sorted(files.items()):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        hashes.append(
            sha256(target.read_bytes()).hexdigest() + "  " + name.as_posix() + "\n"
        )
    (destination / "SHA256SUMS.txt").write_text("".join(hashes))


def archive(destination):
    results = MODULAR / "generated/post-mount/runtime-qualification"
    if not (results / "qualification.json").is_file():
        raise FileNotFoundError(results / "qualification.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as scratch:
        scratch = Path(scratch)
        runtime = scratch / "six-axis-runtime"
        stage(runtime)
        expected = json.loads((results / "qualification.json").read_bytes())["runtime_sha256_manifest"]
        if sha256((runtime / "SHA256SUMS.txt").read_bytes()).hexdigest() != expected:
            raise ValueError("Current sources differ from the captured six-case qualification. Use the archived simulator for this campaign.")
        bundle = scratch / "bundle.zip"
        hashes = {}
        with ZipFile(bundle, "w", ZIP_DEFLATED) as zipped:
            for name, root in (
                ("six-axis-runtime", runtime),
                ("six-axis-runtime-results", results),
            ):
                for path in sorted(root.rglob("*")):
                    if path.is_file():
                        member = name + "/" + path.relative_to(root).as_posix()
                        data = path.read_bytes()
                        hashes[member] = sha256(data).hexdigest()
                        zipped.writestr(member, data)
            zipped.writestr("SHA256SUMS.txt", "".join(
                f"{digest}  {name}\n" for name, digest in sorted(hashes.items())
            ))
        with ZipFile(bundle) as zipped:
            if any(sha256(zipped.read(name)).hexdigest() != digest
                   for name, digest in hashes.items()):
                raise ValueError("Runtime archive readback mismatch")
        bundle.replace(destination)


def unpack_qualified_bundle(bundle, destination, *, prefix=""):
    """Install the exact captured simulator and results and check the nested source manifest."""
    with ZipFile(bundle) as z:
        index = prefix + "SHA256SUMS.txt"
        members = set(z.namelist())
        if len(members) != len(z.namelist()):
            raise ValueError(f"Duplicate release member in {bundle}")
        hashes = {
            key: digest for digest, key in
            (line.split("  ", 1) for line in z.read(index).decode().splitlines())
        }
        if set(hashes) != members - {index}:
            raise ValueError(f"Incomplete release manifest in {bundle}")
        root = prefix + "six-axis-runtime/"
        runtime_index = root + "SHA256SUMS.txt"
        result = json.loads(z.read(prefix + "six-axis-runtime-results/qualification.json"))
        if hashes[runtime_index] != result["runtime_sha256_manifest"]:
            raise ValueError(f"Runtime and capture differ in {bundle}")
        runtime_names = {n for n in members if n.startswith(root)} - {runtime_index}
        source_hashes = {
            root + key: digest for digest, key in
            (line.split("  ", 1) for line in z.read(runtime_index).decode().splitlines())
        }
        if source_hashes != {n: hashes[n] for n in runtime_names}:
            raise ValueError(f"Runtime content and manifest differ in {bundle}")
        for name, digest in hashes.items():
            path = Path(name)
            if not name.startswith(prefix) or path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Unexpected release path {name}")
            if not prefix and path.parts[0] not in ("six-axis-runtime", "six-axis-runtime-results"):
                raise ValueError(f"Unexpected historical simulator member {name}")
            data = z.read(name)
            if sha256(data).hexdigest() != digest:
                raise ValueError(f"Digest mismatch for {name}")
            out = destination / path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
        if prefix:
            (destination / index).write_bytes(z.read(index))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--archive", action="store_true",
                        help="package the runtime and saved qualification campaign in a ZIP")
    args = parser.parse_args()
    if args.archive:
        archive(args.destination)
    else:
        stage(args.destination)
