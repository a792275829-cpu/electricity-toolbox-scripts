from __future__ import annotations

import argparse
from copy import copy
from datetime import date, datetime, time as datetime_time, timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
import math
from uuid import uuid4

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import to_excel, time_to_days, timedelta_to_days


BASE_URL = "https://xhxt.chng.com.cn"
PROVINCE_AREA_ID = "044"
SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE = next(p for p in SCRIPT_DIR.parents if (p / "toolbox_shared" / "storage.py").is_file())
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))
from toolbox_shared.task_cancellation import cancellation_checkpoint
from toolbox_shared.credentials import read_login_config
from toolbox_shared.dates import normalize_date_input
from toolbox_shared.excel_read import load_snapshot_workbook, read_cell_snapshots
from toolbox_shared.native_compute import forecast_days, forecast_increment
from toolbox_shared.native_excel import read_model_frame
from toolbox_shared.native_write import apply_table_style, read_table_layout, save_frame
from toolbox_shared.node_prices import QUARTER_SLOTS

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from gd_price_forecast.paths import DEFAULT_BASE_WORKBOOK, DEFAULT_MASTER_WORKBOOK, resolve_module_path, resolve_paths

from toolbox_shared.storage import tool_data_dir

CONFIG_PATH = tool_data_dir("guangdong-price", "config.json")
SHARED_CONFIG_PATH = tool_data_dir("online-energy", "config.json")


def load_config(path: Path = CONFIG_PATH) -> dict[str, object]:
    selected = path if path.is_file() else SHARED_CONFIG_PATH
    config = read_login_config(path, SHARED_CONFIG_PATH, workspace=SHARED_CONFIG_PATH.parent.parent)
    if not str(config.get("username") or "").strip() or not str(
        config.get("password") or ""
    ):
        raise ValueError(f"配置文件缺少 username 或 password：{selected}")
    return config

FORECAST_LOAD_COLUMNS = {
    "1": "日前统调负荷(MW)",
    "2": "日前A类电源出力(MW)",
    "3": "日前地方电源出力(MW)",
    "4": "日前西电东送电力(MW)",
    "5": "日前粤港联络线(MW)",
    "6": "日前B类竞价空间(MW)",
    "18": "日前发电总出力(MW)",
    "19": "日前光伏出力(MW)",
    "20": "日前风电出力(MW)",
    "22": "日前水电(含抽)蓄总出力(MW)",
}

ACTUAL_LOAD_COLUMNS = {
    "1": "实际统调负荷(MW)",
    "2": "实际A类电源出力(MW)",
    "3": "实际地方电源出力(MW)",
    "4": "实际西电东送电力(MW)",
    "5": "实际粤港联络线(MW)",
    "6": "实际B类竞价空间(MW)",
    "12": "实际风电(MW)",
    "13": "实际光伏(MW)",
    "14": "实际水电(MW)",
    "15": "实际火电(MW)",
    "16": "实际生物质(MW)",
    "17": "实际其他(MW)",
    "18": "实际发电总出力(MW)",
    "21": "实际新能源总出力(MW)",
    "22": "实际水电(含抽)蓄总出力(MW)",
}


class GDFireClient:
    """Forecast-local browser state with the same login policy as the other tools."""
    def __init__(self) -> None:
        from contextlib import ExitStack
        from toolbox_shared.auth_loader import load_login_module
        self.auth = load_login_module(WORKSPACE, module_name="forecast_data_auth", state_dir=tool_data_dir("guangdong-price"))
        self._stack = ExitStack()
        self.context = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            return self._stack.__exit__(exc_type, exc, tb)
        finally:
            self.context = None

    def close(self):
        try:
            self._stack.close()
        finally:
            self.context = None

    def login(self, username: str, password: str) -> None:
        from playwright.sync_api import sync_playwright
        from types import SimpleNamespace
        try:
            if self.context is None:
                self._stack.enter_context(self.auth.AuthStateLock())
                playwright = self._stack.enter_context(sync_playwright())
                self.context = self.auth.launch_context(playwright, headless=True)
                self._stack.callback(self.context.close)
            self.auth.ensure_login(self.context, SimpleNamespace(username=username, password=password))
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def _json_request(self, path: str, *, params=None, method="GET", data=None):
        if self.context is None:
            raise RuntimeError("请先登录后读取预测数据。")
        return self.auth.request_json_with_retry(self.context, method, BASE_URL + path, "读取预测数据",
                params=params, **({"data": data} if data is not None else {}), timeout=30000)

    def get(self, path: str, params: dict[str, object]) -> dict[str, object]:
        return self._json_request(path, params=params)


