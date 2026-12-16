"""Two lost acknowledgements on one relative action across three BHMS servers."""
import asyncio
import json
import os
import shlex
import tempfile
from pathlib import Path

from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig
from bhms.protocol.lookup import LOOKUP_METHOD
from bhms.runtime.authority import Policy

HERE = Path(__file__).resolve().parent
TS = HERE.parents[2] / "sdk/typescript/dist/src"


async def main():
    with tempfile.TemporaryDirectory(prefix="bhms-lookup-") as state:
        tmp = Path(state)
        url = f"unix:{tmp}/hub.sock"
        instrument = shlex.join(["node", str(TS / "testing/conformanceDevice.js"),
                                 "--gateway", "--state-dir", str(tmp / "controller")])
        cfg = GatewayConfig(id="hub", state_dir=tmp / "hub",
                            upstreams=(UpstreamConfig(name="rack", stdio=instrument),),
                            principals={"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}},
                            connect_wait_ms=20000)
        async with Gateway(cfg) as hub:
            await hub.listen(url)
            peer = hub.upstreams["rack"]
            assert peer.available, peer.cause
            calls = []
            send = peer.call

            async def lose(method, params, **options):
                calls.append(method)
                if method == "actions/invoke":
                    result = await send(method, {**params, "waitMs": 2000}, **options)
                    assert result["operation"]["state"] == "completed"
                    raise asyncio.TimeoutError("lost controller acknowledgement")
                return await send(method, params, **options)

            peer.call = lose
            process = await asyncio.create_subprocess_exec("node", str(HERE / "lookup_chain.mjs"), url,
                                                           stdin=asyncio.subprocess.PIPE,
                                                           stdout=asyncio.subprocess.PIPE)
            try:
                async with asyncio.timeout(30):
                    assert await process.stdout.readline() == b"recovered\n"
                    # A policy reload, on the open socket, with the same scopes but a new key namespace.
                    hub.set_policy(Policy({"replacement": {"uids": [os.getuid()], "scopes": ["admin"],
                                                            "gateway": True}}))
                    out, _ = await process.communicate(b"rotated\n")
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            assert process.returncode == 0, process.returncode
            outer = json.loads(out)
            counters = await send("x-conformance/counters", {})
            assert calls.count("actions/invoke") == 1 and LOOKUP_METHOD in calls and "operations/list" not in calls
            assert counters["pulses"] == 3
            assert outer["staleCaller"] == "UNAUTHORIZED" and outer["stopAllowed"]
            print(json.dumps({**outer, "innerForwards": calls.count("actions/invoke"),
                              "innerLookups": calls.count(LOOKUP_METHOD), "pulses": counters["pulses"]}))


if __name__ == "__main__":
    asyncio.run(main())
