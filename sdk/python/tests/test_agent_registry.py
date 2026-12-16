import pytest

from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.protocol import schema
from bhms.protocol.canonical import digest
from bhms.server import DeviceServer
from bhms.testing.memory import connect_in_process


def procedure(i):
    return {"bhmsProgram": "2027-01-15", "name": f"calibration_{i}", "description": f"reference{i:03d}",
            "input": {"type": "object", "properties": {}, "additionalProperties": False},
            "maxDurationMs": 2000, "steps": [{"kind": "read", "deviceId": "panel", "property": "power",
                                             "fresh": True, "saveAs": "value"}], "output": {"watts": "${value.value}"}}


@pytest.fixture
async def lab(tmp_path):
    srv = DeviceServer("lab", state_dir=tmp_path, max_page_size=2)
    reads = []
    for device_id in ["panel", "sensor", "station", "reference", "meter"]:
        device = srv.device(device_id, resources=[device_id])
        device.report_alive()

        @device.property(unit="W", evidence="simulated")
        def power() -> float:
            reads.append(4)
            return 4.0

    async with srv, await Client.from_transport(await connect_in_process(srv.rpc), strict=True) as client:
        bridge = AgentBridge(client)
        try:
            programs = sorted([procedure(i) for i in range(9)], key=digest)
            for program in programs:
                info = (await client.programs_register(program)).info
                assert info.digest == digest(program)
            yield bridge, client, programs, reads
        finally:
            await bridge.aclose()


async def test_agent_can_find_a_program_beyond_the_last_device_page_on_a_list_only_server(lab):
    bridge, client, programs, reads = lab
    client.server.capabilities.extensions.pop("io.bhms/registry.v1", None)
    query = {"text": programs[-1]["description"]}
    results = []
    page = await bridge.call("bhms_find", query)
    assert not page.is_error, page.summary
    assert page.data["totalDevices"] == 2 and "at least 2" in page.summary
    for call_number in range(5):
        schema.validate("AgentFindData", page.data)
        assert len(page.summary) <= 200 and not page.data["devices"]
        results.extend(page.data["programs"])
        if "nextProgramCursor" not in page.data:
            break
        assert "program_cursor" in page.summary
        page = await bridge.call("bhms_find", {**query, "program_cursor": page.data["nextProgramCursor"]})
        assert not page.is_error, page.summary
    assert call_number == 1  # four server pages, then the last matching page
    assert [r["digest"] for r in results] == [digest(programs[-1])], page.summary
    assert programs[-1]["name"] in page.summary
    assert not reads


async def test_both_catalogs_exhaust_independently_and_inspection_has_no_effect(lab):
    bridge, client, programs, reads = lab
    devices, saved, args = [], [], {}
    for _ in range(5):
        page = await bridge.call("bhms_find", args)
        assert not page.is_error, page.summary
        schema.validate("AgentFindData", page.data)
        devices.extend(d["deviceId"] for d in page.data["devices"])
        saved.extend(p["digest"] for p in page.data.get("programs", []))
        args = {k: page.data[v] for k, v in [("cursor", "nextCursor"), ("program_cursor", "nextProgramCursor")]
                if v in page.data}
        if not args:
            break
    assert not args
    assert devices == ["meter", "panel", "reference", "sensor", "station"]
    assert saved == [digest(p) for p in programs]
    described = await bridge.call("bhms_describe", {"program_digest": saved[-1]})
    assert not described.is_error, described.summary
    schema.validate("AgentDescribeData", described.data)
    assert described.data["program"] == programs[-1] and described.data["info"]["digest"] == saved[-1]
    assert not reads and not (await client.operations_list()).operations
    run = await bridge.call("bhms_run_program", {"program_digest": saved[-1], "arguments": {}, "operation_key": "one"})
    assert not run.is_error, run.summary
    assert run.data["operation"]["result"]["watts"] == 4.0 and reads == [4]