def save_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def empty_time_frame(start_date: str, end_date: str) -> pd.DataFrame:
    dates = pd.date_range(start_date, end_date, freq="D")
    index = pd.MultiIndex.from_product([dates, range(96)], names=["日期", "时点序号"])
    frame = index.to_frame(index=False)
    frame["时刻"] = np.tile(np.asarray(QUARTER_SLOTS, dtype=object), len(dates))
    return frame


def latest_period_records(records: list[dict[str, object]]) -> list[dict[str, object]]:
    valid = [
        record
        for record in records
        if record.get("date") and len(record.get("loadVal") or []) == 96
    ]
    valid.sort(
        key=lambda record: (
            str(record.get("date")),
            str(record.get("versionDate") or ""),
            int(record.get("versionNo") or -1),
        )
    )
    latest: dict[str, dict[str, object]] = {}
    for record in valid:
        latest[str(record["date"])[:10]] = record
    return list(latest.values())


def apply_period_list(
    frame: pd.DataFrame,
    records: list[dict[str, object]],
    column: str,
) -> None:
    for record in latest_period_records(records):
        date = pd.Timestamp(str(record["date"])[:10])
        values = [float("nan") if value is None else value for value in record["loadVal"]]
        mask = frame["日期"].eq(date)
        frame.loc[mask, column] = values


def apply_price_list(
    frame: pd.DataFrame,
    records: list[dict[str, object]],
    value_key: str,
    column: str,
) -> None:
    for record in records or []:
        values = record.get(value_key) or []
        if not record.get("date") or len(values) != 96:
            continue
        date = pd.Timestamp(str(record["date"])[:10])
        numeric_values = [float("nan") if value is None else value for value in values]
        frame.loc[frame["日期"].eq(date), column] = numeric_values


WEST_TO_EAST = "日前西电东送电力(MW)"
B_CLASS = "日前B类竞价空间(MW)"
COMBINED_CAPACITY = "日前西电东送电力与B类竞价空间总加(MW)"


def recompute_combined_capacity(frame: pd.DataFrame) -> None:
    west_to_east = pd.to_numeric(frame.get(WEST_TO_EAST, np.nan), errors="coerce")
    b_class = pd.to_numeric(frame.get(B_CLASS, np.nan), errors="coerce")
    frame[COMBINED_CAPACITY] = west_to_east + b_class


def build_increment(
    start_date: str,
    end_date: str,
    load_payload: dict[str, object],
    price_payload: dict[str, object],
) -> pd.DataFrame:
    frame = empty_time_frame(start_date, end_date)
    curves = []
    for item in load_payload["data"].get("dataNetLoadDTOList", []):
        load_type = str(item.get("loadType"))
        if load_type in FORECAST_LOAD_COLUMNS:
            curves.append((FORECAST_LOAD_COLUMNS[load_type], item.get("forecastPeriodList") or [], "loadVal"))
        if load_type in ACTUAL_LOAD_COLUMNS:
            curves.append((ACTUAL_LOAD_COLUMNS[load_type], item.get("actualPeriodList") or [], "loadVal"))

    price_data = price_payload["data"]
    first_price = len(curves)
    curves.extend([
        ("全省日前平均电价", price_data.get("preAvgNodePriceDTOList") or [], "avgNodePrice"),
        ("全省实时平均电价", price_data.get("rtAvgNodePriceDTOList") or [], "avgNodePrice"),
    ])
    days = frame["日期"].iloc[::96].dt.strftime("%Y-%m-%d").tolist()
    plans = forecast_increment(days, curves)
    for index, (column, records, field) in enumerate(curves):
        if index == first_price:
            recompute_combined_capacity(frame)
        selected = plans[index] if plans is not None else None
        if selected is not None and _assign_numeric_curve(frame, column, selected):
            continue
        if field == "loadVal":
            apply_period_list(frame, records, column)
        else:
            apply_price_list(frame, records, field, column)
    return frame.drop(columns=["时点序号"])


