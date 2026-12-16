"""Device list order and agent relevance must both survive paging."""
import pytest

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.protocol.catalog import CATALOG_EXTENSION, CATALOG_METHOD
from bhms.protocol.errors import BhmsError
from bhms.protocol.registry import REGISTRY_EXTENSION
from bhms.protocol.types import to_wire
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process
from helpers.gateway_rig import TOKENS, rig

QUERY = "a meter IRIS"


@pytest.fixture
async def lab(tmp_path):
    srv = DeviceServer("light", state_dir=tmp_path, programs=False, max_page_size=2)
    for uid in ("zz", "a", "b", "Z", "z", "d"):
        name = "Iris" if uid.startswith("z") else "Pine"
        dev = srv.device(uid, name=name + " meter", tags=[name], capabilities=["lab.optics.light"])
        dev.report_alive()
    async with srv, await Client.from_transport(await connect_in_process(srv.rpc), strict=True) as client:
        yield srv, client


async def test_catalog_search_and_core_list_order_are_distinct(lab, monkeypatch):
    _, client = lab
    assert client.server.capabilities.programs is None
    assert [d.device_id async for d in client.iter_devices(filter={"text": QUERY})] == ["Z", "a", "b", "d", "z", "zz"]
    selected = await client.devices_search(QUERY, tag="Iris", status="online", capability="lab.optics.*")
    assert [d.device_id for d in selected.devices] == ["z", "zz"] and not selected.next_cursor
    assert not (await client.devices_search(QUERY, tag="Iris", capability="lab.other.*")).devices
    requests = []
    request = client.session.request

    async def trace(method, *args, **kwargs):
        requests.append(method)
        return await request(method, *args, **kwargs)

    monkeypatch.setattr(client.session, "request", trace)
    bridge = AgentBridge(client)
    try:
        ids, args = [], {"text": QUERY}
        for i in range(3):
            result = await bridge.call("bhms_find", args)
            assert not result.is_error, result.summary
            ids.extend(d["deviceId"] for d in result.data["devices"])
            if i < 2:
                args["cursor"] = result.data["nextCursor"]
        assert "nextCursor" not in result.data
        assert ids == ["z", "zz", "Z", "a", "b", "d"] and requests == [CATALOG_METHOD] * 3
    finally:
        await bridge.aclose()


async def test_changed_filters_and_matching_membership_require_a_new_search(lab):
    srv, client = lab
    start = await client.devices_search(QUERY, limit=1)
    cursor = start.next_cursor
    assert cursor
    ordinary = await client.devices_list(limit=1)
    for args in ({"text": "meter", "cursor": cursor}, {"text": QUERY, "tag": "Iris", "cursor": cursor},
                 {"text": QUERY, "cursor": ordinary.next_cursor}):
        with pytest.raises(BhmsError) as refused:
            await client.devices_search(**args)
        assert refused.value.bhms_code == "INVALID_ARGUMENT" and refused.value.field == "cursor"
    with pytest.raises(BhmsError):
        await client.devices_list(cursor=cursor)
    srv.device("new", name="other instrument")
    assert [d.device_id for d in (await client.devices_search(QUERY, cursor=cursor)).devices] == ["zz", "Z"]
    srv.device("fresh", name="Iris meter")
    with pytest.raises(BhmsError) as stale:
        await client.devices_search(QUERY, cursor=cursor)
    assert stale.value.field == "cursor" and "Restart" in stale.value.hint
    for invalid in ({}, {"filter": {}}, {"filter": {"text": ""}}, {"filter": {"text": "meter"}, "limit": 0}):
        with pytest.raises(BhmsError) as bad:
            await client.request(CATALOG_METHOD, invalid)
        assert bad.value.bhms_code == "INVALID_ARGUMENT" and bad.value.hint


async def test_gateway_search_matches_served_ids_visibility_and_owner(tmp_path):
    async with rig(tmp_path, names=("first", "last"), gateway_kw={"max_page_size": 1}) as r:
        client = await r.client(strict=True)
        other = await r.client(token=TOKENS["agent-b"])
        stop = await r.client(token=TOKENS["stopper"])
        text = "axis last/axis-1"
        assert [d.device_id async for d in client.iter_devices(filter={"text": text})] == ["first/axis-1", "last/axis-1"]
        page = await client.devices_search(text)
        assert page.next_cursor and [d.device_id for d in page.devices] == ["last/axis-1"]
        listed = await client.devices_list(filter={"text": "last/axis-1"})
        assert to_wire(listed.devices) == to_wire(page.devices)
        denied = await stop.devices_search(text)
        assert denied.devices == [] and denied.next_cursor is None
        with pytest.raises(BhmsError) as bad:
            await other.devices_search(text, cursor=page.next_cursor)
        assert bad.value.field == "cursor"
        # The mounted servers also support search. Their advertisements are local to them.
        for ext in (CATALOG_EXTENSION, REGISTRY_EXTENSION):
            assert client.server.capabilities.extensions[ext]["ownerEpoch"] == client.server.epoch
            r.gateway._extensions.pop(ext)
            assert ext not in r.gateway._aggregated_extensions()
            client.server.capabilities.extensions[ext]["ownerEpoch"] = "different-epoch"
        with pytest.raises(BhmsError) as unsupported:
            await client.devices_search(text)
        assert unsupported.value.bhms_code == "UNSUPPORTED"
        bridge = AgentBridge(client)
        try:
            fallback = await bridge.call("bhms_find", {"text": text})
            assert not fallback.is_error and fallback.data["devices"][0]["deviceId"] == "first/axis-1"
        finally:
            await bridge.aclose()


async def test_empty_nonterminal_page_is_not_a_miss(lab, monkeypatch):
    _, client = lab
    rpc = client.session.request
    requests = []

    async def sparse(method, params, **kwargs):
        requests.append(method)
        if method == CATALOG_METHOD and "cursor" not in params:
            return {"resultType": "complete", "devices": [], "nextCursor": "resume"}
        if method == CATALOG_METHOD:
            params = dict(params)
            assert params.pop("cursor") == "resume"
        return await rpc(method, params, **kwargs)

    monkeypatch.setattr(client.session, "request", sparse)
    bridge = AgentBridge(client, catalog_page_size=1)
    try:
        first = await bridge.call("bhms_find", {"text": QUERY})
        assert first.data == {"devices": [], "nextCursor": "resume"}
        assert "nextCursor" in first.summary and "no arguments" not in first.summary
        second = await bridge.call("bhms_find", {"text": QUERY, "cursor": "resume"})
        assert second.data["devices"][0]["deviceId"] == "z"
        assert requests == [CATALOG_METHOD, CATALOG_METHOD]
    finally:
        await bridge.aclose()


@pytest.mark.parametrize("member", ["devices", "operations", "programs"])
async def test_list_iterator_stops_before_yielding_a_cyclic_page(lab, monkeypatch, member):
    from types import SimpleNamespace

    _, client = lab
    cursors = iter(["a", "b", "a"])

    async def cyclic(method, **kwargs):
        assert method == member + "/list"
        return SimpleNamespace(**{member: [kwargs["cursor"]], "next_cursor": next(cursors)})

    monkeypatch.setattr(client, "_call", cyclic)
    pages = getattr(client, "iter_" + member)()
    assert await anext(pages) is None
    assert await anext(pages) == "a"
    with pytest.raises(BhmsError) as caught:
        await anext(pages)
    assert caught.value.bhms_code == "STALE" and caught.value.field == "cursor"
