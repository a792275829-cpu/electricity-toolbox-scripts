"""Copy the configured forecast workbook into a new workspace's data/<tool_id> directory."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from toolbox_shared.credentials import read_json, write_private_json
from toolbox_shared.storage import tool_source_dir

PATHS_FILE = tool_source_dir("guangdong-price") / "gd_price_forecast/paths.py"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def resolve_paths(module_dir: Path | None = None) -> dict[str, Path]:
    spec = importlib.util.spec_from_file_location("forecast_migration_paths", PATHS_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.resolve_paths(module_dir)


def copy_atomic(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".forecast-migration-", dir=target.parent)
    os.close(descriptor)
    temporary = Path(name)
    try:
        shutil.copyfile(source, temporary)
        if digest(temporary) != digest(source):
            raise RuntimeError("总表复制校验失败，原文件未改动。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _legacy_master(source_base: Path, paths: dict[str, Path]) -> Path:
    if paths["masterWorkbook"].is_file():
        return paths["masterWorkbook"]
    fallback = source_base / "输出" / "广东电价数据总表.xlsx"
    return fallback if fallback.is_file() else paths["masterWorkbook"]


def migrate(source: Path, destination: Path) -> dict:
    source, destination = source.resolve(), destination.resolve()
    if source == destination or destination.is_relative_to(source):
        raise ValueError("迁移目标必须是原版工作目录之外的独立目录。")
    new_source_data = source / "data" / "guangdong-price"
    if (new_source_data / "config.json").is_file() or (new_source_data / "outputs").is_dir():
        source_base = new_source_data
        paths = resolve_paths(source_base)
    else:
        source_base = source / "广东电价预测"
        paths = resolve_paths(source_base)
    master_source = _legacy_master(source_base, paths)
    if not master_source.is_file():
        raise FileNotFoundError("原版配置的数据总表不存在，停止迁移。")

    target_data = destination / "data" / "guangdong-price"
    target_config = target_data / "config.json"
    master_rel = (Path("outputs") / master_source.name).as_posix()
    initial_source = paths["initialWorkbook"]
    if not initial_source.is_file() and (source_base / "输入" / "广东数据初始总表.xlsx").is_file():
        initial_source = source_base / "输入" / "广东数据初始总表.xlsx"

    config = dict(read_json(target_config))
    config["masterWorkbook"] = master_rel
    config["predictionOutputDir"] = (Path("outputs") / "D+1预测").as_posix()
    master_target = target_data / master_rel
    prediction_dir = target_data / config["predictionOutputDir"]
    copies = [(master_source, master_target)]
    if initial_source.is_file():
        config["initialWorkbook"] = (Path("inputs") / initial_source.name).as_posix()
        copies.append((initial_source, target_data / config["initialWorkbook"]))
    for path in (target_config, prediction_dir, *(p for _, p in copies)):
        if not path.resolve().is_relative_to(destination):
            raise ValueError("新版数据路径超出目标工作目录，停止迁移。")
    for original, target in copies:
        if target.exists() and (not target.is_file() or digest(target) != digest(original)):
            raise FileExistsError(f"新版已有不同数据，已保留，请先核对：{target}")
        if target.resolve().is_relative_to(source):
            raise ValueError("新版数据路径指向原版目录，停止迁移。")
    backup = (
        destination / ".toolbox/migrations"
        / datetime.now().strftime("forecast-%Y%m%d-%H%M%S-%f")
    )
    backup.mkdir(parents=True, mode=0o700)
    if target_config.exists():
        shutil.copyfile(target_config, backup / "config.json")
        (backup / "config.json").chmod(0o600)
    created = []
    config_written = False
    try:
        for original, target in copies:
            if not target.exists():
                copy_atomic(original, target)
                created.append(target)
        prediction_dir.mkdir(parents=True, exist_ok=True)
        write_private_json(target_config, config)
        config_written = True
        actual = resolve_paths(target_data)
        if actual["masterWorkbook"] != master_target or actual["predictionOutputDir"] != prediction_dir:
            raise RuntimeError("新版预测配置路径回读不一致。")
        if read_json(target_config) != config:
            raise RuntimeError("新版预测配置内容回读不一致。")
        for original, target in copies:
            if digest(original) != digest(target):
                raise RuntimeError("迁移后总表回读校验失败。")
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        if config_written:
            if (backup / "config.json").exists():
                copy_atomic(backup / "config.json", target_config)
            else:
                target_config.unlink(missing_ok=True)
        raise
    report = {
        "master_workbook": str(master_target),
        "prediction_output_dir": str(prediction_dir),
        "copied_workbooks": len(created),
        "initial_workbook_available": initial_source.is_file(),
        "byte_verification_passed": True,
        "backup": str(backup),
    }
    write_private_json(backup / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="迁移预测总表并设置新版业务路径（请先退出新版工具箱）"
    )
    parser.add_argument("--source", type=Path, required=True, help="原版工作目录")
    parser.add_argument("--destination", type=Path, required=True, help="新版用户数据工作目录")
    args = parser.parse_args()
    print(json.dumps(migrate(args.source, args.destination), ensure_ascii=False))