def _assign_numeric_curve(frame, column, selected):
    """Write aligned numeric days together. Keep pandas assignment for mixed cell types."""
    if not selected:
        return True
    if column in frame and frame[column].dtype != np.float64:
        return False
    values = frame[column].to_numpy(copy=True) if column in frame else np.full(len(frame), np.nan)
    values.reshape(-1, 96)[list(selected)] = np.asarray(list(selected.values()), dtype=float)
    frame[column] = values
    return True


def read_data_workbook(path: Path) -> pd.DataFrame:
    return read_model_frame(path)


def duplicate_data_columns(frame: pd.DataFrame) -> list[tuple[str, str]]:
    """Find fully identical, non-empty data columns while preserving semantics."""
    candidates = [column for column in frame.columns if column not in {"日期", "时刻"}]
    buckets: dict[str, list[str]] = {}
    duplicates: list[tuple[str, str]] = []
    for column in candidates:
        series = frame[column]
        if not series.notna().any():
            continue
        digest = hashlib.sha256(
            pd.util.hash_pandas_object(series, index=False).values.tobytes()
        ).hexdigest()
        for original in buckets.get(digest, []):
            if frame[original].equals(series):
                duplicates.append((original, column))
                break
        else:
            buckets.setdefault(digest, []).append(column)
    return duplicates


