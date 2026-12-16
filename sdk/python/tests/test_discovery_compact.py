"""A gateway, an operator, a scoped agent and native C instruments on Linux pseudo-terminals."""

import asyncio
import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager

import pytest
from helpers.compact_rig import BENCH, LED, ROOT

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.extensions.discovery import DISCOVERY_EXT_ID
from bhms.gateway import ConfigError, Gateway, load_config
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import token_digest
from bhms.runtime.elicitation import ELICITATION_META_KEY
from bhms.testing.memory import connect_in_process
from bhms.transport import compact as cp
from bhms.transport.base import Peer

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux by-id and /dev/pts")
SCAN = DISCOVERY_EXT_ID + "/candidates/scan"
LIST = DISCOVERY_EXT_ID + "/candidates/list"
INSPECT = DISCOVERY_EXT_ID + "/candidates/inspect"
COMMISSION = DISCOVERY_EXT_ID + "/candidates/commission"
REMOVE = DISCOVERY_EXT_ID + "/upstreams/remove"
DEVICE = "rig/bench-rig"


class Board:
    """The C process owns the PTY master. The gateway must open the slave through its by-id link."""

    def __init__(self, binary, link):
        self.binary, self.link = binary, link
        self.effects = link.parent.parent / (link.name + ".log")
        self.boot()

    def boot(self, *options):
        import tty

        master, self.slave = os.openpty()
        try:
            tty.setraw(self.slave)
            with self.effects.open("ab") as err:
                self.proc = subprocess.Popen([self.binary, *options, "--epoch", self.effects.with_suffix(".epoch")],
                                             stdin=master, stdout=master, stderr=err)
            self.link.symlink_to(os.ttyname(self.slave))
        finally:
            os.close(master)

    def unplug(self):
        self.link.unlink(missing_ok=True)
        if self.slave is not None:
            self.proc.kill()
            self.proc.wait(timeout=5)
            os.close(self.slave)
            self.slave = None

    def count(self, prefix="SET"):
        return sum(line.startswith(prefix) for line in self.effects.read_text().splitlines())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("BHMS_GATEWAY_STATE_DIR", raising=False)
    (tmp_path / "by-id").mkdir()
    (tmp_path / "profile.json").write_text(json.dumps(BENCH))
    config = tmp_path / "gateway.toml"
    config.write_text(f'''[gateway]
state_dir = "state"
connect_wait_ms = 500
[discovery]
usb_serial_dir = "by-id"
[[discovery.compact]]
by_id = "usb-Bud_Bench_*"
sidecar = "profile.json"
[principals.operator]
uids = [{os.getuid()}]
scopes = ["admin"]
[principals.scientist]
tokens = ["{token_digest("bench-scientist")}"]
scopes = ["read", "invoke:rig/bench-rig/set_level"]
''')
    return config


@pytest.fixture
def board(setup, native):
    bench = Board(native["sim_bench"], setup.parent / "by-id" / "usb-Bud_Bench_A")
    try:
        yield bench
    finally:
        bench.unplug()


@asynccontextmanager
async def lab(config):
    async with Gateway(load_config(config)) as gw:
        async with await Client.from_transport(await connect_in_process(gw.rpc)) as operator:
            peer = Peer("ws", token="bench-scientist")
            async with await Client.from_transport(await connect_in_process(gw.rpc, peer=peer)) as agent:
                yield operator, agent, gw


async def scan(operator, **kwargs):
    candidate, = (await operator.request(SCAN, {}))["candidates"]
    return {"candidateId": candidate["candidateId"], "expectedFingerprint": candidate["compact"]["bindingFingerprint"],
            "upstreamName": "rig", "remember": True, **kwargs}


async def approve(operator, params):
    form = await operator.request(COMMISSION, params)
    assert form["resultType"] == "input_required"
    response = {"requestState": form["elicitation"]["requestState"], "action": "accept",
                "data": {"approved": True, "confirm_fingerprint": params["expectedFingerprint"]}}
    return {**params, "_meta": {ELICITATION_META_KEY: response}}


