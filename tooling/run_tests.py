#!/usr/bin/env python3
"""One module per process to isolate dynamic imports and working directories."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys
import threading
import time
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SUITES = {
    "toolbox": "toolbox/tests",
    "desktop": "desktop/tests/python",
    "section": "tools/analysis/section_500kv/tests",
    "trade": "tools/analysis/trade_analysis/tests",
    "morning": "tools/reporting/morning_report/scripts",
    "wind": "tools/collection/wind_forecast/tests",
    "spot": "tools/collection/spot_price/tests",
    "group": "tools/publishing/group_upload/tests",
    "transaction": "tools/collection/transaction_info/tests",
    "report": "tools/reporting/market_report/tests",
    "forecast": "tools/analysis/guangdong_price/tests",
    "maintenance": "tooling/tests",
}


def save_report(report, results):
    if report is None:
        return
    report = Path(report)
    report.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=report.parent,
                                         prefix=f'.{report.name}-', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(results, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, report)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _kill_process_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _run_module(suite, folder, module, *, timeout, native, active_procs, lock):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["PYTHONPATH"] = os.pathsep.join([
        str(ROOT), str(folder), env.get("PYTHONPATH", "")])
    if native:
        env.update(TOOLBOX_XLSX_BACKEND="rust", TOOLBOX_COMPUTE_BACKEND="rust",
                   TOOLBOX_500KV_BACKEND="rust", TOOLBOX_FEATURE_BACKEND="rust")
    data_directory = tempfile.TemporaryDirectory(prefix="toolbox-test-data-")
    env.update(TOOLBOX_DATA_ROOT=data_directory.name, TOOLBOX_CODE_ROOT=str(ROOT))
    started = time.monotonic()
    process = subprocess.Popen(
        [sys.executable, "-m", "unittest", "discover", "-s", str(folder),
         "-p", module.name, "-v"], cwd=folder.parent, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True)
    with lock:
        active_procs.add(process)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        output = stdout + stderr
        code = process.returncode
    except subprocess.TimeoutExpired:
        _kill_process_group(process)
        stdout, stderr = process.communicate()
        output = stdout + stderr
        output += f"\nModule timed out after {timeout}s"
        code = 124
    except BaseException:
        _kill_process_group(process)
        process.communicate()
        raise
    finally:
        with lock:
            active_procs.discard(process)
        data_directory.cleanup()
    counts = re.findall(r"^Ran (\d+) tests? in", output, re.MULTILINE)
    count = int(counts[-1]) if counts else 0
    # unittest returning 0 with no discovered cases must never green-light CI.
    if code == 0 and count == 0:
        code = 1
        output += "\nNo test cases were executed"
    return dict(suite=suite, module=module.name, returncode=code,
                tests=count, seconds=round(time.monotonic() - started, 3), output=output)


def _record_result(result, results, report):
    results.append(result)
    save_report(report, results)
    print(f"{'PASS' if result['returncode'] == 0 else 'FAIL'} {result['suite']}/{result['module']} "
          f"({result['tests']} tests, {result['seconds']}s)", flush=True)
    if result["returncode"]:
        print(result["output"], flush=True)


def run(suites, *, timeout=180, native=False, report=None, pattern="test_*.py", jobs=1):
    results = []
    save_report(report, results)
    tasks = []
    for suite in suites:
        folder = ROOT / SUITES[suite]
        modules = sorted(folder.glob(pattern))
        if not modules:
            raise ValueError(f"No tests found: {folder / pattern}")
        for module in modules:
            tasks.append((suite, folder, module))
    active_procs = set()
    lock = threading.Lock()
    if jobs <= 1 or len(tasks) <= 1:
        for suite, folder, module in tasks:
            result = _run_module(suite, folder, module, timeout=timeout, native=native,
                                 active_procs=active_procs, lock=lock)
            _record_result(result, results, report)
    else:
        max_workers = min(jobs, len(tasks))
        executor = ThreadPoolExecutor(max_workers=max_workers)
        try:
            futures = [
                executor.submit(_run_module, suite, folder, module, timeout=timeout,
                                native=native, active_procs=active_procs, lock=lock)
                for suite, folder, module in tasks
            ]
            for future in as_completed(futures):
                _record_result(future.result(), results, report)
        except BaseException:
            executor.shutdown(wait=False, cancel_futures=True)
            with lock:
                procs = list(active_procs)
            for proc in procs:
                _kill_process_group(proc)
            raise
        else:
            executor.shutdown(wait=True)
    if native:
        started = time.monotonic()
        cargo = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
        process = subprocess.run(
            [cargo, "test", "--manifest-path", str(ROOT / "native/price-xlsx/Cargo.toml"), "--locked"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        count = sum(map(int, re.findall(r"^running (\d+) tests?$", process.stdout, re.MULTILINE)))
        results.append(dict(suite="native", module="price-xlsx", returncode=process.returncode or int(count == 0),
                            tests=count, seconds=round(time.monotonic() - started, 3), output=process.stdout))
        save_report(report, results)
        print(f"{'PASS' if not results[-1]['returncode'] else 'FAIL'} native/price-xlsx ({count} tests)", flush=True)
        if results[-1]["returncode"]:
            print(process.stdout, flush=True)
    print(f"{sum(r['tests'] for r in results)} tests in {len(results)} modules; "
          f"{sum(r['returncode'] != 0 for r in results)} failed modules", flush=True)
    return int(any(r["returncode"] for r in results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="append", choices=SUITES)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    return run(args.suite or list(SUITES), timeout=args.timeout, native=args.native,
               report=args.report, pattern=args.pattern, jobs=args.jobs)


if __name__ == "__main__":
    raise SystemExit(main())
