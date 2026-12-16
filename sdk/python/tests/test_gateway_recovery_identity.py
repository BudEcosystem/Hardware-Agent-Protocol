"""A retried relative motion can act twice if its upstream key changes namespaces."""
import asyncio

import pytest

from bhms.client import Client
from bhms.gateway import Gateway
from bhms.protocol.lookup import LOOKUP_METHOD
from bhms.runtime.authority import Policy
from helpers.gateway_rig import UID, rig


async def lose_reply(r, client, monkeypatch):
    up = r.gateway.upstreams["a"]
    call = up.call
    r.axes["a"].gate.set()

    async def drop(method, params, **options):
        if method == LOOKUP_METHOD:  # the link stays down through the first automatic reconciliation
            raise asyncio.TimeoutError("lost link")
        if method != "actions/invoke":
            return await call(method, params, **options)
        await call(method, {**params, "waitMs": 1000}, **options)
        raise asyncio.TimeoutError("lost reply")

    monkeypatch.setattr(up, "call", drop)
    result = await client.actions_invoke("a/axis-1", "slow", {"distance": 3}, operation_key="relative")
    assert result.operation.state == "unknown" and r.axes["a"].position == 3
    return result.operation.operation_id


async def test_restarting_under_a_different_upstream_principal_cannot_move_twice(tmp_path, monkeypatch):
    async with rig(tmp_path, names=("a",)) as r:
        client = await r.client(strict=True)
        oid = await lose_reply(r, client, monkeypatch)
        epoch = r.gateway.upstreams["a"].epoch
        await client.close()
        await r.gateway.close()
        r.servers["a"].set_policy(Policy({"new-owner": {"uids": [UID], "scopes": ["admin"], "gateway": True}}))
        async with Gateway(r.gateway.config) as gateway:
            await gateway.listen(r.socket)
            up = gateway.upstreams["a"]
            assert up.epoch == epoch and up.principal_id == "new-owner"
            async with await Client.connect(r.socket, strict=True) as fresh:
                await gateway.router.reconcile(gateway.journal.get(oid))
                result = (await fresh.actions_invoke("a/axis-1", "slow", {"distance": 3},
                                                    operation_key="relative")).operation
                actual = (await fresh.operations_get(oid)).operation
                assert r.axes["a"].commands["slow"] == 1 and r.axes["a"].position == 3
                assert result.operation_id == oid and result.state == actual.state == "unknown"


@pytest.mark.parametrize("change", ["principal_id", "server_name", "epoch"])
async def test_no_cancel_or_read_of_a_different_servers_operation(tmp_path, monkeypatch, change):
    async with rig(tmp_path, names=("a",)) as r:
        client = await r.client(strict=True)
        up = r.gateway.upstreams["a"]
        op = (await client.actions_invoke("a/axis-1", "slow", {"distance": 3}, operation_key="started")).operation
        calls = []
        call = up.call

        async def track(method, params, **options):
            if method.startswith("operations/"):
                calls.append(method)
            return await call(method, params, **options)

        monkeypatch.setattr(up, "call", track)
        # Model a durable record from a different peer. A live health probe can
        # refresh the Upstream object between the two calls.
        previous = up.journal_identity
        previous[{"epoch": 0, "server_name": 1, "principal_id": 2}[change]] = "previous"
        r.gateway.journal.mark_private(r.gateway.journal.get(op.operation_id), upstreamIdentity=previous)
        r.gateway.router.upstream_lost(up, "changed")
        try:
            await client.operations_get(op.operation_id)
            await client.operations_cancel(op.operation_id)
            assert not calls
        finally:
            r.axes["a"].gate.set()


