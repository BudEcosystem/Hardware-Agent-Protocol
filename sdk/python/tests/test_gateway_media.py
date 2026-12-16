"""Two independent cameras are allowed to mint the same opaque local blob ID."""
import asyncio
import secrets
from contextlib import aclosing
from types import SimpleNamespace

import pytest

from bhms import Schema
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway
from bhms.protocol.errors import BhmsError
from bhms.runtime import streams
from bhms.transport.http_octet import http_octet_get_blob, http_octet_pull_frame
from helpers import gateway_rig
from helpers.gateway_rig import TOKENS, rig

IMAGE = Schema({"type": "object", "additionalProperties": True})


@pytest.fixture
def cameras(monkeypatch):
    original = gateway_rig.build
    captures = []

    def build(*args, **kwargs):
        server, axis = original(*args, **kwargs)
        name = kwargs["name"]
        dev = server.device("camera", resources=["sensor"])
        dev.report_alive()
        server.device("side", resources=["side-sensor"]).report_alive()
        blob = {}

        def image():
            if not blob:
                with monkeypatch.context() as patch:
                    patch.setattr(streams, "secrets", SimpleNamespace(token_hex=lambda _: "same"))
                    blob.update(server.blobs.write(name.encode(), "image/png"))
                assert blob["blobId"] == "blob-same"
            return blob

        @dev.property(schema=IMAGE, evidence="simulated", observable=True)
        def frame():
            return image()

        @dev.property(schema=IMAGE, evidence="simulated", read_effect="transaction", requires_lease=False)
        def fifo():
            captures.append(name)
            return image()

        @dev.action(effect="none", idempotency="idempotent")
        def snap(ctx) -> IMAGE:
            captures.append(name)
            return {"frames": [image()]}

        @dev.action(effect="none", idempotency="idempotent")
        def inspect(ctx, blobId: str) -> IMAGE:
            return {"text": server.blobs.read(blobId)[1].decode()}

        return server, axis

    monkeypatch.setattr(gateway_rig, "build", build)
    return captures


async def test_two_cameras_one_local_id_never_cross_routes(tmp_path, cameras):
    async with rig(tmp_path) as r:
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        other = await r.client(strict=True)
        async with aclosing(AgentBridge(viewer)) as bridge:
            for name, encoded in (("b", "dXAtYg=="), ("a", "dXAtYQ==")):
                result = await bridge.call("bhms_read", {"device_id": name + "/camera", "property": "frame", "fresh": True})
                assert result.images == ((encoded, "image/png"),), result
        first = (await viewer.properties_read("b/camera", "fifo", fresh=True)).observation
        retained = (await other.properties_read("b/camera", "fifo")).observation
        assert first.sequence == retained.sequence and cameras == ["up-b"]
        key = first.value["blobId"]
        assert key != retained.value["blobId"] and key.startswith("gblob-")
        assert (await other.blobs_read(retained.value["blobId"])).data_base64 == "dXAtYg=="
        with pytest.raises(BhmsError):
            await other.blobs_read(key)
        with pytest.raises(BhmsError):
            await viewer.blobs_read("blob-same")
        with pytest.raises(BhmsError):
            await viewer.actions_invoke("b/camera", "inspect", {"blobId": "blob-same"})
        with pytest.raises(BhmsError):
            await viewer.blobs_delete(key)
        web = await r.gateway.listen_http_octet("http://127.0.0.1:0")
        base = f"http://127.0.0.1:{web.address[1]}"
        assert await http_octet_get_blob(base, key, token=TOKENS["agent-b"], offset=3, length=1) == ("image/png", b"b")
        with pytest.raises(BhmsError):
            await http_octet_get_blob(base, retained.value["blobId"], token=TOKENS["agent-b"])
        r.servers["b"].blobs.delete("blob-same")
        with pytest.raises(BhmsError):
            await viewer.blobs_read(key)
        assert r.servers["a"].blobs.read("blob-same")[1] == b"up-a"


async def test_gateway_rejects_shm_before_allocating_an_unusable_upstream_stream(tmp_path, cameras):
    async with rig(tmp_path) as r:
        viewer = await r.client(strict=True)
        assert "unix-shm" not in viewer.server.capabilities.streams.transports
        with pytest.raises(BhmsError) as unsupported:
            await viewer.streams_open("a/camera", "video", delivery="unix-shm")
        assert unsupported.value.bhms_code == "UNSUPPORTED"
        assert not r.servers["a"].streams._streams


async def test_blob_frame_is_projected_for_the_stream_viewer(tmp_path, cameras):
    async with rig(tmp_path) as r:
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        other = await r.client(strict=True)
        stream = (await viewer.streams_open("a/camera", "video", delivery="blob-ref")).stream
        await r.servers["a"].streams.push("camera", "video", b"frame", media_type="image/png")
        pulled = await viewer.streams_pull(stream.stream_id, max_frames=1, timeout_ms=500)
        assert len(pulled.frames) == 1
        key = pulled.frames[0].blob_id
        assert key.startswith("gblob-")
        assert (await viewer.blobs_read(key)).data_base64 == "ZnJhbWU="
        with pytest.raises(BhmsError):
            await other.blobs_read(key)
        assert (await viewer.streams_close(stream.stream_id)).closed


