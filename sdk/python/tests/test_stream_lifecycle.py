"""Physical outputs must stop consuming frames when delegated authority ends."""

import asyncio

import pytest

from bhms import DeviceServer, Policy, token_digest
from bhms.client import Client
from bhms.gateway import UpstreamConfig
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Principal
from bhms.runtime.streams import BlobStore, StreamManager
from bhms.transport.http_octet import http_octet_push_frame, serve_http_octet
from bhms.transport.websocket import decode_ws_binary_frame_ex, encode_ws_binary_frame
from helpers.gateway_rig import TOKENS, principals, rig


async def test_gateway_stream_limit_counts_remote_opens_and_both_pipe_ends(tmp_path):
    async with rig(tmp_path, gateway_kw={"max_concurrent_streams": 2}) as r:
        owner = await r.client(strict=True)
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        assert viewer.server.capabilities.streams.max_concurrent == 2
        kept = (await viewer.streams_open("a/axis-1", "video")).stream.stream_id
        with pytest.raises(BhmsError) as busy:
            await owner.streams_pipe("a/axis-1", "preview", "b/axis-1", "display")
        assert busy.value.bhms_code == "BUSY"
        assert list(r.gateway.router._stream_routes()) == [kept]
        requests = [agent.streams_open(device, "trace") for agent, device in (
            (viewer, "a/axis-1"), (owner, "b/axis-1"))]
        results = await asyncio.gather(*requests, return_exceptions=True)
        denied, = [v for v in results if isinstance(v, BhmsError)]
        assert denied.bhms_code == "BUSY"
        for agent, result in zip((viewer, owner), results, strict=True):
            if not isinstance(result, BhmsError):
                assert (await agent.streams_close(result.stream.stream_id)).closed
        assert (await viewer.streams_close(kept)).closed
        pipe = (await owner.streams_pipe("a/axis-1", "preview", "b/axis-1", "display"))["pipe"]
        assert len(r.gateway.router._stream_routes()) == 2
        await owner.streams_close(pipe_id=pipe["pipeId"])
        assert not r.gateway.router._stream_routes()


async def test_gateway_relays_a_unix_camera_to_a_websocket_and_closes_on_disconnect(tmp_path):
    async with rig(tmp_path) as r:
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        messages = asyncio.Queue()
        viewer.session.transport.on_binary = messages.put_nowait
        video = (await viewer.streams_open("a/axis-1", "video", delivery="ws-binary")).stream
        assert video.delivery == "ws-binary"
        source = r.servers["a"].streams
        local_id = r.gateway.router._stream_routes()[video.stream_id].local_id
        await source.push("axis-1", "video", b"live", media_type="image/png", pts_ns=987654321)
        frame = decode_ws_binary_frame_ex(await asyncio.wait_for(messages.get(), 2))
        assert frame == (video.stream_id, 1, "image/png", b"live", 987654321, 0)
        await viewer.close()
        async with asyncio.timeout(3):
            while not source.get_stream(local_id).closed:
                await asyncio.sleep(0.02)


async def test_binary_relay_checks_channel_before_dropping_frame_metadata(tmp_path, monkeypatch):
    async with rig(tmp_path) as r:
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        messages = asyncio.Queue()
        viewer.session.transport.on_binary = messages.put_nowait
        source = r.servers["a"].streams
        pull = source.pull

        async def other_channel(*args, **kwargs):
            reply = await pull(*args, **kwargs)
            for frame in reply["frames"]:
                frame["source"] = "infrared"
            return reply

        monkeypatch.setattr(source, "pull", other_channel)
        video = (await viewer.streams_open("a/axis-1", "video", delivery="ws-binary")).stream
        local_id = r.gateway.router._stream_routes()[video.stream_id].local_id
        await source.push("axis-1", "video", b"wrong channel", media_type="image/png")
        async with asyncio.timeout(3):
            while not source.get_stream(local_id).closed:
                await asyncio.sleep(.02)
        assert messages.empty()


async def test_gateway_rewrites_native_websocket_ids_and_preserves_timestamps(tmp_path):
    policy = Policy({"gateway": {"tokens": [token_digest("native")], "scopes": ["admin"], "gateway": True}})
    async with DeviceServer("webcam", state_dir=tmp_path / "device", policy=policy) as srv:
        srv.device("camera", resources=["sensor"]).report_alive()
        listener = await srv.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        async with rig(tmp_path, names=("a",)) as r:
            await r.gateway.add_upstream(UpstreamConfig(name="native", url=url, token="native"))
            viewer = await r.client(token=TOKENS["agent-b"], strict=True)
            messages = asyncio.Queue()
            viewer.session.transport.on_binary = messages.put_nowait
            video = (await viewer.streams_open("native/camera", "video", delivery="ws-binary")).stream
            native = r.gateway.router._stream_routes()[video.stream_id].local_id
            assert native != video.stream_id and srv.streams.get_stream(native).delivery == "ws-binary"
            for seq, pts in enumerate((None, 0, 2**64 - 1), 1):
                await srv.streams.push("camera", "video", b"live", media_type="image/png", pts_ns=pts)
                frame = decode_ws_binary_frame_ex(await asyncio.wait_for(messages.get(), 3))
                assert frame == (video.stream_id, seq, "image/png", b"live", pts, 0)
            assert (await viewer.streams_close(video.stream_id)).closed
            assert srv.streams.get_stream(native).closed


