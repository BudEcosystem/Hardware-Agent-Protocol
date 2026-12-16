"""Run compiled Uno and Mega firmware through two local PTYs and a discovery-enabled Python gateway."""

import argparse
import asyncio
import json
import os
import secrets
import tempfile
import tty
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path
from subprocess import Popen, TimeoutExpired

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import Gateway, load_config
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY

PROFILE = Path(__file__).resolve().parents[3] / "sdk/c/arduino/BHMS/examples/LedAnalog/led_analog.sidecar.json"
COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"
BOARDS = {"uno": ("atmega328p", 1667, 5), "mega": ("atmega2560", 3334, 7)}


@contextmanager
def board(build, work, name):
    chip, mv, led = BOARDS[name]
    command = [build / "runner", "--mcu", chip, "--freq", "16000000", "--adc0-mv", str(mv),
               "--led-pin", str(led), "--eeprom", work / f"{name}.bin", build / chip / f"{chip}.elf"]
    master, slave = os.openpty()
    try:
        tty.setraw(slave)
        (work / "by-id" / f"usb-AVR_{name}").symlink_to(os.ttyname(slave))
        log = work / f"{name}.log"
        with log.open("wb") as err:
            proc = Popen(command, stdin=master, stdout=master, stderr=err)
        try:
            yield log
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except TimeoutExpired:
                proc.kill()
                proc.wait()
    finally:
        os.close(slave)
        os.close(master)


@asynccontextmanager
async def gateway(work, token):
    async with Gateway(load_config(work / "lab.toml")) as gateway:
        operator_url = f"unix:{work}/operator.sock"
        await gateway.listen(operator_url)
        ws = await gateway.listen("ws://127.0.0.1:0")
        async with await Client.connect(operator_url) as admin, await Client.connect(
                f"ws://127.0.0.1:{ws.address[1]}", token=token) as agent:
            yield admin, agent, gateway


async def commission(admin, agent):
    rows = (await admin.request(DISCOVERY_EXT_ID + "/candidates/scan", {}))["candidates"]
    assert len(rows) == 2 and not (await agent.devices_list()).devices
    for row in rows:
        name = row["name"].removeprefix("usb-AVR_")
        assert name in BOARDS and row["compact"]["deviceId"] == "bench-led"
        pin = row["compact"]["bindingFingerprint"]
        grant = {"candidateId": row["candidateId"], "upstreamName": name, "remember": True,
                 "trustTier": "commissioned-bounded", "expectedFingerprint": pin}
        try:
            await agent.request(COMMISSION, grant)
        except BhmsError as exc:
            assert exc.bhms_code == "UNAUTHORIZED"
        else:
            raise AssertionError("agent had unexpected commissioning authority")
        form = (await admin.request(COMMISSION, grant))["elicitation"]
        response = {"requestState": form["requestState"], "action": "accept",
                    "data": {"approved": True, "confirm_fingerprint": pin}}
        result = await admin.request(COMMISSION, {**grant, "_meta": {ELICITATION_META_KEY: response}})
        assert result["candidate"]["remembered"]


async def experiment(build, work, tagged=False):
    token = secrets.token_hex(24)
    (work / "by-id").mkdir()
    (work / "profile.json").write_bytes(PROFILE.read_bytes())
    (work / "lab.toml").write_text(f'''[gateway]
state_dir = "state"
connect_wait_ms = 5000
trust_same_uid = false
[discovery]
usb_serial_dir = "by-id"
[[discovery.compact]]
by_id = "usb-AVR_*"
sidecar = "profile.json"
require_session_tag = {str(tagged).lower()}
[principals.operator]
uids = [{os.getuid()}]
scopes = ["admin"]
[principals.agent]
tokens = ["{token_digest(token)}"]
scopes = ["read", "invoke:uno/bench-led/led_set", "invoke:mega/bench-led/led_set"]
''')
    calls = 0

    async def tool(bridge, name, **args):
        nonlocal calls
        calls += 1
        result = await bridge.call(name, args)
        assert not result.is_error, result.summary
        return result.data

    async def read(bridge, uid):
        obs = (await tool(bridge, "bhms_read", device_id=uid, property="analog0",
                          fresh=True, max_age_ms=500))["observation"]
        assert obs["quality"] == "valid" and obs["evidence"] == "measured"
        return obs["value"]

    def sessions(gw):
        hellos = {name: gw.upstreams[name].cfg.connector.bridge.hello for name in BOARDS}
        assert all(h.tagged is tagged for h in hellos.values())
        return {name: h.frame_session for name, h in hellos.items()}

    with ExitStack() as rack:
        logs = {name: rack.enter_context(board(build, work, name)) for name in BOARDS}
        async with gateway(work, token) as (admin, agent, gw):
            await commission(admin, agent)
            before = sessions(gw)
            bridge = AgentBridge(agent)
            devices = [d["deviceId"] for d in (await tool(bridge, "bhms_find"))["devices"]
                       if "bhms.io.gpio" in d["capabilities"]]
            assert sorted(devices) == ["mega/bench-led", "uno/bench-led"]
            readings = {uid: await read(bridge, uid) for uid in devices}
            high, low = sorted(devices, key=readings.get, reverse=True)
            assert abs(sum(readings.values()) - 1023) <= 1 and readings[high] > readings[low]
            requests = {}
            for uid in (high, low):
                # Signal the larger reading first. Signal the other board only after the first write completes.
                args = {"device_id": uid, "action": "led_set", "arguments": {"on": True},
                        "operation_key": "pair-" + uid.split("/")[0]}
                op = (await tool(bridge, "bhms_invoke", **args))["operation"]
                assert op["state"] == "completed" and op["result"] == {"writes": 1}
                requests[uid] = args, op["operationId"]
        async with gateway(work, token) as (_, agent, gw):
            bridge = AgentBridge(agent)
            restored = {uid: await read(bridge, uid) for uid in devices}
            assert readings == restored
            after = sessions(gw)
            if tagged:
                for name in BOARDS:
                    assert before[name] != after[name] and before[name] & 0xFFFFFFFF == after[name] & 0xFFFFFFFF
            for args, op_id in requests.values():
                op = (await tool(bridge, "bhms_invoke", **args))["operation"]
                assert op["operationId"] == op_id and op["result"] == {"writes": 1}
        transitions = {name: [s for s in path.read_text().splitlines() if s.startswith("LED ")]
                       for name, path in logs.items()}
        assert transitions == {"uno": ["LED 1"], "mega": ["LED 1"]}, transitions
        assert readings == {"uno/bench-led": 341, "mega/bench-led": 682}
        return {**({"reconnectedWithNewTag": sorted(BOARDS)} if tagged else {}),
                "readings": readings, "readingsAfterRestart": restored,
                "commandOrder": list(requests), "toolCalls": calls,
                "sameOperationsAfterRestart": len(requests), "pinTransitions": transitions}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="Output directory of sdk/c/scripts/avr_sim_test.sh")
    parser.add_argument("--tagged", action="store_true", help="require a tagged Compact v3 connection")
    args = parser.parse_args()
    os.environ.pop("BHMS_GATEWAY_STATE_DIR", None)
    with tempfile.TemporaryDirectory(prefix="bhms-avr-") as tmp:
        print(json.dumps(asyncio.run(experiment(args.build.resolve(), Path(tmp), args.tagged)), indent=2))