@pytest.mark.parametrize("http", [False, True])
async def test_gateway_lookup_is_owner_only_even_for_admin(tmp_path, http):
    from bhms.protocol.errors import BhmsError
    from helpers.gateway_rig import TOKENS

    async with rig(tmp_path, names=("a",)) as r:
        user = await r.client(strict=True)
        admin = await r.client(strict=True, token=TOKENS["admin"], http=http)

        async def invoke(client):
            return (await client.actions_invoke("a/axis-1", "move_to", {"target": 8},
                                                operation_key="same", wait_ms=1000)).operation

        one = await invoke(user)
        assert await admin.operations_lookup("same") is None
        assert (await admin.operations_get(one.operation_id)).operation.operation_id == one.operation_id
        two = await invoke(admin)
        assert one.request_digest == two.request_digest and one.operation_id != two.operation_id
        for caller, expected in ((user, one), (admin, two)):
            got = await caller.operations_lookup("same", original=caller.server, request_digest=one.request_digest)
            assert got.operation_id == expected.operation_id and got.history
        with pytest.raises(BhmsError) as err:
            await admin.operations_lookup("same", original=user.server)
        assert err.value.bhms_code == "STALE"
        with pytest.raises(BhmsError) as err:
            await admin.operations_lookup("same", request_digest="sha256:" + 64 * "0")
        assert err.value.bhms_code == "KEY_CONFLICT"
        params = dict(serverName=admin.server.server_info.name, principalId="admin", epoch=admin.server.epoch,
                      operationKey="same")
        for extra, code in (({"principalId": "agent"}, "UNAUTHORIZED"), ({"epoch": "different"}, "STALE"),
                            ({"serverName": "different"}, "STALE"), ({"operationKey": "x\n"}, "INVALID_ARGUMENT"),
                            ({"requestDigest": None}, "INVALID_ARGUMENT"), ({"action": "move_to"}, "INVALID_ARGUMENT")):
            with pytest.raises(BhmsError) as err:
                await admin.request(LOOKUP_METHOD, {**params, **extra})
            assert err.value.bhms_code == code
        assert r.axes["a"].commands["move_to"] == 2


@pytest.mark.parametrize("mode", ["pruned", "unsupported", "bad-digest", "wrong-id", "legacy", "remapped"])
async def test_missing_or_unverifiable_proof_cannot_settle_or_repeat_a_move(tmp_path, monkeypatch, mode):
    from bhms.protocol.errors import BhmsError
    from bhms.protocol.lookup import LOOKUP_EXTENSION
    from bhms.runtime.operations import now_ns

    async with rig(tmp_path, names=("a",)) as r:
        client = await r.client(strict=True)
        up = r.gateway.upstreams["a"]
        original = up.call
        oid = await lose_reply(r, client, monkeypatch)
        rec = r.gateway.journal.get(oid)
        instrument = r.servers["a"]
        if mode == "pruned":
            assert instrument.store.prune_operations(["completed"], now_ns() + 1) == 1
        if mode == "unsupported":
            monkeypatch.delitem(up.capabilities["extensions"], LOOKUP_EXTENSION)
        if mode == "legacy":
            monkeypatch.delitem(rec.private, "upstreamIdentity")
        if mode == "remapped":
            instrument.set_policy(Policy({"second": {"uids": [UID], "scopes": ["admin"], "gateway": True}}))
        calls = []

        async def track(method, params, **options):
            calls.append(method)
            result = await original(method, params, **options)
            if method == LOOKUP_METHOD and mode in ("bad-digest", "wrong-id"):
                field = "deviceId" if mode == "wrong-id" else "requestDigest"
                result["operation"][field] = "bad"
            return result

        monkeypatch.setattr(up, "call", track)
        await r.gateway.router.reconcile(rec)
        assert rec.state == "unknown" and not rec.private.get("upstreamOperationId")
        assert "actions/invoke" not in calls and "operations/list" not in calls
        if mode in ("pruned", "bad-digest", "wrong-id"):
            assert LOOKUP_METHOD in calls
        with pytest.raises(BhmsError) as preview:
            await client.actions_dry_run("a/axis-1", "slow", {"distance": 3})
        assert preview.value.bhms_code == "STALE" and preview.value.operation_id == oid
        with pytest.raises(BhmsError) as err:
            await client.actions_invoke("a/axis-1", "slow", {"distance": 3}, operation_key="next")
        assert err.value.bhms_code == "STALE"
        assert r.axes["a"].position == 3 and r.axes["a"].commands["slow"] == 1