def deduplicate_columns(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Keep the first repeated header/value column and report what was removed."""
    cleaned = frame.loc[:, ~frame.columns.duplicated(keep="first")].copy()
    duplicates = duplicate_data_columns(cleaned)
    protected = {*FORECAST_LOAD_COLUMNS.values(), *ACTUAL_LOAD_COLUMNS.values(),
                 "全省日前平均电价", "全省实时平均电价", COMBINED_CAPACITY}
    duplicates = [(first, duplicate) for first, duplicate in duplicates if duplicate not in protected]
    if duplicates:
        cleaned = cleaned.drop(columns=[duplicate for _, duplicate in duplicates])
    return cleaned, duplicates


def merge_with_base(base_path: Path, increment: pd.DataFrame) -> pd.DataFrame:
    return merge_data_frames(read_data_workbook(base_path), increment)


def _merge_changed_rows(base, increment, value_columns):
    """Group only keys touched by an increment when historical keys are unique."""
    from pandas.api.types import is_numeric_dtype, is_datetime64_any_dtype
    keys = ["日期", "时刻"]
    if base[keys].isna().any().any() or increment[keys].isna().any().any():
        return None
    if base.duplicated(keys).any():
        return None
    if any(not (is_numeric_dtype(dtype) or is_datetime64_any_dtype(dtype) or isinstance(dtype, pd.StringDtype))
           for dtype in base.dtypes):
        return None
    existing_keys = pd.MultiIndex.from_frame(base[keys])
    changed_keys = pd.MultiIndex.from_frame(increment[keys])
    touched = existing_keys.isin(changed_keys)
    changed = pd.concat([base.loc[touched], increment], ignore_index=True)
    changed = changed.sort_values(keys)
    grouped = changed.groupby(keys, as_index=False, sort=True)[value_columns].last()
    if not grouped.dtypes.reindex(base.columns).equals(base.dtypes):
        return None
    result = pd.concat([base.loc[~touched], grouped], ignore_index=True)
    return result.reindex(columns=keys + value_columns).sort_values(keys).reset_index(drop=True)


def merge_data_frames(base: pd.DataFrame, increment: pd.DataFrame) -> pd.DataFrame:
    """Merge existing data without serializing it through a temporary workbook."""
    base = base.copy()
    increment = increment.copy()
    removed_columns = ["日前风电(MW)", "日前光伏(MW)", "日前火电(MW)", "日前水电(MW)"]
    base = base.drop(columns=removed_columns, errors="ignore")
    increment = increment.drop(columns=removed_columns, errors="ignore")
    base, _ = deduplicate_columns(base)
    base["日期"] = pd.to_datetime(base["日期"]).dt.normalize()
    increment["日期"] = pd.to_datetime(increment["日期"]).dt.normalize()
    all_columns = list(base.columns) + [column for column in increment.columns if column not in base.columns]
    base = base.reindex(columns=all_columns)
    increment = increment.reindex(columns=all_columns)
    value_columns = [column for column in all_columns if column not in ["日期", "时刻"]]
    mode = os.environ.get("TOOLBOX_FORECAST_MERGE", "incremental")
    if mode not in {"full", "incremental"}:
        raise ValueError(f"未知总表合并方式：{mode}")
    merged = _merge_changed_rows(base, increment, value_columns) if mode == "incremental" else None
    if merged is None:
        combined = pd.concat([base, increment], ignore_index=True)
        combined = combined.sort_values(["日期", "时刻"])
        merged = (
            combined.groupby(["日期", "时刻"], as_index=False, sort=True)[value_columns]
            .last()
            .sort_values(["日期", "时刻"])
        )
    if any(column in merged for column in (WEST_TO_EAST, B_CLASS, COMBINED_CAPACITY)):
        recompute_combined_capacity(merged)
    merged, _ = deduplicate_columns(merged)
    if merged.duplicated(["日期", "时刻"]).any():
        raise RuntimeError("合并后仍存在重复的日期+时刻记录")
    return merged


def missing_dates(frame: pd.DataFrame, end_date: str) -> list[date]:
    """Retry missing canonical slots, price labels and partially published curves."""
    if frame.empty:
        return []
    normalized = frame.copy()
    normalized["日期"] = pd.to_datetime(normalized["日期"], errors="raise").dt.normalize()
    end = pd.Timestamp(end_date).normalize()
    start = normalized["日期"].min()
    slots = set(QUARTER_SLOTS)
    # Optional curves may have no publication at all. Once a field has appeared,
    # retry holes in it as well as the mandatory DA price label. Recent dates are
    # refreshed separately so newly published optional fields can be discovered.
    known = {*FORECAST_LOAD_COLUMNS.values(), *ACTUAL_LOAD_COLUMNS.values(), "全省实时平均电价"}
    required = ["全省日前平均电价"] + [column for column in normalized.columns
        if column in known and normalized[column].notna().any()]

    def usable_rows():
        usable = np.ones(len(normalized), dtype=bool)
        for column in required:
            if column not in normalized:
                return False
            values = pd.to_numeric(normalized[column], errors="coerce")
            usable &= np.isfinite(values.to_numpy(dtype=float, na_value=np.nan))
        return usable

    stats = forecast_days(normalized["日期"], usable_rows, normalized["时刻"]) if "时刻" in normalized else None
    if stats is not None:
        days, rows, valid, quarters = stats
        complete = days[(rows == 96) & (quarters == 96) & (valid == 96)]
        return pd.date_range(start, end, freq="D").difference(complete).date.tolist()

    groups = dict(tuple(normalized.groupby("日期", sort=False)))
    missing = []
    for day in pd.date_range(start, end, freq="D"):
        rows = groups.get(day)
        if rows is None or len(rows) != 96 or set(rows["时刻"]) != slots:
            missing.append(day.date())
            continue
        values = rows.reindex(columns=required).apply(pd.to_numeric, errors="coerce")
        if not np.isfinite(values.to_numpy(dtype=float)).all():
            missing.append(day.date())
    return missing


def workbook_layout(path: Path, sheet_name: str = "整合数据") -> dict[str, dict[str, object]]:
    """Read widths and representative styles keyed by header name."""
    return read_table_layout(path, sheet_name)


def write_large_xlsx(frame, path, sheet_name, *, format_source=None):
    """Verify representative values/formats before atomically publishing the table."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.stem}.{uuid4().hex}.tmp.xlsx")
    try:
        cancellation_checkpoint()
        _write_large_xlsx(frame, temporary, sheet_name, format_source=format_source)
        indexes = {0, len(frame) - 1} if len(frame) else set()
        references = [(sheet_name, f"{get_column_letter(column + 1)}{index + 2}")
                      for index in indexes for column in range(len(frame.columns))]
        book = load_snapshot_workbook(temporary, [(sheet_name, "A1"), *references])
        try:
            sheet = book[sheet_name]
            if [cell.value for cell in next(sheet.iter_rows(max_row=1))] != list(frame.columns):
                raise RuntimeError("总表保存后表头回读不一致")
            snapshots = read_cell_snapshots(book, references)
            layout = workbook_layout(format_source) if format_source and Path(format_source).is_file() else {}
            def excel_value(value):
                if isinstance(value, datetime_time):
                    return time_to_days(value)
                if isinstance(value, timedelta):
                    return timedelta_to_days(value)
                if isinstance(value, (date, datetime)) and not pd.isna(value):
                    return to_excel(value, book.epoch)
                if isinstance(value, str):
                    return ILLEGAL_CHARACTERS_RE.sub("", value)[:32767] or None
                return value

            for index in indexes:
                for column, name in enumerate(frame.columns):
                    expected = frame.iloc[index, column]
                    actual, number_format = snapshots[(sheet_name, f"{get_column_letter(column + 1)}{index + 2}")]
                    # Streaming writers omit unstyled blank cells. openpyxl
                    # returns EmptyCell.number_format=None for these; Excel's
                    # effective format is still General, not a lost custom style.
                    if actual is None and number_format is None:
                        number_format = "General"
                    expected, actual = excel_value(expected), excel_value(actual)
                    if pd.isna(expected):
                        matches = actual is None
                    elif isinstance(expected, (int, float, np.number)) and not isinstance(expected, (bool, np.bool_)):
                        matches = isinstance(actual, (int, float)) and math.isclose(float(expected), float(actual), rel_tol=1e-12, abs_tol=1e-12)
                    else:
                        matches = actual == expected
                    if not matches or (str(name) in layout and number_format != layout[str(name)]["data_style"]["number_format"]):
                        raise RuntimeError(f"总表保存后数值或格式回读不一致：{name}，第{index + 2}行")
        finally:
            book.close()
        cancellation_checkpoint()
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_large_xlsx(
    frame: pd.DataFrame,
    path: Path,
    sheet_name: str,
    *,
    format_source: Path | None = None,
) -> None:
    """Serialize to the caller-owned temporary path through the selected backend."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path
    layout = workbook_layout(format_source) if format_source and format_source.is_file() else {}
    if save_frame(frame, temporary_path, sheet_name, layout):
        return
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title=sheet_name)
    sheet.freeze_panes = "A2"
    style_arrays = {}
    for column, column_layout in layout.items():
        arrays = []
        for key in ("header_style", "data_style"):
            sample = WriteOnlyCell(sheet)
            apply_table_style(sample, column_layout[key])
            arrays.append(copy(sample._style))
        style_arrays[column] = arrays
    header_cells = []
    for index, column in enumerate(frame.columns, start=1):
        cell = WriteOnlyCell(sheet, value=column)
        column_layout = layout.get(str(column))
        if column_layout:
            cell._style = copy(style_arrays[str(column)][0])
            sheet.column_dimensions[get_column_letter(index)].width = column_layout["width"]
        header_cells.append(cell)
    sheet.append(header_cells)
    for row in frame.itertuples(index=False, name=None):
        cleaned = []
        for column, value in zip(frame.columns, row):
            if pd.isna(value):
                output = None
            elif isinstance(value, pd.Timestamp):
                output = value.to_pydatetime()
            elif isinstance(value, str):
                output = ILLEGAL_CHARACTERS_RE.sub("", value)
            else:
                output = value
            cell = WriteOnlyCell(sheet, value=output)
            column_layout = layout.get(str(column))
            if column_layout:
                cell._style = copy(style_arrays[str(column)][1])
            cleaned.append(cell)
        sheet.append(cleaned)
    workbook.save(temporary_path)


def build_modeling_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Keep only columns that are safe or potentially available before D+1 clears."""
    drop_columns = [
        column
        for column in frame.columns
        if column.startswith("实际")
        or "实时" in column
        or column in {"来源文件", "来源记录数"}
    ]
    result = frame.drop(columns=drop_columns, errors="ignore").copy()
    keep = ["日期", "时刻", "全省日前平均电价"]
    empty = [
        column
        for column in result.columns
        if column not in keep and result[column].isna().all()
    ]
    return result.drop(columns=empty)