async def wait_for_status(client, expected):
    async with asyncio.timeout(10):
        while True:
            devices = {d.device_id: d.status for d in (await client.devices_list()).devices}
            if devices.get(DEVICE) == expected:
                return
            await asyncio.sleep(0.04)


async def test_lost_ble_link_revokes_shared_lease_and_cancels_serial_motion(setup, board):
    """A light measurement controls a simulated axis. Loss of either grant must fence the whole job."""
    pytest.importorskip("bumble")
    from bhms.gateway.ble import BleSettings
    from bhms.testing.ble import CENTRAL, rack

    settings = BleSettings.load(dict(hci="usb:0", address=CENTRAL, bonds="bonds", scan_ms=250,
                                    profiles=[str(ROOT / "examples/bhms/ble/optical-tile.json")]), setup.parent)
    cfg = load_config(setup)
    cfg.principals["scientist"]["scopes"].extend(["lease", f"invoke:{DEVICE}/move", "invoke:light/tile/set_level"])
    gw = Gateway(cfg)
    peer = Peer("ws", token="bench-scientist")
    async with rack(settings) as (radio, tiles):
        tile, = tiles
        await radio.pair(tile.address, tile.compare)
        gw.discovery.ble = radio
        async with (gw, await Client.from_transport(await connect_in_process(gw.rpc)) as operator,
                    await Client.from_transport(await connect_in_process(gw.rpc, peer=peer)) as agent):
            rows = (await operator.request(SCAN, {}))["candidates"]
            assert {r["source"] for r in rows} == {"ble", "usb-serial"}
            for row in rows:
                key, name = ("ble", "light") if row["source"] == "ble" else ("compact", "rig")
                params = {"candidateId": row["candidateId"], "upstreamName": name,
                          "expectedFingerprint": row[key]["bindingFingerprint"], "trustTier": "commissioned-bounded"}
                assert (await operator.request(COMMISSION, await approve(operator, params)))["commissioned"]
            resources = ["light/tile", f"{DEVICE}/axis"]
            lease = (await agent.leases_acquire(resources, 20000)).lease
            setting = await agent.actions_invoke("light/tile", "set_level", {"value": 20},
                                                 operation_key="probe", lease_id=lease.lease_id, wait_ms=3000)
            assert setting.operation.state == "completed"
            reading = (await agent.properties_read("light/tile", "illuminance", fresh=True)).observation
            move = {"duration_ms": 4000, "target": reading.value / 10}
            started = await agent.actions_invoke(DEVICE, "move", move, operation_key="move",
                                                 lease_id=lease.lease_id, wait_ms=0)
            async with asyncio.timeout(3):
                while not board.count("MOVE-start"):
                    await asyncio.sleep(0.02)
            link, = tile.host.connections.values()
            await link.disconnect()
            async with asyncio.timeout(3):
                while (await agent.operations_get(started.operation.operation_id)).operation.state != "canceled":
                    await asyncio.sleep(0.02)
            assert board.count("MOVE-cancel") == 1
            # Firmware logs terminal code 2 for cancellation, 1 for reaching the requested target.
            terminal, = [line for line in board.effects.read_text().splitlines() if line.startswith("MOVE-done")]
            assert terminal.endswith(" 2")
            assert not (await agent.leases_list()).leases
            with pytest.raises(BhmsError):
                await agent.actions_invoke(DEVICE, "move", move, operation_key="stale", lease_id=lease.lease_id)
            assert board.count("MOVE-start") == 1
            async with asyncio.timeout(8):
                while gw.upstreams["light"].connections < 2:
                    await asyncio.sleep(0.03)
            fresh = (await agent.leases_acquire(resources, 20000)).lease
            done = await agent.actions_invoke(DEVICE, "move", {"target": 0, "duration_ms": 100},
                                              operation_key="home", lease_id=fresh.lease_id, wait_ms=3000)
            assert done.operation.state == "completed" and done.operation.result["reached"] == 0
            off = await agent.actions_invoke("light/tile", "set_level", {"value": 0},
                                             operation_key="off", lease_id=fresh.lease_id, wait_ms=3000)
            assert off.operation.state == "completed" and tile.writes == [200, 0]
            await agent.leases_release(fresh.lease_id)


