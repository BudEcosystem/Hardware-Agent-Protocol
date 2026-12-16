"""Keep original sensor acquisitions together with their metrology and request identity."""

import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from zipfile import ZIP_DEFLATED, ZipFile


UNITS = {"beam_path": "mm", "iris_pct": "deg"}


class Reader:
    def __init__(self, acquisition, directory):
        self.acquisition = acquisition
        self.uid = acquisition.uid
        self.source = acquisition.source
        if self.source not in ("hardware", "fixture"):
            raise ValueError("Unidentified distal acquisition source.")
        self.epoch = secrets.token_hex(16)
        self.sequence = 0
        self.host_boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.directory = Path(directory)
        self.directory.mkdir(exist_ok=True, parents=True)
        self.lock = threading.Lock()
        with closing(self.challenge_db()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS challenges (nonce TEXT PRIMARY KEY)")

    def challenge_db(self):
        return sqlite3.connect(self.directory / "challenges.sqlite3")

    def measure(self, control, challenge):
        if control not in UNITS or not re.fullmatch("[a-f0-9]{32}", challenge):
            raise ValueError(
                "Select a fitted control and issue a fresh 128-bit challenge."
            )
        with self.lock:
            try:
                with closing(self.challenge_db()) as db, db:
                    db.execute("INSERT INTO challenges VALUES (?)", (challenge,))
            except sqlite3.IntegrityError as exc:
                raise ValueError("Distal challenge already used.") from exc
            started = time.monotonic_ns()
            captured = self.acquisition.sample(control, started)
            finished = time.monotonic_ns()
            position, error = captured["position"], captured["uncertainty"]
            if not math.isfinite(position) or not math.isfinite(error) or error <= 0:
                raise ValueError(
                    "The distal reading has no finite position and error bound."
                )
            self.sequence += 1
            result = dict(
                control=control,
                unit=UNITS[control],
                position=position,
                uncertainty=error,
                reader_uid=self.uid,
                mount_id=self.acquisition.mount_id(control),
                calibration_id=self.acquisition.calibration_id,
                source=self.source,
                service_epoch=self.epoch,
                sequence=self.sequence,
                challenge=challenge,
                host_boot_id=self.host_boot,
                started_monotonic_ns=started,
                finished_monotonic_ns=finished,
            )
            archive = io.BytesIO()
            with ZipFile(archive, "w", compression=ZIP_DEFLATED) as output:
                output.writestr(
                    "measurement.json",
                    json.dumps(
                        {**result, "acquisition": captured["details"]},
                        allow_nan=False,
                        indent=2,
                    ),
                )
                for name, data in captured["originals"].items():
                    if not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name in (
                        ".",
                        "..",
                    ):
                        raise ValueError("Invalid source sample archive member.")
                    output.writestr("originals/" + name, data)
            if not captured["originals"]:
                raise ValueError(
                    "A distal measurement requires original sensor evidence."
                )
            payload = archive.getvalue()
            digest = hashlib.sha256(payload).hexdigest()
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as tmp:
                try:
                    tmp.write(payload)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, self.directory / (digest + ".zip"))
                    parent = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(parent)
                    finally:
                        os.close(parent)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            return {**result, "sample_sha256": digest}
