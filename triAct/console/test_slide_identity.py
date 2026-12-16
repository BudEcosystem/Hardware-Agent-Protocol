"""Independent label camera -> BHMS observer -> installed HTTP/MCP and revision-bound memory."""

import asyncio
import base64
from contextlib import AsyncExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import numpy as np
from PIL import Image
from triAct.camera.owner import CameraOwner
from triAct.camera.endpoint import build_server as main_server
from triAct.camera.test_camera import Double
from triAct.loader.identity.codes import decode
from triAct.loader.identity.endpoint import build_server
from triAct.loader.identity.fixture import stand, MATERIAL
from .agent_stdio import LocalConsole
from .installed import read_config

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


async def installed_label_fixture(
    st, root, glass=MATERIAL, *, registration_id="fixture occupancy registration", configure_gauge=None
):
    label, handoff, physical = await st.enter_async_context(
        stand(root, glass, registration_id=registration_id, all_axes=bool(configure_gauge))
    )
    observer = build_server(label)
    st.push_async_callback(observer.close)
    address = "unix:" + str(root / "identity.sock")
    listener = await observer.listen(address)
    st.push_async_callback(listener.close)
    sdk = Double() if configure_gauge is None else configure_gauge.camera(physical)
    sdk.selected = "fixture-main-camera"
    sdk.available = [sdk.selected]
    sdk.serial = "fixture-trinocular-34"
    primary = st.enter_context(
        CameraOwner(sdk, sdk.selected, root / "maincam", lock_dir=root / "locks", timeout_s=1)
    )
    server = main_server(primary)
    st.push_async_callback(server.close)
    main = "unix:" + str(root / "trinocular.sock")
    listener = await server.listen(main)
    st.push_async_callback(listener.close)
    config = dict(
        format=1,
        test_fixture=True,
        name="Stand with independent label camera",
        camera_output="maincam",
        camera_id=sdk.selected,
        camera_endpoint=main,
        camera_serial=sdk.serial,
        ports="ports/ports.json",
        axes={k: dict(uid=v["uid"], boot=v["boot"]) for k, v in label["axes"].items()},
        loader=dict(cassette_id=label["cassette_id"], registration_id=label["registration_id"]),
        slide_identity=dict(endpoint=address, profile="fixture-profile.json"),
    )
    if configure_gauge is not None:
        await configure_gauge.register(st, root, config, physical["rack"])
    profile = root / "stand.json"
    profile.write_text(json.dumps(config))
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "triAct.console",
        "--port",
        "0",
        "--empty",
        "--pace",
        "0",
        "--data",
        str(root / "runs"),
        "--instrument",
        str(profile),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    async def close():
        if proc.returncode is None:
            proc.terminate()
        await proc.wait()

    st.push_async_callback(close)
    line = await asyncio.wait_for(proc.stdout.readline(), 10)
    if b"http://127.0.0.1:" not in line:
        raise RuntimeError(f"Console did not start: {line!r}")
    origin = line.decode().split()[-1]
    api = LocalConsole(origin)
    return label, handoff, physical, config, api, origin


class InstalledIdentity(unittest.IsolatedAsyncioTestCase):
    async def test_registered_label_through_installed_console_and_source_image(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            label, handoff, physical, config, api, origin = await installed_label_fixture(st, root)
            for wrong in [
                dict(camera_id=label["camera_id"]),
                dict(camera_serial=label["camera_serial"]),
                dict(test_fixture=False),
            ]:
                bad = root / "bad-profile.json"
                bad.write_text(json.dumps(dict(config, **wrong)))
                with self.assertRaises(ValueError):
                    read_config(bad)
            run = (
                await api.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        goal="Identify the parked optical reference.",
                        backend="installed",
                        cassette=True,
                    ),
                )
            )["run"]
            rid = run["id"]
            reason = "Read the physical mark on the seated glass."
            with self.assertRaisesRegex(ValueError, "no traceable registered slide"):
                await api.command(rid, "empty", "read_slide_identity", reason)
            sensors = asyncio.create_task(handoff(True, 1))
            move = await api.command(
                rid,
                "load",
                "transfer",
                "Load the first positional shelf.",
                direction="load",
                slide_id="shelf-01",
                slot_number=1,
                expected_tick=0,
            )
            await sensors
            self.assertEqual(move["loader"]["stage"], "shelf-01")
            if ClientSession:
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "triAct.console.agent_stdio", "--url", origin],
                )
                log = st.enter_context(open(os.devnull, "w"))
                chan = await st.enter_async_context(stdio_client(params, errlog=log))
                mcp = await st.enter_async_context(ClientSession(*chan))
                await mcp.initialize()
                result = await mcp.call_tool(
                    "read_slide_identity", dict(run_id=rid, key="pixels", reason=reason)
                )
                self.assertFalse(result.isError, str(result.content[:1])[:700])
                returned = result.structuredContent["result"]
                png = base64.b64decode(next(v.data for v in result.content if v.type == "image"))
            else:
                returned = await api.command(rid, "pixels", "read_slide_identity", reason)
                png = await api.request(
                    api.path(rid)
                    + "/image/"
                    + returned["slide_identity"]["source_images"][0]["frame"],
                    image=True,
                )
            evidence = returned["slide_identity"]
            self.assertEqual(evidence["slide_uid"], MATERIAL[0])
            self.assertEqual(evidence["slot_alias"], "shelf-01")
            self.assertEqual(evidence["loader_revision"], 1)
            self.assertEqual(evidence["evidence"], "fixture-pixels")
            self.assertEqual(len(evidence["source_images"]), 2)
            self.assertLessEqual(
                evidence["accepted_monotonic_ns"], evidence["valid_until_monotonic_ns"]
            )
            pixels = np.array(Image.open(BytesIO(png)))
            self.assertEqual(
                decode(pixels, 8, [0, 0, 1, 1], registration=label["corners_px"])["slide_uid"],
                MATERIAL[0],
            )
            replay = await api.command(rid, "pixels", "read_slide_identity", reason)
            self.assertEqual(replay["slide_identity"], evidence)
            self.assertFalse(list((root / "maincam/frames").glob("*/sensor.raw")))
            memory = await api.command(
                rid,
                "recall",
                "recall",
                "Recall the observed glass identity.",
                topic="slide.identity",
            )
            self.assertEqual(
                memory["observations"][0]["evidence"][0]["source_images"], evidence["source_images"]
            )
            physical["landed"] = None
            with self.assertRaisesRegex(ValueError, "native label contrast"):
                await api.command(rid, "opaque", "read_slide_identity", reason)
            self.assertEqual(
                (
                    await api.command(
                        rid, "after", "inventory", "Verify the loader still owns this glass."
                    )
                )["loader"]["stage"],
                "shelf-01",
            )
            trace = next((root / "runs").rglob("events.jsonl")).read_text()
            self.assertIn(evidence["source_images"][1]["frame"], trace)
            await api.command(
                rid,
                "done",
                "finish",
                "Verified the physical glass and preserved two native exposures.",
            )


if __name__ == "__main__":
    unittest.main()
