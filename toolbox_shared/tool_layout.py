"""Pure-stdlib source and data layout mapping shared by runtime, migration, and packaging bootstrap.

This module must not import third-party packages or ``toolbox_shared`` siblings so it can be
copied verbatim into ``payload/bootstrap/tool_layout.py`` and imported under ``python -I``.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any, Iterable

LAYOUT_VERSION = 3

TOOL_SOURCE_DIRS: dict[str, str] = {
    "online-energy": "tools/collection/online_energy",
    "wind-forecast": "tools/collection/wind_forecast",
    "market-table": "tools/collection/market_table",
    "spot-price": "tools/collection/spot_price",
    "transaction-info": "tools/collection/transaction_info",
    "power-benefit": "tools/collection/power_benefit",
    "daily-pdf-parser": "tools/collection/daily_pdf_parser",
    "guangdong-price": "tools/analysis/guangdong_price",
    "power-adjust": "tools/analysis/power_adjust",
    "trade-analysis": "tools/analysis/trade_analysis",
    "section-analysis": "tools/analysis/section_500kv",
    "market-report": "tools/reporting/market_report",
    "report": "tools/reporting/morning_report",
    "summary-upload": "tools/publishing/energy_summary",
    "private-batch-upload": "tools/publishing/private_uploader",
    "group-upload": "tools/publishing/group_upload",
    "wps-writer": "tools/publishing/wps_writer",
}

# Old workspace-relative source directories (pre-v3). Used only for data migration and docs/tests.
LEGACY_SOURCE_DIRS: dict[str, str] = {
    "online-energy": "上网电量抓取",
    "wind-forecast": "风力预测截图",
    "market-table": "市场表更新",
    "spot-price": "现货价格更新",
    "transaction-info": "交易系统信息更新",
    "power-benefit": "功率调整收益统计表更新",
    "daily-pdf-parser": "广东运行日报PDF解析",
    "guangdong-price": "广东电价预测",
    "power-adjust": "功率调整助手",
    "trade-analysis": "电力工具脚本/电力交易分析工具",
    "section-analysis": "500kV断面分析",
    "market-report": "南方分公司电力市场日报",
    "report": "每日生产经营情况汇报自动生成工具",
    "summary-upload": "电力工具脚本/电量汇总工具",
    "private-batch-upload": "电力工具脚本/private-data-uploader-tool",
    "group-upload": "集团每日上传",
    "wps-writer": "wps自动",
}

TOOLBOX_CORE_DATA_KEY = "toolbox"
CORE_CONFIG_RELPATH = Path(TOOLBOX_CORE_DATA_KEY) / "file_dialog_settings.json"

SECTION_LOCAL_DATA_SLUGS: dict[str, str] = {
    "history": "history",
    "inputs": "inputs",
    "全节点电压核验": "voltage_audit",
    "分层拓扑校对": "layer_review",
    "区域电价曲线": "region_curves",
    "区域节点分类": "node_regions",
    "多选分析核验": "multi_analysis_checks",
    "悬浮曲线核验": "hover_curve_checks",
    "拓扑编辑": "topology",
    "电压取数核验": "voltage_checks",
    "紧凑悬浮框核验": "compact_tooltip_checks",
    "线路检修取样_20261110": "maintenance_samples_20261110",
}

# Tracked tools that use the standard per-tool config/auth/profile layout in their source dir.
STANDARD_TOOL_IDS = tuple(tool_id for tool_id in LEGACY_SOURCE_DIRS if tool_id not in (
    "section-analysis", "market-report", "report",
))

# Runtime-only entry names that must be lifted out of source module directories into data/<tool_id>/.
RUNTIME_ENTRY_NAMES = (
    "config.json",
    "auth_state.json",
    "auth_state.json.lock",
    "auth_state.json.lock.reap",
    ".browser-profile",
    ".browser-profile-uploader",
    ".batch-upload",
    ".qingneng-session",
    "upload.config.json",
    "wps_excel_to_kdocs_config.json",
    "wps-browser-profile",
    "wps-chrome.pid",
    "wps-chrome-state.json",
    "输出",
    "历史分析",
    "uploads",
    "logs",
    "debug",
)

PATH_CONFIG_NAMES = {
    "config.json",
    "upload.config.json",
    "wps_excel_to_kdocs_config.json",
    "file_dialog_settings.json",
}


def tool_source_relpath(tool_id: str) -> Path:
    return Path(TOOL_SOURCE_DIRS[tool_id])


def _map_data_segments(parts: Iterable[str]) -> list[str]:
    renamed = []
    for part in parts:
        if part == "输出":
            renamed.append("outputs")
        elif part == "历史分析":
            renamed.append("history_analysis")
        else:
            renamed.append(part)
    return renamed


def legacy_data_target(rel: Path) -> Path | None:
    """Map a path relative to a legacy data root (home/data or pre-v3 source root) to v3 relative path.

    Returns ``None`` for OS noise (``.DS_Store``) that should simply be removed. Paths already in v3
    locations (or shared hidden directories such as ``.toolbox``) pass through unchanged.
    """
    parts = rel.parts
    if not parts:
        return rel
    if any(part == ".DS_Store" for part in parts):
        return None
    top = parts[0]
    if top in TOOL_SOURCE_DIRS:
        return Path(top, *_map_data_segments(parts[1:]))
    if top in (".toolbox", "logs", "qa-verification") or top == TOOLBOX_CORE_DATA_KEY:
        return rel
    if top == "业务验证":
        return Path("qa-verification", *parts[1:])
    if top == "电力工具箱":
        return Path(TOOLBOX_CORE_DATA_KEY, *_map_data_segments(parts[1:])) if len(parts) > 1 else Path(TOOLBOX_CORE_DATA_KEY)
    if top == "电力工具脚本":
        rest = parts[1:]
        if rest and rest[0] == "private-data-uploader-tool":
            sub = rest[1:]
            return Path("private-batch-upload", *_map_data_segments(sub)) if sub else Path("private-batch-upload")
        if rest and rest[0] in ("电量汇总工具", "电力交易分析工具"):
            tid = "summary-upload" if rest[0] == "电量汇总工具" else "trade-analysis"
            sub = rest[1:]
            return Path(tid, *_map_data_segments(sub)) if sub else Path(tid)
        return Path(TOOLBOX_CORE_DATA_KEY, "legacy_scripts", *_map_data_segments(rest)) if rest else Path(TOOLBOX_CORE_DATA_KEY, "legacy_scripts")
    if top == "南方分公司电力市场日报":
        rest = parts[1:]
        if rest and rest[0] == ".state":
            return Path("market-report", *_map_data_segments(rest[1:])) if len(rest) > 1 else Path("market-report")
        return Path("market-report", *_map_data_segments(rest)) if rest else Path("market-report")
    if top == "每日生产经营情况汇报自动生成工具":
        rest = parts[1:]
        if rest and rest[0] == "scripts":
            return Path("report", *_map_data_segments(rest[1:])) if len(rest) > 1 else Path("report")
        return Path("report", *_map_data_segments(rest)) if rest else Path("report")
    if top == "500kV断面分析":
        rest = parts[1:]
        if rest and rest[0] == "local_data":
            sub = rest[1:]
            if not sub:
                return Path("section-analysis")
            name = sub[0]
            if name == "检修登录":
                return Path("section-analysis", *_map_data_segments(sub[1:])) if len(sub) > 1 else Path("section-analysis")
            slug = SECTION_LOCAL_DATA_SLUGS.get(name)
            if slug is not None:
                tail = _map_data_segments(sub[1:])
                return Path("section-analysis", slug, *tail)
            return Path("section-analysis", "files", *_map_data_segments(sub))
        if rest and rest[0] == "result":
            tail = _map_data_segments(rest[1:])
            return Path("section-analysis", "results", *tail)
        return Path("section-analysis", "files", *_map_data_segments(rest)) if rest else Path("section-analysis")
    legacy_top = next((tid for tid, d in LEGACY_SOURCE_DIRS.items() if PurePosixPath(d).parts == (top,)), None)
    if legacy_top is not None:
        tail = _map_data_segments(parts[1:])
        return Path(legacy_top, *tail)
    return rel


def legacy_base_relpaths() -> list[Path]:
    """Known legacy directory prefixes used to rewrite absolute paths inside JSON configs."""
    bases: set[Path] = {
        Path("电力工具箱"),
        Path("南方分公司电力市场日报/.state"),
        Path("每日生产经营情况汇报自动生成工具/scripts"),
        Path("500kV断面分析/local_data/检修登录"),
        Path("500kV断面分析/local_data/拓扑编辑"),
        Path("500kV断面分析/local_data/分层拓扑校对"),
        Path("500kV断面分析/result"),
        Path("电力工具脚本/private-data-uploader-tool"),
        Path("电力工具脚本/电量汇总工具"),
        Path("电力工具脚本/电力交易分析工具"),
    }
    for name in SECTION_LOCAL_DATA_SLUGS:
        bases.add(Path("500kV断面分析/local_data") / name)
    for legacy in LEGACY_SOURCE_DIRS.values():
        p = Path(legacy)
        bases.add(p)
        bases.add(p / "输出")
        bases.add(p / "历史分析")
    for tid in TOOL_SOURCE_DIRS:
        bases.add(Path(tid, "输出"))
        bases.add(Path(tid, "历史分析"))
    expanded = list(bases)
    for b in bases:
        expanded.append(b / "输出")
        expanded.append(b / "历史分析")
    return sorted(set(expanded), key=lambda p: len(p.parts), reverse=True)


def config_path_replacements(old_root: Path, new_data_root: Path) -> list[tuple[str, str]]:
    """Build (old_absolute_prefix, new_absolute_prefix) pairs sorted longest-first."""
    pairs: list[tuple[str, str]] = []
    for rel in legacy_base_relpaths():
        target = legacy_data_target(rel)
        if target is not None:
            pairs.append((str(old_root / rel), str(new_data_root / target)))
    # Longest prefix first so nested paths win before parent module roots.
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


LEGACY_REL_PATH_SEGMENTS = {
    "输出": "outputs",
    "历史分析": "history_analysis",
    "输入": "inputs",
}


def rewrite_legacy_relative_paths(value: Any) -> Any:
    """Normalize leading legacy Chinese relative path segments inside config JSON values.

    Only rewrites relative path strings whose first segment is exactly a legacy directory name
    (``输出``/``历史分析``/``输入``); absolute paths, URLs, ``~`` paths and filenames are untouched.
    """
    if isinstance(value, str):
        if not value or value.startswith(("/", "~")) or "://" in value:
            return value
        parts = value.split("/")
        if parts[0] == "." and len(parts) > 1 and parts[1] in LEGACY_REL_PATH_SEGMENTS:
            parts[1] = LEGACY_REL_PATH_SEGMENTS[parts[1]]
            return "/".join(parts)
        if parts[0] in LEGACY_REL_PATH_SEGMENTS:
            parts[0] = LEGACY_REL_PATH_SEGMENTS[parts[0]]
            return "/".join(parts)
        return value
    if isinstance(value, list):
        return [rewrite_legacy_relative_paths(item) for item in value]
    if isinstance(value, dict):
        return {k: rewrite_legacy_relative_paths(v) for k, v in value.items()}
    return value


def rewrite_value_paths(value: Any, replacements: list[tuple[str, str]]) -> Any:
    """Rewrite string prefixes (respecting path separator boundary) inside a JSON value tree."""
    if isinstance(value, str):
        for old_prefix, new_prefix in replacements:
            if value == old_prefix or value.startswith(old_prefix.rstrip("/") + "/"):
                return new_prefix.rstrip("/") + value[len(old_prefix.rstrip("/")):]
        return value
    if isinstance(value, list):
        return [rewrite_value_paths(item, replacements) for item in value]
    if isinstance(value, dict):
        return {k: rewrite_value_paths(v, replacements) for k, v in value.items()}
    return value
