"""Reviewed, revision-pinned models for local BHMS vision. No client-supplied repositories or code."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import BinaryIO

CATALOG = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
DINO = "grounding-dino-tiny"
SAM = "sam2.1-hiera-tiny"
SAM_SMALL = "sam2.1-hiera-small"
PICKUP_MODELS = {"pickup": SAM, "pickup_small": SAM_SMALL}
PIPELINES = {"detect": (DINO,), **{name: (DINO, key) for name, key in PICKUP_MODELS.items()}}
DEFAULT_LIMIT = 900_000_000


class ModelUnavailable(RuntimeError):
    """The requested local pipeline could not be prepared."""


def size_bytes(key: str) -> int:
    return sum(f["bytes"] for f in CATALOG[key]["files"].values())


def pipeline_digest(task: str) -> str:
    """Bind a selection to the ordered stages and every local artifact pin."""
    stages = [[key, CATALOG[key]] for key in PIPELINES[task]]
    raw = json.dumps([task, stages], sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def revisions(task: str) -> dict[str, str]:
    return {key: CATALOG[key]["revision"] for key in PIPELINES[task]}


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urllib.parse.urlsplit(newurl)
        host = dest.hostname or ""
        if (dest.scheme != "https" or dest.username is not None or dest.port not in (None, 443)
                or not (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co")))):
            raise ModelUnavailable("unexpected model redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str) -> BinaryIO:
    # No Hub credential, environment token, auth header or camera data travels with a request.
    return urllib.request.build_opener(_HttpsOnly()).open(url, timeout=30)


class ModelStore:
    """Materialize only the listed files into a private directory before local-only initialization."""

    def __init__(self, root: Path, *, downloads: bool = False, limit: int = DEFAULT_LIMIT,
                 hub_cache: Path | None = None):
        self.root = Path(root)
        self.limit = limit
        self.downloads = downloads
        if hub_cache is None:
            home = Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface"))
            hub_cache = Path(os.environ.get("HF_HUB_CACHE", home / "hub"))
        self.hub_cache = hub_cache

    @property
    def can_download(self) -> bool:
        disabled = {"1", "yes", "on", "true"}
        return self.downloads and not any(os.environ.get(v, "").lower() in disabled
                                          for v in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"))

    def _paths(self, key: str) -> tuple[Path, Path]:
        entry = CATALOG[key]
        local = self.root / f"{key}-{entry['revision']}"
        cached = self.hub_cache / ("models--" + entry["repo"].replace("/", "--")) / "snapshots" / entry["revision"]
        return local, cached

    def catalog(self) -> dict:
        entries = []
        for key, entry in CATALOG.items():
            path, cached = self._paths(key)
            entries.append({"id": key, "source": "https://huggingface.co/" + entry["repo"],
                            "revision": entry["revision"], "license": entry["license"], "bytes": size_bytes(key),
                            "downloadBytes": self._missing(key),
                            "snapshotPresent": path.is_dir(), "cached": all((cached / f).is_file() for f in entry["files"]),
                            "task": "text-conditioned boxes" if key == DINO else "box-conditioned masks"})
        return {"models": entries, "tasks": PIPELINES, "downloadsAllowed": self.can_download, "maxBytes": self.limit,
                "pipelineDigests": {task: pipeline_digest(task) for task in PIPELINES}}

    def _missing(self, key: str) -> int:
        """Estimate missing payload bytes. Snapshot integrity is checked separately at activation."""
        path, cache = self._paths(key)
        if path.is_dir():
            return 0
        return sum(info["bytes"] for name, info in CATALOG[key]["files"].items() if not (cache / name).is_file())

    def prepare(self, task: str, *, max_download_bytes: int | None = None) -> dict[str, Path]:
        if task not in PIPELINES:
            raise ModelUnavailable("unknown vision task")
        needed = sum(size_bytes(key) for key in PIPELINES[task])
        if needed > self.limit:
            raise ModelUnavailable(f"pipeline needs {needed} bytes, over configured limit")
        budget = needed if max_download_bytes is None else max_download_bytes
        if type(budget) is not int or budget < 0 or sum(self._missing(k) for k in PIPELINES[task]) > budget:
            raise ModelUnavailable("pipeline exceeds the requested download budget")

        def fetch(url: str, size: int) -> BinaryIO:
            nonlocal budget
            if size > budget:  # the cache may change between inspection and opening each file
                raise ModelUnavailable("model download budget exceeded after cache change")
            budget -= size
            return _download(url)

        return {key: self._ensure(key, fetch) for key in PIPELINES[task]}

    def _ensure(self, key: str, fetch) -> Path:
        dest, cache = self._paths(key)
        entry = CATALOG[key]
        files = entry["files"]
        if dest.exists() or dest.is_symlink():
            if (dest.is_symlink() or not dest.is_dir() or set(f.name for f in dest.iterdir()) != set(files)):
                raise ModelUnavailable(f"unexpected content in {key} snapshot")
            for name, expected in files.items():
                path = dest / name
                if path.is_symlink() or not path.is_file() or path.stat().st_size != expected["bytes"]:
                    raise ModelUnavailable(f"invalid file {key}/{name}")
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected["sha256"]:
                        raise ModelUnavailable(f"digest mismatch for {key}/{name}")
            return dest

        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if shutil.disk_usage(self.root).free < size_bytes(key) + 32 * 1024**2:
            raise ModelUnavailable(f"insufficient space to stage {key}")
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=self.root) as tmp:
            for name, expected in files.items():
                source = cache / name
                if source.is_file():
                    stream = source.open("rb")
                elif self.can_download:
                    try:
                        stream = fetch(f"https://huggingface.co/{entry['repo']}/resolve/{entry['revision']}/{name}",
                                       expected["bytes"])
                    except OSError:
                        raise ModelUnavailable(f"download failed for {key}/{name}") from None
                else:
                    raise ModelUnavailable(f"{key} is missing from the pinned cache and downloads are disabled")
                digest, count = hashlib.sha256(), 0
                with stream, (Path(tmp) / name).open("xb") as output:
                    while chunk := stream.read(min(1024**2, expected["bytes"] - count + 1)):
                        count += len(chunk)
                        if count > expected["bytes"]:
                            raise ModelUnavailable(f"excess bytes in {key}/{name}")
                        digest.update(chunk)
                        output.write(chunk)
                if count != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
                    raise ModelUnavailable(f"digest or size mismatch for {key}/{name}")
            try:
                Path(tmp).rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
                return self._ensure(key, fetch)  # another process published first, verify its snapshot
        return dest


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["list", *PIPELINES])
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--allow-download", action="store_true")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args()
    store = ModelStore(args.work_dir / "models", downloads=args.allow_download, limit=args.max_bytes)
    if args.task != "list":
        store.prepare(args.task)
    print(json.dumps(store.catalog(), indent=2))
