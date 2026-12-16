"""Run the three blind focus trials on a disposable nine-device simulator."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from examples.bhms.hifi_lab.focus_experiment import simulate


async def main(out: Path) -> None:
    runs = []
    for plane in (-32.5, 11.0, 36.5):
        with tempfile.TemporaryDirectory(prefix="bhms-focus-") as work:
            run = await simulate(Path(work), plane)
        runs.append(run)
        print(f"{plane:5.1f} µm   estimate {run['focus_um']:5.1f}   calls {run['tool_calls']}   verified {run['verified']}")
    out.write_text(json.dumps(runs, indent=2))
    if not all(r["verified"] for r in runs):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
