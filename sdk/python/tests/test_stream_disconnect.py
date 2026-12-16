"""Explicit stream lifetime on persistent connections, including a lost open reply."""
import asyncio

import pytest

from bhms import DeviceServer, Policy, token_digest
from bhms.bridges.core import AgentBridge
from bhms.client import Client
from bhms.protocol.errors import BhmsError
from bhms.protocol.stream_support import STREAM_EXTENSION
from helpers.gateway_rig import TOKENS, rig


async def eventually(check):
    async with asyncio.timeout(3):
        while not check():
            await asyncio.sleep(.005)


async def test_device_disconnect_runs_sink_hook_and_keeps_the_same_users_other_session(tmp_path):
    policy = Policy({"operator": {"tokens": [token_digest("test")], "scopes": ["read", "streams:write"]}})
    async with DeviceServer("monitor", state_dir=tmp_path, policy=policy) as srv:
        srv.device("panel", resources=["screen"]).report_alive()
        stopped = []
        srv.streams.register_sink("panel", "display", lambda *_: None,
                                  on_stop=lambda sid, reason: stopped.append((sid, reason)))
        listener = await srv.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        async with await Client.connect(url, token="test", strict=True) as viewer:
            held = (await viewer.streams_open("panel", "preview", close_on_disconnect=True)).stream.stream_id
            async with await Client.connect(url, token="test", strict=True) as owner:
                assert owner.supports_stream_cleanup
                sink = (await owner.streams_open("panel", "display", direction="sink", close_on_disconnect=True)).stream
                assert sink.close_on_disconnect
                await owner.streams_push(sink.stream_id, "YQ==")
                assert srv.streams.get_stream(sink.stream_id).binary_session is None
            await eventually(lambda: stopped)
            assert stopped == [(sink.stream_id, "disconnect")]
            assert not (await viewer.streams_stats(held)).stats.closed
            await viewer.streams_close(held)
        assert all(st.closed and st.disconnect is None for st in srv.streams._streams.values())


async def test_http_handles_remain_explicit(tmp_path):
    async with rig(tmp_path) as r:
        client = await r.client(token=TOKENS["agent-b"], http=True, strict=True)
        assert not client.supports_stream_cleanup
        with pytest.raises(BhmsError, match="cleanup"):
            await client.streams_open("a/axis-1", "trace", close_on_disconnect=True)
        with pytest.raises(BhmsError) as err:
            await client.request("streams/open", {"deviceId": "a/axis-1", "source": "trace", "closeOnDisconnect": True})
        assert err.value.bhms_code == "UNSUPPORTED"
        assert not r.servers["a"].streams._streams
        stream = (await client.streams_open("a/axis-1", "trace")).stream
        assert stream.close_on_disconnect is None
        assert not (await client.streams_stats(stream.stream_id)).stats.closed
        assert (await client.streams_close(stream.stream_id)).closed


@pytest.mark.parametrize("legacy", [False, True])
async def test_abandoned_open_never_keeps_a_slot(tmp_path, monkeypatch, legacy):
    async with rig(tmp_path, gateway_kw={"max_concurrent_streams": 1}) as r:
        client = await r.client(strict=True)
        up = r.gateway.upstreams["a"]
        if legacy:
            up.capabilities["extensions"].pop(STREAM_EXTENSION)
        send = up.call
        arrived, release = asyncio.Event(), asyncio.Event()

        async def delayed(method, params, **kw):
            if method == "streams/open":
                assert ("closeOnDisconnect" in params) == (not legacy)
            reply = await send(method, params, **kw)
            if method == "streams/open":
                arrived.set()
                await release.wait()
            return reply

        monkeypatch.setattr(up, "call", delayed)
        pending = asyncio.create_task(client.streams_open("a/axis-1", "trace", close_on_disconnect=True))
        try:
            await asyncio.wait_for(arrived.wait(), 3)
            await client.close()
            await eventually(lambda: not r.gateway.rpc.sessions)
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
        await eventually(lambda: not r.gateway.streams._remote_streams)
        assert all(s.closed for s in r.servers["a"].streams._streams.values())
        assert not r.gateway.router._stream_sessions and not r.gateway.router._stream_bindings
        next_client = await r.client(strict=True)
        handle = (await next_client.streams_open("a/axis-1", "trace", close_on_disconnect=True)).stream.stream_id
        await r.servers["a"].streams.push("axis-1", "trace", b"next", media_type="text/plain")
        assert len((await next_client.streams_pull(handle)).frames) == 1
        await next_client.close()
        await eventually(lambda: not r.gateway.streams._remote_streams)


