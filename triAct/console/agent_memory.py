"""Persistent, evidence-linked observations for one registered microscope configuration."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


class AgentMemory:
    def __init__(self, directory, fingerprint):
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "agent-observations.sqlite3"
        self.fingerprint = fingerprint

    def record(self, run, key, topic, note, evidence):
        item = dict(
            run_id=run,
            command_key=key,
            topic=topic,
            note=note,
            evidence=evidence,
            recorded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS observations(
                id INTEGER PRIMARY KEY, scope TEXT NOT NULL, run TEXT NOT NULL, command TEXT NOT NULL,
                topic TEXT NOT NULL, entry TEXT NOT NULL, UNIQUE(scope, run, command))""")
            db.execute(
                "CREATE INDEX IF NOT EXISTS observations_topic ON observations(scope, topic, id)"
            )
            db.execute(
                "INSERT INTO observations(scope, run, command, topic, entry) VALUES(?,?,?,?,?)",
                (self.fingerprint, run, key, topic, json.dumps(item, allow_nan=False)),
            )
        return item

    def stage_registration(self, run, key):
        if self.path.exists():
            with closing(sqlite3.connect(self.path, timeout=5)) as db:
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'"
                ).fetchone()
                row = (
                    exists
                    and db.execute(
                        "SELECT entry FROM observations WHERE scope=? AND run=? AND command=? AND topic='stage.registration'",
                        (self.fingerprint, run, key),
                    ).fetchone()
                )
            if row:
                proof = json.loads(row[0])["evidence"][0]
                if proof.get("action") == "calibrate_stage" and "registration" in proof:
                    return proof["registration"]
        raise ValueError(
            "No measured stage registration with that instrument, run and command key."
        )

    def find(self, topic):
        if not self.path.exists():
            return []
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'"
            ).fetchone():
                return []
            if topic:
                rows = db.execute(
                    "SELECT entry FROM observations WHERE scope=? AND topic=? ORDER BY id DESC LIMIT 20",
                    (self.fingerprint, topic),
                )
            else:
                rows = db.execute(
                    "SELECT entry FROM observations WHERE scope=? ORDER BY id DESC LIMIT 20",
                    (self.fingerprint,),
                )
            return [json.loads(r[0]) for r in rows]
