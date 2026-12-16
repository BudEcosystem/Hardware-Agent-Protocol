"""Dedicated BLE HCI controller. The optional Bumble stack is loaded only when a local radio is requested."""
from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from bhms.gateway.ble import BleBinding, BleSettings

_T = TypeVar("_T")


async def _io(operation: Awaitable[_T]) -> _T:
    """Bumble cancels pending replies on disconnection. Preserve actual task cancellation."""
    try:
        return await operation
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is None or task.cancelling():
            raise
        raise ConnectionError("BLE peer disconnected during the exchange") from None


def _pairing_config(compare: Callable[[int, int], Awaitable[bool]] | None = None) -> Any:
    from bumble.pairing import PairingConfig, PairingDelegate

    class Operator(PairingDelegate):
        async def accept(self) -> bool:
            return False  # never initiate a new bond in response to the peer

        async def confirm(self, auto: bool = False) -> bool:
            return False  # no automatic confirmation or Just Works fallback

        async def compare_numbers(self, number: int, digits: int) -> bool:
            return await compare(number, digits) if compare else False

    return PairingConfig(sc=True, mitm=True, bonding=True, identity_address_type=PairingConfig.AddressType.RANDOM,
                         delegate=Operator(PairingDelegate.DISPLAY_OUTPUT_AND_YES_NO_INPUT))


async def _disconnect(conn: Any) -> None:
    if conn and conn.device.connections.get(conn.handle) is conn:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(_io(conn.disconnect()), 2)


class GattSession:
    """One encrypted link with a verified local service/characteristic layout."""

    def __init__(self, conn: Any, fields: dict[str, Any]):
        self.conn, self.fields = conn, fields
        self.lost = asyncio.Event()
        conn.on(conn.EVENT_DISCONNECTION, lambda *_: self.lost.set())
        conn.on(conn.EVENT_CONNECTION_ENCRYPTION_CHANGE, self._check_encryption)
        self._check_encryption()

    def _check_encryption(self, *_: Any) -> None:
        if not self.conn.is_encrypted or self.conn.device.connections.get(self.conn.handle) is not self.conn:
            self.lost.set()

    def ensure_connected(self) -> None:
        self._check_encryption()
        if self.lost.is_set():
            raise ConnectionError("BLE session ended")

    async def read(self, uuid: str) -> bytes:
        self.ensure_connected()
        return await _io(self.fields[uuid].read_value(no_long_read=True))

    async def write(self, uuid: str, data: bytes) -> None:
        self.ensure_connected()
        await _io(self.fields[uuid].write_value(data, with_response=True))

    async def close(self) -> None:
        self.lost.set()
        await _disconnect(self.conn)


