"""Transactional migration of desktop data directories to layout v3 (data keyed by tool_id)."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
try:
    from tool_layout import (
        LAYOUT_VERSION,
        PATH_CONFIG_NAMES,
        RUNTIME_ENTRY_NAMES,
        TOOL_SOURCE_DIRS,
        config_path_replacements,
        legacy_data_target,
        rewrite_legacy_relative_paths,
        rewrite_value_paths,
        LEGACY_SOURCE_DIRS,
    )
except ModuleNotFoundError:
    _repo_root = str(_HERE.parents[1])
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)
    from toolbox_shared.tool_layout import (
        LAYOUT_VERSION,
        PATH_CONFIG_NAMES,
        RUNTIME_ENTRY_NAMES,
        TOOL_SOURCE_DIRS,
        config_path_replacements,
        legacy_data_target,
        rewrite_legacy_relative_paths,
        rewrite_value_paths,
        LEGACY_SOURCE_DIRS,
    )

DIRECTORIES = ("app", "data", "samples", "state", "backups", "logs", "cache")
PATH_CONFIGS = set(PATH_CONFIG_NAMES) | {"session.json"}


def safe(root: Path, name: str) -> Path:
    parts = PurePosixPath(name)
    if parts.is_absolute() or not parts.parts or any(p == ".." or "\\" in p or ":" in p for p in parts.parts):
        raise ValueError("非法目录迁移路径")
    target = root.joinpath(*parts.parts)
    if not target.parent.resolve().is_relative_to(root.resolve()):
        raise ValueError("目录迁移路径超出用户目录")
    return target


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.chmod(0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def destination(name: str, managed: set[str]) -> str:
    """Legacy v1 workspace -> v2 app/data/samples relative path (reused for v1 source planning)."""
    if name == "测试样例":
        return "samples"
    if name.startswith("测试样例/"):
        return "samples/" + name.removeprefix("测试样例/")
    if name == ".toolbox/desktop/installed.json":
        return "state/installed.json"
    if name.startswith(".toolbox/desktop/backups/"):
        return "backups/source-updates/" + name.removeprefix(".toolbox/desktop/backups/")
    if name.startswith(".toolbox/migrations/"):
        return "backups/migrations/" + name.removeprefix(".toolbox/migrations/")
    if "__pycache__" in PurePosixPath(name).parts:
        return "cache/legacy/" + name
    return ("app/" if name in managed else "data/") + name


def entries(root: Path):
    for folder, directories, files in os.walk(root, followlinks=False):
        parent = Path(folder)
        for name in list(directories):
            path = parent / name
            if path.is_symlink():
                directories.remove(name)
                yield path
        for name in files:
            yield parent / name


def _iter_files_and_links(path: Path):
    if path.is_file() or path.is_symlink():
        yield path
    elif path.is_dir():
        yield from entries(path)


def exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _restore_config_backups(home: Path, plan: dict) -> None:
    for item in reversed(plan.get("rewritten_configs", [])):
        if isinstance(item, str):
            backup = safe(home / plan.get("backup_dir", "backups/layout-v1-configs"), item)
            target = safe(home, item)
        else:
            target = safe(home, item["path"])
            backup = safe(home, item["backup"])
        if backup.is_file() and target.is_file():
            shutil.copy2(backup, target)


def recover(home: Path) -> None:
    journal = home / "state/layout-pending.json"
    if not journal.exists():
        return
    plan = json.loads(journal.read_text(encoding="utf-8"))
    _restore_config_backups(home, plan)
    for source_name, target_name in reversed(plan["moves"]):
        source, target = safe(home, source_name), safe(home, target_name)
        if exists(source) and exists(target):
            raise RuntimeError("目录迁移恢复遇到冲突，已保留两份文件。")
        if exists(target):
            source.parent.mkdir(parents=True, exist_ok=True)
            target.rename(source)
    journal.unlink()


def _remove_empty_dirs_under(root: Path, stop: Path) -> None:
    if not root.is_dir() or root.is_symlink():
        return
    for folder, _, _ in os.walk(root, topdown=False):
        path = Path(folder)
        if path == stop or not path.resolve().is_relative_to(stop.resolve()):
            continue
        try:
            path.rmdir()
        except OSError:
            pass


def _prune_after_remap(home: Path) -> None:
    # Only empty directories are removed; never delete non-empty user folders.
    data_root = home / "data"
    for folder, _, _ in os.walk(data_root, topdown=False):
        path = Path(folder)
        if path in (data_root, data_root / ".toolbox") or data_root.joinpath(".toolbox") in path.parents:
            continue
        try:
            path.rmdir()
        except OSError:
            pass
    legacy = home / "workspace"
    if legacy.exists():
        _remove_empty_dirs_under(legacy, legacy)
        try:
            legacy.rmdir()
        except OSError:
            pass


def _app_leftover_moves(home: Path, data_root: Path) -> list[tuple[Path, Path]]:
    """Pick up runtime files that legacy Node uploader bug wrote into app/ module dirs."""
    app_root = home / "app"
    result: list[tuple[Path, Path]] = []
    legacy_bases = set(LEGACY_SOURCE_DIRS.values()) | {
        "南方分公司电力市场日报/.state",
        "每日生产经营情况汇报自动生成工具/scripts",
        "500kV断面分析/local_data/检修登录",
    }
    for legacy_rel in sorted(legacy_bases):
        folder = app_root / legacy_rel
        if not folder.is_dir() or folder.is_symlink():
            continue
        for name in RUNTIME_ENTRY_NAMES:
            src = folder / name
            if not (src.exists() or src.is_symlink()):
                continue
            # Map app/<legacy>/<name> through its legacy workspace-relative path.
            target_rel = legacy_data_target(Path(legacy_rel) / name)
            if target_rel is None:
                continue
            result.append((src, data_root / target_rel))
    return result


def _session_path_pairs(home: Path) -> list[tuple[str, str]]:
    """Targeted path rewrites for GPUI session.json draft fields (data roots + code assets)."""
    data_root = home / "data"
    pairs = config_path_replacements(data_root, data_root)
    section_src = home / "app" / TOOL_SOURCE_DIRS["section-analysis"]
    for legacy_name, new_name in (("500kV节点拓扑.md", "topology_500kv.md"), ("接线图.png", "wiring_diagram.png")):
        for legacy_parent in (home / "app" / "500kV断面分析", data_root / "500kV断面分析"):
            pairs.append((str(legacy_parent / legacy_name), str(section_src / new_name)))
    return sorted(set(pairs), key=lambda item: len(item[0]), reverse=True)


def _config_candidates(data_root: Path, extra: set[Path] | None = None) -> list[Path]:
    found = {
        p for p in data_root.rglob("*.json")
        if p.name in PATH_CONFIGS and p.is_file() and not p.is_symlink() and ".browser-profile" not in p.parts
    }
    if extra:
        found.update(p for p in extra if p.name in PATH_CONFIGS and p.is_file() and not p.is_symlink())
    return sorted(found)


def _rewrite_session_on_v3(home: Path) -> None:
    """Idempotently refresh stale paths in session.json and per-tool configs without moving files."""
    data_root = home / "data"
    session_target = data_root / ".toolbox/desktop/session.json"
    session_pairs = _session_path_pairs(home)
    for target in _config_candidates(data_root, {session_target}):
        raw_text = target.read_text(encoding="utf-8")
        try:
            raw = json.loads(raw_text)
        except ValueError:
            continue
        pairs = session_pairs if target.name == "session.json" else ()
        updated = rewrite_legacy_relative_paths(rewrite_value_paths(raw, pairs))
        if updated == raw:
            continue
        backup = home / "backups/config-path-fix" / target.relative_to(data_root)
        if not backup.exists():
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text(raw_text, encoding="utf-8")
            backup.chmod(0o600)
        write_json(target, updated)


def _plan_v3_file_moves(home: Path, legacy: Path | None, managed: set[str]) -> tuple[list[tuple[Path, Path]], set[Path]]:
    data_root = home / "data"
    raw_moves: list[tuple[Path, Path]] = []
    removals: set[Path] = set()
    if legacy is not None and legacy.exists():
        for src in entries(legacy):
            rel = src.relative_to(legacy).as_posix()
            d_rel = destination(rel, managed)
            if d_rel.startswith("data/"):
                t_rel = legacy_data_target(Path(d_rel).relative_to("data"))
                if t_rel is None:
                    removals.add(src)
                    continue
                d_rel = (Path("data") / t_rel).as_posix()
            raw_moves.append((src, home / d_rel))
    else:
        if data_root.is_dir():
            for child in sorted(data_root.iterdir()):
                for item in _iter_files_and_links(child):
                    rel = item.relative_to(data_root)
                    t_rel = legacy_data_target(rel)
                    if t_rel is None:
                        removals.add(item)
                        continue
                    if t_rel == rel:
                        continue
                    raw_moves.append((item, data_root / t_rel))
    sources_set = {src for src, _ in raw_moves}
    for src, dst in _app_leftover_moves(home, data_root):
        if src in sources_set or exists(dst):
            continue
        raw_moves.append((src, dst))
        sources_set.add(src)

    seen_targets: set[str] = set()
    source_set = {src for src, _ in raw_moves}
    for _, target in raw_moves:
        key = target.as_posix().casefold()
        if key in seen_targets:
            raise FileExistsError(f"两个来源映射到同一目标，已停止迁移：{target}")
        if exists(target) and target not in source_set:
            raise FileExistsError(f"新目录已有文件，已停止迁移以保留用户数据：{target}")
        seen_targets.add(key)
    return raw_moves, removals


def initialize(home: Path, *, reference_root: Path | None = None) -> dict:
    raw_home = Path(home)
    home = raw_home.resolve()
    state = home / "state/layout.json"
    if state.exists():
        result = json.loads(state.read_text(encoding="utf-8"))
        version = result.get("version")
        if version == LAYOUT_VERSION:
            (home / "state/layout-pending.json").unlink(missing_ok=True)
            _rewrite_session_on_v3(home)
            return result
        if version != 2:
            raise ValueError("无法识别桌面目录版本")

    recover(home)
    legacy = home / "workspace"
    managed: set[str] = set()
    has_legacy = legacy.exists()
    if has_legacy:
        previous = legacy / ".toolbox/desktop/installed.json"
        if not previous.is_file():
            raise RuntimeError("旧版工作目录缺少发行清单，无法安全区分源码和用户数据。")
        managed = set(json.loads(previous.read_text(encoding="utf-8"))["files"])

    raw_moves, removals = _plan_v3_file_moves(home, legacy if has_legacy else None, managed)
    for name in DIRECTORIES:
        (home / name).mkdir(parents=True, exist_ok=True)
    plan = {
        "version": LAYOUT_VERSION,
        "moves": [
            (src.relative_to(home).as_posix(), dst.relative_to(home).as_posix())
            for src, dst in raw_moves
        ],
        "rewritten_configs": [],
        "backup_dir": "backups/layout-v3-configs",
    }
    write_json(home / "state/layout-pending.json", plan)
    try:
        for source, target in raw_moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)

        # Build path-prefix replacements covering legacy data roots and code roots.
        data_root = home / "data"
        old_roots = [data_root, home / "app"]
        if has_legacy:
            old_roots.append(legacy)
        if reference_root is not None:
            old_roots.append(Path(reference_root).resolve())
        pairs: list[tuple[str, str]] = []
        for old_root in old_roots:
            pairs.extend(config_path_replacements(old_root, data_root))
        for base in (data_root, home / "app", legacy):
            pairs.append((str(base / "测试样例"), str(home / "samples")))
        ref_root = Path(reference_root).resolve() if reference_root is not None else None
        for src_file, dst_file in raw_moves:
            if ".browser-profile" in src_file.parts or "node_modules" in src_file.parts:
                continue
            pairs.append((str(src_file.parent), str(dst_file.parent)))
            if ref_root is not None and has_legacy and src_file.is_relative_to(legacy):
                rel_parent = src_file.relative_to(legacy).parent
                pairs.append((str(ref_root / rel_parent), str(dst_file.parent)))
        pairs = sorted(set(pairs), key=lambda item: len(item[0]), reverse=True)

        session_target = data_root / ".toolbox/desktop/session.json"
        dst_files = {dst for _, dst in raw_moves}
        candidates = _config_candidates(data_root, dst_files | {session_target})
        session_pairs = sorted(set(pairs) | set(_session_path_pairs(home)), key=lambda item: len(item[0]), reverse=True)
        rewritten = 0
        for target in candidates:
            raw_text = target.read_text(encoding="utf-8")
            try:
                raw = json.loads(raw_text)
            except ValueError:
                continue
            active_pairs = session_pairs if target.name == "session.json" else pairs
            updated = rewrite_legacy_relative_paths(rewrite_value_paths(raw, active_pairs))
            if updated == raw:
                continue
            dst_rel = target.relative_to(home).as_posix()
            backup = home / "backups/layout-v3-configs" / dst_rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text(raw_text, encoding="utf-8")
            backup.chmod(0o600)
            plan["rewritten_configs"].append({
                "path": dst_rel,
                "backup": backup.relative_to(home).as_posix(),
            })
            write_json(home / "state/layout-pending.json", plan)
            write_json(target, updated)
            rewritten += 1

        for item in removals:
            item.unlink(missing_ok=True)
        _prune_after_remap(home)
        result = {
            "version": LAYOUT_VERSION,
            "moved_files": {name: sum(1 for _, dst in raw_moves if dst.is_relative_to(home / name)) for name in DIRECTORIES},
            "rewritten_configs": rewritten,
        }
        write_json(state, result)
    except BaseException:
        recover(home)
        if has_legacy:
            # If v1 legacy directory had been emptied but state was never committed, restore dirs.
            legacy.mkdir(parents=True, exist_ok=True)
        raise
    (home / "state/layout-pending.json").unlink(missing_ok=True)
    return result


def import_legacy(source: Path, home: Path) -> dict:
    """Make one isolated development copy, without altering installed user data."""
    source, home = source.resolve(), home.resolve()
    if home == source or home.is_relative_to(source) or source.is_relative_to(home):
        raise ValueError("开发目录不能包含旧工作目录，旧工作目录也不能包含开发目录。")
    if home.exists() and any(home.iterdir()):
        raise FileExistsError("开发目录已有数据，已保留；不能重复导入覆盖。")
    if not (source / ".toolbox/desktop/installed.json").is_file():
        raise ValueError("导入来源缺少原安装清单。")
    shutil.copytree(source, home / "workspace", symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.lock", "SingletonLock", "SingletonCookie", "SingletonSocket"))
    return initialize(home, reference_root=source)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="初始化或迁移 桌面用户目录（不构建安装包）")
    parser.add_argument("home", type=Path)
    parser.add_argument("--import-from", type=Path, help="从旧目录复制一份开发数据，保留来源目录")
    args = parser.parse_args()
    result = import_legacy(args.import_from, args.home) if args.import_from else initialize(args.home)
    print(json.dumps(result, ensure_ascii=False))