async def test_scan_approve_agent_set_read_replay_after_restart_and_revoke(setup, board, monkeypatch):
    opens = []
    original = cp._open_serial_fd

    def trace(*args, **kwargs):
        opens.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(cp, "_open_serial_fd", trace)
    async with lab(setup) as (operator, agent, gw):
        assert (await AgentBridge(agent).call("bhms_candidates", {})).is_error
        observer = AgentBridge(agent, discovery_tool=True)
        result = await observer.call("bhms_candidates", {"scan": True})
        candidate, = result.data["candidates"]
        assert candidate["hasCompactProfile"] and candidate["status"] == "quarantined"
        assert board.link.name not in str(result) and "local-usb:" not in str(result)
        params = await scan(operator)
        assert params["candidateId"] == candidate["candidateId"]
        inspection = await agent.request(INSPECT, {"candidateId": params["candidateId"]})
        assert not inspection["devices"] and "spkiFingerprint" not in inspection["candidate"]
        assert inspection["candidate"]["compact"]["descriptionDigest"] == cp.description_digest(BENCH)
        with pytest.raises(BhmsError) as denied:
            await agent.request(COMMISSION, params)
        assert denied.value.bhms_code == "UNAUTHORIZED"
        signed = await approve(operator, params)
        assert params == await scan(agent)
        assert not opens and not (await agent.devices_list()).devices
        result = await operator.request(COMMISSION, signed)
        assert result["candidate"]["remembered"] and opens == [os.ttyname(board.slave)]
        bridge = AgentBridge(agent)
        found = await bridge.call("bhms_find", {})
        device, = [d["deviceId"] for d in found.data["devices"] if "bhms.test.compact" in d["capabilities"]]
        assert device == DEVICE
        args = {"device_id": device, "action": "set_level", "arguments": {"value": 42.5}, "operation_key": "cal-1"}
        assert (await bridge.call("bhms_invoke", {**args, "action": "move",
                                                   "arguments": {"duration_ms": 500, "target": 0}})).is_error
        reply = await bridge.call("bhms_invoke", args)
        assert not reply.is_error, reply.summary
        op = reply.data["operation"]
        assert op["state"] == "completed" and op["result"]["writes"] == 1
        read = await bridge.call("bhms_read", {"device_id": device, "property": "level", "fresh": True})
        assert read.data["observation"]["value"] == 425 and board.count() == 1 and not board.count("MOVE")
        assert all(str(board.link) not in value and "profile.json" not in value
                   for value in gw.store.meta_prefix("discovery:mount:").values())

    async with lab(setup) as (operator, agent, gw):
        await wait_for_status(agent, "online")
        replay = await AgentBridge(agent).call("bhms_invoke", args)
        assert replay.data["operation"]["operationId"] == op["operationId"] and board.count() == 1
        assert (await operator.request(REMOVE, {"upstreamName": "rig"}))["removed"]
        assert not (await agent.devices_list()).devices
    async with lab(setup) as (_, agent, _):
        assert not (await agent.devices_list()).devices and len(opens) == 2