async def test_inspection_refuses_ambiguous_inputs_and_inconsistent_documents(lab, monkeypatch):
    bridge, client, programs, reads = lab
    requested = digest(programs[0])
    raw = await client.request("programs/get", {"digest": requested})
    requests = []

    async def fake(method, params):
        requests.append((method, params))
        return raw

    monkeypatch.setattr(client, "request", fake)
    args = {"program_digest": requested}
    for extra in ({"names": ["power"]}, {"sections": ["actions"]}, {"device_id": "panel"}, {"topic": "program-grammar"}):
        result = await bridge.call("bhms_describe", {**args, **extra})
        assert result.error["bhmsCode"] == "INVALID_ARGUMENT"
    assert not requests
    info = raw["info"]
    for changes in ({"info": {**info, "name": "renamed"}}, {"info": {**info, "digest": digest(programs[1])}},
                    {"info": info, "program": {**programs[0], "output": {"watts": 99}}}):
        raw.update(changes)
        result = await bridge.call("bhms_describe", args)
        assert result.error["bhmsCode"] == "STALE" and not result.error["mayHaveActed"]
    assert requests == [("programs/get", {"digest": requested})] * 3 and not reads


async def test_explicit_continuation_reports_loss_of_access_and_stalled_pages(lab, monkeypatch):
    from bhms.protocol.errors import BhmsError

    bridge, client, _, reads = lab
    page = await client.programs_list(limit=1)

    async def stalled(**kwargs):
        return page

    async def denied(**kwargs):
        raise BhmsError("UNAUTHORIZED", "registry unavailable")

    args = {"program_cursor": page.next_cursor}
    monkeypatch.setattr(client, "programs_list", stalled)
    assert (await bridge.call("bhms_find", args)).error["bhmsCode"] == "STALE"
    monkeypatch.setattr(client, "programs_list", denied)
    assert (await bridge.call("bhms_find", args)).error["bhmsCode"] == "UNAUTHORIZED"
    assert "programs" not in (await bridge.call("bhms_find", {})).data
    assert not reads


async def test_bounded_search_setting_and_ranking_are_host_controlled(lab):
    _, client, programs, reads = lab
    for invalid in (0, 17, 1.5, True):
        with pytest.raises(ValueError, match="program_search_pages"):
            AgentBridge(client, program_search_pages=invalid)
    query = {"text": "calibration " + programs[-1]["description"]}
    for bound, size in ((1, 2), (4, 8), (16, 9)):
        bridge = AgentBridge(client, program_search_pages=bound)
        try:
            result = await bridge.call("bhms_find", query)
            assert len(result.data["programs"]) == size
            if size == 9:
                assert "nextProgramCursor" not in result.data
                assert result.data["programs"][0]["digest"] == digest(programs[-1])
            else:
                assert result.data["nextProgramCursor"]
            assert (await bridge.call("bhms_find", {"program_search_pages": 16})).is_error
        finally:
            await bridge.aclose()
    assert not reads


async def test_search_filters_and_ranks_before_pagination_with_one_rpc(lab, monkeypatch):
    _, client, programs, reads = lab
    methods = []
    send = client.session.request

    async def trace(method, *args, **kwargs):
        methods.append(method)
        return await send(method, *args, **kwargs)

    monkeypatch.setattr(client.session, "request", trace)
    bridge = AgentBridge(client, program_search_pages=1)
    try:
        text = programs[-1]["description"]
        found = await bridge.call("bhms_find", {"text": text})
        assert not found.is_error, found.summary
        assert [p["digest"] for p in found.data["programs"]] == [digest(programs[-1])]
        assert "nextProgramCursor" not in found.data
        assert methods.count("io.bhms/registry.v1/search") == 1 and "programs/list" not in methods
        ranked = await bridge.call("bhms_find", {"text": f"a CALIBRATION {text}"})
        assert [p["digest"] for p in ranked.data["programs"]] == [digest(programs[-1]), digest(programs[0])]
        assert ranked.data["nextProgramCursor"] and not reads
    finally:
        await bridge.aclose()


