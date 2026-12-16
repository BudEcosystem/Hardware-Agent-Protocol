"""Passive by-id matching and admission of operator-owned, point-to-point Compact lines.

A by-id name locates a line. HELLO checks the layout. Neither authenticates a board.
Only the local operator can install a profile or select the directory of trusted links.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bhms.protocol import types
from bhms.protocol.errors import BhmsError
from bhms.transport import compact as cp
from bhms.transport.base import Transport

# Never turn an advertisement or RPC parameter into a path or an open_stream URL.
_BY_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:+-]{0,254}")
_SERIAL = re.compile(r"/dev/(?:tty(?:USB|ACM|S|AMA|XRUSB|AP)\d+|pts/\d+)")


def usb_id(name: str) -> str:
    return "usb-" + hashlib.sha256(os.fsencode(name)).hexdigest()[:28]


@dataclass(frozen=True)
class CompactProfile:
    """An immutable snapshot of a locally installed description, never fetched from the device."""

    by_id: str
    baud: int
    description: str
    digest: str
    device_id: str
    require_session_tag: bool = False

    def matches(self, name: str) -> bool:
        if not _BY_ID.fullmatch(name):
            return False
        return name.startswith(self.by_id[:-1]) if self.by_id.endswith("*") else name == self.by_id

    @classmethod
    def load(cls, entries: Any, base: Path) -> tuple[CompactProfile, ...]:
        if not isinstance(entries, list):
            raise ValueError("expected an array of tables")
        if not entries:
            return ()
        try:
            import termios
        except ImportError:
            raise ValueError("local Compact discovery requires serial terminal support") from None
        profiles: list[CompactProfile] = []
        for item in entries:
            if not isinstance(item, dict) or set(item) - {"by_id", "baud", "sidecar", "require_session_tag"}:
                raise ValueError("expected by_id, sidecar and optional baud or require_session_tag")
            required = item.get("require_session_tag", False)
            if not isinstance(required, bool):
                raise ValueError("require_session_tag must be a boolean")
            pattern, baud, path = item.get("by_id"), item.get("baud", 115200), item.get("sidecar")
            if not isinstance(pattern, str) or not _BY_ID.fullmatch(pattern.removesuffix("*")):
                raise ValueError("by_id must be a basename or a prefix with one trailing *")
            if type(baud) is not int or baud <= 0 or not hasattr(termios, f"B{baud}"):
                raise ValueError("unsupported serial baud rate")
            if not isinstance(path, str) or not path:
                raise ValueError("sidecar must be a local file")
            raw = json.loads((base / Path(path).expanduser()).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("invalid sidecar")
            digest = cp.description_digest(raw)
            if raw.get("digest", digest) != digest:
                raise ValueError("incorrect sidecar digest")
            desc = types.DeviceDescription.model_validate({**raw, "digest": digest})
            problems = cp.layout_problems(raw)
            if problems:
                raise ValueError(f"sidecar layout: {problems[0]}")
            cp.layouts_from_description(raw)
            profile = cls(pattern, baud, json.dumps(raw), digest, desc.device_id, required)
            if any(p.matches(pattern.removesuffix("*")) or profile.matches(p.by_id.removesuffix("*")) for p in profiles):
                raise ValueError("overlapping by_id profiles")
            profiles.append(profile)
        return tuple(profiles)


@dataclass(frozen=True)
class SerialSnapshot:
    target: str
    link: tuple[int, int, int]
    device: tuple[int, int, int]

    @classmethod
    def read(cls, path: Path) -> SerialSnapshot | None:
        try:
            link = path.lstat()
            if stat.S_ISLNK(link.st_mode):
                target = path.resolve(strict=True)
                if _SERIAL.fullmatch(str(target)):
                    dev = target.stat()
                    if stat.S_ISCHR(dev.st_mode):
                        return cls(str(target), (link.st_dev, link.st_ino, link.st_ctime_ns),
                                   (dev.st_dev, dev.st_ino, dev.st_rdev))
        except (OSError, RuntimeError):
            pass  # concurrent unplug, dangling link or symlink loop
        return None


@dataclass(frozen=True)
class SerialBinding:
    path: Path
    profile: CompactProfile

    @property
    def fingerprint(self) -> str:
        fields = [str(self.path), self.profile.baud, self.profile.digest]
        if self.profile.require_session_tag:
            fields.append("require_session_tag")  # preserve previous fingerprints for unchanged profiles
        return "local-usb:" + hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()

    def check(self, snapshot: SerialSnapshot | None) -> None:
        if snapshot is None or snapshot != SerialSnapshot.read(self.path):
            raise BhmsError("PRECONDITION_FAILED", "serial link changed or is missing, scan again", may_have_acted=False)


def open_verified_line(path: Path, snapshot: SerialSnapshot, baud: int) -> int:
    """Lock and configure a previously inspected line only after checking the actual descriptor."""
    def verify(fd: int) -> None:
        dev = os.fstat(fd)
        if (not os.isatty(fd) or (dev.st_dev, dev.st_ino, dev.st_rdev) != snapshot.device
                or SerialSnapshot.read(path) != snapshot):
            raise OSError("serial descriptor does not match the approved line")

    return cp._open_serial_fd(snapshot.target, baud, verify=verify)


class SerialConnector:
    """Wait for the board itself before presenting the in-process server to the gateway."""

    def __init__(self, binding: SerialBinding, name: str, state: Path | None,
                 pending: SerialSnapshot | None = None) -> None:
        from bhms.gateway.compact_bridge import CompactBridge

        self.binding, self.pending = binding, pending
        directory = state / "compact" / binding.fingerprint.removeprefix("local-usb:") if state is not None else None
        self.bridge = CompactBridge(name, str(binding.path), json.loads(binding.profile.description),
                                    baud=binding.profile.baud, state_dir=directory, opener=self._open, strict_hello=True,
                                    require_session_tag=binding.profile.require_session_tag)

    async def _open(self, port: str, baud: int) -> cp.ByteStream:
        # The first open must use the line seen during approval. After admission and on
        # restart the stable by-id link may legitimately point to a renumbered tty.
        snapshot = SerialSnapshot.read(self.binding.path)
        if snapshot is None or (self.pending is not None and self.pending != snapshot):
            raise OSError("approved serial line is absent or has changed")

        return cp.FdStream(open_verified_line(self.binding.path, snapshot, baud))

    def admit(self, descriptions: dict[str, Any]) -> None:
        self.binding.check(self.pending)
        if not self.bridge.ready or self.bridge.device_id not in descriptions:
            raise BhmsError("DEVICE_UNAVAILABLE", "Compact device unavailable during admission", may_have_acted=False)
        self.pending = None

    @property
    def observation_generation(self) -> int:
        return self.bridge.observation_generation

    async def __call__(self) -> Transport:
        await self.bridge.start()
        await self.bridge.wait_hello()
        return await self.bridge.connector()

    async def aclose(self) -> None:
        await self.bridge.close()