def fetch_increment(client: GDFireClient, start: str, end: str) -> pd.DataFrame:
    """Bound API response size while sharing one tool-local authenticated session."""
    frames = []
    for batch_start in pd.date_range(start, end, freq="31D"):
        cancellation_checkpoint()
        batch_end = min(batch_start + pd.Timedelta(days=30), pd.Timestamp(end))
        first, last = str(batch_start.date()), str(batch_end.date())
        print(f"补抓总表数据：{first} 至 {last}", flush=True)
        common = {"startDate": first, "endDate": last, "provinceAreaId": PROVINCE_AREA_ID}
        load_payload = client.get("/gdfire/api/data/net/load", common)
        price_payload = client.get(
            "/gdfire/api/data/price/avg/node/price", {"startDate": first, "endDate": last},
        )
        frames.append(build_increment(first, last, load_payload, price_payload))
    return pd.concat(frames, ignore_index=True, sort=False)


def master_date_window(run_date: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Keep the last calendar year, with D included and its anniversary excluded."""
    end = pd.Timestamp(normalize_date_input(run_date))
    return end - pd.DateOffset(years=1) + pd.Timedelta(days=1), end


def trim_master_frame(frame: pd.DataFrame, start, end) -> pd.DataFrame:
    dates = pd.to_datetime(frame["日期"], errors="raise").dt.normalize()
    return frame.loc[dates.between(start, end)].copy()


def update_master_workbook(
    *,
    run_date: str | None = None,
    config_path: Path = CONFIG_PATH,
    master_workbook: Path | None = None,
) -> dict[str, object]:
    """Fill gaps within the last calendar year and atomically discard other dates."""
    config = load_config(config_path)
    paths = resolve_paths(None, config_path)
    master_path = (
        resolve_module_path(master_workbook, SCRIPT_DIR)
        if master_workbook is not None else paths["masterWorkbook"]
    )
    base_path = paths["initialWorkbook"]
    end_date = normalize_date_input(run_date) if run_date is not None else date.today().isoformat()
    window_start, window_end = master_date_window(end_date)

    if master_path.is_file():
        current = read_data_workbook(master_path)
    elif base_path.is_file():
        current = read_data_workbook(base_path)
    else:
        current = empty_time_frame(str(window_start.date()), str(window_start.date())).drop(columns=["时点序号"]).iloc[:0]

    original_rows = len(current)
    current = trim_master_frame(current, window_start, window_end)
    truncated = len(current) != original_rows
    gaps = missing_dates(current, end_date)
    present_dates = set(pd.to_datetime(current["日期"]).dt.date)
    gaps = sorted(set(gaps) | {
        day.date() for day in pd.date_range(window_start, window_end, freq="D")
        if day.date() not in present_dates
    })
    refresh_days = config.get("refreshDays", 7)
    if type(refresh_days) is not int or refresh_days < 0:
        raise ValueError("refreshDays 必须是大于或等于0的整数")
    if master_path.is_file() and refresh_days and not current.empty:
        end = pd.Timestamp(end_date)
        start = max(window_start, end - pd.Timedelta(days=refresh_days - 1))
        gaps = sorted(set(gaps) | {day.date() for day in pd.date_range(start, end, freq="D")})
    if not gaps:
        if not master_path.is_file() or truncated:
            write_large_xlsx(current, master_path, "整合数据", format_source=master_path if master_path.is_file() else base_path)
        return {
            "master": master_path.resolve(),
            "requested_dates": [],
            "updated": truncated,
        }

    # Fetch bounded intervals in one session, then publish once. Existing values
    # survive because merge_data_frames takes the latest non-empty value per field.
    start = min(gaps).isoformat()
    end = max(gaps).isoformat()
    with GDFireClient() as client:
        client.login(str(config["username"]), str(config["password"]))
        increment = fetch_increment(client, start, end)

    merged = trim_master_frame(merge_data_frames(current, increment), window_start, window_end)
    write_large_xlsx(merged, master_path, "整合数据", format_source=master_path)
    present_dates = set(pd.to_datetime(merged["日期"]).dt.date)
    remaining = sorted(set(missing_dates(merged, end_date)) | {
        day.date() for day in pd.date_range(window_start, window_end, freq="D")
        if day.date() not in present_dates
    })
    return {
        "master": master_path.resolve(),
        "requested_dates": [value.isoformat() for value in gaps],
        "remaining_missing_dates": [value.isoformat() for value in remaining],
        "updated": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="补齐广东电价数据总表")
    parser.add_argument("--date", help="运行日 D，默认今天，格式 YYYY-MM-DD")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--master-workbook", type=Path, help="指定数据总表，覆盖模块配置")
    args = parser.parse_args()
    print(
        json.dumps(
            update_master_workbook(
                run_date=args.date, config_path=args.config, master_workbook=args.master_workbook
            ),
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
