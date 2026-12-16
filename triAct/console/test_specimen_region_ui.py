"""Browser checkout for the native photosite inspector using archived installed-endpoint frames."""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

import numpy as np
from PIL import Image

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ARCHIVE = Path(__file__).resolve().parent / "review/gauge-comparison/session.zip"


@unittest.skipUnless(
    sync_playwright, "Playwright is required for this optional browser checkout"
)
class RegionBrowser(unittest.TestCase):
    def test_handwheel_trace_and_camera_only_field_links(self):
        archive = Path(__file__).resolve().parent / "review/handwheel/session.zip"

        def verify(browser, origin, run, frames):
            trace = [json.loads(line) for line in (run/"events.jsonl").read_text().splitlines()]
            located = next(x["passive_location"] for x in trace if x.get("passive_location"))
            page = browser.new_page(viewport={"width": 1440, "height": 1060})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(origin + "/#run/" + run.name)
            page.get_by_text("Position requires a fresh reference",exact=True).wait_for()
            self.assertIn("5.62 px",page.locator("#stage-fit").inner_text())
            page.get_by_text("AX03 clutch released, encoder 8 edges.",exact=True).wait_for()
            buttons = page.locator("#stage-probes button")
            self.assertEqual(buttons.count(),2)
            for i, sample in enumerate(located["samples"]):
                buttons.nth(i).click()
                source = next(f for f in frames if f["sensor"]["frame_id"]==sample["frame_id"])
                self.assertTrue(page.locator("#frame-image").get_attribute("src").endswith(source["frame"]))
                self.assertIn("unreferenced",page.locator("#x").inner_text())
            if output := os.getenv("TRIACT_HANDWHEEL_UI"):
                page.locator("#stage-map").scroll_into_view_if_needed()
                page.get_by_text("Position requires a fresh reference",exact=True).evaluate(
                    "(el) => {const t=document.querySelector('#timeline'); t.scrollTop+=el.closest('article').getBoundingClientRect().top-t.getBoundingClientRect().top;}"
                )
                page.screenshot(path=output)
            self.assertEqual(errors,[])

        self.serve_archive(archive,verify)

    def test_region_pointer_keyboard_archives_races_and_failure(self):
        self.serve_archive(ARCHIVE, self.exercise)

    def test_classified_marks_require_the_same_native_exposure(self):
        archive = Path(__file__).resolve().parent / "review/spot-inspection/session.zip"
        self.serve_archive(archive, self.exercise_annotations)

    def test_six_archived_slide_mark_sets(self):
        archive = (
            Path(__file__).resolve().parent
            / "review/spot-inspection/cassette-session.zip"
        )

        def verify(browser, origin, run, frames):
            path = run / "events.jsonl"
            all_events = [json.loads(line) for line in path.read_text().splitlines()]
            marks = [
                e["specimen_annotation"]
                for e in all_events
                if e["kind"] == "annotation"
            ]
            self.assertEqual(len(marks), 6)
            page = browser.new_page()
            page.goto(origin + "/#run/" + run.name)
            for mark in marks:
                link = page.locator(
                    f'article[data-kind="annotation"][data-source-event="{mark["source_event"]}"] button.frame-link'
                )
                link.click()
                target = page.locator("#specimen-marks")
                target.wait_for(state="visible")
                self.assertEqual(
                    target.locator("g text").all_text_contents(),
                    [p["label"] for p in mark["points"]],
                )
                self.assertTrue(
                    page.locator("#frame-image")
                    .get_attribute("src")
                    .endswith(mark["frame"])
                )

        self.serve_archive(archive, verify)

    def serve_archive(self, archive, visitor):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with zipfile.ZipFile(archive) as z:
                z.extractall(root)
            run = next(root.glob("*/run.json")).parent
            trace = [
                json.loads(line)
                for line in (run / "events.jsonl").read_text().splitlines()
            ]
            frames = [e for e in trace if e.get("kind") == "frame" and "sensor" in e]
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "triAct.console",
                    "--port",
                    "0",
                    "--data",
                    td,
                    "--empty",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                origin = proc.stdout.readline().split()[-1]
                with sync_playwright() as p:
                    binary = os.environ.get(
                        "TRIACT_CHROMIUM", p.chromium.executable_path
                    )
                    if not Path(binary).is_file():
                        self.skipTest(
                            "Install the Playwright Chromium binary or set TRIACT_CHROMIUM."
                        )
                    browser = p.chromium.launch(
                        executable_path=binary, args=["--no-sandbox"]
                    )
                    try:
                        visitor(browser, origin, run, frames)
                    finally:
                        browser.close()
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                proc.stdout.close()

    def exercise_annotations(self, browser, origin, run, frames):
        path = run / "events.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()]
        annotation = next(e for e in events if e["kind"] == "annotation")
        marks = annotation["specimen_annotation"]
        source = next(f for f in frames if f["seq"] == marks["source_event"])
        target_index = frames.index(source)
        self.assertEqual(
            sorted(p["label"] for p in marks["points"]),
            ["Image-fixed", "Moves with glass", "Moves with glass"],
        )
        # Exercise wrong hash, dimensions, event, ID and frame path on the temporary archive only.
        with path.open("a") as out:
            for i, mismatched in enumerate(
                (
                    {"source_sha256": "a" * 64},
                    {"source_event": 0},
                    {"source_size_xy": [1, 1]},
                    {"frame_id": "e" * 32},
                    {"frame": "frames/other.png"},
                ),
                1,
            ):
                invalid = dict(
                    marks,
                    points=[dict(x=10, y=10, label="Mismatched source")],
                    **mismatched,
                )
                entry = dict(
                    annotation, seq=len(events) + i, specimen_annotation=invalid
                )
                out.write(json.dumps(entry) + "\n")
        page = browser.new_page(
            viewport={"width": 1380, "height": 1000}, device_scale_factor=1
        )
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(origin + "/#run/" + run.name)
        page.wait_for_function(
            f"document.querySelectorAll('#strip button').length==={len(frames)}"
        )
        page.locator("#strip button").nth(target_index).click()
        layer = page.locator("#specimen-marks")
        layer.wait_for(state="visible")
        self.assertEqual(layer.locator("g").count(), len(marks["points"]))

        def check_positions(layer, points, box):
            sx, sy, width, height = box
            measured = layer.evaluate(
                """svg=>{let m=svg.viewBox.baseVal;return {width:m.width,height:m.height,marks:Array.from(svg.querySelectorAll('g'),g=>({x:Number(g.querySelector('circle').getAttribute('cx')),y:Number(g.querySelector('circle').getAttribute('cy')),label:g.querySelector('text').textContent}))}}"""
            )
            for p, v in zip(points, measured["marks"], strict=True):
                self.assertEqual(v["label"], p["label"])
                self.assertAlmostEqual(
                    v["x"], (p["x"] + 0.5 - sx) * measured["width"] / width, places=4
                )
                self.assertAlmostEqual(
                    v["y"], (p["y"] + 0.5 - sy) * measured["height"] / height, places=4
                )

        check_positions(layer, marks["points"], [0, 0, *marks["source_size_xy"]])
        page.locator("#photosites").click()
        point = marks["points"][0]
        rect = [int(point["x"]) - 39, int(point["y"]) - 35, 80, 70]
        for name, v in zip(("x", "y", "width", "height"), rect, strict=True):
            page.locator("#photosite-" + name).fill(str(v))
        page.locator("#photosite-form button").click()
        tile = page.locator("#photosite-marks")
        tile.wait_for(state="visible")
        check_positions(tile, [point], rect)
        page.locator("#specimen-labels").focus()
        page.keyboard.press("Space")
        self.assertTrue(layer.is_hidden())
        self.assertTrue(tile.is_hidden())
        self.assertEqual(
            page.locator("#specimen-labels").get_attribute("aria-pressed"), "false"
        )
        page.keyboard.press("Space")
        layer.wait_for(state="visible")
        tile.wait_for(state="visible")
        if out := os.environ.get("TRIACT_ROI_UI_REVIEW"):
            target = Path(out)
            target.mkdir(exist_ok=True, parents=True)
            page.evaluate("window.scrollTo(0,0)")
            page.locator(".camera").screenshot(
                path=str(target / "annotated-inspector.png")
            )
            (target / "annotations.json").write_text(
                json.dumps(
                    dict(
                        run=run.name,
                        source_event=marks["source_event"],
                        source_sha256=marks["source_sha256"],
                        frame_id=marks["frame_id"],
                        points=marks["points"],
                        inspected_box_xywh=rect,
                        mismatched_annotations_excluded=5,
                    ),
                    indent=2,
                )
                + "\n"
            )
        page.locator("#strip button").nth((target_index + 1) % len(frames)).click()
        self.assertTrue(layer.is_hidden())
        self.assertTrue(tile.is_hidden())
        self.assertTrue(page.locator("#specimen-labels").is_hidden())
        self.assertEqual(errors, [])

    def exercise(self, browser, origin, run, frames):
        self.assertEqual(len(frames), 12)
        page = browser.new_page(
            viewport={"width": 1380, "height": 1000}, device_scale_factor=1
        )
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        pages = []
        page.on(
            "request",
            lambda request: (
                pages.append(request.url)
                if "/specimen-region/" in request.url
                else None
            ),
        )
        page.goto(origin + "/#run/" + run.name)
        page.locator("#strip .thumb").last.wait_for()
        page.wait_for_function("document.querySelectorAll('#strip .thumb').length===12")
        page.locator("#strip button").first.click()
        page.locator("#photosites").focus()
        page.keyboard.press("Enter")
        tile = page.locator("#photosite-image")
        tile.wait_for(state="visible")
        self.assertEqual(
            page.locator("#photosites").get_attribute("aria-expanded"), "true"
        )
        self.assertEqual(tile.evaluate("n=>[n.naturalWidth,n.naturalHeight]"), [80, 80])
        for name, v in (("x", 91), ("y", 94), ("width", 81), ("height", 63)):
            page.locator("#photosite-" + name).fill(str(v))
        with page.expect_response(lambda r: "/specimen-region/" in r.url) as packet:
            page.locator("#photosite-height").press("Enter")
        data = packet.value.json()
        r = data["region"]
        self.assertEqual(r["box_xywh"], [91, 94, 81, 63])
        tile.wait_for(state="visible")
        source = np.load(run / frames[0]["raw_frame"], allow_pickle=False)
        actual = source[94:157, 91:172]
        self.assertEqual(
            [int(actual.min()), int(actual.max())], [r["min_count"], r["max_count"]]
        )
        self.assertTrue(page.locator("#photosite-range").inner_text())
        page.locator("#photosite-zoom").select_option("1")
        self.assertEqual(
            tile.evaluate(
                "n=>[n.getBoundingClientRect().width,n.getBoundingClientRect().height]"
            ),
            [81, 63],
        )
        # Compare downloaded native PNG to the real NPY, including Bayer phase and the reversible storage shift.
        with page.expect_download() as downloaded:
            page.locator("#photosite-download").click()
        png = Path(downloaded.value.path()).read_bytes()
        self.assertEqual(hashlib.sha256(png).hexdigest(), r["png_sha256"])
        self.assertTrue(
            np.array_equal(
                np.array(Image.open(io.BytesIO(png))) >> r["png_left_shift"], actual
            )
        )
        view = page.locator("#frame-image")
        geo = view.evaluate(
            """n=>{const b=n.getBoundingClientRect(),s=Math.min(b.width/n.naturalWidth,b.height/n.naturalHeight);const w=s*n.naturalWidth,h=s*n.naturalHeight;return {left:b.left+(b.width-w)/2,top:b.top+(b.height-h)/2,w,h,outerLeft:b.left}}"""
        )
        nreq = len(pages)
        self.assertGreater(geo["left"] - geo["outerLeft"], 10)
        page.mouse.click(geo["outerLeft"] + 2, geo["top"] + geo["h"] / 2)
        self.assertEqual(len(pages), nreq)
        with page.expect_response(
            lambda response: "/specimen-region/" in response.url
        ) as reply:
            page.mouse.click(geo["left"] + geo["w"] - 1, geo["top"] + geo["h"] - 1)
        self.assertEqual(reply.value.json()["region"]["box_xywh"], [239, 257, 81, 63])
        tile.wait_for(state="visible")
        # Near-edge typed origins are exact, and the rectangle is clipped to remaining photosites.
        page.locator("#photosite-x").fill("318")
        page.locator("#photosite-y").fill("319")
        with page.expect_response(
            lambda response: "/specimen-region/" in response.url
        ) as reply:
            page.locator("#photosite-form button").click()
        self.assertEqual(reply.value.json()["region"]["box_xywh"], [318, 319, 2, 1])
        tile.wait_for(state="visible")
        # Delay the old generation past a newly selected frame even when abort is swallowed by transport.
        page.evaluate(
            """() => {const request=window.fetch;window.fetch=(path, init) => {
          if(String(path).includes('/specimen-region/') && String(path).includes('x=317&')) {
            const opts={...init};delete opts.signal;
            return request(path,opts).then(response=>new Promise(resolve=>{window.releaseOld=()=>resolve(response);}));
          }return request(path,init);};}"""
        )
        page.locator("#photosite-x").fill("317")
        page.locator("#photosite-form button").click()
        page.wait_for_function("typeof window.releaseOld==='function'")
        page.locator("#photosite-x").fill("152")
        page.locator("#photosite-form button").click()
        tile.wait_for(state="visible")
        page.locator("#strip button").last.click()
        page.wait_for_function(
            "document.querySelector('#photosite-status').textContent.startsWith('Frame 12 ·')"
        )
        page.evaluate("releaseOld()")
        self.assertTrue(
            page.locator("#photosite-status").inner_text().startswith("Frame 12 ·")
        )
        self.assertIn(
            frames[-1]["frame_id"],
            page.locator("#photosite-download").get_attribute("download"),
        )
        # A failing hash/display request clears the prior pixels and retains recoverable input.
        page.route(
            "**/specimen-region/**",
            lambda route: route.fulfill(
                status=400,
                content_type="application/json",
                body='{"error":"Archived source digest mismatch."}',
            ),
        )
        page.locator("#photosite-form button").click()
        page.wait_for_function(
            "document.querySelector('#photosite-status').textContent.includes('digest mismatch')"
        )
        self.assertTrue(tile.is_hidden())
        self.assertTrue(page.locator("#photosite-download").is_hidden())
        page.unroute("**/specimen-region/**")
        for name, v in (("x", 170), ("y", 119), ("width", 86), ("height", 72)):
            page.locator("#photosite-" + name).fill(str(v))
        page.locator("#photosite-zoom").select_option("2")
        page.locator("#photosite-form button").click()
        tile.wait_for(state="visible")
        with page.expect_download() as again:
            page.locator("#photosite-download").click()
        final_png = Path(again.value.path()).read_bytes()
        final_source = np.load(run / frames[-1]["raw_frame"], allow_pickle=False)[
            119:191, 170:256
        ]
        final_shift = (
            frames[-1]["sensor"]["storage_bits"] - frames[-1]["sensor"]["valid_bits"]
        )
        self.assertTrue(
            np.array_equal(
                np.array(Image.open(io.BytesIO(final_png))) >> final_shift, final_source
            )
        )
        self.assertIn(
            "counts × " + str(2**final_shift),
            page.locator("#photosite-encoding").inner_text(),
        )
        if page.locator("#dimensions").get_attribute("aria-pressed") == "true":
            page.locator("#dimensions").click()
        proof = {}
        if out := os.environ.get("TRIACT_ROI_UI_REVIEW"):
            target = Path(out)
            target.mkdir(exist_ok=True, parents=True)
            page.evaluate("window.scrollTo(0,0)")
            page.screenshot(path=str(target / "console.png"))
            page.locator(".camera").screenshot(path=str(target / "inspector.png"))
            proof = dict(
                run=run.name,
                accepted_frames=len(frames),
                historical_frame=frames[0]["frame_id"],
                tested_box_xywh=[91, 94, 81, 63],
                source_sha256=r["source_sha256"],
                verified_png_sha256=r["png_sha256"],
                edge_pointer_xywh=[239, 257, 81, 63],
                edge_typed_xywh=[318, 319, 2, 1],
                recovered_display_frame=frames[-1]["frame_id"],
                displayed_box_xywh=[170, 119, 86, 72],
                displayed_png_sha256=hashlib.sha256(final_png).hexdigest(),
                evidence="Archived native service fixture camera; two exact native NPY-to-PNG comparisons",
            )
        page.set_viewport_size({"width": 390, "height": 844})
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
        )
        if proof:
            page.locator("#photosite-panel").screenshot(
                path=str(target / "mobile-inspector.png")
            )
            proof["mobile_viewport"] = 390
            proof["window_errors"] = errors
            (target / "browser.json").write_text(json.dumps(proof, indent=2) + "\n")
        page.locator("#photosites").click()
        self.assertTrue(page.locator("#photosite-panel").is_hidden())

        # Public metadata for a legacy simulation has no eligible installed camera receipt.
        run_file = run / "run.json"
        metadata = json.loads(run_file.read_text())
        metadata["backend"] = "twin"
        run_file.write_text(json.dumps(metadata))
        page.reload()
        page.wait_for_function("document.querySelectorAll('#strip .thumb').length===12")
        self.assertTrue(page.locator("#photosites").is_hidden())
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