async def test_advertised_search_failure_is_visible_and_never_restarts_listing(lab, monkeypatch):
    from bhms.protocol.errors import BhmsError

    bridge, client, _, reads = lab
    send = client.session.request
    methods = []

    async def refuse(method, *args, **kwargs):
        methods.append(method)
        if method == "io.bhms/registry.v1/search":
            raise BhmsError("UNSUPPORTED", "search was removed")
        return await send(method, *args, **kwargs)

    monkeypatch.setattr(client.session, "request", refuse)
    found = await bridge.call("bhms_find", {"text": "calibration"})
    assert found.is_error and found.error["bhmsCode"] == "UNSUPPORTED"
    assert methods.count("io.bhms/registry.v1/search") == 1 and "programs/list" not in methods
    assert not reads


async def test_search_snapshot_is_stable_under_registration_and_cursors_stay_with_the_query(lab):
    from bhms.protocol.errors import BhmsError

    _, client, programs, reads = lab
    text = "a CALIBRATION " + programs[-1]["description"]
    first = await client.programs_search(text, limit=1)
    assert [p.digest for p in first.programs] == [digest(programs[-1])]
    ordinary = await client.programs_list(limit=1)
    for method, args in (("programs/list", {"cursor": first.next_cursor}),
                         ("io.bhms/registry.v1/search", {"cursor": first.next_cursor, "text": "calibration"}),
                         ("io.bhms/registry.v1/search", {"cursor": ordinary.next_cursor, "text": text})):
        with pytest.raises(BhmsError) as caught:
            await client.request(method, args)
        assert caught.value.bhms_code == "INVALID_ARGUMENT" and caught.value.field == "cursor"

    # Insert a highly ranked match and a lower-ranked one during traversal.
    extra = {**procedure(100), "description": programs[-1]["description"]}
    for p in [extra, procedure(101)]:
        await client.programs_register(p)
    seen = []
    cursor = first.next_cursor
    while cursor:
        page = await client.programs_search(text, limit=100, cursor=cursor)
        assert 0 < len(page.programs) <= 2
        seen.extend(p.digest for p in page.programs)
        assert len(seen) < 10
        cursor = page.next_cursor
    assert seen == [digest(p) for p in programs[:-1]]
    new = await client.programs_search(text)
    assert [p.digest for p in new.programs] == sorted([digest(programs[-1]), digest(extra)])
    assert not reads


async def test_search_checks_read_scope_and_rejects_foreign_or_malformed_cursors(tmp_path):
    from contextlib import AsyncExitStack

    from bhms.protocol.errors import BhmsError
    from bhms.runtime.authority import Policy, token_digest
    from bhms.transport.base import Peer

    policy = Policy({role: {"tokens": [token_digest(role)], "scopes": scopes} for role, scopes in (
        ("observer", ["read"]), ("runner", ["programs:run"]))})
    async with DeviceServer("lab", state_dir=tmp_path, policy=policy) as srv, AsyncExitStack() as stack:
        async def connect(role):
            transport = await connect_in_process(srv.rpc, peer=Peer("ws", token=role) if role else None)
            return await stack.enter_async_context(await Client.from_transport(transport, strict=True))

        operator, observer, runner = await connect(None), await connect("observer"), await connect("runner")
        for i in range(3):
            await operator.programs_register({**procedure(i), "steps": [{"kind": "sleep", "durationMs": 1}], "output": {}})
        page = await observer.programs_search("calibration", limit=1)
        assert page.next_cursor
        with pytest.raises(BhmsError, match="read") as denied:
            await runner.programs_search("calibration")
        assert "read" in denied.value.hint
        with pytest.raises(BhmsError) as caught:
            await operator.programs_search("calibration", cursor=page.next_cursor)
        assert caught.value.bhms_code == "INVALID_ARGUMENT" and caught.value.field == "cursor"
        assert "without a cursor" in caught.value.hint and page.next_cursor not in caught.value.hint
        for bad in ({"text": ""}, {"text": "x" * 201}, {"text": "x", "limit": 0}, {"text": "x", "cursor": "abc"},
                    {"text": "x", "principal": "other"}, {"text": "x", "limit": 1001}):
            with pytest.raises(BhmsError) as invalid:
                await observer.request("io.bhms/registry.v1/search", bad)
            assert invalid.value.bhms_code == "INVALID_ARGUMENT"
        assert not (await operator.operations_list()).operations


