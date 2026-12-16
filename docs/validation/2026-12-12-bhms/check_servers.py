"""Run the Python wire conformance harness against each local stdio simulator."""
import asyncio
import csv
import sys
from collections import Counter
from pathlib import Path

from bhms.conformance.runner import RunOptions, run


async def main(out: Path) -> int:
    out.mkdir(exist_ok=True, parents=True)
    command = "node " + str(Path("sdk/typescript/dist/src/testing/conformanceDevice.js").resolve())
    code = 0
    for language, device in [("python", None), ("typescript", command)]:
        report = await run(RunOptions(target="conformance-device", device_command=device, seed=7, strict=True, simulated=True))
        if report.fatal:
            raise RuntimeError(report.fatal)
        print(language, "requirements", report.counts,
              "checks", dict(Counter(c.status.value for c in report.checks)), flush=True)
        for check in report.checks:
            if check.status.value == "failed":
                print(check.name, check.message[:300], flush=True)
        with (out / f"{language}-requirements.csv").open("w", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["id", "profile", "level", "status", "unproven", "checks", "reason"])
            for row in report.rows:
                writer.writerow([row.id, row.profile, row.level, row.status.value, int(row.unproven),
                                 " ".join(row.checks), row.reason if row.status.value != "failed" else "see runner output"])
        code = max(code, report.exit_code)
    return code


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(Path(sys.argv[1]))))
