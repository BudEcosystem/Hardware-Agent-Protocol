"""Supervision races and validly framed negative responses from simulated buses."""

import asyncio
import struct
from types import SimpleNamespace

import pytest

from bhms.drivers import CANOpenDriver, Driver, DriverState, ManagedDevice, ModbusDriver, PosixSerialDriver


@pytest.mark.parametrize("phase", ["connect", "health", "reconcile"])
@pytest.mark.parametrize("failed", [True, False])
async def test_emergency_stop_latches_even_during_watchdog_io(phase, failed):
    blocked, acknowledged = asyncio.Event(), asyncio.Event()
    history = []
    alive = SimpleNamespace(report_alive=lambda: history.append("online"),
                            report_unreachable=lambda: history.append("offline"))

    async def slow():
        blocked.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            # Even an uncooperative driver returning success after cancellation must not rearm.
            await acknowledged.wait()

    class Fake(Driver):
        attempts = 0

        async def connect(self):
            self.attempts += 1
            if self.attempts == 1 and phase == "connect":
                await slow()

        async def health_check(self):
            if phase == "health" and self.attempts == 1:
                await slow()
            return self.attempts > 1

        async def emergency_stop(self, reason):
            assert reason == "interlock"
            acknowledged.set()
            if failed:
                raise OSError("no confirmation")

    async def reconcile():
        if phase == "reconcile" and not acknowledged.is_set():
            await slow()

    driver = Fake()
    managed = ManagedDevice(alive, driver, health_interval_s=0.005, on_reconnect=reconcile)
    try:
        await managed.start(wait_ready_s=None)
        await asyncio.wait_for(blocked.wait(), 2)
        before = driver.attempts
        if failed:
            with pytest.raises(OSError, match="no confirmation"):
                await asyncio.wait_for(managed.emergency_stop("interlock"), 1)
        else:
            await asyncio.wait_for(managed.emergency_stop("interlock"), 1)
        await asyncio.sleep(0.04)
        assert managed.state == DriverState.STOPPED and history[-1] == "offline" and driver.attempts == before
        await managed.start()
        assert managed.state == DriverState.READY and driver.attempts == before + 1
    finally:
        await managed.close()
    assert managed.state == DriverState.CLOSED and history[-1] == "offline"


async def test_driver_cannot_imply_default_stop_confirmation():
    with pytest.raises(NotImplementedError):
        await Driver().emergency_stop()


async def test_no_ready_state_until_reconciliation_succeeds():
    results, count = [], 0

    class Reconnecting(Driver):
        async def connect(self):
            nonlocal count
            count += 1
            if count == 1:
                raise OSError("offline")

    async def reconcile():
        results.append(manager.state)
        if count == 2:
            raise OSError("incomplete")

    manager = ManagedDevice(None, Reconnecting(), on_reconnect=reconcile, backoff_initial_s=0.005)
    try:
        await manager.start()
        assert manager.state == DriverState.READY
        assert results == [DriverState.CONNECTING, DriverState.CONNECTING]
    finally:
        await manager.close()


@pytest.mark.parametrize(("unit", "code", "data"), [
    (2, 3, b"\x02\x00\x07"), (1, 4, b"\x02\x00\x07"), (1, 3, b"\x01\x00\x07"),
    (1, 3, b"\x02\x00\x07\x00"), (1, 3, b"\x04\x00\x07\x00\x08"), (1, 3, b""),
    (1, 0x83, b"\x02"), (1, 0x83, b""),
])
async def test_modbus_checks_response_even_with_valid_crc(unit, code, data):
    response = ModbusDriver.build_pdu(unit, code, data)
    bus = ModbusDriver("rtu", exchange_fn=lambda req: response)
    posix = PosixSerialDriver("/dev/null", mock_exchange=lambda req: response)
    with pytest.raises(OSError):
        await bus.read_holding_registers(4, 1)
    with pytest.raises(OSError):
        await posix.modbus_read_holding(1, 4, 1)


async def test_modbus_write_needs_exact_echo_and_request_ranges():
    exchanges = []
    bus = ModbusDriver("rtu", exchange_fn=lambda req: exchanges.append(req) or response)
    for start, count in [(0, 0), (0, 126), (65535, 2), (-1, 1)]:
        with pytest.raises(ValueError):
            await bus.read_holding_registers(start, count)
    with pytest.raises(ValueError):
        await bus.write_single_register(3, 65536)
    assert not exchanges
    for response in [ModbusDriver.build_pdu(1, 0x86, b"\x02"), ModbusDriver.build_pdu(2, 6, b"\0\3\0\4"),
                     ModbusDriver.build_pdu(1, 6, b"\0\3\0\5"), ModbusDriver.build_pdu(1, 3, b"\0\3\0\4")]:
        with pytest.raises(OSError):
            await bus.write_single_register(3, 4)
    response = ModbusDriver.build_pdu(1, 6, b"\0\3\0\4")
    await bus.write_single_register(3, 4)


@pytest.mark.parametrize("reply", [
    None, (0x583, b""), (0x583, struct.pack("<BHBI", 0x80, 0x1000, 0, 0x06090030)),
    (0x583, struct.pack("<BHBI", 0x43, 0x1001, 0, 1)), (0x583, struct.pack("<BHBI", 0x60, 0x1000, 1, 0)),
    (0x583, struct.pack("<BHBI", 0x4b, 0x1000, 0, 1)), (0x584, struct.pack("<BHBI", 0x60, 0x1000, 0, 0)),
])
async def test_canopen_rejects_aborts_and_foreign_sdo_replies(reply):
    bus = CANOpenDriver("can0", 3, exchange_fn=lambda cob, request: reply)
    with pytest.raises(OSError):
        await bus.sdo_read_u32(0x1000)
    with pytest.raises(OSError):
        await bus.sdo_write_u32(0x1000, 0, 1)
