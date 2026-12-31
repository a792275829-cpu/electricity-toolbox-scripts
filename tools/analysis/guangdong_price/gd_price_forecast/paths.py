"""Shared business paths for the updater, prediction CLI and toolbox page."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())))
from toolbox_shared.storage import tool_data_dir

MODULE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_MASTER_WORKBOOK = tool_data_dir("guangdong-price", "outputs/广东电价数据总表.xlsx")
DEFAULT_OUTPUT_DIR = tool_data_dir("guangdong-price", "outputs/D+1预测")
DEFAULT_BASE_WORKBOOK = tool_data_dir("guangdong-price", "inputs/广东数据初始总表.xlsx")


def resolve_module_path(value: str | Path, module_dir: Path | None = None) -> Path:
    path = Path(value).expanduser()
    base = Path(module_dir) if module_dir is not None else tool_data_dir("guangdong-price")
    return (path if path.is_absolute() else base / path).resolve()


def resolve_paths(
    module_dir: Path | None = None, config_path: Path | None = None
) -> dict[str, Path]:
    if config_path is not None:
        base = Path(config_path).resolve().parent
    elif module_dir is not None:
        base = Path(module_dir)
    else:
        base = tool_data_dir("guangdong-price")
    config_path = config_path or base / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    if not isinstance(config, dict):
        raise ValueError(f"模块配置应为 JSON 对象：{config_path}")
    defaults = {
        "masterWorkbook": "outputs/广东电价数据总表.xlsx",
        "predictionOutputDir": "outputs/D+1预测",
        "initialWorkbook": "inputs/广东数据初始总表.xlsx",
    }
    return {
        key: resolve_module_path(config.get(key) or default, base)
        for key, default in defaults.items()
    }
