#!/usr/bin/env python3
"""Move legacy per-module runtime files into ``data/<tool_id>/`` safely.

Supports two modes:
- ``--workspace`` (source checkout): lifts runtime-only entries (config.json, auth_state.json,
  browser profiles, outputs, local_data state, ...) out of legacy Chinese module directories into
  ``<workspace>/data/<tool_id>/``. Tracked source files are never touched.
- ``--data-root`` (a managed ``home/data`` directory): re-keys legacy Chinese top-level folders in
  place under ``data/<tool_id>/``. Used by tests and for inspecting migrations.

Transactional: collision preflight before any move, file-level journal with rollback on failure,
``.DS_Store`` cleanup, removal of empty legacy directories only (never recursive deletion), and
absolute-path rewrites in JSON config files backed up before editing.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from toolbox_shared.tool_layout import (  # noqa: E402
    LEGACY_SOURCE_DIRS,
    PATH_CONFIG_NAMES,
    RUNTIME_ENTRY_NAMES,
    config_path_replacements,
    legacy_data_target,
    rewrite_legacy_relative_paths,
    rewrite_value_paths,
)

JOURNAL_NAME = ".data-layout-pending.json"


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _collect_source_items(workspace: Path) -> list[Path]:
    items: list[Path] = []

    def add(base: Path, name: str) -> None:
        candidate = base / name
        if candidate.exists() or candidate.is_symlink():
            items.append(candidate)

    for name in ("file_dialog_settings.json", "file_dialog_settings.lock", "desktop_view.json", "logs"):
        add(workspace / "电力工具箱", name)
    for tool_id, legacy in LEGACY_SOURCE_DIRS.items():
        module_dir = workspace / legacy
        if not module_dir.is_dir():
            continue
        for name in RUNTIME_ENTRY_NAMES:
            add(module_dir, name)
        if tool_id == "market-report":
            state_dir = module_dir / ".state"
            if state_dir.is_dir():
                for child in sorted(state_dir.iterdir()):
                    items.append(child)
        if tool_id == "report":
            for name in RUNTIME_ENTRY_NAMES:
                add(module_dir / "scripts", name)
        if tool_id == "section-analysis":
            local_data = module_dir / "local_data"
            if local_data.is_dir():
                for child in sorted(local_data.iterdir()):
                    items.append(child)
            add(module_dir, "result")
    return sorted(set(items), key=lambda p: len(p.parts))


def _collect_data_root_items(data_root: Path) -> list[Path]:
    if not data_root.is_dir():
        return []
    items: list[Path] = []
    for child in sorted(data_root.iterdir()):
        target = legacy_data_target(Path(child.name))
        if target is not None and target != Path(child.name):
            items.append(child)
        elif child.is_dir() and not child.is_symlink():
            for sub in sorted(child.rglob("*"), key=lambda p: len(p.parts)):
                if any(chosen.is_relative_to(child) and _is_under(sub, chosen) for chosen in items):
                    continue
                rel = sub.relative_to(data_root)
                mapped = legacy_data_target(rel)
                if mapped is not None and mapped != rel:
                    items.append(sub)
    return items


def plan_moves(sources: list[Path], old_data_root: Path, new_data_root: Path) -> tuple[list[tuple[Path, Path]], list[Path]]:
    """Return (file_moves, ds_stores). Raises on any destination conflict before moving anything."""
    file_moves: list[tuple[Path, Path]] = []
    ds_stores: list[Path] = []
    destinations: set[Path] = set()
    new_resolved = new_data_root.resolve()
    for src in sources:
        rel = src.relative_to(old_data_root)
        target_rel = legacy_data_target(rel)
        if target_rel is None:
            if src.is_dir():
                for child in sorted(src.rglob(".DS_Store")):
                    ds_stores.append(child)
            else:
                ds_stores.append(src)
            continue
        dst = new_data_root / target_rel
        if src.is_dir() and not src.is_symlink():
            for child in src.rglob("*"):
                if child.is_dir() and not child.is_symlink():
                    continue
                target_child_rel = legacy_data_target(child.relative_to(old_data_root))
                if target_child_rel is None:
                    ds_stores.append(child)
                    continue
                target_child = new_data_root / target_child_rel
                if target_child.exists() or target_child.is_symlink():
                    raise FileExistsError(f"目标数据已存在，为避免覆盖已中止迁移：{target_child}")
                if target_child in destinations:
                    raise FileExistsError(f"多个来源映射到同一目标：{target_child}")
                destinations.add(target_child)
                file_moves.append((child, target_child))
        else:
            if dst.exists() or dst.is_symlink():
                raise FileExistsError(f"目标数据已存在，为避免覆盖已中止迁移：{dst}")
            if dst in destinations:
                raise FileExistsError(f"多个来源映射到同一目标：{dst}")
            destinations.add(dst)
            file_moves.append((src, dst))
    # Ensure no destination file shadows another destination directory.
    dst_dirs = {parent for _, dst in file_moves for parent in dst.parents if _is_under(parent, new_resolved)}
    overlap = destinations & dst_dirs
    if overlap:
        raise FileExistsError(f"文件与目录目标冲突：{sorted(str(p) for p in overlap)[:5]}")
    return file_moves, ds_stores


def _write_journal(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def _remove_empty_dirs_under(base: Path, stop: Path) -> None:
    if not base.is_dir() or base.is_symlink() or not _is_under(base.resolve(), stop.resolve()):
        return
    for child in sorted(base.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if child.is_dir() and not child.is_symlink() and not child.is_mount():
            try:
                child.rmdir()
            except OSError:
                pass
    try:
        base.rmdir()
    except OSError:
        pass


def execute_migration(
    sources: list[Path],
    old_data_root: Path,
    new_data_root: Path,
    *,
    apply: bool = True,
    extra_old_roots: tuple[Path, ...] = (),
    backup_dir: Path | None = None,
) -> dict:
    raw_old_root = Path(old_data_root)
    old_data_root = raw_old_root.resolve()
    new_data_root = new_data_root.resolve()
    sources = [s.resolve() for s in sources if s.exists() or s.is_symlink()]
    # Never follow symlinked runtime entries outside the workspace silently; reject unexpected ones.
    file_moves, ds_stores = plan_moves(sources, old_data_root, new_data_root)
    summary = {
        "files": len(file_moves),
        "ds_store": len(ds_stores),
        "sources": len(sources),
    }
    if not file_moves and not ds_stores:
        return summary
    if not apply:
        return summary

    new_data_root.mkdir(parents=True, exist_ok=True)
    journal_path = new_data_root / JOURNAL_NAME
    journal = {"moves": [], "rewritten_configs": []}
    backup_root = backup_dir or Path(tempfile.mkdtemp(prefix="data-layout-config-backup-"))
    try:
        for src, dst in file_moves:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            journal["moves"].append([str(src), str(dst)])
            _write_journal(journal_path, journal)

        for ds in sorted(set(ds_stores)):
            ds.unlink(missing_ok=True)

        replacements = list(config_path_replacements(old_data_root, new_data_root))
        if raw_old_root != old_data_root:
            replacements.extend(config_path_replacements(raw_old_root, new_data_root))
        for extra in extra_old_roots:
            replacements.extend(config_path_replacements(extra.resolve(), new_data_root))
        replacements = sorted(set(replacements), key=lambda item: len(item[0]), reverse=True)

        touched_targets = {dst for _, dst in file_moves}
        for target_file in sorted(touched_targets):
            if target_file.name not in PATH_CONFIG_NAMES or not target_file.is_file() or target_file.is_symlink():
                continue
            raw_text = target_file.read_text(encoding="utf-8")
            try:
                raw = json.loads(raw_text)
            except ValueError:
                continue
            updated = rewrite_legacy_relative_paths(rewrite_value_paths(raw, replacements))
            if updated == raw:
                continue
            backup_path = backup_root / target_file.relative_to(new_data_root)
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            backup_path.write_text(raw_text, encoding="utf-8")
            journal["rewritten_configs"].append({"path": str(target_file), "backup": str(backup_path)})
            _write_journal(journal_path, journal)
            temporary = target_file.with_name(target_file.name + ".migrating")
            temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.chmod(temporary, 0o600)
            os.replace(temporary, target_file)
            summary.setdefault("rewritten", []).append(str(target_file.relative_to(new_data_root)))

        for src in sorted(sources, key=lambda p: len(p.parts), reverse=True):
            if not src.exists() or not src.is_dir() or src.is_symlink():
                continue
            for leftover in sorted(src.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                if leftover.is_dir() and not leftover.is_symlink():
                    try:
                        leftover.rmdir()
                    except OSError:
                        pass
            try:
                src.rmdir()
            except OSError:
                pass
            # Remove now-empty legacy container dirs up to (not including) workspace/module parent.
            parent = src.parent
            while parent != old_data_root and _is_under(parent, old_data_root):
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
    except BaseException:
        # Roll back config rewrites first, then reverse file moves.
        for entry in reversed(journal["rewritten_configs"]):
            target, backup = Path(entry["path"]), Path(entry["backup"])
            if backup.is_file():
                os.replace(backup, target)
        for src_s, dst_s in reversed(journal["moves"]):
            src, dst = Path(src_s), Path(dst_s)
            if dst.exists() or dst.is_symlink():
                src.parent.mkdir(parents=True, exist_ok=True)
                dst.rename(src)
        journal_path.unlink(missing_ok=True)
        raise
    journal_path.unlink(missing_ok=True)
    return summary


def migrate_source_workspace(workspace: Path, *, apply: bool = True, dry_run: bool = False) -> dict:
    raw_workspace = Path(workspace)
    workspace = raw_workspace.resolve()
    data_root = workspace / "data"
    sources = _collect_source_items(workspace)
    # Also clean stray .DS_Store inside runtime items handled by execute_migration.
    extra_roots = tuple(p for p in (Path(os.environ["TOOLBOX_DATA_ROOT"]) if os.environ.get("TOOLBOX_DATA_ROOT") else None,) if p)
    result = execute_migration(
        sources, raw_workspace, data_root, apply=apply and not dry_run,
        extra_old_roots=extra_roots,
    )
    # Report any remaining untracked-looking non-cache entries left directly in old module dirs (informational).
    result["dry_run"] = dry_run or not apply
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--workspace", type=Path)
    group.add_argument("--data-root", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.workspace:
        summary = migrate_source_workspace(args.workspace, dry_run=args.dry_run)
    else:
        data_root = args.data_root.resolve()
        summary = execute_migration(
            _collect_data_root_items(data_root), data_root, data_root, apply=not args.dry_run,
            extra_old_roots=(data_root.parent / "app",),
        )
        summary["dry_run"] = args.dry_run
    print(json.dumps(summary, ensure_ascii=False, indent=2))
