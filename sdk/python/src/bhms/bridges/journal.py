"""Durable operation keys for an agent host. No stored arguments, tokens, results or model text."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bhms.client import Client
from bhms.protocol.errors import BhmsError
from bhms.protocol.lookup import LOOKUP_EXTENSION, identity_for
from bhms.runtime.operations import intent_digest


def _peer(client: Client) -> tuple[str, str, str]:
    server = client.server
    pin = identity_for(server, "actions/invoke")
    if (not server or not pin or not server.capabilities.operations.durable
            or server.capabilities.operations.key_retention_s < 86400
            or (server.capabilities.extensions or {})[LOOKUP_EXTENSION].get("lookup") is not True):
        raise BhmsError("UNSUPPORTED", "operation journaling needs durable keys, identity binding and read-only lookup")
    return pin["serverName"], pin["epoch"], pin["principalId"]


def _uncertain(message: str) -> BhmsError:
    return BhmsError("STALE", message, field="operation_key", may_have_acted=True, retry="after-reconcile",
                     hint="Inspect the original account, server journal and device before issuing another command.")


@dataclass(frozen=True)
class _Receipt:
    key: str
    digest: str
    issued_ns: int
    retention_s: int
    first: bool

    def check_time(self, client: Client) -> None:
        assert client.server is not None
        window = min(self.retention_s, client.server.capabilities.operations.key_retention_s)
        if not 0 <= time.time_ns() - self.issued_ns < window * 1_000_000_000:
            raise _uncertain("the original key retention window cannot be established")

    def verify(self, op: Any) -> None:
        if op.operation_key != self.key or op.request_digest != self.digest or op.key_origin != "client":
            raise _uncertain("the operation does not match the saved intent")


class OperationJournal:
    """Agent-side record of operation keys for one authenticated server, epoch and principal.

    Call ``OperationJournal.create(path, client)`` once on commissioning. Open the same
    file with ``OperationJournal(path)`` after restart. A missing file cannot be reopened.
    Use a private local directory. The file retains keys and request digests indefinitely.
    """

    def __init__(self, path: str | Path) -> None:
        self._uri = Path(path).resolve().as_uri() + "?mode=rw"
        with closing(self._connect()) as db:
            self._identity = self._binding(db)

    @classmethod
    def create(cls, path: str | Path, client: Client) -> OperationJournal:
        """Create a new journal exclusively, bound to the connected peer."""
        peer = _peer(client)
        path = Path(path).absolute()
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE binding(server TEXT, epoch TEXT, principal TEXT)")
            db.execute("INSERT INTO binding VALUES(?,?,?)", peer)
            db.execute("CREATE TABLE intents(key TEXT PRIMARY KEY, digest TEXT NOT NULL, "
                       "issued_ns INTEGER NOT NULL, retention_s INTEGER NOT NULL)")
        return cls(path)

    def keys(self) -> list[str]:
        """Return saved operation keys in reservation order, including uncertain or refused attempts."""
        with closing(self._connect()) as db:
            self._check_binding(db)
            return [row[0] for row in db.execute("SELECT key FROM intents ORDER BY rowid")]

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._uri, uri=True, timeout=2)

    @staticmethod
    def _binding(db: sqlite3.Connection) -> tuple[str, str, str]:
        [row] = db.execute("SELECT server, epoch, principal FROM binding")
        return row

    def _check_binding(self, db: sqlite3.Connection) -> None:
        if self._binding(db) != self._identity:
            raise _uncertain("the agent journal changed")

    def _check(self, client: Client, receipt: _Receipt | None = None) -> None:
        try:
            current = _peer(client)
        except BhmsError:
            raise _uncertain("cannot verify the original journal identity and recovery capabilities") from None
        if current != self._identity:
            raise _uncertain("the server, epoch or principal differs from the original agent journal")
        if receipt:
            receipt.check_time(client)

    def _reserve(self, key: str, expected: str | None, retention: int) -> _Receipt:
        # Serialize competing hosts before either can send. An interrupted first sender leaves
        # an uncertain reservation. A second sender can only look it up, even on a lookup miss.
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            self._check_binding(db)
            row = db.execute("SELECT digest, issued_ns, retention_s FROM intents WHERE key=?", (key,)).fetchone()
            if row is not None:
                if expected is not None and row[0] != expected:
                    raise BhmsError("KEY_CONFLICT", "the local key belongs to another intent", field="operation_key",
                                    retry="never", hint="Inspect the original operation using bhms_operation.")
                return _Receipt(key, *row, first=False)
            if expected is None:
                raise _uncertain("the agent journal has no record for this key")
            issued = time.time_ns()
            db.execute("INSERT INTO intents VALUES(?,?,?,?)", (key, expected, issued, retention))
            return _Receipt(key, expected, issued, retention, first=True)

    async def _prepare(self, client: Client, key: str, method: str | None = None, **params: Any) -> _Receipt:
        self._check(client)
        assert client.server is not None
        expected = intent_digest(method, params) if method else None
        try:
            receipt = await asyncio.to_thread(self._reserve, key, expected, client.server.capabilities.operations.key_retention_s)
        except (sqlite3.Error, ValueError):
            raise _uncertain("could not verify the agent journal") from None
        self._check(client, receipt)
        return receipt
