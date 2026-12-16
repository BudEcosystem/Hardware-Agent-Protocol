"""Use disposable Chromium and a loopback Studio simulator to commission a view through the UI."""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path


def serve(fd, work):
    import uvicorn
    from guardian_agent import QuboGuardianStack
    from qubo_stream_decoder import SimSceneState
    from run_guardian import create_app

    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225), pan_deg=700)
    stack = QuboGuardianStack(work, mode="sim", vision_backend="fast_cv", sim_scene=scene, default_fps=8,
                              auto_handle_triggers_with_claude=False)
    uvicorn.run(create_app(stack), fd=fd, access_log=False, log_level="warning", timeout_graceful_shutdown=3)


def test_browser(url):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.environ.get("STUDIO_CHROMIUM"))
        page = browser.new_page()
        errors, calls = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: calls.append(r.url) if r.method == "POST" else None)
        page.goto(url, wait_until="domcontentloaded")
        page.locator('[data-preset="pickup"]').click()
        page.locator("#pickup-survey summary").click()
        run = page.locator("#survey-start")
        note = page.locator("#survey-result")
        assert not calls
        with page.expect_response(url + "/api/vision/survey") as first:
            run.click()
        result = first.value.json()
        assert result["selected"] is None and result["finalPosition"] == [700, 0], result
        expect(note).to_contain_text("No suitable view")
        positions = page.locator("#survey-positions")
        positions.fill("0.1,0")
        run.click()
        expect(note).to_contain_text("whole numbers")
        assert len(calls) == 1
        positions.fill("-480,0\n0,0\n300,0")
        expect(run).to_have_text("Search with camera moves")
        with page.expect_response(url + "/api/vision/survey") as moved:
            run.click()
        response = moved.value.json()
        assert response["selected"] == [0, 0] and response["finalViewId"] != result["finalViewId"], response
        expect(note).to_contain_text("Review the feed")
        monitor, deploy = page.locator("#monitor-input"), page.locator("#btn-deploy-rule")
        instruction = monitor.input_value()
        monitor.fill(instruction.replace("bag", "phone"))
        deploy.click()
        expect(page.locator("#composer-status")).to_contain_text("discard the previous search")
        assert len(calls) == 2
        monitor.fill(instruction)
        with page.expect_response(url + "/api/rules/nl") as deployed:
            deploy.click()
        rule, = deployed.value.json()["rules"]
        expect(page.locator("#composer-status")).to_contain_text("Deployed")
        assert rule["cameraViewId"] == response["finalViewId"] and rule["ruleType"] == "conditional_pickup"
        assert calls == [url + "/api/vision/survey"] * 2 + [url + "/api/rules/nl"]
        assert not errors, errors
        browser.close()
        return {"browser": "Chromium", "simulator": "fast_cv", "initial": result["finalPosition"],
                "views": response["views"], "selected": response["selected"], "pinned": True, "postCount": len(calls),
                "automaticMoves": 0, "invalidPointBlocked": True, "changedInstructionBlocked": True, "pageErrors": errors}


def run(python):
    with tempfile.TemporaryDirectory() as directory, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        env = {**os.environ, "BHMS_STATE_DIR": directory + "/state"}
        env.pop("ANTHROPIC_API_KEY", None)
        with subprocess.Popen([python, __file__, "--serve", str(sock.fileno()), directory],
                              env=env, pass_fds=[sock.fileno()]) as server:
            try:
                return test_browser(url)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    server.kill()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        serve(int(sys.argv[2]), Path(sys.argv[3]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("guardian_python", type=Path)
        parser.add_argument("report", type=Path)
        args = parser.parse_args()
        report = run(args.guardian_python)
        args.report.write_text(json.dumps(report, indent=2) + "\n")
        print(report)