async def test_device_stream_owner_is_checked_without_a_gateway(tmp_path):
    policy = Policy({p: {"tokens": [token_digest(p)], "scopes": ["read", "streams:write"]} for p in ("one", "two")})
    async with DeviceServer("monitor", state_dir=tmp_path, policy=policy) as srv:
        srv.device("panel", resources=["screen"]).report_alive()
        listener = await srv.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        async with (await Client.connect(url, token="one", strict=True) as a,
                    await Client.connect(url, token="two", strict=True) as b):
            stream = (await a.streams_open("panel", "preview", direction="duplex")).stream
            for call in (b.streams_pull, b.streams_stats, b.streams_close):
                with pytest.raises(BhmsError, match="principal"):
                    await call(stream.stream_id)
            with pytest.raises(BhmsError, match="principal"):
                await b.streams_push(stream.stream_id, "YWJj")
            assert (await a.streams_close(stream.stream_id)).closed


async def test_binary_device_frames_carry_timestamps_and_recheck_the_sink_grant(tmp_path):
    def policy(*scopes):
        return Policy({"fixture": {"tokens": [token_digest("fixture")], "scopes": ["read", *scopes]}})

    srv = DeviceServer("monitor", state_dir=tmp_path, policy=policy("streams:write"))
    srv.device("panel", resources=["screen"]).report_alive()
    received = []
    async with srv:
        srv.streams.register_sink("panel", "display", lambda frame, data: received.append((frame["ptsNs"], data)))
        listener = await srv.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        async with await Client.connect(url, token="fixture", strict=True) as c:
            ws = c.session.transport
            messages = asyncio.Queue()
            ws.on_binary = messages.put_nowait
            video = (await c.streams_open("panel", "video", delivery="ws-binary")).stream
            await srv.streams.push("panel", "video", b"live", media_type="image/png", pts_ns=345)
            binary = await asyncio.wait_for(messages.get(), 2)
            assert decode_ws_binary_frame_ex(binary) == (video.stream_id, 1, "image/png", b"live", 345, 0)
            sink = (await c.streams_open("panel", "display", delivery="ws-binary", direction="sink")).stream
            frame = encode_ws_binary_frame(sink.stream_id, 1, "image/png", b"output", pts_ns=456)
            await ws.send_binary(frame)
            async with asyncio.timeout(2):
                while not received:
                    await asyncio.sleep(0.01)
            srv.set_policy(policy())
            await ws.send_binary(frame)
            await asyncio.wait_for(c.session.wait_closed(), 2)
            assert received == [(456, b"output")]
            async with asyncio.timeout(2):
                while not all(srv.streams.get_stream(s.stream_id).closed for s in (video, sink)):
                    await asyncio.sleep(0.01)


async def test_direct_http_sink_checks_the_specific_destination():
    mgr = StreamManager(BlobStore())
    frames = []
    mgr.register_sink("panel", "display", lambda _, data: frames.append(data))
    sid = mgr.open("panel", "display", direction="sink")["streamId"]
    actors = {s: Principal(s, ("read", s)) for s in ["blobs:write", "invoke:other/*", "invoke:panel/display"]}
    listener = await serve_http_octet("127.0.0.1", 0, mgr.blobs, mgr, authenticate_principal=actors.get)
    try:
        url = f"http://127.0.0.1:{listener.address[1]}"
        for token in ("blobs:write", "invoke:other/*"):
            with pytest.raises(BhmsError) as denied:
                await http_octet_push_frame(url, sid, b"wrong", token=token)
            assert denied.value.bhms_code == "UNAUTHORIZED"
        await http_octet_push_frame(url, sid, b"output", token="invoke:panel/display")
        assert frames == [b"output"]
    finally:
        await listener.close()
        await mgr.close(sid)


