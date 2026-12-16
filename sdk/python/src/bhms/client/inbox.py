"""A single-consumer, crash-resumable inbox for BHMS device events (BHMS-EVT-010/020)."""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import secrets
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from bhms.client.client import Client
from bhms.protocol.errors import BhmsError
from bhms.protocol.types import Event, EventsFilter, to_wire


class EventGap(RuntimeError):
    """The server lost history after the saved cursor. Reconcile before establishing a new starting point."""


@dataclass(frozen=True)
class EventDelivery:
    """One recorded event. A redelivery means an earlier handler may have acted."""

    event: Event
    redelivered: bool
    _seed: str

    def operation_key(self, step: str) -> str:
        """Stable caller key for one named effect of this event. Use a different name per logical step."""
        if not isinstance(step, str) or not step.strip():
            raise ValueError("an effect needs a stable, nonempty step name")
        return "event-" + hashlib.sha256(json.dumps([self._seed, step]).encode()).hexdigest()


class EventInbox:
    """Consume one device's events in order using a private local SQLite file.

    Use one file per consumer and filter. Initialize once, then call consume on each
    connection. Handle one event at a time. Returning normally commits its cursor.
    On interruption the handler may run again with the same event and keys. For
    non-repeatable effects pair the keys with an OperationJournal and reconcile
    unknown outcomes. Cursor persistence alone cannot make external work atomic.
    """

    def __init__(self, path: str | Path, *, consumer: str, device_id: str, types: list[str]):
        if not isinstance(consumer, str) or not consumer.strip() or not types:
            raise ValueError("an inbox needs a consumer name and at least one event type")
        filt = EventsFilter(device_ids=[device_id], types=types)
        self.path = Path(path).absolute()
        self._uri = self.path.as_uri() + "?mode=rw"
        self._consumer = consumer
        self._device_id = device_id
        self._types = tuple(sorted(set(filt.types or [])))

    def _binding(self, client: Client) -> str:
        peer = client.server
        if not peer or not peer.capabilities.events or not peer.principal:
            raise BhmsError("UNSUPPORTED", "event inbox needs events and a discovered principal")
        if not {"read", "admin"}.intersection(peer.principal.scopes):
            raise BhmsError("UNAUTHORIZED", "event inbox needs read authority")
        return json.dumps([peer.server_info.name, peer.epoch, peer.principal.id, sorted(peer.principal.scopes),
                           self._consumer, self._device_id, self._types])

    def initialize(self, client: Client, *, after: str | None = None) -> None:
        """Create a new private inbox. Omit after to start with the oldest retained matching event."""
        bound = self._binding(client)
        if after is not None:
            EventsFilter(after=after)
        os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(self._uri, uri=True)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE position (binding TEXT PRIMARY KEY, revision TEXT NOT NULL, cursor TEXT, pending TEXT)")
            db.execute("INSERT INTO position VALUES (?,?,?,NULL)", (bound, secrets.token_hex(16), after))

    def _load(self, bound: str) -> tuple[str, str | None, str | None]:
        with closing(sqlite3.connect(self._uri, uri=True)) as db:
            [(binding, revision, cursor, pending)] = db.execute("SELECT * FROM position")
        if binding != bound:
            raise BhmsError("STALE", "event inbox belongs to another server, epoch, account, scope or filter")
        return revision, cursor, pending

    def _save(self, bound: str, revision: str, cursor: str | None, pending: str | None) -> str:
        # Compare-and-swap also fences a disk worker that finishes after cancellation.
        updated = secrets.token_hex(16)
        with closing(sqlite3.connect(self._uri, uri=True)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            result = db.execute("UPDATE position SET revision=?, cursor=?, pending=? WHERE binding=? AND revision=?",
                                (updated, cursor, pending, bound, revision))
            if result.rowcount != 1:
                raise BhmsError("STALE", "event inbox changed while processing")
        return updated

    async def consume(self, client: Client, handler: Callable[[EventDelivery], Awaitable[None]], *,
                      follow: bool = True, limit: int | None = None,
                      on_start: Callable[[], Awaitable[None]] | None = None) -> int:
        """Drain retained events and optionally listen for more. Return the number committed.

        Optional on_start runs once under the consumer lock after binding validation,
        before any pending or new delivery. Use it to check device-specific readiness.
        A handler exception or cancellation leaves the current event pending. An EventGap
        or a subscription failure stops delivery. Reopen the same inbox on reconnect.
        """
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("limit must be positive")
        with self.path.open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise BhmsError("BUSY", "another consumer owns this inbox") from None
            return await self._consume(client, handler, follow, limit, on_start)

    async def _consume(self, client: Client, handler: Callable[[EventDelivery], Awaitable[None]],
                       follow: bool, limit: int | None, on_start: Callable[[], Awaitable[None]] | None) -> int:
        await client.discover()
        bound = self._binding(client)
        revision, cursor, pending = await asyncio.to_thread(self._load, bound)
        count = 0

        def check() -> None:
            if self._binding(client) != bound:
                raise BhmsError("STALE", "event source or authority changed")

        async def save(after: str | None, body: str | None) -> None:
            nonlocal revision, cursor
            check()
            revision = await asyncio.to_thread(self._save, bound, revision, after, body)
            cursor = after

        async def deliver(event: Event, redelivered: bool = False) -> None:
            nonlocal count
            position = event.cursor  # the handler may mutate the model it receives
            if event.device_id != self._device_id or event.type not in self._types or position == cursor:
                raise BhmsError("STALE", "unexpected event or repeated cursor")
            # A token can be reassigned while the socket remains open. Check before
            # persisting a new delivery or revealing a pending one to a handler.
            await client.discover()
            check()
            if not redelivered:
                await save(cursor, json.dumps(to_wire(event), allow_nan=False))
                check()
            await handler(EventDelivery(event, redelivered, json.dumps([bound, position])))
            await client.discover()
            await save(position, None)
            count += 1

        if on_start is not None:
            await on_start()
            await client.discover()
            check()
        if pending is not None:
            await deliver(Event.model_validate_json(pending), True)
        while count != limit:
            check()
            page = await client.events_read(after=cursor, device_id=self._device_id, types=list(self._types))
            check()
            if page.gap:
                raise EventGap("events/read reported a gap after the inbox cursor")
            if not page.events:
                await client.discover()
                check()
                if page.cursor != cursor:
                    await save(page.cursor, None)
                break
            seen = {cursor}
            for event in page.events:
                if event.cursor in seen:
                    raise BhmsError("STALE", "repeated cursor in event page")
                seen.add(event.cursor)
            for event in page.events:
                await deliver(event)
                if count == limit:
                    return count
        if not follow or count == limit:
            return count

        requested = EventsFilter(after=cursor, device_ids=[self._device_id], types=list(self._types))
        async with await client.subscribe(events=requested) as subscription:
            check()
            ack = subscription.acknowledged
            if ack.events_gap:
                raise EventGap("subscription reported a gap after the inbox cursor")
            if ack.refused or ack.notifications.events != requested or ack.meta.subscription_id != subscription.id:
                raise BhmsError("UNSUPPORTED", "subscription did not acknowledge the requested event filter")
            async for note in subscription:
                if note.method != "notifications/event" or note.params.meta.subscription_id != subscription.id:
                    raise BhmsError("STALE", "unexpected message on event subscription")
                await deliver(note.params.event)
                if count == limit:
                    return count
            reason = subscription.end_reason
            code = {"unauthorized": "UNAUTHORIZED", "overflow": "BUSY"}.get(reason, "DEVICE_UNAVAILABLE")
            raise BhmsError(code, f"event subscription ended ({reason})")
