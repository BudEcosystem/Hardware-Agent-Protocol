"""Run the blind focus controller through a Node gateway and three simulated Python device servers."""
import argparse
import asyncio
import hashlib
import json
import os
import secrets
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.protocol.errors import BhmsError
from bhms.transport.stdio import spawn_stdio
from bhms.transport.websocket import decode_ws_binary_frame_ex
from examples.bhms.hifi_lab.focus_experiment import measure
from examples.bhms.hifi_lab.hifi_cell import HiFiLabCell


@asynccontextmanager
async def controller(directory, video):
    env = {"PATH": os.environ["PATH"], "TEST_LAB_DIR": directory}
    command = ["node", str(Path(__file__).with_name("serve_managed_lab.mjs"))]
    if not video:
        async with await Client.from_transport(await spawn_stdio(command, env=env), strict=True) as client:
            yield client, None
        return
    env.update(TEST_OPERATOR=secrets.token_hex(24), TEST_VIEWER=secrets.token_hex(24))
    process = await asyncio.create_subprocess_exec(*command, "--video", env=env,
                                                   stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    try:
        address = (await asyncio.wait_for(process.stdout.readline(), 20)).decode().strip()
        assert address.startswith("127.0.0.1:") and address.split(":")[1].isdigit()
        url = "ws://" + address
        async with await Client.connect(url, token=env["TEST_VIEWER"], strict=True) as viewer:
            assert viewer.server.principal.scopes == ["read"]
            frames = asyncio.Queue(maxsize=35)
            viewer.session.transport.on_binary = frames.put_nowait
            stream = (await viewer.streams_open("lab/microscope-1", "camera_live", delivery="ws-binary")).stream
            async with await Client.connect(url, token=env["TEST_OPERATOR"], strict=True) as client:
                yield client, (stream.stream_id, frames)
            await viewer.streams_close(stream.stream_id)
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise


def drop_two_replies(client):
    """Hide the first successful stage and camera replies before the bridge can learn either id."""
    sent, lost = [], {}
    invoke = client.actions_invoke

    async def lossy(device, action, args, **kwargs):
        sent.append(kwargs["operation_key"])
        result = await invoke(device, action, args, **kwargs)
        if action not in lost and result.operation.state == "completed":
            lost[action] = (result.operation.operation_key, result.operation.operation_id)
            raise BhmsError("DEADLINE_EXCEEDED", "simulated acknowledgement loss", may_have_acted=True)
        return result

    client.actions_invoke = lossy
    return sent, lost


async def main(path, video, lose_replies=False):
    with tempfile.TemporaryDirectory(prefix="bhms-managed-", dir="/tmp") as directory:
        work = Path(directory)
        async with HiFiLabCell(work, include_subprocesses=False) as cell:
            cell.microscope.z_true_um = 27.5
            for name, server in (("lab", cell.lab_srv), ("thermal", cell.thermal_srv), ("smu", cell.smu_srv)):
                await server.listen(f"unix:{work / name}.sock")
            async with controller(directory, video) as (client, live):
                if lose_replies:
                    sent, lost = drop_two_replies(client)
                bridge = AgentBridge(client, session_lease_tool=True)
                try:
                    result = await measure(bridge)
                finally:
                    await bridge.aclose()
                assert not (await client.leases_list()).leases
                assert len(result["devices"]) == 6
                assert len(result["samples"]) == 34
                if lose_replies:
                    assert set(lost) == {"move_stage", "snap"} and len(sent) == len(set(sent)) == 69
                    assert result["trace"].count("bhms_operation") == 2
                    actions = [op async for op in client.iter_operations() if op.device_id == "lab/microscope-1"]
                    assert len(actions) == len(sent) and all(op.state == "completed" for op in actions)
                    assert {op.operation_key for op in actions} == set(sent)
                    for key, oid in lost.values():
                        assert (await client.operations_lookup(key)).operation_id == oid
                    result["lostReplies"] = sorted(lost)
                    result["uniqueCommands"] = len(sent)
                if live:
                    stream_id, frames = live
                    previous = -1
                    async with asyncio.timeout(5):
                        for index, sample in enumerate(result["samples"], start=1):
                            sid, seq, mime, raw, pts, flags = decode_ws_binary_frame_ex(await frames.get())
                            assert (sid, seq, mime, flags) == (stream_id, index, "image/png", 0)
                            assert pts is not None and pts > previous
                            assert hashlib.sha256(raw).hexdigest() == sample["sha256"]
                            sample.update(sequence=seq, ptsNs=pts, bytes=len(raw))
                            previous = pts
                    assert frames.empty()
                    result["matchingLiveFrames"] = len(result["samples"])
                    print("All binary frames matched the action images and arrived in timestamp order.")
                assert abs(result["focus_um"] - cell.microscope.z_true_um) <= 1.0
                assert abs(cell.microscope.stage.position_um()[2] - result["restored_um"]) <= 0.15
                result["fixture_plane_um"] = cell.microscope.z_true_um
                print(f'{result["tool_calls"]} calls, {len(result["samples"])} exposures, focus at {result["focus_um"]} µm')
                path.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--video", action="store_true", help="also verify the live images through a read-only socket")
    parser.add_argument("--lose-replies", action="store_true", help="lose one stage reply and one camera reply")
    options = parser.parse_args()
    asyncio.run(main(options.report, options.video, options.lose_replies))
