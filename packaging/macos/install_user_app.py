"""Install a DMG application in ~/Applications, without administrator privileges."""
from __future__ import annotations
from pathlib import Path
import fcntl
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

APP_ID = "com.electricity.toolbox"
APP_NAME = "电力工具箱.app"
STARTUP_TIMEOUT = 120


def app_info(path: Path):
    data = plistlib.loads((path / "Contents/Info.plist").read_bytes())
    if data.get("CFBundleIdentifier") != APP_ID:
        raise ValueError("应用标识不匹配，已停止安装")
    version = data.get("CFBundleShortVersionString", "")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("应用版本无效")
    return tuple(map(int, version.split(".")))


def ensure_stopped():
    processes = subprocess.check_output(["/bin/ps", "-axo", "command="], text=True)
    if any(re.match(r"^.+\.app/Contents/MacOS/electricity-toolbox(?:\s|$)", line.strip()) for line in processes.splitlines()):
        raise ValueError("请先退出正在运行的电力工具箱（包括旧系统安装版），再重新安装；不会强制终止任务。")


def launch_and_confirm(target, work, state, version):
    marker = work / "startup.json"
    # Launch the canonical executable to validate the exact installed bundle.
    executable = target.resolve() / "Contents/MacOS/electricity-toolbox"
    env = dict(os.environ, TOOLBOX_UPDATE_HEALTH_FILE=str(marker))
    with tempfile.NamedTemporaryFile(prefix="startup-", suffix=".log", dir=state, delete=False) as log:
        process = subprocess.Popen([str(executable)], env=env, cwd=target.parent,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   start_new_session=True)
    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"新版本在就绪前退出（{process.returncode}）")
            if marker.is_file():
                report = json.loads(marker.read_text(encoding="utf-8"))
                if report != {"version": version, "pid": process.pid}:
                    raise RuntimeError("新版本启动确认的版本或进程不一致")
                if process.poll() is not None:
                    raise RuntimeError("新版本在启动确认时退出")
                Path(log.name).unlink()
                marker.unlink(missing_ok=True)
                return
            time.sleep(.1)
        raise TimeoutError(f"新版本在 {STARTUP_TIMEOUT:g} 秒内未完成桌面初始化及服务版本确认")
    except BaseException as exc:
        # Stop the new desktop and its startup children before swapping bundles back.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        raise RuntimeError(f"{exc}。启动日志：{log.name}") from exc


def retain_previous(backup, saved):
    older = backup.with_name("older.app")
    if saved.exists():
        saved.rename(older)
    try:
        backup.rename(saved)
    except OSError:
        if older.exists():
            older.rename(saved)
        raise


def install(source: Path, destination: Path | None = None, *, after_install=None, launch=False) -> Path:
    """Use the health gate for DMG installs and both generations of update helpers."""
    target = destination or Path.home() / "Applications" / APP_NAME
    if target.is_symlink() or target.parent.is_symlink():
        raise ValueError("安装位置是符号链接，请先检查用户应用程序目录")
    target.parent.mkdir(parents=True, exist_ok=True)
    state = target.parent / ".toolbox-update"
    state.mkdir(mode=0o700, exist_ok=True)
    if state.is_symlink():
        raise ValueError("更新状态目录是符号链接，请先检查用户应用程序目录")
    lock = os.open(state / "install.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "wb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Older released helpers pass their LaunchServices callback with no destination.
        return install_locked(source, target, state, after_install, launch or destination is None)


def install_locked(source, target, state, after_install, launch):
    source = source.resolve()
    version = app_info(source)
    previous_version = app_info(target) if target.exists() else None
    if previous_version is not None and previous_version > version:
        raise ValueError("已有更新版本，已保留原应用")
    ensure_stopped()
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(source)], check=True)
    folder = Path(tempfile.mkdtemp(prefix=".toolbox-install-", dir=target.parent))
    staged = folder / APP_NAME
    backup = folder / "previous.app"
    try:
        subprocess.run(["/usr/bin/ditto", "--norsrc", "--noextattr", "--noqtn", "--noacl", str(source), str(staged)], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(staged)], check=True)
        ensure_stopped()
        if target.exists():
            target.rename(backup)
        try:
            staged.rename(target)
            if launch:
                launch_and_confirm(target, folder, state, ".".join(map(str, version)))
            # Custom callbacks are supported for callers that take care of launching.
            elif after_install is not None:
                after_install(target)
        except BaseException:
            if backup.exists():
                if target.exists():
                    target.rename(staged)
                backup.rename(target)
            elif target.exists():
                target.rename(staged)
            raise
        if backup.exists():
            saved = state / "previous.app"
            try:
                if not saved.exists() or previous_version < version:
                    retain_previous(backup, saved)
                else:
                    shutil.rmtree(backup)
            except OSError as exc:
                print(f"已安装；旧应用备份仍可从 {folder} 恢复：{exc}", file=sys.stderr)
    finally:
        # Never delete the previous app if rollback itself failed.
        if not backup.exists():
            shutil.rmtree(folder, ignore_errors=True)
    return target


if __name__ == "__main__":
    try:
        target = install(Path(sys.argv[1]))
        print(f"安装完成：{target}\n后续在应用内点击“开始更新”即可自动安装并重启；原配置和数据保留。")
    except Exception as error:
        print(f"安装未完成：{error}", file=sys.stderr)
        sys.exit(1)