@pytest.mark.parametrize("relation", ["aliases", "partOf", "exclusiveWith"])
async def test_unresolved_work_holds_coupled_resources_only(tmp_path, monkeypatch, relation):
    from bhms.protocol.errors import BhmsError

    target = "a/axis-1" if relation != "exclusiveWith" else ["a/axis-1"]
    topology = {relation: {"b/axis-1": target}}
    async with rig(tmp_path, names=("a", "b", "c"), gateway_kw={"topology": topology}) as r:
        client = await r.client(strict=True)
        oid = await lose_reply(r, client, monkeypatch)
        for device in ("a/axis-1", "b/axis-1"):
            with pytest.raises(BhmsError) as error:
                await client.actions_invoke(device, "move_to", {"target": 10}, operation_key=device[0])
            assert error.value.bhms_code == "STALE" and error.value.operation_id == oid
        assert (await client.actions_invoke("c/axis-1", "move_to", {"target": 4},
                                            operation_key="c", wait_ms=1000)).operation.state == "completed"
        assert [r.axes[k].position for k in "abc"] == [3, 0, 4]


async def test_device_lookup_checks_current_transport_principal_and_journal(tmp_path):
    from bhms.protocol.errors import BhmsError

    async with rig(tmp_path, names=("a",)) as r:
        async with await Client.connect(f"unix:{tmp_path}/a.sock", strict=True) as c:
            assert await c.operations_lookup("test") is None
            result = (await c.actions_invoke("axis-1", "move_to", {"target": 8},
                                             operation_key="test", wait_ms=1000)).operation
            assert (await c.operations_lookup("test")).operation_id == result.operation_id
            r.servers["a"].set_policy(Policy({"second": {"uids": [UID], "scopes": ["admin"]}}))
            with pytest.raises(BhmsError) as err:
                await c.operations_lookup("test")
            assert err.value.bhms_code == "UNAUTHORIZED"
            await c.discover()
            assert await c.operations_lookup("test") is None


@pytest.mark.parametrize("change", ["reconnect", "uncertain", "stop", "expired"])
async def test_a_waiting_forward_must_still_be_dispatchable_when_a_slot_opens(tmp_path, monkeypatch, change):
    from bhms.protocol.errors import BhmsError

    async with rig(tmp_path, names=("a",), upstream_kw={"max_inflight": 1}) as r:
        client = await r.client(strict=True)
        up = r.gateway.upstreams["a"]
        # Occupy the one forwarding slot after an earlier request has begun.
        prior = (await client.actions_invoke("a/axis-1", "slow", {"distance": 1}, operation_key="prior")).operation
        await up._slots.acquire()
        task = asyncio.create_task(client.actions_invoke("a/axis-1", "move_to", {"target": 25}, operation_key="queued",
                                                        deadline_ms=200 if change == "expired" else None))
        try:
            async with asyncio.timeout(3):
                while up._waiting_slot is None:
                    await asyncio.sleep(0.002)
            if change == "reconnect":
                replacement = await Client.connect(f"unix:{tmp_path}/a.sock")
                r.clients.append(replacement)
                monkeypatch.setattr(up, "client", replacement)
            elif change == "uncertain":
                r.gateway.router.upstream_lost(up, "lost acknowledgement of prior move")
                assert prior.operation_id in r.gateway.router.unknown
            elif change == "expired":
                await asyncio.sleep(0.25)
            else:
                from helpers.gateway_rig import TOKENS
                stopper = await r.client(token=TOKENS["stopper"])
                await stopper.stop(device_ids=["a/axis-1"], reason="operator stop")
        finally:
            up._slots.release()
        try:
            with pytest.raises(BhmsError) as err:
                await task
            assert err.value.bhms_code == {"uncertain": "STALE", "expired": "DEADLINE_EXCEEDED"}.get(
                change, "DEVICE_UNAVAILABLE")
            assert not err.value.may_have_acted
            assert r.axes["a"].commands["move_to"] == 0
            assert await client.operations_lookup("queued") is None
        finally:
            r.axes["a"].gate.set()


