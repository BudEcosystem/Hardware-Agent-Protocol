"""In-process BLE controllers for BHMS tests. No HCI device or system Bluetooth daemon is accessed."""
from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from bumble import att, controller, core, device, gatt, hci, keys, link, pairing

from bhms.gateway.ble import BleSettings
from bhms.transport.ble import BleRadio

SERVICE = "50264000-3B5A-4C67-97BD-E6592853F993"
CENTRAL = "F0:00:00:00:00:01"


def make_device(bus: link.LocalLink, address: str) -> device.Device:
    hci_controller = controller.Controller(address, link=bus)
    host = device.Device.with_hci("BHMS Lab", hci.Address(address), hci_controller, hci_controller)
    host.keystore = keys.MemoryKeyStore()
    return host


@dataclass
class Tile:
    bus: link.LocalLink
    index: int
    gain: float
    ambient: float
    ready: bool = True
    level: int = 0  # tenths of a percent
    writes: list[int] = field(default_factory=list)
    reads: int = 0
    bad_sample: bytes | None = None
    response_gate: asyncio.Event | None = None
    written: asyncio.Event = field(default_factory=asyncio.Event)
    pairing_display: asyncio.Queue[tuple[int, int]] = field(default_factory=asyncio.Queue)

    def __post_init__(self):
        self.address = f"F0:00:00:00:01:{self.index:02X}"
        self.host = make_device(self.bus, self.address)
        display = self.pairing_display

        class Display(pairing.PairingDelegate):
            async def compare_numbers(self, number: int, digits: int) -> bool:
                display.put_nowait((number, digits))
                return True

        self.host.pairing_config_factory = lambda _: pairing.PairingConfig(
            sc=True, mitm=True, bonding=True, identity_address_type=pairing.PairingConfig.AddressType.RANDOM,
            delegate=Display(pairing.PairingDelegate.DISPLAY_OUTPUT_AND_YES_NO_INPUT))
        permissions = att.Attribute.Permissions
        flags = gatt.Characteristic.Properties
        read = permissions.READABLE | permissions.READ_REQUIRES_ENCRYPTION
        write = permissions.WRITEABLE | permissions.WRITE_REQUIRES_ENCRYPTION
        self.host.add_service(gatt.Service(SERVICE, [
            gatt.Characteristic(SERVICE.replace("4000-", "4001-"), flags.READ, read,
                                gatt.CharacteristicValue(read=self._light)),
            gatt.Characteristic(SERVICE.replace("4000-", "4002-"), flags.READ, read,
                                gatt.CharacteristicValue(read=lambda _: bytes([self.ready]))),
            gatt.Characteristic(SERVICE.replace("4000-", "4003-"), flags.READ | flags.WRITE, read | write,
                                gatt.CharacteristicValue(read=lambda _: struct.pack("<H", self.level), write=self._set)),
        ]))

    async def compare(self, number: int, digits: int) -> bool:
        return (number, digits) == await asyncio.wait_for(self.pairing_display.get(), 2)

    def _light(self, conn: Any) -> bytes:
        assert conn.is_encrypted
        self.reads += 1
        if self.bad_sample is not None:
            return self.bad_sample
        return struct.pack("<H", round(self.ambient * 10 + self.gain * self.level))

    async def _set(self, conn: Any, data: bytes) -> None:
        assert conn.is_encrypted
        value, = struct.unpack("<H", data)
        assert self.ready and value <= 1000
        self.level = value
        self.writes.append(value)
        self.written.set()
        if self.response_gate:
            await self.response_gate.wait()

    async def start(self) -> None:
        await self.host.power_on()
        ad = core.AdvertisingData([(7, bytes(core.UUID(SERVICE)))])
        await self.host.start_advertising(auto_restart=True, advertising_data=bytes(ad),
                                          advertising_interval_min=50, advertising_interval_max=50)

    async def close(self) -> None:
        if self.response_gate:
            self.response_gate.set()
        # Let the simulated peripheral finish its advertising restart on link shutdown.
        await asyncio.sleep(0.05)
        await self.host.stop_advertising()
        await self.host.power_off()


@asynccontextmanager
async def rack(settings: BleSettings, count: int = 1) -> AsyncIterator[tuple[BleRadio, list[Tile]]]:
    bus = link.LocalLink()
    radio = BleRadio(settings, local_device=make_device(bus, settings.address))
    tiles = [Tile(bus, i, 5.0 + i * 1.3, 12.0 + i * 3.0) for i in range(count)]
    try:
        for tile in tiles:
            await tile.start()
        yield radio, tiles
    finally:
        await radio.close()
        await asyncio.gather(*(tile.close() for tile in tiles))