@pytest.mark.parametrize("field,value", [("deviceId", "side"), ("source", "infrared")])
@pytest.mark.parametrize("stage", ["open", "inline-base64", "blob-ref"])
async def test_stream_rejects_wrong_camera_or_source(tmp_path, cameras, monkeypatch, field, value, stage):
    async with rig(tmp_path) as r:
        viewer = await r.client(strict=True)
        upstream = r.gateway.upstreams["a"]
        call = upstream.call

        async def misroute(method, *args, **kwargs):
            reply = await call(method, *args, **kwargs)
            if method == "streams/open" and stage == "open":
                reply["stream"][field] = value
            if method == "streams/pull":
                for frame in reply["frames"]:
                    frame[field] = value  # Stream ID and digest still match.
            return reply

        monkeypatch.setattr(upstream, "call", misroute)
        if stage == "open":
            with pytest.raises(BhmsError, match="producer"):
                await viewer.streams_open("a/camera", "video")
            assert not r.gateway.router._streams_map
            return
        stream = (await viewer.streams_open("a/camera", "video", delivery=stage)).stream
        await r.servers["a"].streams.push("camera", "video", b"frame", media_type="image/png")
        with pytest.raises(BhmsError, match="producer"):
            await viewer.streams_pull(stream.stream_id, timeout_ms=500)
        assert (await viewer.streams_close(stream.stream_id)).closed


async def test_duplicate_open_on_one_server_cannot_share_another_viewers_queue(tmp_path, cameras, monkeypatch):
    async with rig(tmp_path) as r:
        viewer = await r.client(strict=True)
        other = await r.client(token=TOKENS["agent-b"], strict=True)
        upstream = r.gateway.upstreams["a"]
        call = upstream.call
        saved = None

        async def repeat_open(method, *args, **kwargs):
            nonlocal saved
            if method != "streams/open":
                return await call(method, *args, **kwargs)
            if saved is None:
                saved = await call(method, *args, **kwargs)
            return saved

        monkeypatch.setattr(upstream, "call", repeat_open)
        first = (await viewer.streams_open("a/camera", "video")).stream
        with pytest.raises(BhmsError, match="in use"):
            await other.streams_open("a/camera", "video")
        await r.servers["a"].streams.push("camera", "video", b"frame", media_type="image/png")
        frame, = (await viewer.streams_pull(first.stream_id, timeout_ms=500)).frames
        assert frame.data_base64 == "ZnJhbWU="
        assert (await viewer.streams_close(first.stream_id)).closed


async def test_identical_stream_ids_on_two_servers_remain_independent(tmp_path, cameras, monkeypatch):
    async with rig(tmp_path) as r:
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        with monkeypatch.context() as patch:
            def mint(size):
                return "same" if size == 10 else secrets.token_hex(size)

            patch.setattr(streams, "secrets", SimpleNamespace(token_hex=mint))
            a = (await viewer.streams_open("a/camera", "video", delivery="inline-base64")).stream
            b = (await viewer.streams_open("b/camera", "video", delivery="http-octet")).stream
        assert all(server.streams.get_stream("str-same") for server in r.servers.values())
        assert a.stream_id != b.stream_id
        for name in ("a", "b"):
            await r.servers[name].streams.push("camera", "video", name.encode(), media_type="image/png")
        frame, = (await viewer.streams_pull(a.stream_id, timeout_ms=500)).frames
        assert (frame.stream_id, frame.device_id, frame.data_base64) == (a.stream_id, "a/camera", "YQ==")
        assert (await viewer.streams_close(a.stream_id)).closed
        assert (await viewer.streams_stats(b.stream_id)).stats.buffered == 1
        web = await r.gateway.listen_http_octet("http://127.0.0.1:0")
        base = f"http://127.0.0.1:{web.address[1]}"
        header, raw = await http_octet_pull_frame(base, b.stream_id, token=TOKENS["agent-b"])
        assert (header["streamId"], header["deviceId"], raw) == (b.stream_id, "b/camera", b"b")
        assert (await viewer.streams_close(b.stream_id)).closed
        assert all(server.streams.stats("str-same")["closed"] for server in r.servers.values())


