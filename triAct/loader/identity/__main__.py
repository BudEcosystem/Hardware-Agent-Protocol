"""Generate physical labels, observe a seated slide, or audit an explicitly commissioned cassette."""

import argparse, asyncio, json, secrets, time
from pathlib import Path
from .codes import sheet, new_uid


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    labels = sub.add_parser("labels")
    labels.add_argument("--out", type=Path, required=True)
    labels.add_argument("--uid", action="append")
    labels.add_argument("--count", type=int, default=6)
    for name in ("observe", "audit", "serve"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--profile", type=Path, required=True)
        if name == "observe":
            cmd.add_argument("--expected-uid")
            cmd.add_argument("--challenge")
            cmd.add_argument("--out", type=Path)
            cmd.add_argument("--map", type=Path)
        elif name == "audit":
            cmd.add_argument("--key", required=True)
            cmd.add_argument("--out", type=Path, required=True)
        else:
            cmd.add_argument("--transport", required=True)
    a = p.parse_args()
    if a.action == "labels":
        if not 1 <= a.count <= 1000:
            p.error("--count must be within 1–1000")
        out = sheet(a.out, a.uid or [new_uid() for _ in range(a.count)])
        (a.out / "tokens.json").write_text(json.dumps(out, indent=2) + "\n")
        print(a.out / "tokens.json")
        return
    from .collector import read_profile, observe_stage, audit, match_map, validate_live

    c = read_profile(a.profile)
    if a.action == "serve":
        from .endpoint import build_server

        server = build_server(c)
        try:
            await server.serve(a.transport)
        finally:
            await server.close()
        return
    if a.action == "audit":
        out = await audit(c, key=a.key)
    else:
        nonce = a.challenge or secrets.token_hex(16)
        requested = time.monotonic_ns()
        out = await observe_stage(c, challenge=nonce, expected_uid=a.expected_uid)
        validate_live(out, nonce, requested)
        if a.map:
            match_map(out, json.loads(a.map.read_text()))
    text = json.dumps(out, indent=2, allow_nan=False)
    if a.out:
        a.out.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    asyncio.run(main())
