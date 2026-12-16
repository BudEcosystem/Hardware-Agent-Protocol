"""Exercise GuardedLed in simavr and compare the emulated output pin with gateway operations."""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from run_avr_lab import BOARDS

from bhms.client import Client
from bhms.gateway.compact_bridge import CompactBridge, Timing
from bhms.testing.compact_endpoint import TO_DEVICE, TO_GATEWAY, NativeEndpoint, Wire
from bhms.transport import compact as cp

PROFILE = Path(__file__).resolve().parents[3] / "sdk/c/arduino/BHMS/examples/GuardedLed/guarded_led.sidecar.json"


async def until(predicate):
    async with asyncio.timeout(8):
        while not predicate():
            await asyncio.sleep(.01)


async def run(build, work, name):
    chip, _, pin = BOARDS[name]
    work.mkdir()
    device = NativeEndpoint(build / "runner", work, "--mcu", chip, "--freq", "16000000", "--led-pin", str(pin),
                            "--eeprom", str(work / "epoch.bin"), str(build / chip / f"{chip}.elf"), epoch=False)
    wire = Wire(device, str(work / "board.sock"))
    desc = json.loads(PROFILE.read_text())
    bridge = CompactBridge(name, wire.url, desc, state_dir=work / "bridge", require_session_tag=True,
                           timing=Timing(probe=3, reply=.6, retries=8, poll=.4, hello=1))
    await wire.start()
    try:
        await bridge.start()
        await until(lambda: bridge.ready and bridge.hello.run_guard)
        async with await Client.from_transport(await bridge.connector(), strict=True) as client:
            lease = (await client.leases_acquire(["guarded-led/led"], 30000)).lease

            async def pulse(ms, wait_ms=7000):
                return (await client.actions_invoke("guarded-led", "pulse", {"duration_ms": ms},
                                                    lease_id=lease.lease_id, wait_ms=wait_ms)).operation

            def pins():
                return [int(row.split()[1]) for row in device.effects() if row.startswith("LED ")]

            wire.drop(TO_DEVICE, 100, match=lambda m: isinstance(m, cp.RunPermit))
            refused = await pulse(3000)
            assert refused.state == "failed" and refused.effect == "none" and pins() == [], (refused, device.effects())
            wire.clear_rules()
            normal = await pulse(1600)
            assert normal.state == "completed" and pins() == [1, 0], (normal, device.effects())
            assert max(p.message.round for p in wire.sent(cp.RunPermit)) >= 3
            interrupted = await pulse(5000, wait_ms=0)
            await until(lambda: pins() == [1, 0, 1])
            for direction in (TO_GATEWAY, TO_DEVICE):
                wire.hold(direction)
            await until(lambda: wire.sent(cp.GuardTrip))
            assert pins() == [1, 0, 1, 0] and not wire.sent(cp.Hold)
            trip, = wire.sent(cp.GuardTrip)
            assert not trip.delivered and trip.message.status == cp.HOLD_REPORTED
            for direction in (TO_GATEWAY, TO_DEVICE):
                wire.release(direction, deliver=False)
            await until(lambda: any(s.message.handle == trip.message.handle and s.delivered for s in wire.sent(cp.Result)))
            op = (await client.operations_wait(interrupted.operation_id, 3000)).operation
            assert op.state == "canceled" and wire.sent(cp.Query), op
            assert pins() == [1, 0, 1, 0]
            await client.leases_release(lease.lease_id)
            return dict(chip=chip, portB=pin, denied=refused.state, normal=normal.state, blackout=op.state,
                        pinTransitions=pins(), tripDelivered=trip.delivered, recoveredByQuery=True)
    finally:
        await bridge.close()
        await wire.close()


async def main(build):
    with tempfile.TemporaryDirectory() as tmp:
        return {n: await run(build, Path(tmp) / n, n) for n in BOARDS}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="GuardedLed AVR build directory with a simavr runner")
    print(json.dumps(asyncio.run(main(parser.parse_args().build)), indent=2))
