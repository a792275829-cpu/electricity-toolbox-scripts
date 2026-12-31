#!/usr/bin/env python3
"""Launch the offline GPUI prototype and capture its main window as a PNG for visual self-check."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TMP_DIR = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
DEFAULT_OUTPUT = TMP_DIR / "toolbox-gpui-preview.png"
DEFAULT_BUILD_LOG = TMP_DIR / "toolbox-gpui-build.log"
DEFAULT_RUN_LOG = TMP_DIR / "toolbox-gpui-run.log"
FAILURE_TAIL_LINES = 40

WINDOW_LOOKUP_SWIFT = r"""
import CoreGraphics
import Foundation

guard CommandLine.arguments.count > 1, let targetPid = Int32(CommandLine.arguments[1]) else {
    exit(2)
}
let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
guard let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
    exit(1)
}
var bestId: Int = -1
var bestArea: Double = 0
for info in list {
    guard let pid = info[kCGWindowOwnerPID as String] as? Int32, pid == targetPid else { continue }
    let layer = info[kCGWindowLayer as String] as? Int ?? 0
    if layer != 0 { continue }
    guard let bounds = info[kCGWindowBounds as String] as? [String: Any],
          let w = bounds["Width"] as? Double,
          let h = bounds["Height"] as? Double,
          w >= 100, h >= 100 else { continue }
    let area = w * h
    if area > bestArea, let wid = info[kCGWindowNumber as String] as? Int {
        bestArea = area
        bestId = wid
    }
}
if bestId >= 0 {
    print(bestId)
    exit(0)
}
exit(1)
"""


def _run_logged(cmd: list[str], *, log_path: Path, verbose: bool, env: dict[str, str] | None = None) -> None:
    if verbose:
        subprocess.run(cmd, cwd=ROOT, env=env, check=True)
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as stream:
        proc = subprocess.run(cmd, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-FAILURE_TAIL_LINES:])
        print(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\nFull log: {log_path}\n{tail}",
            file=sys.stderr,
        )
        raise subprocess.CalledProcessError(proc.returncode, cmd)


def _find_window_id(pid: int, timeout: float) -> int | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        proc = subprocess.run(
            ["swift", "-e", WINDOW_LOOKUP_SWIFT, str(pid)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and proc.stdout.strip().isdigit():
            return int(proc.stdout.strip())
        time.sleep(0.25)
    return None


def capture_preview(
    *,
    output: Path,
    wait_seconds: float,
    skip_build: bool,
    verbose: bool,
    build_log: Path,
    run_log: Path,
) -> Path:
    run_dir = ROOT / "logs/gpui-comparison"
    target_bin = run_dir / "gpui-target/release/toolbox-gpui-pilot"
    data_dir = run_dir / "gpui-data"
    workbooks_dir = run_dir / "gpui-workbooks"

    if not skip_build or not target_bin.exists():
        _run_logged(
            ["/bin/zsh", str(ROOT / "scripts/gpui_offline_preview.command"), "--build-only"],
            log_path=build_log,
            verbose=verbose,
        )

    data_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    _run_logged(
        [sys.executable, "-B", str(ROOT / "desktop/tests/python/market_report_pilot.py"), str(data_dir), str(workbooks_dir)],
        log_path=run_log,
        verbose=verbose,
        env=env,
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)

    with run_log.open("a", encoding="utf-8") as stream:
        app = subprocess.Popen(
            [str(target_bin), str(ROOT), str(data_dir)],
            cwd=ROOT,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            wid = _find_window_id(app.pid, timeout=max(wait_seconds + 8.0, 10.0))
            if wid is None:
                raise RuntimeError(
                    f"GPUI window did not appear for pid {app.pid} (app exit={app.poll()}; log={run_log})"
                )
            time.sleep(wait_seconds)
            cap = subprocess.run(
                ["screencapture", "-x", "-o", "-l", str(wid), str(output)],
                capture_output=True,
                text=True,
            )
            if cap.returncode != 0 or not output.exists() or output.stat().st_size == 0:
                detail = (cap.stderr or cap.stdout).strip()
                raise RuntimeError(
                    f"screencapture failed (exit {cap.returncode}, wid={wid}): {detail or 'no output'}. "
                    "Grant Screen Recording permission to the terminal/host app in macOS System Settings if blocked."
                )
        finally:
            if app.poll() is None:
                try:
                    os.killpg(app.pid, signal.SIGTERM)
                    app.wait(timeout=3)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(app.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
    return output


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build/launch the offline GPUI prototype and capture its window PNG for visual inspection."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help=f"PNG output path (default: {DEFAULT_OUTPUT}).")
    parser.add_argument("--wait", type=float, default=1.5, help="Seconds to wait after window appears before capture.")
    parser.add_argument("--skip-build", action="store_true", help="Reuse existing release binary if present.")
    parser.add_argument("--build-log", type=Path, default=DEFAULT_BUILD_LOG, help=f"Build log path (default: {DEFAULT_BUILD_LOG}).")
    parser.add_argument("--run-log", type=Path, default=DEFAULT_RUN_LOG, help=f"Runtime log path (default: {DEFAULT_RUN_LOG}).")
    parser.add_argument("--verbose", action="store_true", help="Stream build output to terminal instead of log file.")
    args = parser.parse_args()
    try:
        path = capture_preview(
            output=args.output,
            wait_seconds=args.wait,
            skip_build=args.skip_build,
            verbose=args.verbose,
            build_log=args.build_log,
            run_log=args.run_log,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"OK {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
