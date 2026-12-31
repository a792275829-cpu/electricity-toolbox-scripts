"""Map writable paths for the managed desktop; keep source-mode paths unchanged."""

from __future__ import annotations

import os
from pathlib import Path

from .tool_layout import TOOL_SOURCE_DIRS

# Code root: holds toolbox/, toolbox_shared/ and tools/ in both source and packaged layouts.
WORKSPACE_ROOT = Path(__file__).resolve().parents[1]


def find_workspace_root(start: Path | None = None) -> Path:
    """Locate the code root by the presence of toolbox_shared/storage.py."""
    origin = (start or Path(__file__).resolve()).resolve()
    for candidate in (origin, *origin.parents):
        if (candidate / "toolbox_shared" / "storage.py").is_file():
            return candidate
    raise RuntimeError(f"无法定位代码根目录（缺少 toolbox_shared/storage.py）：{origin}")


def tool_source_dir(tool_id: str, *, workspace: Path | None = None) -> Path:
    return (Path(workspace).resolve() if workspace is not None else WORKSPACE_ROOT) / TOOL_SOURCE_DIRS[tool_id]


def tool_data_root(workspace: Path | None = None) -> Path:
    if workspace is not None:
        base = Path(workspace).resolve()
        code_base = (Path(os.environ["TOOLBOX_CODE_ROOT"]).resolve()
                     if os.environ.get("TOOLBOX_CODE_ROOT") else WORKSPACE_ROOT.resolve())
        if base != WORKSPACE_ROOT.resolve() and base != code_base:
            return base / "data"
    destination = os.environ.get("TOOLBOX_DATA_ROOT")
    if destination:
        return Path(destination).expanduser().resolve()
    base = Path(workspace).resolve() if workspace is not None else WORKSPACE_ROOT
    return base / "data"


def tool_data_dir(tool_id: str, *parts: str, workspace: Path | None = None) -> Path:
    return tool_data_root(workspace).joinpath(tool_id, *parts)


def online_energy_output_dir(output_dir: str | Path | None = None) -> Path:
    if output_dir:
        return data_path(Path(output_dir).expanduser())
    return Path.home() / "Downloads" / "上网电量"


def wind_forecast_output_dir(
    output_dir: str | Path | None = None, *, script_dir: Path | None = None,
) -> Path:
    if not output_dir:
        return Path.home() / "Downloads" / "风力预测截图"
    path = Path(output_dir).expanduser()
    if path.is_absolute():
        return path
    root = script_dir if script_dir is not None else tool_data_dir("wind-forecast")
    return data_path(root / path)


def data_path(path: str | Path) -> Path:
    path = Path(path)
    destination = os.environ.get("TOOLBOX_DATA_ROOT")
    if not destination:
        return path
    source = Path(os.environ.get("TOOLBOX_CODE_ROOT", WORKSPACE_ROOT)).resolve()
    try:
        relative = path.resolve().relative_to(source)
    except ValueError:
        # Explicit external workbooks and paths already in data/ stay untouched.
        return path
    return Path(destination).expanduser().resolve() / relative