async def test_late_hotplug_wrong_firmware_then_renumbered_tty_preserves_guest_access(setup, board, native):
    async with lab(setup) as (operator, agent, gw):
        params = await scan(operator, trustTier="guest-read")
        await operator.request(COMMISSION, await approve(operator, params))
        with pytest.raises(BlockingIOError):
            await cp.open_stream(str(board.link))
        with pytest.raises(BhmsError) as denied:
            await agent.actions_invoke(DEVICE, "set_level", {"value": 15})
        assert denied.value.bhms_code == "UNAUTHORIZED" and not board.count()
        board.unplug()
        await wait_for_status(agent, "offline")
    async with lab(setup) as (operator, agent, gw):
        # Restore while unplugged. A different board on the approved line must stay invisible.
        assert not (await agent.devices_list()).devices
        other = Board(native["sim_device"], board.link)
        try:
            # Wait for positive evidence the other board sent a mismatching HELLO.
            async with asyncio.timeout(8):
                while not gw.upstreams["rig"].cfg.connector.bridge.mismatch:
                    await asyncio.sleep(0.025)
            assert not (await agent.devices_list()).devices
        finally:
            other.unplug()
        spare, slave = os.openpty()
        try:
            board.boot()
            await wait_for_status(agent, "online")
            assert (await agent.properties_read(DEVICE, "level", fresh=True)).observation.value == 0
            with pytest.raises(BhmsError) as denied:
                await operator.actions_invoke(DEVICE, "set_level", {"value": 15})
            assert denied.value.bhms_code == "UNAUTHORIZED" and not board.count()
        finally:
            os.close(spare)
            os.close(slave)


async def test_changed_link_before_open_and_stale_approval_never_touch_a_port(setup, board, monkeypatch):
    monkeypatch.setattr(cp, "_open_serial_fd", lambda *a, **kw: pytest.fail("unapproved open"))
    async with lab(setup) as (operator, agent, gw):
        params = await scan(operator)
        signed = await approve(operator, params)
        board.unplug()
        board.boot()
        for attempt in (signed, {**params, "port": "/dev/ttyUSB0"}):
            with pytest.raises(BhmsError) as refused:
                await operator.request(COMMISSION, attempt)
            assert refused.value.bhms_code in ("PRECONDITION_FAILED", "INVALID_ARGUMENT")
        assert params == await scan(operator)
        with pytest.raises(BhmsError) as stale:
            await operator.request(COMMISSION, signed)
        assert stale.value.bhms_code == "PRECONDITION_FAILED"
        assert not gw.upstreams and not gw.store.meta_prefix("discovery:mount:")
        board.unplug()
        assert not (await agent.request(SCAN, {}))["candidates"]


async def test_invalid_hello_rolls_back_and_does_not_lock_the_port(setup, board):
    (setup.parent / "profile.json").write_text(json.dumps(LED))
    async with lab(setup) as (operator, agent, gw):
        with pytest.raises(BhmsError) as wrong:
            await operator.request(COMMISSION, await approve(operator, await scan(operator)))
        assert wrong.value.bhms_code == "DEVICE_UNAVAILABLE" and "HELLO" in str(wrong.value)
        assert not (await agent.devices_list()).devices and not gw.upstreams and not board.count()
        assert not gw.store.meta_prefix("discovery:mount:")
        candidate, = (await operator.request(LIST, {}))["candidates"]
        assert candidate["status"] == "quarantined"
        stream = await cp.open_stream(str(board.link))
        await stream.close()


@pytest.mark.parametrize("change", ["baud", "description", "remove", "tag"])
async def test_restart_with_profile_drift_suspends_without_opening(setup, board, change, monkeypatch):
    async with lab(setup) as (operator, agent, gw):
        await operator.request(COMMISSION, await approve(operator, await scan(operator)))
    if change == "description":
        (setup.parent / "profile.json").write_text(json.dumps({**BENCH, "name": "replacement"}))
    elif change == "tag":
        setup.write_text(setup.read_text().replace("[[discovery.compact]]", "[[discovery.compact]]\nrequire_session_tag = true"))
    elif change == "baud":
        setup.write_text(setup.read_text().replace("[[discovery.compact]]", "[[discovery.compact]]\nbaud = 57600"))
    else:
        setup.write_text(setup.read_text().replace("usb-Bud_Bench_*", "usb-Unrelated_*"))
    monkeypatch.setattr(cp, "_open_serial_fd", lambda *a, **kw: pytest.fail("profile drift opened port"))
    async with lab(setup) as (operator, agent, gw):
        candidate, = (await agent.request(SCAN, {}))["candidates"]
        assert candidate["status"] == "suspended" and "profile" in candidate["restoreError"]
        assert not gw.upstreams and not (await agent.devices_list()).devices
        assert (await operator.request(REMOVE, {"upstreamName": "rig"}))["removed"]
        candidate, = (await agent.request(SCAN, {}))["candidates"]
        assert candidate["status"] == "quarantined"