async def test_sink_grant_is_distinct_from_blob_storage_over_rpc_and_http(tmp_path):
    policy = principals()
    policy["agent-b"]["scopes"] = ["read", "streams:write"]
    policy["stopper"]["scopes"] = ["read", "blobs:write"]
    async with rig(tmp_path, principals_doc=policy) as r:
        worker = await r.client(token=TOKENS["agent-b"], strict=True)
        uploader = await r.client(token=TOKENS["stopper"], strict=True)
        received = []
        r.servers["b"].streams.register_sink("axis-1", "display", lambda _, data: received.append(data))
        with pytest.raises(BhmsError) as denied:
            await worker.blobs_write("YWJj", "image/png")
        assert denied.value.bhms_code == "UNAUTHORIZED"
        with pytest.raises(BhmsError) as denied:
            await uploader.streams_open("b/axis-1", "display", direction="sink")
        assert denied.value.bhms_code == "UNAUTHORIZED"
        stream = (await worker.streams_open("b/axis-1", "display", direction="sink")).stream
        await worker.streams_push(stream.stream_id, "YWJj")
        listener = await r.gateway.listen_http_octet("http://127.0.0.1:0")
        url = f"http://127.0.0.1:{listener.address[1]}"
        with pytest.raises(BhmsError) as denied:
            await http_octet_push_frame(url, stream.stream_id, b"not delivered", token=TOKENS["stopper"])
        assert denied.value.bhms_code == "UNAUTHORIZED"
        await http_octet_push_frame(url, stream.stream_id, b"def", token=TOKENS["agent-b"])
        assert received == [b"abc", b"def"]


async def test_pipe_setup_failure_and_immediate_close_leave_no_open_streams():
    manager = StreamManager(BlobStore(), max_streams=1)
    with pytest.raises(BhmsError, match="maximum active streams"):
        await manager.pipe("cam", "video", "display", "frame")
    assert all(s.closed for s in manager._streams.values())
    manager.max_streams = 2
    info = await manager.pipe("cam", "video", "display", "frame")
    assert await manager.close_pipe(info["pipeId"])
    assert all(s.closed for s in manager._streams.values())


async def test_closed_history_is_bounded_and_does_not_retain_camera_payloads():
    manager = StreamManager(BlobStore())
    active = manager.open("camera", "keep")["streamId"]
    for _ in range(100):
        sid = manager.open("camera", "transient")["streamId"]
        await manager.push("camera", "transient", b"payload", media_type="image/png")
        assert await manager.close(sid)
        assert manager.stats(sid)["buffered"] == 0
        pipe = await manager.pipe("camera", "preview", "screen", "display")
        assert await manager.close_pipe(pipe["pipeId"])
    assert len(manager._streams) == 65 and len(manager._pipes) == 64
    assert not manager.stats(active)["closed"] and manager.pipe_info(pipe["pipeId"])["closed"]
    sink = manager.open("screen", "display", direction="sink")["streamId"]
    await manager.push_sink(sink, b"final", eos=True)
    assert (await manager.pull_raw(sink))[0][1] == b"final"
    await manager.close_all()


async def test_lease_loss_unblocks_a_waiting_producer():
    manager = StreamManager(BlobStore())
    st = manager.open("display", "frame", direction="sink", max_buffered=1,
                      lease_id="lease", drop_policy="block-producer")
    sid = st["streamId"]
    await manager.push_sink(sid, b"first")
    blocked = asyncio.create_task(manager.push_sink(sid, b"second"))
    await asyncio.sleep(0)
    assert not blocked.done()
    manager.on_lease_revoked("lease")
    with pytest.raises(BhmsError, match="closed"):
        await asyncio.wait_for(blocked, 1)
    assert manager.stats(sid)["buffered"] == 0


