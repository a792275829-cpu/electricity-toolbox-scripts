from pathlib import Path
import sys

import pandas as pd

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from toolbox_shared.native_compute import forecast_days
from toolbox_shared.native_excel import read_model_frame

TARGET = "全省日前平均电价"


def drop_unavailable_model_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Remove fields unavailable when a day-ahead forecast is produced."""
    drop = [
        column
        for column in frame.columns
        if column.startswith("实际")
        or "实时" in column
        or column in {"来源文件", "来源记录数"}
    ]
    return frame.drop(columns=drop, errors="ignore")


def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    required = {"日期", "时刻", TARGET}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"缺少必要字段: {sorted(missing)}")
    result = frame.copy()
    result["日期"] = pd.to_datetime(result["日期"], errors="raise").dt.normalize()
    parsed_time = pd.to_datetime(result["时刻"].astype(str), format="mixed", errors="coerce")
    if parsed_time.isna().any():
        raise ValueError("时刻字段包含无法解析的值")
    # Format each distinct timestamp once even when a year repeats the same 96 times.
    codes, times = pd.factorize(parsed_time)
    result["时刻"] = times.strftime("%H:%M").take(codes).to_numpy()
    return result.sort_values(["日期", "时刻"]).reset_index(drop=True)


def load_model_data(path: Path | str) -> pd.DataFrame:
    source = read_model_frame(path)
    frame = _normalize(drop_unavailable_model_columns(source))
    validate_quarter_hour_grain(frame)
    return frame


def validate_quarter_hour_grain(frame: pd.DataFrame) -> None:
    normalized = _normalize(frame)
    if normalized.duplicated(["日期", "时刻"]).any():
        raise ValueError("日期+时刻存在重复记录")
    counts = normalized.groupby("日期", observed=True)["时刻"].nunique()
    bad = counts[counts != 96]
    if not bad.empty:
        raise ValueError(f"每天必须有96个时点，异常日期: {bad.to_dict()}")
    expected_slots = {f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)}
    if set(normalized["时刻"]) != expected_slots:
        raise ValueError("时刻必须为00:00至23:45的标准15分钟时点")
    dates = pd.DatetimeIndex(normalized["日期"].unique()).sort_values()
    missing = pd.date_range(dates.min(), dates.max()).difference(dates)
    if len(missing):
        raise ValueError(f"日期不连续，缺少: {missing.strftime('%Y-%m-%d').tolist()}")


def split_labeled_prediction_dates(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    normalized = _normalize(frame)
    stats = forecast_days(normalized["日期"], lambda: normalized[TARGET].notna())
    if stats is None:
        grouped = normalized.groupby("日期", observed=True)[TARGET]
        completeness = grouped.apply(lambda s: s.notna().all())
        partial = grouped.apply(lambda s: s.notna().any() and s.isna().any())
        partial_dates = partial[partial].index
        labeled_dates = completeness[completeness].index
    else:
        days, rows, valid, _ = stats
        partial_dates = days[(valid > 0) & (valid < rows)]
        labeled_dates = days[valid == rows]
    if len(partial_dates):
        raise ValueError(f"目标存在部分缺失日期: {list(partial_dates)}")
    return (
        normalized[normalized["日期"].isin(labeled_dates)].copy(),
        normalized[~normalized["日期"].isin(labeled_dates)].copy(),
    )
