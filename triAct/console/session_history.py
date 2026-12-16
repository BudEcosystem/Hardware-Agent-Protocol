"""Durable, read-only recovery of per-run command arguments, progress and terminal receipts."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import re
import sqlite3

KEY = re.compile(r"[A-Za-z0-9_-]{1,96}")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def encode(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


class CommandJournal:
    def __init__(self, directory):
        self.path = directory / "command-history.sqlite3"

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            yield db

    def prepare(self):
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS commands(
                ordinal INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, args TEXT NOT NULL,
                state TEXT NOT NULL, accepted TEXT NOT NULL, dispatched TEXT, settled TEXT,
                result TEXT, error TEXT)""")

    def accept(self, key, args):
        with self.transaction() as db:
            db.execute(
                "INSERT INTO commands(key,args,state,accepted) VALUES(?,?,'queued',?)",
                (key, encode(args), now()),
            )

    def dispatched(self, key):
        with self.transaction() as db:
            changed = db.execute(
                "UPDATE commands SET state='dispatched', dispatched=? WHERE key=? AND state='queued'",
                (now(), key),
            ).rowcount
            if changed != 1:
                raise RuntimeError("Command never acquired its dispatch record.")

    def settle(self, key, state, *, result=None, error=None):
        with self.transaction() as db:
            changed = db.execute(
                "UPDATE commands SET state=?, settled=?, result=?, error=? "
                "WHERE key=? AND state='dispatched'",
                (
                    state,
                    now(),
                    encode(result) if result is not None else None,
                    error,
                    key,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("Command has no unique unsettled dispatch.")

    def inspect(self, *, active, key=None, after=0, limit=20):
        if key is not None and (not isinstance(key, str) or not KEY.fullmatch(key)):
            raise ValueError("Use the stable command key for this run.")
        if (
            type(after) is not int
            or not 0 <= after <= 2**63 - 1
            or type(limit) is not int
            or not 1 <= limit <= 100
        ):
            raise ValueError(
                "Choose an integer history cursor ≥0 and a limit from 1 to 100."
            )
        packet = {"journal_available": self.path.is_file(), "session_open": active}
        if not packet["journal_available"]:
            return (
                {**packet, "command": None}
                if key is not None
                else {**packet, "commands": [], "next_after": after, "more": False}
            )
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            columns = "ordinal,key,args,state,accepted,dispatched,settled,error"
            if key is not None:
                row = db.execute(
                    f"SELECT {columns},result FROM commands WHERE key=?", (key,)
                ).fetchone()
                return {**packet, "command": self._record(row, active) if row else None}
            rows = db.execute(
                f"SELECT {columns} FROM commands WHERE ordinal>? ORDER BY ordinal LIMIT ?",
                (after, limit + 1),
            ).fetchall()
            items = [self._record(row, active) for row in rows[:limit]]
            return {
                **packet,
                "commands": items,
                "next_after": items[-1]["ordinal"] if items else after,
                "more": len(rows) > limit,
            }

    @staticmethod
    def _record(row, active):
        info = dict(row)
        info["arguments"] = json.loads(info.pop("args"))
        if "result" in info:
            stored = info.pop("result")
            if stored is not None:
                info["receipt"] = json.loads(stored)
        if not active:
            if info["state"] == "queued":
                info["state"] = "never_dispatched"
            elif info["state"] == "dispatched":
                info["state"] = "outcome_unknown"
        return info
