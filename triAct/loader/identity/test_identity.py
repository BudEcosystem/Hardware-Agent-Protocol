"""Material label and custody proof with affirmative and refusal cases."""

import asyncio
from contextlib import AsyncExitStack
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import time
import unittest
import cv2
import numpy as np
from bhms.client import Client
from .codes import matrix, decode, parse, Refused
from .collector import Station, audit, compare_corners, validate_live, match_map
from .endpoint import build_server, DEVICE
from .fixture import run, stand, audit_plant, MATERIAL, REVIEW


class Decoding(unittest.TestCase):
    def test_render_qualified_at_both_resolutions(self):
        fit = json.loads((REVIEW / "station-fit.json").read_text())
        for uid in MATERIAL:
            raw = cv2.imread(str(REVIEW / (uid + ".png")), 0)
            for scale in (1, 0.5):
                corners = np.float32(fit["corners_px"]) * scale
                p = cv2.resize(raw, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                r = decode(p, 8, [0, 0, 1, 1], registration=corners)
                self.assertEqual(r["slide_uid"], uid)
                self.assertLess(compare_corners(r["corners_px"], corners), 2)

    def test_blank_ambiguous_corrupted_and_undersampled(self):
        def code(uid, sz):
            return cv2.resize(matrix(uid), (29 * sz, 29 * sz), interpolation=cv2.INTER_NEAREST)

        a = code(MATERIAL[0], 9)
        b = code(MATERIAL[1], 9)
        im = np.full((440, 680), 255, np.uint8)
        im[75:336, 30:291] = a
        im[75:336, 340:601] = b
        with self.assertRaisesRegex(Refused, "unambiguous"):
            decode(im, 8, [0, 0, 1, 1])
        im[:] = 160
        with self.assertRaisesRegex(Refused, "contrast"):
            decode(im, 8, [0, 0, 1, 1])
        a = code(MATERIAL[0], 2)
        im[100:158, 100:158] = a
        with self.assertRaises(Refused):
            decode(im, 8, [0, 0, 1, 1])
        with self.assertRaises(Refused):
            parse("T1-9A01M4X7-0000")
        im[:] = 255
        a = code(MATERIAL[0], 8)
        a[:15, :] = 0
        im[50:282, 50:282] = a
        with self.assertRaises(Refused):
            decode(im, 8, [0, 0, 1, 1])
        im[:] = 255
        im[50:282, 50:282] = code(MATERIAL[0], 8)
        with self.assertRaisesRegex(Refused, "window"):
            decode(im, 8, [0.7, 0.7, 1, 1])

    def test_challenge_expiry_and_binding(self):
        from .collector import HOST_BOOT

        n = time.monotonic_ns()
        r = dict(
            schema="triact.slide-observation/1",
            challenge="a" * 32,
            host_boot_id=HOST_BOOT.read_text().strip(),
            issued_monotonic_ns=n,
            received_monotonic_ns=n,
            valid_until_monotonic_ns=n + 500_000_000,
        )
        validate_live(r, "a" * 32, n)
        for c in [
            dict(challenge="b" * 32),
            dict(host_boot_id="other"),
            dict(valid_until_monotonic_ns=n - 1),
        ]:
            with self.assertRaises(Refused):
                validate_live(dict(r, **c), "a" * 32, n)


class Native(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    async def test_native_six_shelves(self):
        with tempfile.TemporaryDirectory() as d:
            r = await run(Path(d))
            self.assertEqual([o["slide_uid"] for o in r["mapped_slots"].values()], list(MATERIAL))
            self.assertEqual(r["terminal_revision"], 12)
            for slot, o in r["mapped_slots"].items():
                self.assertEqual(o["slot_alias"], f"shelf-{int(slot):02d}")
                frames = o["raw_frames"]
                self.assertNotEqual(frames[0]["sha256"], frames[1]["sha256"])
                self.assertEqual(o["evidence"], "fixture-pixels")
                for f in frames:
                    self.assertEqual(
                        hashlib.sha256((Path(d) / "camera" / f["raw"]).read_bytes()).hexdigest(),
                        f["sha256"],
                    )
            live = dict(r["mapped_slots"]["6"], loader_revision=13)
            match_map(live, r)
            for c in [dict(custody_epoch=99), dict(slide_uid=MATERIAL[0])]:
                with self.assertRaises(Refused):
                    match_map(dict(live, **c), r)

    async def test_duplicate_quarantines_loaded_slide_and_denies_restart(self):
        with tempfile.TemporaryDirectory() as d:
            async with stand(Path(d), glass=(MATERIAL[0],) * 6) as (c, handoff, _):
                with self.assertRaisesRegex(Refused, "Duplicate"):
                    await audit_plant(c, handoff)
                with self.assertRaisesRegex(Refused, "reconciliation"):
                    await audit(c, key="different-audit-key")
            pending = json.loads(next(Path(d).rglob("pending.json")).read_text())
            self.assertEqual(
                (pending["stage"], pending["slot"], pending["mode"]), ("shelf-02", 2, "identify")
            )
            failed = next(
                p
                for p in (next(Path(d).rglob("pending.json")).parent.glob("*.json"))
                if p.stem != "pending"
            )
            self.assertEqual(json.loads(failed.read_text())["status"], "quarantined")

    async def test_bhms_observer_expected_uid_and_nonce_collision(self):
        with tempfile.TemporaryDirectory() as d:
            async with stand(Path(d)) as (c, handoff, state):
                async with Station(c).connected() as s:
                    _, before = await s.snapshot()
                    command = asyncio.create_task(
                        s.transfer("load", 1, "shelf-01", before, "single-load")
                    )
                    await handoff(True, 1)
                    await command
                server = build_server(c)
                uri = "unix:" + d + "/observer.sock"
                async with AsyncExitStack() as st:
                    st.push_async_callback(server.close)
                    listener = await server.listen(uri)
                    st.push_async_callback(listener.close)
                    v = await st.enter_async_context(await Client.connect(uri, strict=True))
                    challenge = secrets.token_hex(16)

                    async def call(ch, key):
                        o = (
                            await v.actions_invoke(
                                DEVICE, "observe", dict(challenge=ch), operation_key=key, wait_ms=0
                            )
                        ).operation
                        while not o.settled:
                            o = (await v.operations_wait(o.operation_id, 100)).operation
                        return o

                    a = await call(challenge, "observe-1")
                    self.assertEqual(a.state, "completed", a.error)
                    self.assertEqual(a.result["slide_uid"], MATERIAL[0])
                    b = await call(challenge, "observe-2")
                    self.assertEqual(b.state, "failed")
                async with Station(c).connected() as s:
                    with self.assertRaisesRegex(Refused, "differs"):
                        await s.observe(secrets.token_hex(16), MATERIAL[4])
                    self.assertEqual((await s.snapshot())[1]["revision"], 1)
                    # Replace only incoming pixels: the same native shelf, stage, camera ID and axis metadata remain.
                    state["landed"] = MATERIAL[1]
                    self.assertEqual(
                        (await s.observe(secrets.token_hex(16)))["slide_uid"], MATERIAL[1]
                    )


if __name__ == "__main__":
    unittest.main()
