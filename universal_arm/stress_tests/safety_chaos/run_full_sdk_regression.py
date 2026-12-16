#!/usr/bin/env python3
"""Full Repo-Wide BHMS SDK Regression Sweep (Python + TypeScript + C/C++).

Runs all three BHMS SDK test suites across the repository without modifying any SDK source:
  1. Python SDK:     ``/usr/bin/python3 -m pytest -q sdk/python/tests`` (full dev extras installed)
  2. TypeScript SDK: ``npm test`` in ``sdk/typescript`` (TypeScript build + ``node --test``)
  3. C / C++ SDK:    Out-of-tree CMake build (with ASan+UBSan) + ``ctest --output-on-failure``

Outputs exact pass/fail/skip/error breakdown to ``full_sdk_regression_results.json``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

OUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = OUT_DIR.parents[2]
OUT_JSON = OUT_DIR / "full_sdk_regression_results.json"
C_BUILD_DIR = OUT_DIR / "_c_sdk_build"


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout_s: int = 600,
) -> tuple[int, str, str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout_s,
    )
    elapsed = round(time.perf_counter() - t0, 3)
    return proc.returncode, proc.stdout, proc.stderr, elapsed


def parse_pytest_summary(output: str) -> dict[str, int]:
    """Parse final pytest summary line like '2685 passed, 5 skipped in 42.10s'."""
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0, "xfailed": 0, "xpassed": 0, "deselected": 0}
    summary_line = ""
    for line in reversed(output.splitlines()):
        if any(tok in line for tok in (" passed", " failed", " error", " skipped")):
            summary_line = line
            break
    for key, pat in (
        ("passed", r"(\d+)\s+passed"),
        ("failed", r"(\d+)\s+failed"),
        ("skipped", r"(\d+)\s+skipped"),
        ("errors", r"(\d+)\s+errors?"),
        ("xfailed", r"(\d+)\s+xfailed"),
        ("xpassed", r"(\d+)\s+xpassed"),
        ("deselected", r"(\d+)\s+deselected"),
    ):
        m = re.search(pat, summary_line)
        if m:
            counts[key] = int(m.group(1))
    return counts


def parse_node_test_summary(output: str) -> dict[str, int]:
    """Parse Node.js native test runner summary (# tests, # pass, # fail, # skipped, # cancelled)."""
    counts = {"total": 0, "passed": 0, "failed": 0, "skipped": 0, "cancelled": 0, "todo": 0}
    patterns = {
        "total": r"(?:^|\n)[ℹ#]\s*tests\s+(\d+)",
        "passed": r"(?:^|\n)[ℹ#]\s*pass\s+(\d+)",
        "failed": r"(?:^|\n)[ℹ#]\s*fail\s+(\d+)",
        "skipped": r"(?:^|\n)[ℹ#]\s*skipped\s+(\d+)",
        "cancelled": r"(?:^|\n)[ℹ#]\s*cancelled\s+(\d+)",
        "todo": r"(?:^|\n)[ℹ#]\s*todo\s+(\d+)",
    }
    for key, pat in patterns.items():
        matches = re.findall(pat, output)
        if matches:
            counts[key] = int(matches[-1])
    return counts


def parse_ctest_summary(output: str) -> dict[str, Any]:
    """Parse CTest summary ('100% tests passed, 0 tests failed out of 10') and individual test names."""
    passed_tests = re.findall(r"Test\s+#\d+:\s+(\S+)\s+\.+\s+Passed", output)
    failed_tests = re.findall(r"Test\s+#\d+:\s+(\S+)\s+\.+\*+Failed", output)
    m_tot = re.search(r"(\d+)\s+tests failed out of\s+(\d+)", output)
    total = int(m_tot.group(2)) if m_tot else len(passed_tests) + len(failed_tests)
    failed = int(m_tot.group(1)) if m_tot else len(failed_tests)
    passed = total - failed
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "skipped": 0,
        "passed_test_names": passed_tests,
        "failed_test_names": failed_tests,
    }


