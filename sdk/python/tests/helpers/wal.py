"""Fault injection for SQLite dispatch-mode barriers."""
import asyncio
import os
import threading


class Pause:
    """Gate just one WAL sync. A watchdog prevents a regression from hanging the test process."""

    def __init__(self, monkeypatch, store, nth=1):
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.finished = threading.Event()
        fd = store._wal()
        real = os.fdatasync

        def pause(file):
            nonlocal nth
            if file == fd:
                nth -= 1
                if nth == 0:
                    self.entered.set()
                    self.resume.wait(5)
                    self.finished.set()
            real(file)

        monkeypatch.setattr(os, "fdatasync", pause)

    async def wait(self):
        assert await asyncio.to_thread(self.entered.wait, 3)
        assert not self.finished.is_set(), "the WAL sync blocked the event loop"
