"""Gateway step 4: cross-device leases.

Spec: BHMS-LSE-001/002/003/005/011/013, AUTH-013.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from bhms.client.client import Client
from bhms.gateway import Gateway
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy
from helpers.gateway_rig import TOKENS, principals, rig

CLAMP, PLUNGER = "a/axis-1/clamp", "b/pump-1/plunger"


def upstream_leases(r, name):
    return [lease for lease in r.servers[name].leases.active()]


async def test_a_cross_upstream_lease_is_held_on_both(tmp_path):  # BHMS-LSE-013
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        lease = (await client.leases_acquire([PLUNGER, CLAMP], 5000)).lease
        assert lease.resources == [PLUNGER, CLAMP] and lease.state == "active"
        a, b = upstream_leases(r, "a"), upstream_leases(r, "b")
        assert [x.resources for x in a] == [("axis-1/clamp",)] and [x.resources for x in b] == [("pump-1/plunger",)]
        assert a[0].lease_id != lease.lease_id  # the upstream holds its own lease, for the gateway
        renewed = (await client.leases_renew(lease.lease_id, 8000)).lease
        assert renewed.fence == lease.fence and renewed.ttl_ms == 8000
        assert a[0].ttl_ms == 8000 and b[0].ttl_ms == 8000  # renewed together
        released = (await client.leases_release(lease.lease_id)).lease
        assert released.state == "released"
        assert upstream_leases(r, "a") == [] and upstream_leases(r, "b") == []  # released together
        assert (await client.leases_release(lease.lease_id)).lease.state == "released"  # unchanged (BHMS-LSE-006)


async def test_upstream_leases_are_acquired_in_ascending_resource_order(tmp_path, monkeypatch):  # BHMS-LSE-013
    from bhms.gateway.upstreams import Upstream

    order = []
    original = Upstream.call

    async def spy(self, method, params, **kw):
        if method == "leases/acquire":
            order.append((self.name, params["resources"]))
        return await original(self, method, params, **kw)

    monkeypatch.setattr(Upstream, "call", spy)
    async with rig(tmp_path, names=("a", "b", "c"), conformance=True) as r:
        client = await r.client()
        await client.leases_acquire(["c/pump-1/plunger", "b/axis-1/motion", "a/axis-1/motion", "b/axis-1/clamp"], 5000)
        assert order == [("a", ["axis-1/motion"]), ("b", ["axis-1/clamp", "axis-1/motion"]), ("c", ["pump-1/plunger"])]


async def test_nothing_is_held_when_one_upstream_cannot_grant(tmp_path):  # BHMS-LSE-001, LSE-013, LSE-002
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        rival = await Client.connect(f"unix:{tmp_path}/b.sock")  # another path to the same upstream
        held = (await rival.leases_acquire(["pump-1/plunger"], 5000)).lease
        with pytest.raises(BhmsError) as exc:
            await client.leases_acquire([CLAMP, PLUNGER], 5000)
        assert exc.value.bhms_code == "LEASE_CONFLICT" and exc.value.bound == [PLUNGER]
        assert held.lease_id not in str(exc.value) and "pump-1/plunger" not in exc.value.message.replace(PLUNGER, "")
        assert upstream_leases(r, "a") == [] and r.gateway.leases.manager.active() == []
        await rival.close()
        await asyncio.sleep(0.05)
        assert (await client.leases_acquire([CLAMP], 5000)).lease.state == "active"  # nothing was left behind


async def test_gateway_arbitrates_contenders_and_never_names_the_holder(tmp_path):  # BHMS-LSE-002, LSE-005
    async with rig(tmp_path, conformance=True) as r:
        one = await r.client()
        two = await r.client(token=TOKENS["agent-b"])
        lease = (await one.leases_acquire([CLAMP], 5000)).lease
        with pytest.raises(BhmsError) as exc:
            await two.leases_acquire([CLAMP], 5000)
        assert exc.value.bhms_code == "LEASE_CONFLICT" and exc.value.bound == [CLAMP] and "agent" not in exc.value.message
        with pytest.raises(BhmsError) as exc:
            await two.leases_renew(lease.lease_id, 5000)  # another principal's lease
        assert exc.value.bhms_code == "LEASE_CONFLICT"
        waiter = asyncio.create_task(two.leases_acquire([CLAMP], 5000, wait_ms=3000))
        await asyncio.sleep(0.2)
        assert not waiter.done()
        await one.leases_release(lease.lease_id)
        assert (await asyncio.wait_for(waiter, 3)).lease.fence > lease.fence


async def test_leased_actions_use_the_gateway_lease_and_forward_the_upstream_one(tmp_path):  # BHMS-LSE-010/011
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        other = await r.client(token=TOKENS["agent-b"])
        with pytest.raises(BhmsError) as exc:
            await client.actions_invoke("a/axis-1", "clamp", {"force": 10}, operation_key="c0")
        assert exc.value.bhms_code == "LEASE_REQUIRED"
        lease = (await client.leases_acquire([CLAMP], 5000)).lease
        with pytest.raises(BhmsError) as exc:
            await other.actions_invoke("a/axis-1", "clamp", {"force": 10}, operation_key="c1", lease_id=lease.lease_id)
        assert exc.value.bhms_code == "LEASE_CONFLICT"
        op = (await client.actions_invoke("a/axis-1", "clamp", {"force": 10}, operation_key="c2",
                                          lease_id=lease.lease_id, wait_ms=2000)).operation
        assert op.state == "completed" and op.lease_id == lease.lease_id and op.fence == lease.fence
        upstream_op = next(row.record for row in r.servers["a"].store.list_operations(principal=None, limit=10))
        assert upstream_op["leaseId"] == upstream_leases(r, "a")[0].lease_id != lease.lease_id
        await client.leases_release(lease.lease_id)
        with pytest.raises(BhmsError) as exc:
            await client.actions_invoke("a/axis-1", "clamp", {"force": 10}, operation_key="c3", lease_id=lease.lease_id)
        assert exc.value.bhms_code == "LEASE_EXPIRED"


async def test_a_superseded_holder_is_rejected_by_the_upstream(tmp_path):  # BHMS-LSE-011, 14-conformance fault row
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        lease = (await client.leases_acquire([CLAMP], 60000)).lease
        sim = r.axes["a"]
        before = sim.counter
        # "partition": the upstream's lease for this gateway lease is taken away and a newer one is granted
        # through another path; the gateway still believes its lease is active
        r.servers["a"].leases.revoke_covering(["axis-1/clamp"])
        rival = await Client.connect(f"unix:{tmp_path}/a.sock")
        newer = (await rival.leases_acquire(["axis-1/clamp"], 5000)).lease
        assert newer.fence > lease.fence or newer.fence > 0
        with pytest.raises(BhmsError) as exc:
            await client.actions_invoke("a/axis-1", "clamp", {"force": 10}, operation_key="old", lease_id=lease.lease_id)
        assert exc.value.bhms_code in ("FENCED", "LEASE_EXPIRED", "LEASE_CONFLICT") and exc.value.may_have_acted is False
        assert sim.counter == before  # the endpoint rejected the old holder; nothing executed
        await rival.close()


async def test_a_lost_upstream_lease_revokes_the_gateway_lease_on_renew(tmp_path):
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        lease = (await client.leases_acquire([CLAMP, PLUNGER], 60000)).lease
        r.servers["b"].leases.revoke_covering(["pump-1/plunger"])
        with pytest.raises(BhmsError) as exc:
            await client.leases_renew(lease.lease_id, 60000)
        assert exc.value.bhms_code in ("FENCED", "LEASE_EXPIRED")
        with pytest.raises(BhmsError) as exc:
            await client.actions_invoke("a/axis-1", "clamp", {"force": 1}, operation_key="x", lease_id=lease.lease_id)
        assert exc.value.bhms_code == "FENCED"
        await asyncio.sleep(0.1)
        assert upstream_leases(r, "a") == []  # the part still held was released


async def test_expiry_releases_the_upstream_parts(tmp_path):  # BHMS-LSE-006
    async with rig(tmp_path, conformance=True, gateway_kw={"lease_min_ttl_ms": 50}) as r:
        client = await r.client()
        # Start the short expiry window after both grants. The peers would
        # keep their parts for five seconds without the gateway's releases.
        lease = (await client.leases_acquire([CLAMP, PLUNGER], 5000)).lease
        assert all(len(upstream_leases(r, name)) == 1 for name in ("a", "b"))
        manager = r.gateway.leases.manager
        local = manager.get(lease.lease_id)
        local.expires_mono = time.monotonic() + .100
        manager._arm(local)
        async with asyncio.timeout(2):
            while local.state == "active" or upstream_leases(r, "a") or upstream_leases(r, "b"):
                await asyncio.sleep(.01)
        assert r.gateway.leases.manager.get(lease.lease_id).state == "expired"
        assert upstream_leases(r, "a") == [] and upstream_leases(r, "b") == []
        with pytest.raises(BhmsError) as exc:
            await client.leases_renew(lease.lease_id, 1000)
        assert exc.value.bhms_code == "LEASE_EXPIRED"


async def test_fences_increase_across_a_gateway_restart(tmp_path):  # BHMS-LSE-003
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        first = (await client.leases_acquire([CLAMP], 5000)).lease
        await client.close()
        await r.gateway.close()
        again = Gateway(r.gateway.config)
        await again.start()
        try:
            listener = await again.listen(r.socket)
            async with await Client.connect(r.socket) as fresh:
                with pytest.raises(BhmsError) as exc:  # leases are not persisted: the old id is unknown
                    await fresh.leases_renew(first.lease_id, 5000)
                assert exc.value.bhms_code == "LEASE_EXPIRED"
                await asyncio.sleep(0.1)
                second = (await fresh.leases_acquire([CLAMP], 5000)).lease
            await listener.close()
        finally:
            await again.close()
        assert second.fence > first.fence


async def test_revoking_the_lease_scope_revokes_the_leases(tmp_path):  # BHMS-AUTH-013
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        lease = (await client.leases_acquire([CLAMP], 60000)).lease
        r.gateway.set_policy(Policy(principals(agent_scopes=["read", "invoke:*/*"])))
        assert r.gateway.leases.manager.get(lease.lease_id).state == "revoked"
        await asyncio.sleep(0.1)
        assert upstream_leases(r, "a") == []


async def test_delegation_enforces_actions_and_preserves_the_parent_reservation(tmp_path):
    async with rig(tmp_path, conformance=True) as r:
        owner = await r.client()
        worker = await r.client(token=TOKENS["agent-b"])
        root = (await owner.leases_acquire([CLAMP], 10000)).lease
        upstream = upstream_leases(r, "a")[0]
        grant = await owner.leases_delegate(root.lease_id, "agent-b", allowed_actions=[], ttl_ms=3000)
        child = grant["lease"]["leaseId"]
        assert grant["lease"]["allowedActions"] == []
        for call in (worker.actions_invoke, worker.actions_dry_run):
            with pytest.raises(BhmsError) as denied:
                await call("a/axis-1", "clamp", {"force": 1}, lease_id=child)
            assert denied.value.bhms_code == "UNAUTHORIZED"
        with pytest.raises(BhmsError) as denied:
            await worker.leases_delegate(child, "agent-b", allowed_actions=["a/axis-1/clamp"])
        assert denied.value.bhms_code == "UNAUTHORIZED"
        grandchild = (await worker.leases_delegate(child, "agent-b"))["lease"]
        assert grandchild["allowedActions"] == []
        assert (await worker.leases_renew(child, 20000)).lease.ttl_ms <= root.ttl_ms
        assert upstream.ttl_ms == 10000
        await worker.leases_release(child)
        assert not (await worker.leases_list())["leases"]
        assert upstream_leases(r, "a") == [upstream]
        grant = await owner.leases_delegate(root.lease_id, "agent-b", allowed_actions=["a/axis-1/clamp"])
        op = await worker.actions_invoke("a/axis-1", "clamp", {"force": 1}, lease_id=grant["lease"]["leaseId"],
                                         wait_ms=2000)
        assert op.operation.state == "completed"
        await owner.leases_release(root.lease_id)
        assert not upstream_leases(r, "a")
        assert not (await worker.leases_list())["leases"]


@pytest.mark.parametrize("point", ["reply", "timer", "journal", "renew"])
async def test_no_grant_when_local_ttl_ends_during_upstream_work(tmp_path, monkeypatch, point):
    async with rig(tmp_path, conformance=True) as r:
        client = await r.client()
        manager = r.gateway.leases.manager
        peer = r.gateway.upstreams["b"]
        request = peer.call
        save = r.gateway.store.meta_set
        method = "leases/renew" if point == "renew" else "leases/acquire"

        def expire():
            # Emulate the monotonic deadline passing before the timer callback
            # has a chance to run, or the timer already having fired.
            grant, = manager.active()
            grant.expires_mono = 0
            if point == "timer":
                manager.get(grant.lease_id)

        async def delayed(name, *args, **kwargs):
            result = await request(name, *args, **kwargs)
            if name == method and point != "journal":
                expire()
            return result

        def delayed_save(key, value):
            save(key, value)
            if point == "journal" and key.startswith("uplease:b:"):
                expire()

        monkeypatch.setattr(peer, "call", delayed)
        monkeypatch.setattr(r.gateway.store, "meta_set", delayed_save)
        if point == "renew":
            initial = (await client.leases_acquire([CLAMP, PLUNGER], 5000)).lease
        with pytest.raises(BhmsError) as ended:
            if point == "renew":
                await client.leases_renew(initial.lease_id, 5000)
            else:
                await client.leases_acquire([CLAMP, PLUNGER], 5000)
        assert ended.value.bhms_code == "LEASE_EXPIRED" and not ended.value.may_have_acted
        assert not manager.active()
        async with asyncio.timeout(2):
            while upstream_leases(r, "a") or upstream_leases(r, "b") or r.gateway.store.meta_prefix("uplease:"):
                await asyncio.sleep(.01)
        assert not r.gateway.leases._upstream and not r.gateway.leases._reverse
