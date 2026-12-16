"""Measure admission of remembered loopback instruments while local journal startup is slow.

Each simulated peer answers SCPI over its own TCP port. Keep the instrument
timeout and the checks at commissioning unchanged in all schedules.
"""
import argparse
import asyncio
import json
import time
from collections import Counter
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import Gateway, load_config
from bhms.gateway.upstreams import Upstream
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process

PREFIX = DISCOVERY_EXT_ID + "/candidates/"
PROFILE = Path("examples/bhms/scpi_profiles/balance.json").resolve()


class Scale:
    def __init__(self, i):
        self.name = f"scpi-b{i}"
        self.identity = f"SIMLAB,BALANCE-220,SN{i+1:04d},1.0"
        self.reply = self.identity
        self.log = Counter()
        self.mass = i + 1

    async def serve(self, reader, writer):
        try:
            while line := await reader.readline():
                command = line.decode().strip()
                self.log[command] += 1
                value = {"*IDN?": self.reply, "MEAS:MASS?": str(self.mass)}.get(command)
                if value is not None:
                    writer.write((value + "\n").encode())
                    await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


async def approve(client, scale):
    args = {"candidateId": scale.name}
    result = await client.request(PREFIX + "inspect", args)
    assert result["profileMatched"] and result["untrustedIdentity"] == scale.identity
    pin = result["candidate"]["scpi"]["bindingFingerprint"]
    args.update(expectedFingerprint=pin, upstreamName=scale.name, remember=True, trustTier="commissioned-bounded")
    form = await client.request(PREFIX + "commission", args)
    response = {"requestState": form["elicitation"]["requestState"], "action": "accept",
                "data": {"approved": True, "confirm_fingerprint": pin}}
    reply = await client.request(PREFIX + "commission", {**args, "_meta": {ELICITATION_META_KEY: response}})
    assert reply["commissioned"]


async def trial(config, scales, delay, faults):
    path = DeviceServer._store_path
    change = Upstream._set_status
    first, causes, opened, ticks = {}, {}, [], []
    if faults:
        scales[0].reply = None
        scales[1].reply = "UNKNOWN"
        scales[2].reply = "SIMLAB,BALANCE-220,REPLACEMENT,1.0"

    def pause(server):
        # Synchronous startup cost immediately before each adapter opens its own durable store.
        opened.append(server.name)
        time.sleep(delay / 1000)
        return path(server)

    def record(upstream, status, cause):
        if status in ("up", "down") and upstream.name not in first:
            first[upstream.name] = status
            if status == "down":
                causes[upstream.name] = cause
        change(upstream, status, cause)

    async def heartbeat():
        while True:
            start = time.monotonic()
            await asyncio.sleep(.01)
            ticks.append((time.monotonic() - start) * 1000 - 10)

    ticker = asyncio.create_task(heartbeat())
    await asyncio.sleep(0)
    start = time.monotonic()
    try:
        with patch.object(DeviceServer, "_store_path", pause), patch.object(Upstream, "_set_status", record):
            async with Gateway(config) as gw:
                elapsed = time.monotonic() - start
                assert set(first) == {s.name for s in scales} and len(opened) == len(set(opened)) == len(scales)
                online = len(gw.catalog)
                if faults:
                    for s in scales[:3]:
                        assert first[s.name] == "down" and f"{s.name}/balance" not in gw.catalog
                        assert not s.log["MEAS:MASS?"]
                        s.reply = s.identity
                async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
                    async with asyncio.timeout(15):
                        while len(gw.catalog) != len(scales):
                            await asyncio.sleep(.05)

                    async def weigh(s):
                        nonce = "weigh-" + s.name
                        obs = (await client.properties_read(s.name + "/balance", "mass", challenge=nonce,
                                                            max_age_ms=1000)).observation
                        assert obs.quality == "valid" and obs.evidence == "simulated" and obs.value == s.mass
                        assert obs.unit == "g" and obs.challenge == nonce

                    await asyncio.gather(*(weigh(s) for s in scales))
                    assert not (await client.leases_list()).leases
    finally:
        ticker.cancel()
        await asyncio.gather(ticker, return_exceptions=True)
    assert all(s.log["MEAS:MASS?"] == 1 and set(s.log) == {"MEAS:MASS?", "*IDN?"} for s in scales)
    return {"injectedFaults": faults, "journalDelayMs": delay, "startupMs": round(elapsed * 1000),
            "maxTimerDelayMs": round(max(ticks, default=0)), "first": dict(Counter(first.values())),
            "visibleAtStartup": online, "causes": dict(Counter(causes.values())),
            "verifiedMassesAfterRecovery": len(scales), "commands": 0}


async def run(root, n, delay):
    config = root / "gateway.toml"
    settings = [f'[gateway]\nstate_dir = "state"\n[discovery]\nusb_serial_dir = "empty"\nscpi_profiles = ["{PROFILE}"]']
    scales = [Scale(i) for i in range(n)]
    async with AsyncExitStack() as stack:
        for i, scale in enumerate(scales):
            server = await stack.enter_async_context(await asyncio.start_server(scale.serve, "127.0.0.1", 0))
            port = server.sockets[0].getsockname()[1]
            settings.append(f'[[discovery.scpi]]\nid = "b{i}"\nhost = "127.0.0.1"\nport = {port}\ntimeout_ms = 1000')
        config.write_text("\n".join(settings) + "\n")
        async with Gateway(load_config(config)) as gw:
            async with await Client.from_transport(await connect_in_process(gw.rpc)) as client:
                await client.request(PREFIX + "scan", {})
                for scale in scales:
                    await approve(client, scale)
        trials = []
        for stall, faults in [(0, False), (delay, False), (delay, True)]:
            for scale in scales:
                scale.log.clear()
            trials.append(await trial(load_config(config), scales, stall, faults))
    return {"instruments": n, "timeoutMs": 1000, "trials": trials}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instruments", type=int, choices=range(4, 65), default=64)
    parser.add_argument("--delay-ms", type=int, default=24)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        result = asyncio.run(run(Path(temp), args.instruments, args.delay_ms))
    args.report.write_text(json.dumps(result, indent=2) + "\n")
    for trial in result["trials"]:
        print(trial)
    assert [r["first"].get("down", 0) for r in result["trials"]] == [0, 0, 3]
    assert result["trials"][-1]["causes"] == {
        "OSError: SCPI identity timed out": 1,
        "OSError: SCPI identity malformed": 1,
        "OSError: SCPI identity changed": 1,
    }