async def test_gateway_lease_bound_streams_and_cross_server_pipe(tmp_path):
    async with rig(tmp_path) as r:
        owner = await r.client(strict=True)
        worker = await r.client(token=TOKENS["agent-b"], strict=True)
        source, sink = r.servers["a"].streams, r.servers["b"].streams
        received = []
        sink.register_sink("axis-1", "display", lambda frame, data: received.append((frame["mediaType"], data)))
        resources = ["b/" + res for res in r.servers["b"].devices["axis-1"].resources]
        root = (await owner.leases_acquire(resources, 10000)).lease.lease_id
        child = (await owner.leases_delegate(root, "agent-b", allowed_actions=["b/axis-1/display"]))["lease"]["leaseId"]
        with pytest.raises(BhmsError) as denied:
            await worker.streams_open("b/axis-1", "audio", direction="sink", lease_id=child)
        assert denied.value.bhms_code == "UNAUTHORIZED"
        with pytest.raises(BhmsError) as conflict:
            await worker.streams_open("b/axis-1", "display", direction="sink")
        assert conflict.value.bhms_code == "LEASE_CONFLICT"
        stream = (await worker.streams_open("b/axis-1", "display", direction="sink", lease_id=child)).stream
        assert stream.lease_id == child
        local_id = r.gateway.router._stream_routes()[stream.stream_id].local_id
        assert sink.get_stream(local_id).lease_id != child
        with pytest.raises(BhmsError) as denied:
            await owner.streams_push(stream.stream_id, "YWJj")
        assert denied.value.bhms_code == "UNAUTHORIZED"
        blob = (await worker.blobs_write("YWJj", "image/png")).blob
        result = await worker.streams_push(stream.stream_id, blob_id=blob.blob_id)
        assert result["frame"]["deviceId"] == "b/axis-1"
        assert result["creditsRemaining"] > 0 and received == [("image/png", b"abc")]
        pipe = (await worker.streams_pipe("a/axis-1", "camera", "b/axis-1", "display", lease_id=child))["pipe"]
        await source.push("axis-1", "camera", b"123", media_type="image/jpeg")
        async with asyncio.timeout(2):
            while len(received) < 2:
                await asyncio.sleep(0.01)
        assert received[-1] == ("image/jpeg", b"123")
        await worker.leases_release(child)
        async with asyncio.timeout(2):
            while not all(st.closed for m in (source, sink) for st in m._streams.values()):
                await asyncio.sleep(0.01)
        assert r.gateway.streams.pipe_info(pipe["pipeId"])["closed"]
        assert not r.gateway.router._stream_routes()
        with pytest.raises(BhmsError):
            await worker.streams_push(stream.stream_id, "YWJj")
        stream = (await owner.streams_open("b/axis-1", "display", direction="sink", lease_id=root)).stream
        await owner.streams_push(stream.stream_id, "YWJj", eos=True)
        local_id = r.gateway.router._stream_routes()[stream.stream_id].local_id
        assert sink.stats(local_id)["closed"]
        await owner.streams_close(stream.stream_id)
        pipe = (await owner.streams_pipe("a/axis-1", "camera", "b/axis-1", "display", lease_id=root))["pipe"]
        assert (await owner.streams_close(pipe_id=pipe["pipeId"])).closed
        assert not r.gateway.router._stream_routes()
        sink.max_streams = 0
        with pytest.raises(BhmsError) as busy:
            await owner.streams_pipe("a/axis-1", "camera", "b/axis-1", "display", lease_id=root)
        assert busy.value.bhms_code == "BUSY"
        assert all(st.closed for st in source._streams.values())
        assert not r.gateway.router._stream_routes()
        await owner.leases_release(root)


@pytest.mark.parametrize("field,value", [("digest", "sha256:" + "0" * 64), ("source", "infrared")])
async def test_corrupt_frame_ends_pipe_before_dispatch(tmp_path, monkeypatch, field, value):
    async with rig(tmp_path) as r:
        client = await r.client(strict=True)
        received = []
        source, sink = r.servers["a"].streams, r.servers["b"].streams
        sink.register_sink("axis-1", "display", lambda _, data: received.append(data))
        pull = source.pull

        async def corrupt(*args, **kwargs):
            reply = await pull(*args, **kwargs)
            for frame in reply["frames"]:
                frame[field] = value
            return reply

        monkeypatch.setattr(source, "pull", corrupt)
        pipe = (await client.streams_pipe("a/axis-1", "video", "b/axis-1", "display"))["pipe"]
        await source.push("axis-1", "video", b"frame", media_type="image/png")
        async with asyncio.timeout(3):
            while not r.gateway.streams.pipe_info(pipe["pipeId"])["closed"] or r.gateway.router._stream_routes():
                await asyncio.sleep(0.01)
        assert not received


async def test_remove_upstream_closes_both_ends_and_releases_the_entire_grant(tmp_path):
    async with rig(tmp_path) as r:
        owner = await r.client(strict=True)
        source, sink = r.servers["a"].streams, r.servers["b"].streams
        resources = [f"{ns}/{resource}" for ns in ("a", "b")
                     for resource in r.servers[ns].devices["axis-1"].resources]
        lease = (await owner.leases_acquire(resources, 15000)).lease
        single = (await owner.streams_open("b/axis-1", "camera")).stream
        pipe = (await owner.streams_pipe("a/axis-1", "camera", "b/axis-1", "display",
                                         lease_id=lease.lease_id))["pipe"]
        assert len(r.gateway.router._stream_routes()) == 3
        assert await r.gateway.remove_upstream("b")
        assert sorted(r.gateway.catalog) == ["a/axis-1"]
        assert r.gateway.leases.manager.get(lease.lease_id).state == "revoked"
        async with asyncio.timeout(3):
            while not all(st.closed for m in (source, sink) for st in m._streams.values()):
                await asyncio.sleep(0.01)
        assert not r.servers["a"].leases.active() and not r.servers["b"].leases.active()
        assert not r.gateway.store.meta_prefix("uplease:")
        assert not r.gateway.router._stream_routes()
        assert r.gateway.streams.pipe_info(pipe["pipeId"])["closed"]
        with pytest.raises(BhmsError) as exc:
            await owner.streams_pull(single.stream_id)
        assert exc.value.bhms_code != "INTERNAL"
