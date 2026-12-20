"""Reclaim workspace space without touching anything that cannot be rebuilt.

``dist`` is treated as a pure artifact directory: only the newest ``--keep``
installers, their digests, ``updates/`` (incremental patches), ``macos-build/``
(the packaging download cache) and migration ``*.zip`` deliverables survive.
Anything else there is release staging left behind by a publish run and belongs
under ``logs/release-<tag>/`` instead.

Published installers live in GitHub Releases, so nothing here keeps the newest
package: a local copy only goes stale. ``payload`` is staging plus one reusable
piece -- ``payload/runtime`` is skipped by ``prepare_payload.py`` when its
``target.txt`` still matches the build target -- so that directory survives and
the regenerated siblings (``app``, ``defaults``, ``bootstrap``, manifests) are
reclaimed. ``--drop-runtime`` removes it too.

``--archive-logs`` keeps the top of ``logs/`` readable: one-off verification
reports and older ``release-v*`` copies are moved into
``logs/release-archive/`` (never deleted), keeping the archive itself, the test
reports and the newest ``--keep-release`` release directories in place.

``--prune-logs`` reclaims stale or oversized entries under ``logs/`` (including
children of ``logs/release-archive/``) by age (``--log-days``, default 14) or
size (``--log-max-mb``, default 100), while preserving ``tests.json``,
``ci-tests.json`` and the newest ``--keep-release`` release directories.

Default cleanup includes Markdown reviews older than seven days in logs/.
Use --prune-reviews to select only those reports.
Dry run by default; pass ``--apply`` to delete (or, with ``--archive-logs``,
to move).
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
TARGET = ROOT / "desktop/gpui-pilot/target"
PAYLOAD = ROOT / "desktop/gpui-pilot/payload"
LOGS = ROOT / "logs"

INSTALLER_RE = re.compile(r"^ElectricityToolbox-(\d+)\.(\d+)\.(\d+)-apple-silicon\.dmg$")
RELEASE_DIR_RE = re.compile(r"^release-v(\d+)\.(\d+)\.(\d+)$")
BUILD_DIRS = ("debug", "release", "aarch64-apple-darwin")
# Staging subtree prepare_payload keeps across builds when target.txt matches.
RUNTIME = "runtime"
# Products other tooling depends on: patch index, download cache, migration samples.
KEEP_NAMES = {"updates", "macos-build"}
KEEP_SUFFIXES = (".zip",)
# logs/ entries that stay at the top level when archiving.
LOG_ARCHIVE = "release-archive"
LOG_KEEP_NAMES = {LOG_ARCHIVE, "tests.json", "ci-tests.json"}


def installer_versions(names):
    """Map version tuples to installer file names, ignoring unrelated files."""

    found = {}
    for name in names:
        match = INSTALLER_RE.match(name)
        if match:
            found[tuple(int(part) for part in match.groups())] = name
    return found


def stale_installers(names, keep):
    """Return the installers older than the newest ``keep`` versions."""

    if keep < 1:
        raise ValueError("--keep 至少为 1，否则会删掉所有安装包")
    versions = installer_versions(names)
    ordered = sorted(versions, reverse=True)
    return [versions[version] for version in ordered[keep:]]


def kept_installers(names, keep):
    versions = installer_versions(names)
    ordered = sorted(versions, reverse=True)
    return {versions[version] for version in ordered[:keep]}


def host_target():
    """Rust triple ``prepare_payload`` provisions a runtime for on this machine."""

    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "aarch64-apple-darwin"
    return None


def reusable_runtime(payload, target=None):
    """``payload/runtime`` when its marker still matches the build target."""

    marker = payload / RUNTIME / "target.txt"
    if not marker.is_file():
        return None
    expected = host_target() if target is None else target
    if not expected:
        return None
    try:
        if marker.read_text() != expected:
            return None
    except OSError:
        return None
    return payload / RUNTIME


def payload_plan(payload, *, keep_runtime=True, target=None):
    """Payload entries to delete; a reusable runtime survives by default."""

    if not payload.exists():
        return []
    runtime = reusable_runtime(payload, target) if keep_runtime else None
    if runtime is None:
        return [payload]
    return [child for child in sorted(payload.iterdir()) if child != runtime]


def plan(keep, *, dist=DIST, target=TARGET, payload=PAYLOAD, keep_runtime=True):
    """List every path that :func:`apply` would delete."""

    items = []
    names = sorted(path.name for path in dist.glob("*.dmg"))
    keep_set = kept_installers(names, keep)
    for name in stale_installers(names, keep):
        items.append(dist / name)
        digest = dist / f"{name}.sha256"
        if digest.exists():
            items.append(digest)

    if dist.is_dir():
        for entry in sorted(dist.iterdir()):
            name = entry.name
            if name in KEEP_NAMES or name.endswith(KEEP_SUFFIXES):
                continue
            if name in keep_set or name in {f"{kept}.sha256" for kept in keep_set}:
                continue
            items.append(entry)

    for name in BUILD_DIRS:
        candidate = target / name
        if candidate.exists():
            items.append(candidate)
    items.extend(payload_plan(payload, keep_runtime=keep_runtime))
    return items


def path_size(path):
    try:
        if path.is_symlink() or path.is_file():
            return path.lstat().st_size
        total = 0
        for entry in path.rglob("*"):
            if entry.is_file() and not entry.is_symlink():
                total += entry.stat().st_size
        return total
    except OSError:
        return 0


def human(size):
    for unit in ("B", "K", "M", "G"):
        if size < 1024 or unit == "G":
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}G"


def apply(items):
    removed = 0
    for path in items:
        if not path.exists() and not path.is_symlink():
            continue
        removed += path_size(path)
        if path.is_symlink() or path.is_file():
            path.unlink()
        else:
            shutil.rmtree(path)
    return removed


def kept_release_dirs(names, keep):
    """Newest ``release-vX.Y.Z`` directories that stay visible in ``logs/``."""

    if keep < 0:
        raise ValueError("--keep-release 不能为负数")
    versions = {}
    for name in names:
        match = RELEASE_DIR_RE.match(name)
        if match:
            versions[tuple(int(part) for part in match.groups())] = name
    ordered = sorted(versions, reverse=True)
    return {versions[version] for version in ordered[:keep]}


REVIEW_TTL = 7 * 24 * 60 * 60
DEFAULT_LOG_MAX_DAYS = 14
DEFAULT_LOG_MAX_MB = 100
REVIEW_NAME = re.compile(
    r"(?:^|[-_. ])(?:reviews?|audit|validation|evaluation|comparison|test-results?)(?:$|[-_. ])"
    r"|审查|审计|评审|检查|验证|测试结果|测试报告|功能测试|评估报告|对比报告|性能测试",
    re.I,
)


def log_document_kind(relative):
    """Classify a Markdown path relative to logs/. Keep release and staging evidence."""
    if {'staged', 'payload', 'node_modules', '.git', '.venv', 'target'} & set(relative.parts[:-1]):
        return 'artifact'
    stem = re.sub(r'\.md(?:-\d+)?$', '', relative.name, flags=re.I)
    if re.fullmatch(r'release-v\d+\.\d+\.\d+|release-notes(?:-.*)?|更新说明|发布说明|'
                    r'changelog(?:-before-.*)?', stem, re.I):
        return 'artifact'
    if stem.lower() == 'notes' and RELEASE_DIR_RE.fullmatch(relative.parent.name):
        return 'artifact'
    if REVIEW_NAME.search(stem) or stem == '试验说明':
        return 'review'
    return 'document'


def expired_reviews(*, logs=LOGS, now=None):
    """Only regular report files. Do not follow symlinks or remove directories."""
    if logs.is_symlink() or not logs.is_dir():
        return []
    cutoff = (time.time() if now is None else now) - REVIEW_TTL
    expired = []
    for folder, _, names in os.walk(logs):
        for name in names:
            if not re.search(r'\.md(?:-\d+)?$', name, re.I):
                continue
            path = Path(folder) / name
            if log_document_kind(path.relative_to(logs)) != 'review':
                continue
            if not path.is_symlink() and path.is_file() and path.stat().st_mtime <= cutoff:
                expired.append(path)
    return sorted(expired)


def latest_mtime(path):
    """Newest mtime of ``path`` and its non-symlink descendants."""

    try:
        newest = path.lstat().st_mtime
    except OSError:
        return 0.0
    if path.is_symlink() or not path.is_dir():
        return newest
    for folder, dirs, files in os.walk(path, followlinks=False):
        folder_path = Path(folder)
        for name in dirs + files:
            try:
                stamp = (folder_path / name).lstat().st_mtime
            except OSError:
                continue
            if stamp > newest:
                newest = stamp
    return newest


def prune_logs(*, logs=LOGS, max_days=DEFAULT_LOG_MAX_DAYS,
               max_mb=DEFAULT_LOG_MAX_MB, keep_release=2, now=None):
    """Select stale or oversized ``logs/`` entries (including archived children)."""

    if max_days is not None and max_days < 0:
        raise ValueError("--log-days 不能为负数")
    if max_mb is not None and max_mb < 0:
        raise ValueError("--log-max-mb 不能为负数")
    if logs.is_symlink() or not logs.is_dir():
        return []
    keep = kept_release_dirs([path.name for path in logs.iterdir() if path.is_dir()], keep_release)
    now_ts = time.time() if now is None else now
    cutoff = now_ts - max_days * 24 * 60 * 60 if (max_days is not None and max_days > 0) else None
    size_limit = max_mb * 1024 * 1024 if (max_mb is not None and max_mb > 0) else None

    candidates = []
    for entry in sorted(logs.iterdir()):
        if entry.name in LOG_KEEP_NAMES or entry.name in keep:
            continue
        candidates.append(entry)
    archive_dir = logs / LOG_ARCHIVE
    if archive_dir.is_dir() and not archive_dir.is_symlink():
        candidates.extend(sorted(archive_dir.iterdir()))

    selected = []
    for entry in candidates:
        if entry.is_symlink():
            continue
        too_old = cutoff is not None and latest_mtime(entry) <= cutoff
        too_large = size_limit is not None and path_size(entry) >= size_limit
        if too_old or too_large:
            selected.append(entry)
    return sorted(selected)


def plan_logs(*, logs=LOGS, keep_release=2):
    """Top-level ``logs/`` entries that :func:`archive` would move away."""

    if not logs.is_dir():
        return []
    keep = kept_release_dirs([path.name for path in logs.iterdir() if path.is_dir()], keep_release)
    items = []
    for entry in sorted(logs.iterdir()):
        if entry.name in LOG_KEEP_NAMES or entry.name in keep:
            continue
        if entry == logs / LOG_ARCHIVE:
            continue
        items.append(entry)
    return items


def archive(items, *, logs=LOGS):
    """Move entries into ``logs/release-archive/`` without deleting anything."""

    destination = logs / LOG_ARCHIVE
    destination.mkdir(parents=True, exist_ok=True)
    moved = []
    for path in items:
        path = Path(path)
        if not path.exists() or path.parent != logs:
            continue
        target = destination / path.name
        index = 1
        while target.exists():
            target = destination / f"{path.name}-{index}"
            index += 1
        shutil.move(str(path), str(target))
        moved.append((path.name, target.name))
    return moved


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=int, default=2, help="保留最新几个版本的安装包")
    parser.add_argument("--keep-build", action="store_true",
                        help="保留 target 与整个 payload，只清理安装包与 dist 残留")
    parser.add_argument("--drop-runtime", action="store_true",
                        help="连 payload/runtime 一起清掉；默认保留可复用的运行时")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--prune-reviews", action="store_true",
                       help="只清理 logs/ 下最后修改已满 7 天的 Markdown 审查与验证报告")
    modes.add_argument("--prune-logs", action="store_true",
                       help="只清理 logs/（含 release-archive）中超龄或超大的临时产物")
    modes.add_argument("--archive-logs", action="store_true",
                        help="只把 logs/ 顶层的一次性报告与旧版释放目录移入 logs/release-archive/")
    parser.add_argument("--keep-release", type=int, default=2,
                        help="logs/ 顶层保留最新几个 release-v* 目录（配合 --archive-logs / --prune-logs）")
    parser.add_argument("--log-days", type=int, default=DEFAULT_LOG_MAX_DAYS,
                        help="logs/ 条目保留天数，0 表示不按天数清理（配合 --prune-logs，默认 14）")
    parser.add_argument("--log-max-mb", type=int, default=DEFAULT_LOG_MAX_MB,
                        help="logs/ 单项体积上限 MiB，0 表示不按体积清理（配合 --prune-logs，默认 100）")
    parser.add_argument("--apply", action="store_true", help="真正执行；默认只列出")
    args = parser.parse_args(argv)

    if args.prune_logs:
        items = prune_logs(
            max_days=args.log_days,
            max_mb=args.log_max_mb,
            keep_release=args.keep_release,
        )
        total = sum(path_size(item) for item in items)
        for item in items:
            print(f"{human(path_size(item)):>7}  {item.relative_to(ROOT)}")
        print(f"{len(items)} 项，合计 {human(total)}")
        if not args.apply:
            print("干跑：确认后加 --apply 执行删除")
            return 0
        removed = apply(items)
        print(f"已清理 logs/ 产物 {human(removed)}")
        return 0

    if args.archive_logs:
        items = plan_logs(keep_release=args.keep_release)
        total = sum(path_size(item) for item in items)
        for item in items:
            print(f"{human(path_size(item)):>7}  {item.name}")
        print(f"{len(items)} 项，合计 {human(total)}，将移入 logs/{LOG_ARCHIVE}/")
        if not args.apply:
            print("干跑：确认后加 --apply 执行归档（只移动，不删除）")
            return 0
        moved = archive(items)
        print(f"已归档 {len(moved)} 项；logs/ 顶层剩余 {len(list(LOGS.iterdir()))} 项")
        return 0

    items = [] if args.prune_reviews else plan(args.keep, keep_runtime=not args.drop_runtime)
    items.extend(expired_reviews())
    if args.keep_build:
        items = [item for item in items
                 if item != PAYLOAD and PAYLOAD not in item.parents
                 and TARGET not in item.parents]
    total = sum(path_size(item) for item in items)
    for item in items:
        print(f"{human(path_size(item)):>7}  {item.relative_to(ROOT)}")
    print(f"{len(items)} 项，合计 {human(total)}")
    if not args.apply:
        print("干跑：确认后加 --apply 执行删除")
        return 0
    removed = apply(items)
    if args.prune_reviews:
        print(f"已删除过期报告 {human(removed)}")
    else:
        print(f"已删除 {human(removed)}；当前工作区 {human(path_size(ROOT))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