async def test_unmatched_non_tty_and_cyclic_links_are_passive(setup, board, monkeypatch):
    monkeypatch.setattr(cp, "_open_serial_fd", lambda *a, **kw: pytest.fail("passive candidate opened port"))
    board.link.rename(board.link.with_name("unrelated"))
    board.link.symlink_to(setup)
    loop = board.link.with_name("loop")
    loop.symlink_to(loop)
    async with lab(setup) as (operator, _, gw):
        candidates = (await operator.request(SCAN, {}))["candidates"]
        assert len(candidates) == 2
        for candidate in candidates:
            assert "compact" not in candidate
            with pytest.raises(BhmsError) as refused:
                await operator.request(COMMISSION, {"candidateId": candidate["candidateId"]})
            assert refused.value.bhms_code == "PRECONDITION_FAILED"
        assert not gw.upstreams


@pytest.mark.parametrize("override", [
    'by_id = "*"',
    'by_id = "../usb-*"',
    'by_id = "usb-Bud_*"\nbaud = true',
    'by_id = "usb-Bud_*"\nrequire_session_tag = "yes"',
    'by_id = "usb-Bud_*"\nport = "spawn:command"',
    'by_id = "usb-Bud_*"\nsidecar = "profile.json"\n[[discovery.compact]]\nby_id = "usb-Bud_A"',
])
def test_reject_invalid_or_ambiguous_profile_at_load(setup, override):
    setup.write_text(setup.read_text().replace('by_id = "usb-Bud_Bench_*"', override))
    with pytest.raises(ConfigError, match="discovery.compact"):
        load_config(setup)


def test_operator_cli_round_trip(setup, board, monkeypatch):
    monkeypatch.delenv("BHMS_URL", raising=False)
    monkeypatch.delenv("BHMS_TOKEN", raising=False)

    def command(name, *args, answer="", code=0):
        result = subprocess.run([sys.executable, "-m", "bhms", name, str(setup), *args], input=answer,
                                capture_output=True, text=True, timeout=25)
        assert result.returncode == code, result.stderr
        return result.stdout

    candidate, = json.loads(command("discover"))["candidates"]
    cid = candidate["candidateId"]
    assert json.loads(command("discover", "--inspect", cid))["quarantined"]
    args = (cid, "--as", "rig", "--remember", "--fingerprint", candidate["compact"]["bindingFingerprint"])
    command("commission", *args, answer="n\n", code=1)
    assert not json.loads(command("ls", "--json"))
    approved = json.loads(command("commission", *args, answer="y\n"))
    assert approved["candidate"]["trustTier"] == "guest-read"
    assert json.loads(command("ls", "--json"))[0]["deviceId"] == DEVICE
    command("unmount", "rig", answer="n\n", code=1)
    assert json.loads(command("discover", "--cached"))["candidates"][0]["remembered"]
    assert json.loads(command("unmount", "rig", answer="y\n"))["removed"]
    assert not json.loads(command("ls", "--json"))


async def test_hello_contradicting_stop_support_blocks_admission(setup, board):
    board.unplug()
    board.boot("--no-stop")
    async with lab(setup) as (operator, agent, gw):
        with pytest.raises(BhmsError, match="HELLO"):
            await operator.request(COMMISSION, await approve(operator, await scan(operator)))
        assert not gw.upstreams and not (await agent.devices_list()).devices and not board.count()