def run_python_sdk_suite() -> dict[str, Any]:
    py_exe = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable
    py_sdk_dir = REPO_ROOT / "sdk" / "python"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(py_sdk_dir / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    cache_dir = OUT_DIR / "_pytest_cache_sdk"
    cmd = [
        py_exe,
        "-m",
        "pytest",
        "-q",
        "-n",
        "6",
        "--dist",
        "loadfile",
        "-o",
        f"cache_dir={cache_dir}",
        str(py_sdk_dir / "tests"),
    ]
    rc, out, err, elapsed = _run_cmd(cmd, cwd=py_sdk_dir, env=env, timeout_s=900)
    shutil.rmtree(cache_dir, ignore_errors=True)
    combined = out + "\n" + err
    counts = parse_pytest_summary(combined)
    tail_lines = [ln for ln in combined.strip().splitlines()[-12:]]
    return {
        "suite": "sdk/python",
        "command": " ".join(cmd),
        "interpreter": py_exe,
        "exit_code": rc,
        "runtime_s": elapsed,
        "passed": counts["passed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "errors": counts["errors"],
        "xfailed": counts["xfailed"],
        "deselected": counts["deselected"],
        "zero_regressions": rc == 0 and counts["failed"] == 0 and counts["errors"] == 0 and counts["passed"] > 0,
        "summary_tail": tail_lines,
    }


def run_typescript_sdk_suite() -> dict[str, Any]:
    ts_sdk_dir = REPO_ROOT / "sdk" / "typescript"
    cmd = ["npm", "test"]
    rc, out, err, elapsed = _run_cmd(cmd, cwd=ts_sdk_dir, timeout_s=300)
    combined = out + "\n" + err
    counts = parse_node_test_summary(combined)
    tail_lines = [ln for ln in combined.strip().splitlines()[-15:]]
    return {
        "suite": "sdk/typescript",
        "command": "npm test",
        "exit_code": rc,
        "runtime_s": elapsed,
        "total": counts["total"],
        "passed": counts["passed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "cancelled": counts["cancelled"],
        "todo": counts["todo"],
        "zero_regressions": rc == 0 and counts["failed"] == 0 and counts["cancelled"] == 0 and counts["passed"] > 0,
        "summary_tail": tail_lines,
    }


def run_c_sdk_suite() -> dict[str, Any]:
    c_sdk_dir = REPO_ROOT / "sdk" / "c"
    if C_BUILD_DIR.exists():
        shutil.rmtree(C_BUILD_DIR)
    C_BUILD_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    try:
        rc_cfg, out_cfg, err_cfg, t_cfg = _run_cmd(
            ["cmake", "-S", str(c_sdk_dir), "-B", str(C_BUILD_DIR), "-DBHMS_SANITIZE=ON", "-DBHMS_BUILD_TESTS=ON"],
            cwd=OUT_DIR,
            timeout_s=120,
        )
        if rc_cfg != 0:
            return {
                "suite": "sdk/c",
                "stage_failed": "cmake_configure",
                "exit_code": rc_cfg,
                "runtime_s": t_cfg,
                "passed": 0,
                "failed": 1,
                "skipped": 0,
                "zero_regressions": False,
                "summary_tail": (out_cfg + "\n" + err_cfg).splitlines()[-15:],
            }

        jobs = str(max(2, min(8, os.cpu_count() or 4)))
        rc_bld, out_bld, err_bld, t_bld = _run_cmd(
            ["cmake", "--build", str(C_BUILD_DIR), f"-j{jobs}"],
            cwd=OUT_DIR,
            timeout_s=180,
        )
        if rc_bld != 0:
            return {
                "suite": "sdk/c",
                "stage_failed": "cmake_build",
                "exit_code": rc_bld,
                "runtime_s": round(t_cfg + t_bld, 3),
                "passed": 0,
                "failed": 1,
                "skipped": 0,
                "zero_regressions": False,
                "summary_tail": (out_bld + "\n" + err_bld).splitlines()[-15:],
            }

        rc_tst, out_tst, err_tst, t_tst = _run_cmd(
            ["ctest", "--test-dir", str(C_BUILD_DIR), "--output-on-failure"],
            cwd=OUT_DIR,
            timeout_s=180,
        )
        combined = out_tst + "\n" + err_tst
        parsed = parse_ctest_summary(combined)
        return {
            "suite": "sdk/c",
            "command": f"cmake -S sdk/c -B <out-of-tree> -DBHMS_SANITIZE=ON && cmake --build && ctest --output-on-failure",
            "sanitizers": "ASan+UBSan",
            "exit_code": rc_tst,
            "runtime_s": round(time.perf_counter() - t0, 3),
            "configure_s": t_cfg,
            "build_s": t_bld,
            "ctest_s": t_tst,
            "total": parsed["total"],
            "passed": parsed["passed"],
            "failed": parsed["failed"],
            "skipped": parsed["skipped"],
            "passed_test_names": parsed["passed_test_names"],
            "failed_test_names": parsed["failed_test_names"],
            "zero_regressions": rc_tst == 0 and parsed["failed"] == 0 and parsed["passed"] > 0,
            "summary_tail": combined.strip().splitlines()[-18:],
        }
    finally:
        shutil.rmtree(C_BUILD_DIR, ignore_errors=True)


def main() -> int:
    t0 = time.perf_counter()
    print("Running C/C++ SDK suite (CMake + ASan/UBSan + CTest)...", flush=True)
    c_res = run_c_sdk_suite()
    print(f"  sdk/c:          {c_res['passed']}/{c_res.get('total', c_res['passed'])} passed, {c_res['failed']} failed ({c_res['runtime_s']} s)", flush=True)

    print("Running TypeScript/JS SDK suite (npm test)...", flush=True)
    ts_res = run_typescript_sdk_suite()
    print(f"  sdk/typescript: {ts_res['passed']}/{ts_res['total']} passed, {ts_res['failed']} failed, {ts_res['skipped']} skipped ({ts_res['runtime_s']} s)", flush=True)

    print("Running Python SDK suite (/usr/bin/python3 -m pytest -q sdk/python/tests)...", flush=True)
    py_res = run_python_sdk_suite()
    print(f"  sdk/python:     {py_res['passed']} passed, {py_res['failed']} failed, {py_res['skipped']} skipped, {py_res['errors']} errors ({py_res['runtime_s']} s)", flush=True)

    all_zero_regressions = c_res["zero_regressions"] and ts_res["zero_regressions"] and py_res["zero_regressions"]
    report = {
        "schema": "tendobrick.full_sdk_regression.v1",
        "runtime_s": round(time.perf_counter() - t0, 3),
        "zero_regressions_confirmed": all_zero_regressions,
        "totals": {
            "passed": py_res["passed"] + ts_res["passed"] + c_res["passed"],
            "failed": py_res["failed"] + ts_res["failed"] + c_res["failed"],
            "skipped": py_res["skipped"] + ts_res["skipped"] + c_res["skipped"],
            "errors": py_res["errors"],
        },
        "suites": {
            "python": py_res,
            "typescript": ts_res,
            "c": c_res,
        },
    }
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nTOTAL ACROSS ALL 3 SDKS: {report['totals']} | zero_regressions={all_zero_regressions}")
    print(f"Saved: {OUT_JSON}")
    return 0 if all_zero_regressions else 1


if __name__ == "__main__":
    raise SystemExit(main())
