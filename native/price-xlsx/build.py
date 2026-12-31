"""Build and install the optional helper beside the 500kV Python modules."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TMP_DIR = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
DEFAULT_LOG = TMP_DIR / "toolbox-price-xlsx-build.log"
FAILURE_TAIL_LINES = 40


def _run_cargo(args: list[str], *, verbose: bool, log_path: Path) -> None:
    if verbose:
        subprocess.run(args, check=True)
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as stream:
        proc = subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-FAILURE_TAIL_LINES:])
        print(
            f"cargo build failed (exit {proc.returncode}); full log: {log_path}\n{tail}",
            file=sys.stderr,
        )
        raise subprocess.CalledProcessError(proc.returncode, args)


def build(
    destination: Path | None = None,
    target: str | None = None,
    *,
    verbose: bool = False,
    log_path: Path | None = None,
) -> Path:
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
    crate = Path(__file__).resolve().parent
    args = [cargo, "build", "--release", "--locked", "--manifest-path", str(crate / "Cargo.toml")]
    if target:
        args.extend(["--target", target])
    _run_cargo(args, verbose=verbose, log_path=log_path or DEFAULT_LOG)
    artifacts = Path(os.environ.get("CARGO_TARGET_DIR", crate / "target"))
    if target:
        artifacts /= target
    binary = artifacts / "release/toolbox-price-xlsx"
    destination = destination or ROOT / "tools/analysis/section_500kv/bin/toolbox-price-xlsx"
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Replacing the inode keeps macOS code-signature validation coherent while
    # running readers retain a handle to the previous binary.
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / destination.name
        shutil.copy2(binary, staged)
        staged.chmod(0o755)
        staged.replace(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build and install toolbox-price-xlsx (verbose cargo output defaults to /tmp log)."
    )
    parser.add_argument("--target", help="Optional Rust target triple.")
    parser.add_argument("--output", type=Path, help="Override destination binary path.")
    parser.add_argument(
        "--log",
        type=Path,
        default=DEFAULT_LOG,
        help=f"Path to write cargo build output when not --verbose (default: {DEFAULT_LOG}).",
    )
    parser.add_argument("--verbose", action="store_true", help="Stream full cargo output to stdout/stderr.")
    args = parser.parse_args()
    print(build(destination=args.output, target=args.target, verbose=args.verbose, log_path=args.log))
