"""Local instrument console for simulated BHMS runs."""

import argparse
from datetime import datetime, timezone
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4
from .agent_control import AgentControl, ControlConflict, UnknownEffect, validate
from .session_history import CommandJournal

STATIC = Path(__file__).resolve().parent / "static"
INSTRUMENT = STATIC.parents[1] / "design/rotor-reader/compact/docked/Workstation.webp"
TERMINAL = {"complete", "cancelled", "failed", "interrupted"}
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
SURVEY = "Stage micrometer survey"


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def read_meta(directory):
    return json.loads((directory / "run.json").read_text())


def write_meta(directory, meta):
    tmp = directory / "run.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2, allow_nan=False) + "\n")
    tmp.replace(directory / "run.json")


class Runs:
    def __init__(self, root, pace, instrument=None):
        self.instrument = instrument
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lockfile = (self.root / ".console.lock").open("a")
        try:
            fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lockfile.close()
            raise RuntimeError(
                "Another console is already using this run directory."
            ) from None
        self.changed = threading.Condition()
        self.active = None
        self.worker = None
        self.stop_requested = threading.Event()
        self.pace = pace
        self.cache = {}
        self.control = None
        self.control_id = None
        for meta in self.list():
            if meta["status"] not in TERMINAL:
                meta.update(
                    status="interrupted",
                    ended=timestamp(),
                    detail="The console stopped before the run finished.",
                )
                write_meta(self.root / meta["id"], meta)

    def directory(self, run_id):
        if (
            not RUN_ID.fullmatch(run_id)
            or not (self.root / run_id / "run.json").is_file()
        ):
            raise FileNotFoundError(run_id)
        return self.root / run_id

    def list(self):
        with self.changed:
            result = [
                read_meta(p.parent)
                for p in self.root.glob("*/run.json")
                if RUN_ID.fullmatch(p.parent.name)
            ]
            return sorted(result, key=lambda m: m["started"], reverse=True)

    def start(
        self,
        seed,
        source="stage",
        goal=None,
        backend="twin",
        stand="reference",
        slot_number=4,
        cassette=False,
        beam_reference=False,
    ):
        with self.changed:
            if self.active:
                return read_meta(self.root / self.active), False
            run_id = (
                datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                + "-"
                + uuid4().hex[:8]
            )
            directory = self.root / run_id
            directory.mkdir()
            (directory / "events.jsonl").touch()
            title = (
                goal
                if source == "agent"
                else {
                    "stage": SURVEY,
                    "rack": SURVEY + " · Nine-pod firmware",
                    "gemko": SURVEY + " · Gemko dry objectives",
                    "rack-cassette": f"{SURVEY} · Gemko slot {slot_number:02d}",
                    "cassette": SURVEY + " · Slot 04",
                }[source]
            )
            meta = dict(
                id=run_id,
                title=title,
                started=timestamp(),
                ended=None,
                seed=seed,
                status="running",
                mode=(
                    "test_fixture"
                    if self.instrument.get("test_fixture")
                    else "installed"
                )
                if backend == "installed"
                else "simulation",
                source=source,
                backend="firmware"
                if source in ("rack", "gemko", "rack-cassette")
                else backend,
                stand="gemko" if source in ("gemko", "rack-cassette") else stand,
            )
            if beam_reference:
                meta["beam_reference"] = True
            if source == "rack-cassette":
                meta["slot_number"] = slot_number
            if source == "agent" and cassette:
                meta["cassette"] = True
            if source == "agent":
                journal = CommandJournal(directory)
                journal.prepare()
            write_meta(directory, meta)
            self.cache.clear()
            self.cache[run_id] = []
            self.active = run_id
            if source == "agent":
                self.control = AgentControl(journal)
                self.control_id = run_id
            self.stop_requested.clear()
            self.worker = threading.Thread(
                target=self.execute, args=(directory, meta), name="triact-survey"
            )
            self.worker.start()
            return dict(meta), True

    def execute(self, directory, meta):
        run_id = meta["id"]
        status, detail = "failed", "Acquisition ended unexpectedly."
        try:
            from .micrometer import JobCancelled, run_job

            options = {}
            result_path = directory / "measurement.json"
            if meta.get("source") == "cassette":
                from .cassette import run_cassette_job as run_job
            elif meta.get("source") == "rack-cassette":
                from .rack_cassette import run_rack_cassette_job as run_job

                options.update(
                    stand=meta["stand"], slot_number=meta.get("slot_number", 4)
                )
            elif meta.get("source") in ("rack", "gemko"):
                from .rack_survey import run_rack_job as run_job

                options.update(stand=meta["stand"])
            elif meta.get("source") == "agent":
                from .agent_control import run_agent_job as run_job

                options.update(
                    control=self.control,
                    goal=meta["title"],
                    backend=meta["backend"],
                    stand=meta["stand"],
                    cassette=meta.get("cassette", False),
                    beam_reference=meta.get("beam_reference", False),
                    installed_config=self.instrument
                    if meta["backend"] == "installed"
                    else None,
                )
                result_path = directory / "agent-result.json"

            with (directory / "events.jsonl").open("a", buffering=1) as log:

                def emit(event):
                    with self.changed:
                        events = self.cache[run_id]
                        entry = dict(event, seq=len(events) + 1, at=timestamp())
                        log.write(json.dumps(entry, allow_nan=False) + "\n")
                        events.append(entry)
                        self.changed.notify_all()
                    if (
                        self.pace
                        and "loader_phase" not in event
                        and "control_progress" not in event
                    ):
                        self.stop_requested.wait(self.pace)

                try:
                    result = run_job(
                        directory,
                        emit,
                        seed=meta["seed"],
                        cancel=self.stop_requested.is_set,
                        calibration_dir=self.root / "calibration",
                        **options,
                    )
                except JobCancelled as exc:
                    status, detail = "cancelled", str(exc)
                    return
            if not isinstance(result, dict) or not result_path.is_file():
                raise RuntimeError("Acquisition ended without a saved result.")
            status, detail = "complete", None
        except Exception as exc:
            detail = str(exc) or exc.__class__.__name__
            print(f"Run {run_id} failed: {detail}", file=sys.stderr, flush=True)
        finally:
            with self.changed:
                if self.control_id == run_id:
                    self.control.close(detail)
                meta.update(status=status, detail=detail, ended=timestamp())
                write_meta(directory, meta)
                self.active = None
                self.changed.notify_all()

    def events(self, run_id, after, wait):
        directory = self.directory(run_id)
        with self.changed:
            if run_id != self.active and run_id not in self.cache:
                path = directory / "events.jsonl"
                # A power interruption may leave an incomplete final JSON line.
                rows = (
                    path.read_bytes().splitlines(keepends=True)
                    if path.is_file()
                    else []
                )
                events = [json.loads(row) for row in rows if row.endswith(b"\n")]
            else:
                events = self.cache[run_id]
            deadline = time.monotonic() + wait
            while after >= len(events) and run_id == self.active:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.changed.wait(remaining)
            return dict(
                run=read_meta(directory), events=events[after:], count=len(events)
            )

    def history(self, run_id, **selection):
        directory = self.directory(run_id)
        with self.changed:
            run = read_meta(directory)
            if run.get("source") != "agent":
                raise ValueError("Command recovery requires an agent-directed session.")
            active = self.active == run_id and not self.stop_requested.is_set()
            # A stopping worker can still settle its in-flight command.
            packet = CommandJournal(directory).inspect(active=self.active == run_id, **selection)
            return dict(packet, session_open=active, run=run)

    def cancel(self, run_id):
        directory = self.directory(run_id)
        with self.changed:
            if self.active == run_id:
                self.stop_requested.set()
            return read_meta(directory)

    def command(self, run_id, body):
        with self.changed:
            if self.control_id != run_id:
                raise ControlConflict(
                    "This run does not have an active external controller."
                )
            control = self.control
        args = {k: v for k, v in body.items() if k != "key"}
        validate(args)
        return control.submit(body.get("key"), args)

    def close(self):
        self.stop_requested.set()
        if self.worker:
            self.worker.join()
        self.lockfile.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def respond(self, status, payload, mime="application/json"):
        data = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload, allow_nan=False).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header(
            "Cache-Control", "no-store" if mime == "application/json" else "no-cache"
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def file(self, path):
        self.respond(
            200,
            path.read_bytes(),
            mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        )

    def dispatch(self):
        target = urlsplit(self.path)
        path = unquote(target.path)
        runs = self.server.runs
        if self.command == "GET":
            if path == "/":
                return self.file(STATIC / "index.html")
            assets = {
                "/app.js": STATIC / "app.js",
                "/style.css": STATIC / "style.css",
                "/dm-sans.woff2": STATIC / "dm-sans.woff2",
                "/instrument.webp": INSTRUMENT,
            }
            if path in assets:
                return self.file(assets[path])
            if path == "/api/runs":
                return self.respond(200, {"runs": runs.list()})
        else:
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                return self.respond(403, {"error": "Use this console's local origin."})
            if self.headers.get_content_type() != "application/json":
                return self.respond(415, {"error": "A JSON request body is required."})
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                self.close_connection = True
                return self.respond(400, {"error": "Invalid request size."})
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if path == "/api/runs":
                seed = body.get("seed", 7)
                if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
                    raise ValueError("Seed must be an unsigned 32-bit integer.")
                source = body.get("source", "stage")
                if source not in (
                    "stage",
                    "rack",
                    "cassette",
                    "gemko",
                    "rack-cassette",
                    "agent",
                ):
                    raise ValueError(
                        "Choose stage, rack, cassette, gemko, rack-cassette or agent control."
                    )
                stand = body.get(
                    "stand",
                    "gemko" if source in ("gemko", "rack-cassette") else "reference",
                )
                if stand not in ("reference", "gemko") or (
                    source != "agent"
                    and stand
                    != (
                        "gemko" if source in ("gemko", "rack-cassette") else "reference"
                    )
                ):
                    raise ValueError("This workflow has no such stand profile.")
                cassette = body.get("cassette", False)
                if type(cassette) is not bool or (
                    "cassette" in body and source != "agent"
                ):
                    raise ValueError(
                        "The cassette option selects the loader in an agent session."
                    )
                native = (
                    source in ("rack", "gemko", "rack-cassette")
                    or stand == "gemko"
                    or cassette
                )
                backend = body.get("backend", "firmware" if native else "twin")
                beam_reference = body.get("beam_reference", False)
                if type(beam_reference) is not bool or (
                    beam_reference
                    and (source, backend, stand) != ("agent", "firmware", "gemko")
                ):
                    raise ValueError(
                        "The optical reference is available on the commissioned native Gemko agent fixture only."
                    )
                if backend == "installed":
                    if source != "agent" or runs.instrument is None:
                        raise ValueError(
                            "Installed sessions require an agent and a console started with --instrument."
                        )
                    if cassette and not runs.instrument.get("loader"):
                        raise ValueError(
                            "This instrument profile has no registered loader."
                        )
                    stand = runs.instrument.get("name", "Installed microscope")
                elif (
                    backend not in ("twin", "firmware")
                    or (native and backend != "firmware")
                    or (source in ("stage", "cassette") and backend != "twin")
                ):
                    raise ValueError("This backend cannot operate the selected stand.")
                goal = body.get("goal")
                slot_number = body.get("slot_number", 4)
                if "slot_number" in body and (
                    source != "rack-cassette"
                    or type(slot_number) is not int
                    or not 1 <= slot_number <= 6
                ):
                    raise ValueError("Choose cassette mode and a slot from 1 to 6.")
                if source == "agent" and (
                    not isinstance(goal, str) or not goal.strip() or len(goal) > 200
                ):
                    raise ValueError("Provide a session goal of 1–200 characters.")
                run, created = runs.start(
                    seed,
                    source,
                    goal.strip() if source == "agent" else None,
                    backend,
                    stand,
                    slot_number,
                    cassette,
                    beam_reference,
                )
                return self.respond(201 if created else 409, {"run": run})
        parts = path.strip("/").split("/")
        if len(parts) >= 4 and parts[:2] == ["api", "runs"]:
            run_id, resource = parts[2:4]
            directory = runs.directory(run_id)
            if self.command == "GET" and len(parts) == 4:
                if resource == "command-history":
                    params = parse_qs(target.query, keep_blank_values=True)
                    if set(params) - {"key", "after", "limit"} or any(len(v) != 1 for v in params.values()):
                        raise ValueError("Unsupported history selection.")
                    if "key" in params:
                        if len(params) != 1:
                            raise ValueError("Select either one command key or an ordinal page.")
                        return self.respond(200, runs.history(run_id, key=params["key"][0]))
                    return self.respond(200, runs.history(run_id, after=int(params.get("after", ["0"])[0]),
                                                               limit=int(params.get("limit", ["20"])[0])))
                if resource == "events":
                    params = parse_qs(target.query)
                    after = max(0, int(params.get("after", ["0"])[0]))
                    wait = min(15, max(0, int(params.get("wait", ["0"])[0])))
                    return self.respond(200, runs.events(run_id, after, wait))
                if resource == "trace":
                    return self.respond(
                        200,
                        (directory / "events.jsonl").read_bytes(),
                        "application/x-ndjson",
                    )
                if resource == "measurement":
                    return self.file(directory / "measurement.json")
                if resource == "agent-result":
                    return self.file(directory / "agent-result.json")
            if self.command == "GET" and resource == "image" and len(parts) > 4:
                image = directory.joinpath(*parts[4:]).resolve()
                if (
                    image.is_relative_to(directory)
                    and image.suffix == ".png"
                    and image.is_file()
                ):
                    return self.file(image)
            if self.command == "GET" and resource == "specimen-region" and len(parts) == 6:
                from .specimen_region import inspect_region

                q = parse_qs(target.query, keep_blank_values=True)
                names = ("x", "y", "width", "height")
                if set(q) != set(names) or any(len(q[k]) != 1 for k in names):
                    raise ValueError("Provide one x, y, width and height in native photosites.")
                box = [int(q[k][0]) for k in names]
                events = runs.events(run_id, 0, 0)["events"]
                return self.respond(200, inspect_region(directory, events, *parts[4:], box))
            if self.command == "GET" and resource == "raw" and len(parts) == 5:
                frame = (directory / "raw" / parts[4]).resolve()
                if frame.parent == directory / "raw" and frame.suffix == ".npy":
                    return self.file(frame)
            if self.command == "GET" and resource == "stage-datum" and len(parts) == 6:
                from .stage_metrology import DIGEST, JPEG, read_archive, unpack

                digest, member = parts[4:]
                if DIGEST.fullmatch(digest) and member in JPEG:
                    _, frames = unpack(read_archive(directory / "stage-datum", digest))
                    return self.respond(200, frames[JPEG.index(member)], "image/jpeg")
            if (
                self.command == "GET"
                and resource == "control-images"
                and len(parts) == 5
            ):
                name = parts[4]
                if re.fullmatch(r"[0-9a-f]{64}\.jpg", name):
                    frame = (directory / "control-images" / name).resolve()
                    if frame.parent == directory / "control-images":
                        return self.file(frame)
            if self.command == "POST" and len(parts) == 4 and resource == "stop":
                return self.respond(200, {"run": runs.cancel(run_id)})
            if self.command == "POST" and len(parts) == 4 and resource == "command":
                return self.respond(200, {"result": runs.command(run_id, body)})
        raise FileNotFoundError(path)

    def handle_request(self):
        try:
            hosts = {"localhost", "127.0.0.1"}
            if urlsplit("//" + self.headers.get("Host", "")).hostname not in hosts:
                self.close_connection = True
                return self.respond(
                    403, {"error": "Only local connections are accepted."}
                )
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except FileNotFoundError:
            self.respond(404, {"error": "Resource not found."})
        except (ControlConflict, UnknownEffect) as exc:
            self.respond(409, {"error": str(exc)})
        except (ValueError, UnicodeDecodeError) as exc:
            self.respond(400, {"error": str(exc)})

    do_GET = handle_request
    do_POST = handle_request

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--instrument",
        type=Path,
        help="Local commissioning profile for a fitted hub and camera",
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=Path(
            os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))
        )
        / "triact",
    )
    parser.add_argument(
        "--pace",
        type=float,
        default=0.12,
        help="Observation delay per event, in seconds.",
    )
    parser.add_argument(
        "--empty", action="store_true", help="Skip the first-run simulated example."
    )
    args = parser.parse_args()
    if not 0 <= args.pace <= 10:
        parser.error("Choose a pace between 0 and 10 seconds.")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        config = None
        if args.instrument:
            from .installed import read_config

            config = read_config(args.instrument)
        runs = Runs(args.data, args.pace, config)
        server.runs = runs
        try:
            if not runs.list() and not args.empty:
                runs.start(7)
            print(f"TriAct console: http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            runs.close()


if __name__ == "__main__":
    main()
