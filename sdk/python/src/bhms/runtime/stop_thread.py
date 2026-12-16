"""Out-of-band hardware emergency stop watchdog thread (immune to asyncio event loop starvation)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger("bhms.estop")


class StopWatchdogThread:
    """Dedicated daemon OS thread that invokes synchronous E-stop callbacks out-of-band via an OS pipe."""

    def __init__(self, handler: Callable[[str], Any] | None = None) -> None:
        self._r_fd, self._w_fd = os.pipe()
        os.set_blocking(self._r_fd, False)
        os.set_blocking(self._w_fd, False)
        self._stop_r, self._stop_w = os.pipe()
        os.set_blocking(self._stop_r, False)
        os.set_blocking(self._stop_w, False)
        self._handlers: list[Callable[[str], Any]] = [handler] if handler is not None else []
        self._lock = threading.Lock()
        self._closed = False
        self.stop_count = 0
        self.last_reason: str | None = None
        self.fired = threading.Event()
        self._thread = threading.Thread(target=self._run, name="bhms-estop-watchdog", daemon=True)
        self._thread.start()

    def register(self, handler: Callable[[str], Any]) -> None:
        with self._lock:
            self._handlers.append(handler)

    def watch_gpio_estop(self, gpio_chip: Any, pin: int, *, active_level: int = 0,
                         reason: str = "hardware-gpio-estop") -> None:
        """Bind a hardware GPIO E-stop pin directly to this out-of-band watchdog thread."""
        def _on_edge(_pin: int, level: int) -> None:
            if level == active_level:
                self.trigger(reason)

        gpio_chip.watch_edge(pin, _on_edge)

    def trigger(self, reason: str = "estop") -> None:
        """Signal the out-of-band watchdog thread without acquiring the asyncio loop lock."""
        payload = json.dumps({"reason": reason}).encode("utf-8") + b"\n"
        with self._lock:
            if self._closed:
                return
            try:
                os.write(self._w_fd, payload)
            except OSError as exc:
                log.warning("estop watchdog trigger pipe write failed: %s", exc)

    def _run(self) -> None:
        buf = b""
        while True:
            try:
                readable, _, _ = select.select([self._r_fd, self._stop_r], [], [])
            except (OSError, ValueError):
                break
            if self._stop_r in readable:
                break
            if self._r_fd in readable:
                with contextlib.suppress(BlockingIOError, OSError):
                    chunk = os.read(self._r_fd, 4096)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        reason = "estop"
                        if line:
                            with contextlib.suppress(Exception):
                                reason = json.loads(line.decode("utf-8")).get("reason") or "estop"
                        self._invoke_all(reason)

    def _invoke_all(self, reason: str) -> None:
        with self._lock:
            handlers = list(self._handlers)
            self.stop_count += 1
            self.last_reason = reason
            self.fired.set()
        for fn in handlers:
            try:
                fn(reason)
            except Exception:
                log.exception("estop watchdog handler %r failed", fn)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            with contextlib.suppress(OSError):
                os.write(self._stop_w, b"x")
        self._thread.join(timeout=2.0)
        with self._lock:
            for fd in (self._r_fd, self._w_fd, self._stop_r, self._stop_w):
                with contextlib.suppress(OSError):
                    os.close(fd)


__all__ = ["StopWatchdogThread"]