async def test_search_yields_between_registry_batches(lab, monkeypatch):
    import asyncio

    from bhms.runtime.store import Store

    bridge, client, _, reads = lab
    for i in range(10, 80):
        await client.programs_register(procedure(i))
    page = await client.programs_search("calibration")
    assert page.next_cursor
    # At two entries per page the default bridge uses four search requests at most.
    data = (await bridge.call("bhms_find", {"text": "calibration"})).data
    assert len(data["programs"]) == 8 and data["nextProgramCursor"]
    # A status/stop callback queued while a batch is being read has to run before the next batch.
    pending, observed = [], []
    original = Store.program_info_batch

    def monitored(store, *args):
        assert observed == pending, "the registry scan held the event loop across batches"
        pending.append(args[0])
        asyncio.get_running_loop().call_soon(observed.append, args[0])
        return original(store, *args)

    monkeypatch.setattr(Store, "program_info_batch", monitored)
    assert not (await client.programs_search("nomatch")).programs and not reads
    assert len(pending) > 1


async def test_dense_results_are_capped_at_fifty_and_resume_without_omissions(tmp_path):
    async with DeviceServer("lab", state_dir=tmp_path, max_page_size=17) as srv:
        async with await Client.from_transport(await connect_in_process(srv.rpc), strict=True) as client:
            expected = []
            for i in range(75):
                doc = {**procedure(i), "steps": [{"kind": "sleep", "durationMs": 1}], "output": {}}
                expected.append((await client.programs_register(doc)).info.digest)
            bridge = AgentBridge(client)
            try:
                query = {"text": "calibration"}
                first = (await bridge.call("bhms_find", query)).data
                rest = (await bridge.call("bhms_find", {**query, "program_cursor": first["nextProgramCursor"]})).data
                assert len(first["programs"]) == 50 and len(rest["programs"]) == 25
                assert [p["digest"] for p in first["programs"] + rest["programs"]] == sorted(expected)
                assert "nextProgramCursor" not in rest and not rest["devices"]
            finally:
                await bridge.aclose()


@pytest.mark.parametrize("ranked", [True, False])
async def test_host_page_limit_applies_to_both_catalogs_and_the_count(lab, ranked):
    _, client, programs, reads = lab
    for invalid in (0, 51, 1.5, True):
        with pytest.raises(ValueError, match="catalog_page_size"):
            AgentBridge(client, catalog_page_size=invalid)
    if not ranked:
        for feature in ("io.bhms/catalog.v1", "io.bhms/registry.v1"):
            client.server.capabilities.extensions.pop(feature, None)
    bridge = AgentBridge(client, catalog_page_size=1)
    try:
        for query in ({}, {"text": "calibration panel sensor reference meter station"}):
            args = dict(query)
            devices, found = [], []
            for _ in range(10):
                page = await bridge.call("bhms_find", args)
                assert not page.is_error
                data = page.data
                assert len(data["devices"]) <= 1 and len(data.get("programs", [])) <= 1
                devices.extend(d["deviceId"] for d in data["devices"])
                found.extend(p["digest"] for p in data.get("programs", []))
                args = dict(query)
                if "nextCursor" in data:
                    args["cursor"] = data["nextCursor"]
                if "nextProgramCursor" in data:
                    args["program_cursor"] = data["nextProgramCursor"]
                if args == query:
                    break
            assert sorted(devices) == ["meter", "panel", "reference", "sensor", "station"]
            assert sorted(found) == sorted(map(digest, programs))
        miss = await bridge.call("bhms_find", {"text": "calibration", "capability": "measurement.*"})
        assert miss.data["totalDevices"] == 1 and "at least 1" in miss.summary
        assert "text alone" in miss.summary and "program_cursor" in miss.summary and len(miss.summary) <= 200
        assert (await bridge.call("bhms_find", {"limit": 10})).is_error
        assert not reads
    finally:
        await bridge.aclose()