async def test_streams_and_pipes_belong_to_the_opening_principal(tmp_path, cameras):
    async with rig(tmp_path) as r:
        owner = await r.client(strict=True)
        other = await r.client(token=TOKENS["agent-b"], strict=True)
        sid = (await owner.streams_open("a/camera", "video", delivery="blob-ref")).stream.stream_id
        web = await r.gateway.listen_http_octet("http://127.0.0.1:0")
        base = f"http://127.0.0.1:{web.address[1]}"
        await r.servers["a"].streams.push("camera", "video", b"frame", media_type="image/png")
        with pytest.raises(BhmsError, match="principal"):
            await http_octet_pull_frame(base, sid, token=TOKENS["agent-b"])
        for call in (other.streams_pull, other.streams_stats, other.streams_close):
            with pytest.raises(BhmsError, match="principal"):
                await call(sid)
        assert (await owner.streams_stats(sid)).stats.buffered == 1
        assert (await owner.streams_close(sid)).closed
        sink = (await owner.streams_open("b/camera", "display", direction="sink")).stream
        with pytest.raises(BhmsError, match="principal"):
            await other.streams_push(sink.stream_id, "YWJj")
        assert (await owner.streams_close(sink.stream_id)).closed
        pipe = (await owner.streams_pipe("a/camera", "video", "b/camera", "display"))["pipe"]
        with pytest.raises(BhmsError, match="principal"):
            await other.streams_close(pipe_id=pipe["pipeId"])
        assert (await owner.streams_close(pipe_id=pipe["pipeId"])).closed


async def test_projected_action_replay_upload_and_subscription(tmp_path, cameras):
    async with rig(tmp_path) as r:
        viewer = await r.client(token=TOKENS["agent-b"], strict=True)
        other = await r.client(strict=True)
        capture = await viewer.actions_invoke("b/camera", "snap", {}, operation_key="image", wait_ms=2000)
        key = capture.operation.result["frames"][0]["blobId"]
        assert key.startswith("gblob-op-")
        r.gateway.router.media.routes.clear()
        replay = await viewer.actions_invoke("b/camera", "snap", {}, operation_key="image", wait_ms=2000)
        assert replay.replayed and replay.operation.result == capture.operation.result and cameras == ["up-b"]
        assert (await viewer.blobs_read(key)).data_base64 == "dXAtYg=="
        with pytest.raises(BhmsError):
            await other.blobs_read(key)
        upload = (await viewer.blobs_write("YWJj", "text/plain", target_device_id="b/camera")).blob
        args = {"blobId": upload.blob_id}
        read = await viewer.actions_invoke("b/camera", "inspect", args, wait_ms=2000)
        assert read.operation.result == {"text": "abc"} and read.operation.arguments == args
        with pytest.raises(BhmsError):
            await viewer.actions_invoke("a/camera", "inspect", args, wait_ms=2000)
        with pytest.raises(BhmsError):
            await other.blobs_delete(upload.blob_id)
        assert (await viewer.blobs_delete(upload.blob_id)).deleted
        watch = [{"deviceId": "b/camera", "property": "frame", "minIntervalMs": 100}]
        async with await viewer.subscribe(observations=watch) as subscription:
            notification = await asyncio.wait_for(anext(aiter(subscription)), 4)
            frame = notification.params.observation.value["blobId"]
            assert (await viewer.blobs_read(frame)).data_base64 == "dXAtYg=="
            with pytest.raises(BhmsError):
                await other.blobs_read(frame)


async def test_image_replay_survives_gateway_restart_and_rejects_a_different_source(tmp_path, cameras):
    async with rig(tmp_path) as r:
        viewer = await r.client(strict=True)
        capture = await viewer.actions_invoke("b/camera", "snap", {}, operation_key="image", wait_ms=2000)
        key = capture.operation.result["frames"][0]["blobId"]
        await viewer.close()
        await r.gateway.close()
        async with Gateway(r.gateway.config) as gateway:
            await gateway.listen(r.socket)
            async with await Client.connect(r.socket, strict=True) as fresh:
                replay = await fresh.actions_invoke("b/camera", "snap", {}, operation_key="image", wait_ms=2000)
                assert replay.replayed and replay.operation.result == capture.operation.result
                assert (await fresh.blobs_read(key)).data_base64 == "dXAtYg==" and cameras == ["up-b"]
                upstream = gateway.upstreams["b"]
                epoch = upstream.epoch
                upstream.epoch = "another-instrument"
                try:
                    with pytest.raises(BhmsError) as failed:
                        await fresh.blobs_read(key)
                    assert failed.value.bhms_code == "DEVICE_UNAVAILABLE"
                finally:
                    upstream.epoch = epoch


async def test_corrupt_picture_and_expired_reference_never_project(tmp_path, cameras, monkeypatch):
    async with rig(tmp_path) as r:
        viewer = await r.client(strict=True)
        key = (await viewer.properties_read("b/camera", "frame")).observation.value["blobId"]
        upstream = r.gateway.upstreams["b"]
        call = upstream.call
        seen = []

        async def corrupt(method, *args, **kwargs):
            response = await call(method, *args, **kwargs)
            if method == "blobs/read":
                seen.append(method)
                response["dataBase64"] = "dXAtYQ=="  # up-a, correct length but wrong digest
            return response

        monkeypatch.setattr(upstream, "call", corrupt)
        with pytest.raises(BhmsError, match="integrity"):
            await viewer.blobs_read(key)
        r.gateway.router.media.routes[key]["expires"] = 0
        with pytest.raises(BhmsError) as expired:
            await viewer.blobs_read(key)
        assert expired.value.bhms_code == "INVALID_ARGUMENT" and seen == ["blobs/read"]
