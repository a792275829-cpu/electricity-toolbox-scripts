"""Build and sign the native macOS application with the shared release payload."""
from __future__ import annotations

import argparse
import json
import os
import platform
import plistlib
from pathlib import Path
import shutil
import subprocess
import tempfile

from build_support import ROOT

CONFIG = Path(__file__).with_name("app.json")
CRATE = ROOT / "desktop/gpui-pilot"
DEFAULT_OUTPUT = CRATE / "target/release/bundle/macos"


def build(output: Path, target_dir: Path) -> Path:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("仅支持在 Apple 芯片 Mac 构建桌面应用。")
    spec = json.loads(CONFIG.read_text(encoding="utf-8"))
    payload = CRATE / "payload"
    if not (payload / "manifest.json").is_file() or not (payload / "runtime/python/bin/python3").is_file():
        raise ValueError("缺少发行版运行时。请先运行 prepare_payload.py。")
    manifest = json.loads((payload / "manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != spec["version"]:
        raise ValueError("发行版运行时版本不匹配。请重新运行 prepare_payload.py。")
    env = {
        **os.environ,
        "MACOSX_DEPLOYMENT_TARGET": spec["minimumSystemVersion"],
        "RUSTC_WRAPPER": str(CRATE / "rustc-gpui.sh"),
    }
    subprocess.run([
        "cargo", "build", "--locked", "--release", "--manifest-path", str(CRATE / "Cargo.toml"),
        "--target-dir", str(target_dir),
    ], env=env, check=True)
    name = spec["productName"]
    executable = "electricity-toolbox"
    output.mkdir(parents=True, exist_ok=True)
    app = output / f"{name}.app"
    with tempfile.TemporaryDirectory(prefix="gpui-bundle-", dir=output) as staging:
        staged = Path(staging) / app.name
        contents = staged / "Contents"
        resources = contents / "Resources"
        binaries = contents / "MacOS"
        binaries.mkdir(parents=True)
        resources.mkdir()
        shutil.copy2(target_dir / "release/toolbox-gpui-pilot", binaries / executable)
        shutil.copy2(ROOT / "desktop/assets/app-icon.icns", resources / "icon.icns")
        shutil.copytree(payload, resources / "payload", symlinks=True)
        info = {
            "CFBundleDisplayName": name,
            "CFBundleName": name,
            "CFBundleExecutable": executable,
            "CFBundleIconFile": "icon.icns",
            "CFBundleIdentifier": spec["identifier"],
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": spec["version"],
            "CFBundleVersion": spec["version"],
            "LSApplicationCategoryType": "public.app-category.productivity",
            "LSMinimumSystemVersion": env["MACOSX_DEPLOYMENT_TARGET"],
            "NSHighResolutionCapable": True,
        }
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run([
            "/usr/bin/codesign", "--force", "--deep", "--sign", spec["signingIdentity"], staged,
        ], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", staged], check=True)
        if app.exists():
            shutil.rmtree(app)
        staged.rename(app)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--target-dir", type=Path, default=ROOT / "logs/gpui-comparison/gpui-target")
    options = parser.parse_args()
    print(build(options.output.resolve(), options.target_dir.resolve()))
