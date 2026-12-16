"""Fetch only the pinned files used by this target; an already verified cache works offline."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sys
import urllib.request

dest = Path(sys.argv[1])
dest.mkdir(parents=True, exist_ok=True)
sources = json.loads(Path(__file__).with_name("sources.json").read_text())


def fetch(item):
    name, (path, digest) = item
    file = dest / name
    if file.exists() and hashlib.sha256(file.read_bytes()).hexdigest() == digest:
        return
    last = None
    for _ in range(3):
        try:
            with urllib.request.urlopen(
                "https://raw.githubusercontent.com/" + path, timeout=25
            ) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Content hash mismatch for {name}")
            file.write_bytes(data)
            return
        except OSError as exc:
            last = exc
    raise RuntimeError(f"Unable to retrieve {name}") from last


with ThreadPoolExecutor(max_workers=4) as pool:
    list(pool.map(fetch, sources.items()))