async def test_device_server_holds_the_whole_topology_of_an_unknown_action(tmp_path):
    from bhms.protocol.errors import BhmsError
    from helpers.devices import build

    server, _ = build(tmp_path)
    monitor = server.device("encoder", resources=["sensor"], topology={"partOf": {"sensor": "axis-1"}})
    monitor.report_alive()

    @monitor.action(effect="reversible", idempotency="absolute", max_duration_ms=500)
    async def reset(ctx) -> None:
        raise AssertionError("must not execute while the parent axis is unknown")

    url = f"unix:{tmp_path}/controller.sock"
    async with server:
        await server.listen(url)
        async with await Client.connect(url, strict=True) as client:
            op = (await client.actions_invoke("axis-1", "explode", {}, operation_key="fault", wait_ms=500)).operation
            assert op.state == "unknown"
            with pytest.raises(BhmsError) as error:
                await client.actions_invoke("encoder", "reset", {}, operation_key="blocked")
            assert error.value.bhms_code == "STALE" and error.value.operation_id == op.operation_id


async def test_live_mount_rejects_a_reconnect_under_another_account_then_recovers(tmp_path, monkeypatch):
    from bhms.protocol.errors import BhmsError
    from helpers.gateway_rig import gateway_policy

    async with rig(tmp_path, names=("a",)) as r:
        client = await r.client(strict=True)
        up, server = r.gateway.upstreams["a"], r.servers["a"]
        original = up.journal_identity
        opened = asyncio.Event()
        connect = up._open

        async def observe_reconnect():
            peer = await connect()
            opened.set()
            return peer

        monkeypatch.setattr(up, "_open", observe_reconnect)
        server.set_policy(Policy({"replacement": {"uids": [UID], "scopes": ["admin"], "gateway": True}}))
        await asyncio.wait_for(opened.wait(), 5)
        async with asyncio.timeout(5):
            while up.status == "connecting":
                await asyncio.sleep(0.01)
        assert not up.available and up.journal_identity == original
        with pytest.raises(BhmsError) as blocked:
            await client.actions_invoke("a/axis-1", "move_to", {"target": 8}, operation_key="blocked")
        assert blocked.value.bhms_code == "DEVICE_UNAVAILABLE" and not blocked.value.may_have_acted
        assert r.axes["a"].commands["move_to"] == 0

        server.set_policy(gateway_policy())
        async with asyncio.timeout(5):
            while not up.available:
                await asyncio.sleep(0.01)
        assert up.journal_identity == original
        result = await client.actions_invoke("a/axis-1", "move_to", {"target": 8}, operation_key="ok", wait_ms=2000)
        assert result.operation.state == "completed" and r.axes["a"].commands["move_to"] == 1


@pytest.mark.parametrize("via_gateway", [False, True])
async def test_same_connection_cannot_cross_principals_between_identical_moves(tmp_path, via_gateway):
    from bhms.protocol.errors import BhmsError

    async with rig(tmp_path, names=("a",)) as r:
        axis = r.axes["a"]
        axis.gate.set()
        server = r.servers["a"]
        up = r.gateway.upstreams["a"]
        client = await r.client(strict=True) if via_gateway else up.client
        device = "a/axis-1" if via_gateway else "axis-1"

        async def send(key):
            return (await client.actions_invoke(device, "slow", {"distance": 2}, operation_key=key,
                                                wait_ms=1000)).operation

        assert (await send("first")).state == "completed"
        assert axis.position == 2
        server.set_policy(Policy({"replacement": {"uids": [UID], "scopes": ["admin"], "gateway": True}}))
        # The original session remains usable until the next health probe. The receiver
        # must compare the authenticated principal with discovery on this request.
        with pytest.raises(BhmsError) as refusal:
            await send("new" if via_gateway else "first")
        assert refusal.value.bhms_code in ("UNAUTHORIZED", "DEVICE_UNAVAILABLE")
        assert not refusal.value.may_have_acted and axis.commands["slow"] == 1 and axis.position == 2
        assert not server.journal.lookup_key("replacement", "first")
