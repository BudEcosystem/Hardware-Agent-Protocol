"""Six registered shelf aliases and a separate optical camera over real native BHMS endpoints."""

import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
import json
import cv2
import numpy as np
from triAct.camera.test_camera import Double
from triAct.camera.owner import CameraOwner
from triAct.camera.endpoint import build_server
from triAct.firmware.gateway import Commission
from triAct.firmware.hub.fixture import native_fixture
from triAct.firmware.hub.__main__ import serve
from triAct.loader.client import HubLoader, Op
from triAct.loader.endpoint import LoaderCommission
from triAct.loader.test_contacts import ContactFixture
from .collector import audit, read_profile

REVIEW = Path(__file__).resolve().parent / "review"
# The plant's material is deliberately unrelated to loader aliases or the generation order.
MATERIAL = ("X42T5N9A", "81F2VS6P", "9A01M4X7", "V3A7K21Q", "2HG6KM71", "7N3Q6R20")


@asynccontextmanager
async def stand(root, glass=MATERIAL, *, registration_id="fixture occupancy registration", all_axes=False):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    plant = ContactFixture(root / "contacts", root / "outputs")
    async with AsyncExitStack() as stack:
        rack = stack.enter_context(
            native_fixture(loader_sensors=plant.sensor, loader_actuators=plant.output)
        )
        configs = []
        axes = {}
        for i in range(1, 10 if all_axes else 6):
            node = rack.connection.port(i).read()
            axis = f"AX{i:02d}"
            configs.append(
                Commission(
                    axis,
                    node.uid,
                    node.boot,
                    node.owner,
                    node.encoder,
                    node.invalid_edges,
                    0,
                    -100,
                    100,
                    1,
                    2,
                    85,
                )
            )
            axes[axis] = dict(uid=node.uid, boot=node.boot, pulses=0)
        boot = HubLoader(rack.connection, None).command(Op.READ).boot
        loader = LoaderCommission(
            "fixture positional cassette",
            registration_id,
            f"{boot:016x}",
            tuple(f"shelf-{n+1:02d}" for n in range(6)),
        )
        gateway = asyncio.create_task(
            serve(
                rack.connection,
                configs,
                root / "state",
                root / "ports",
                simulated=True,
                loader_profile=loader,
            )
        )

        async def stop(task):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        stack.push_async_callback(stop, gateway)
        for _ in range(200):
            if (root / "ports/ports.json").exists():
                break
            if gateway.done():
                await gateway
            await asyncio.sleep(0.02)
        else:
            raise TimeoutError("Native strict service failed to publish")
        fit = json.loads((REVIEW / "station-fit.json").read_text())
        h, w = fit["shape"]
        h //= 2
        w //= 2
        # The physical plant chooses a glass when the independently simulated jaw/handoff lands.
        # The camera gets pixels only. A sequence-dependent bounded read-noise pattern makes distinct exposures.
        library = {
            u: cv2.resize(
                cv2.imread(str(REVIEW / (u + ".png")), 0), (w, h), interpolation=cv2.INTER_AREA
            )
            .clip(0, 252)
            .astype(np.uint8)
            for u in set(glass)
        }
        blank = np.zeros((h, w), np.uint8)
        state = {"landed": None, "rack": rack}

        def optics(seq):
            a = blank if state.get("obscured") else library.get(state["landed"], blank)
            return (a + np.random.default_rng(seq).integers(0, 4, (h, w), dtype=np.uint8)).tobytes()

        sdk = Double(size=(w, h), frame_source=optics)
        sdk.depth = 8
        owner = stack.enter_context(
            CameraOwner(sdk, sdk.selected, root / "camera", lock_dir=root / "locks", timeout_s=2)
        )
        server = build_server(owner)
        stack.push_async_callback(server.close)
        address = "unix:" + str(root / "camera.sock")
        listener = await server.listen(address)
        stack.push_async_callback(listener.close)
        config = dict(
            schema="triact.slide-identity/1",
            station_id="fixture-camera-station",
            scope_id="fixture-Gemko",
            mount_id="fixture-front-left-mast",
            qualification_id="fixture-render-projection",
            fixture=True,
            ports_file="ports/ports.json",
            camera_endpoint=address,
            camera_output="camera",
            audit_state_dir="audit",
            camera_id=sdk.selected,
            camera_serial=sdk.serial,
            axes={k: v for k, v in axes.items() if k <= "AX05"},
            controller_boot=loader.controller_boot,
            cassette_id=loader.cassette_id,
            registration_id=loader.registration_id,
            shape=[h, w],
            corners_px=(np.array(fit["corners_px"]) * 0.5).tolist(),
            position_tolerance_px=5.0,
        )
        path = root / "fixture-profile.json"
        path.write_text(json.dumps(config, indent=2))
        await plant.key()

        async def handoff(loading, slot):
            async with asyncio.timeout(45):
                while not (plant.output.exists() and plant.output.read_text().split()[:1] == ["3"]):
                    await asyncio.sleep(0.01)
            await plant.sensors_for_transfer(loading, slot)
            state["landed"] = glass[slot - 1] if loading else None

        yield read_profile(path), handoff, state


async def audit_plant(c, handoff):
    task = asyncio.create_task(audit(c, key="six-slot-fixture"))
    try:
        for slot in range(1, 7):
            for loading in (True, False):
                # The fixture may wait while the host verifies two full-frame captures.
                hand = asyncio.create_task(handoff(loading, slot))
                try:
                    done, _ = await asyncio.wait([task, hand], return_when=asyncio.FIRST_COMPLETED)
                    if task in done:
                        await task
                    await hand
                finally:
                    hand.cancel()
                    await asyncio.gather(hand, return_exceptions=True)
        report = await task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return report


async def run(out, glass=MATERIAL):
    async with stand(out, glass) as (c, handoff, _):
        report = await audit_plant(c, handoff)
    (Path(out) / "six-slot-observations.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    r = asyncio.run(run(a.out))
    print({s: v["slide_uid"] for s, v in r["mapped_slots"].items()})