async def test_transient_tty_configuration_error_is_retried(setup, board, monkeypatch):
    import termios

    original = termios.tcsetattr
    failures = [termios.error(5, "simulated hangup during open")]

    def transient(*args):
        if failures:
            raise failures.pop()
        return original(*args)

    monkeypatch.setattr(termios, "tcsetattr", transient)
    async with lab(setup) as (operator, agent, gw):
        await operator.request(COMMISSION, await approve(operator, await scan(operator, remember=False)))
        await wait_for_status(agent, "online")
        assert not failures and not gw.store.meta_prefix("discovery:mount:")


@pytest.mark.parametrize("tagged", [False, True])
async def test_twelve_boards_one_profile_independent_namespaces_and_effects(setup, native, tagged):
    """Use public agent tools for three concurrent chains of four setpoint/readback stages."""
    setup.write_text(setup.read_text().replace("invoke:rig/", "invoke:station*/"))
    if tagged:
        setup.write_text(setup.read_text().replace("[[discovery.compact]]", "[[discovery.compact]]\nrequire_session_tag = true"))
    boards = {}
    try:
        for i in range(12):
            name = f"station{i:02d}"
            boards[name] = Board(native["sim_bench"], setup.parent / "by-id" / f"usb-Bud_Bench_{name}")
        async with lab(setup) as (operator, agent, gw):
            candidates = (await operator.request(SCAN, {}))["candidates"]
            assert len(candidates) == len({c["compact"]["bindingFingerprint"] for c in candidates}) == 12

            async def commission(c):
                params = {"candidateId": c["candidateId"], "upstreamName": c["name"].rsplit("_", 1)[1],
                          "expectedFingerprint": c["compact"]["bindingFingerprint"]}
                await operator.request(COMMISSION, await approve(operator, params))

            await asyncio.gather(*(commission(c) for c in candidates))
            assert len(gw.upstreams) == 12
            for c in candidates:
                assert c["compact"].get("requireSessionTag", False) is tagged
            for up in gw.upstreams.values():
                assert up.cfg.connector.bridge.hello.tagged is tagged
            bridge = AgentBridge(agent)

            async def tool(name, **params):
                reply = await bridge.call(name, params)
                assert not reply.is_error, reply.summary
                return reply.data

            devices = sorted(d["deviceId"] for d in (await tool("bhms_find"))["devices"]
                             if "bhms.test.compact" in d["capabilities"])
            assert len(devices) == 12

            async def chain(first):
                stations = devices[first:first + 4]
                temp = await tool("bhms_read", device_id=stations[0], property="temp", fresh=True)
                assert temp["observation"]["quality"] == "valid"
                value = temp["observation"]["value"] + first
                for dev in stations:
                    args = {"device_id": dev, "action": "set_level", "arguments": {"value": value},
                            "operation_key": "sweep-" + dev.split("/")[0]}
                    op = (await tool("bhms_invoke", **args))["operation"]
                    assert op["state"] == "completed" and op["result"]["writes"] == 1
                    repeat = (await tool("bhms_invoke", **args))["operation"]
                    assert repeat["operationId"] == op["operationId"]
                    sample = await tool("bhms_read", device_id=dev, property="level", fresh=True)
                    counts = sample["observation"]["value"]
                    assert counts == round(value * 10)
                    value = counts / 10 + 1
                return value

            assert await asyncio.gather(*(chain(first) for first in (0, 4, 8))) == [25.5, 29.5, 33.5]
            assert bridge.stats.calls == 40
            for i, board in enumerate(boards.values()):
                assert board.count() == board.count(f"SET {215 + 10 * i}") == 1
            await operator.request(REMOVE, {"upstreamName": "station02"})
            assert {d.device_id for d in (await agent.devices_list()).devices} == set(devices) - {"station02/bench-rig"}
    finally:
        for board in boards.values():
            board.unplug()