@pytest.mark.parametrize("failed", ["a", "b"])
async def test_stalled_instrument_cannot_be_replaced_by_an_empty_local_queue(tmp_path, monkeypatch, failed):
    async with rig(tmp_path) as r:
        client = await r.client(strict=True)
        monkeypatch.setattr(r.gateway.upstreams[failed], "status", "stalled")
        for call in (client.streams_open(f"{failed}/axis-1", "video"),
                     client.streams_pipe("a/axis-1", "video", "b/axis-1", "display")):
            with pytest.raises(BhmsError) as err:
                await call
            assert err.value.bhms_code == "DEVICE_UNAVAILABLE" and not err.value.may_have_acted
        assert not r.gateway.streams._streams and not r.gateway.router._stream_routes()
        assert all(st.closed for srv in r.servers.values() for st in srv.streams._streams.values())


@pytest.mark.parametrize("problem", ["none", "source", "digest", "timeout", "nested"])
async def test_frame_tool_uses_a_single_verified_latest_frame(tmp_path, monkeypatch, problem):
    async with rig(tmp_path) as r:
        client = await r.client(strict=True)
        bridge = AgentBridge(client, stream_tools=True)
        pull = client.streams_pull
        queues = r.servers["a"].streams

        async def read(stream_id, **options):
            st, = [s for s in queues._streams.values() if not s.closed]
            assert st.disconnect and st.max_buffered == 1
            if problem != "timeout":
                for payload in (b"first", b"second"):
                    await queues.push("axis-1", "trace", payload,
                                      media_type="text/plain" if problem == "nested" else "image/png",
                                      metadata={"other": {"dataBase64": "YQ==", "mediaType": "image/png"}})
            result = await pull(stream_id, **options)
            if problem in ("source", "digest"):
                wrong = "other" if problem == "source" else "sha256:" + "0" * 64
                result.frames[0] = result.frames[0].model_copy(update={problem: wrong})
            return result

        monkeypatch.setattr(client, "streams_pull", read)
        try:
            result = await bridge.call("bhms_capture_frame", {"device_id": "a/axis-1", "stream": "trace", "timeout_ms": 100})
            assert result.is_error == (problem not in ("none", "nested")), result
            if not result.is_error:
                assert result.data["frame"]["sequence"] == 2 and result.data["dropped"] == 1
            assert result.images == ((("c2Vjb25k", "image/png"),) if problem == "none" else ())
            assert not r.gateway.router._stream_routes() and not r.gateway.router._stream_sessions
            assert all(st.closed and not st.buffer for st in queues._streams.values())
        finally:
            await bridge.aclose()


def test_stream_declarations_change_the_description_and_keep_separate_directions():
    from bhms.bridges.core import tool_definitions
    from bhms.bridges.render import signature_block
    from bhms.server.device import Device

    dev = Device(None, "panel", extensions={"org.example/screen": {"version": 1}})
    initial = dev.description()
    dev.stream("panel_view", media_type="image/png", description="Sensor view")
    source = dev.description()
    dev.sink("panel_view", media_type="image/jpeg", description="Display input")
    updated = dev.description()
    assert len({d["digest"] for d in (initial, source, updated)}) == 3
    assert STREAM_EXTENSION not in initial["extensions"]
    assert not source["extensions"][STREAM_EXTENSION]["sinks"]
    assert updated["extensions"] == {
        "org.example/screen": {"version": 1},
        STREAM_EXTENSION: {
            "sources": {"panel_view": {"mediaType": "image/png", "description": "Sensor view"}},
            "sinks": {"panel_view": {"mediaType": "image/jpeg", "description": "Display input"}},
        },
    }
    text = signature_block(updated)
    assert "stream sources: panel_view" in text and "stream sinks: panel_view" in text
    assert "Display input" not in text
    for modes in (["blob-ref"], ["inline-base64", "blob-ref"]):
        tools = tool_definitions({"streams": {"transports": modes}}, include_stream_tools=True)
        assert any(t.name == "bhms_capture_frame" for t in tools) == ("inline-base64" in modes)