class BleRadio:
    """Serialize HCI discovery/connection establishment. Admitted links perform independent GATT operations."""

    def __init__(self, settings: BleSettings, *, local_device: Any = None):
        self.settings = settings
        self._local_device = local_device
        self._device: Any = None
        self._transport: Any = None
        self._line_fd: int | None = None
        self._lock = asyncio.Lock()

    def _claim_controller(self) -> str:
        port = self.settings.serial_port
        if port is None:
            return self.settings.hci
        import fcntl

        # Cooperate with Compact and SCPI before pyserial reconfigures or flushes the line.
        # Reopen the locked Linux terminal through its descriptor to avoid a path change.
        self._line_fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
        if not os.isatty(self._line_fd):
            raise OSError("BLE controller port is not a terminal")
        fcntl.flock(self._line_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        baud = self.settings.hci.rsplit(",", 1)[1]
        return f"serial:/proc/self/fd/{self._line_fd},{baud}"

    async def _open(self) -> Any:
        if self._transport is not None and self._transport.source.terminated.done():
            # Bumble flushes the connections on loss. The HCI object itself cannot be reused.
            await self._shutdown()
        if self._device is not None:
            return self._device
        from bumble.device import Device
        from bumble.hci import Address
        from bumble.keys import MemoryKeyStore
        from bumble.transport import open_transport

        try:
            async with asyncio.timeout(8):
                device = self._local_device
                if device is None:
                    self._transport = await open_transport(self._claim_controller())
                    device = Device.with_hci("BHMS", Address(self.settings.address), self._transport.source,
                                             self._transport.sink)
                device.keystore = MemoryKeyStore()
                device.pairing_config_factory = lambda _: _pairing_config()
                await device.power_on()
                self._device = device
                if str(device.random_address) != self.settings.address:
                    raise OSError("unexpected BLE central address")
        except BaseException:
            await self._shutdown()
            raise
        return device

    async def _shutdown(self) -> None:
        device, self._device = self._device, None
        transport, self._transport = self._transport, None
        fd, self._line_fd = self._line_fd, None
        try:
            if device:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(device.power_off(), 2)
                device.keystore = None
        finally:
            try:
                if transport:
                    await transport.close()
                    if fd is not None:
                        # Serial close schedules connection_lost after the output queue drains.
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(asyncio.shield(transport.source.terminated), 2)
            finally:
                if fd is not None:
                    os.close(fd)

    async def close(self) -> None:
        async with self._lock:
            await self._shutdown()

    async def scan(self) -> dict[str, str]:
        """Observe connectable advertisements for configured services on stable addresses only."""
        async with self._lock:
            device = await self._open()
            wanted = {profile.service for profile in self.settings.profiles}
            peers: dict[str, set[str]] = {}

            def saw(ad: Any) -> None:
                if not ad.is_connectable or not (ad.address.is_public or ad.address.is_static):
                    return
                peer = str(ad.address)
                if peer == self.settings.address or (len(peers) >= 64 and peer not in peers):
                    return
                try:
                    # Incomplete and complete UUID lists, both 16 and 128 bit.
                    matched = {u.to_hex_str("-").upper() for kind in (2, 3, 6, 7)
                               for group in ad.data.get_all(kind) for u in group} & wanted
                except (AttributeError, ValueError, TypeError):
                    return
                if matched:
                    peers.setdefault(peer, set()).update(matched)

            device.on(device.EVENT_ADVERTISEMENT, saw)
            try:
                await asyncio.wait_for(device.start_scanning(active=False), 3)
                await asyncio.sleep(self.settings.scan_ms / 1000)
            finally:
                device.remove_listener(device.EVENT_ADVERTISEMENT, saw)
                if device.is_scanning:
                    await asyncio.wait_for(device.stop_scanning(), 3)
            return {peer: next(iter(matched)) for peer, matched in peers.items() if len(matched) == 1}

    async def pair(self, peer: str, compare: Callable[[int, int], Awaitable[bool]]) -> None:
        """Local operator only. Use a fresh controller session while the gateway is stopped."""
        from bumble.hci import Address

        self.settings.prepare_bond(peer)
        if peer not in await self.scan():
            raise ValueError("a unique configured service was not advertised at this address")
        async with self._lock:
            device = await self._open()
            conn = None
            approved = False
            paired = asyncio.Event()

            async def confirm(number: int, digits: int) -> bool:
                nonlocal approved
                approved = digits == 6 and await compare(number, digits)
                return approved

            try:
                async with asyncio.timeout(90):
                    conn = await _io(device.connect(Address(peer), timeout=self.settings.timeout_ms / 1000))
                    conn.on(conn.EVENT_PAIRING, lambda *_: paired.set())
                    device.pairing_config_factory = lambda c: _pairing_config(confirm if c is conn else None)
                    await _io(conn.pair())
                    await asyncio.wait_for(paired.wait(), 5)
                    keys = await device.keystore.get(peer)
                    if (str(conn.peer_address) != peer or not approved or not conn.sc or not conn.is_encrypted
                            or not keys or not keys.ltk or not keys.ltk.authenticated):
                        raise OSError("authenticated numeric comparison did not complete")
                    self.settings.save(peer, keys.ltk.value)
            finally:
                device.pairing_config_factory = lambda _: _pairing_config()
                await _disconnect(conn)
                await device.keystore.delete(peer)

    async def connect(self, binding: BleBinding) -> GattSession:
        from bumble.device import Peer
        from bumble.gatt import Characteristic
        from bumble.hci import Address
        from bumble.keys import PairingKeys

        props = Characteristic.Properties
        async with self._lock:
            device = await self._open()
            profile = binding.profile
            address = Address(binding.peer)
            timeout = self.settings.timeout_ms / 1000
            conn = None
            key = binding.verified_key()
            try:
                async with asyncio.timeout(timeout * 2):
                    await device.keystore.update(binding.peer, PairingKeys(ltk=PairingKeys.Key(key, authenticated=True)))
                    conn = await _io(device.connect(address, timeout=timeout))
                    if str(conn.peer_address) != binding.peer:
                        raise OSError("BLE identity changed")
                    await _io(conn.encrypt())
                    if not conn.is_encrypted:
                        raise OSError("BLE link could not be authenticated")
                    services = [s for s in await _io(Peer(conn).discover_services())
                                if s.uuid.to_hex_str("-").upper() == profile.service]
                    if len(services) != 1:
                        raise OSError("missing or ambiguous GATT service")
                    fields: dict[str, Any] = {}
                    for char in await _io(services[0].discover_characteristics()):
                        uuid = char.uuid.to_hex_str("-").upper()
                        if uuid in fields:
                            raise OSError("ambiguous GATT characteristic")
                        fields[uuid] = char
                    for group, flag in ((profile.properties, props.READ), (profile.actions, props.WRITE)):
                        for field in group:
                            if field.uuid not in fields or not fields[field.uuid].properties & flag:
                                raise OSError("missing GATT read or acknowledged write capability")
                    binding.verified_key()
                    session = GattSession(conn, fields)
                    session.ensure_connected()
                    return session
            except BaseException:
                await _disconnect(conn)
                raise
            finally:
                await device.keystore.delete(binding.peer)
