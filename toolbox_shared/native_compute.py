"""Scoped native numeric kernels; binary float transport preserves precision."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps, lru_cache
import base64
import json
import os
import subprocess
import warnings

from .native_excel import native_binary, call

_session = ContextVar("toolbox_compute_session", default=None)


def compute_mode():
    mode = os.environ.get("TOOLBOX_COMPUTE_BACKEND", "auto")
    if mode not in {"auto", "python", "rust"}:
        raise ValueError(f"未知计算后端: {mode}")
    return mode


@lru_cache(maxsize=8)
def _supports_stream(binary, modified, size):
    response = call(binary, "capabilities", "")
    return response.get("stream") is True and "unmix" in response.get("operations", ())


@contextmanager
def native_session():
    if _session.get() is not None or compute_mode() == "python":
        yield
        return
    binary = native_binary()
    if binary is None:
        if compute_mode() == "rust":
            raise RuntimeError("未安装 Rust 计算后端")
        yield
        return
    try:
        state = binary.stat()
        if not _supports_stream(str(binary), state.st_mtime_ns, state.st_size):
            raise RuntimeError("Rust 后端不支持流式计算，请重新构建")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        if compute_mode() == "rust":
            raise
        warnings.warn(f"Rust 计算后端版本不兼容，使用 Python: {exc}", RuntimeWarning)
        token = _session.set(False)
        try:
            yield
        finally:
            _session.reset(token)
        return
    try:
        process = subprocess.Popen([str(binary), "--serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    except OSError as exc:
        if compute_mode() == "rust":
            raise
        warnings.warn(f"Rust 计算进程不可用，使用 Python: {exc}", RuntimeWarning)
        yield
        return
    token = _session.set(process)
    try:
        yield
    finally:
        _session.reset(token)
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()


def with_native_session(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with native_session():
            return function(*args, **kwargs)
    return wrapped


def _request(binary, operation, payload):
    process = _session.get()
    if process is None:
        response = call(binary, operation, "", payload=payload)
    else:
        process.stdin.write(json.dumps(dict(protocol=1, operation=operation, path="", payload=payload)) + "\n")
        process.stdin.flush()
        line = process.stdout.readline()
        if not line:
            raise RuntimeError("Rust 计算进程意外退出")
        response = json.loads(line)
    if not isinstance(response, dict):
        raise ValueError("Rust 计算协议错误")
    if response.get("protocol") != 1 or "error" in response:
        raise ValueError(response.get("error", "Rust 计算协议错误"))
    return response


def unmix(pixels, background, palette, *, profile=False):
    import numpy as np
    mode = compute_mode()
    if _session.get() is False:
        return None
    if mode == "python" or (mode == "auto" and pixels.shape[0] * pixels.shape[1] < 2048):
        return None
    binary = native_binary()
    if binary is None:
        if mode == "rust":
            raise RuntimeError("未安装 Rust 计算后端")
        return None
    encode = lambda a: base64.b64encode(np.asarray(a, dtype="<f8").tobytes(order="C")).decode("ascii")
    uint8 = pixels.dtype == np.uint8
    encoded_pixels = base64.b64encode(pixels.tobytes(order="C")).decode("ascii") if uint8 else encode(pixels)
    payload = dict(height=pixels.shape[0], width=pixels.shape[1], pixels=encoded_pixels,
                   uint8=uint8, profile=profile, background=encode(background),
                   palette=[None if c is None else encode(c) for c in palette])
    try:
        response = _request(binary, "unmix", payload)
        result = np.frombuffer(base64.b64decode(response["coverage"], validate=True), dtype="<f8")
        return result.reshape((pixels.shape[0], 1 if profile else pixels.shape[1], 3)).copy()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        if mode == "rust":
            raise
        warnings.warn(f"Rust 图表计算失败，使用 Python: {exc}", RuntimeWarning)
        return None


def optional_kernel(mode, label, run):
    """Only auto mode may recover from missing, old or malformed native helpers."""
    if mode == "python":
        return None
    binary = native_binary()
    if binary is None:
        if mode == "rust":
            raise RuntimeError(f"未安装 Rust {label}后端")
        return None
    try:
        return run(binary)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, subprocess.SubprocessError) as exc:
        if mode == "rust":
            raise
        warnings.warn(f"Rust {label}失败，使用 Python ({type(exc).__name__})", RuntimeWarning)
        return None


def feature_mode():
    mode = os.environ.get("TOOLBOX_FEATURE_BACKEND", "auto")
    if mode not in {"auto", "python", "rust"}:
        raise ValueError(f"未知特征后端: {mode}")
    return mode


def forecast_increment(days, curves):
    """Send only date/version keys, leaving the 96 values of each curve in Python."""
    mode = feature_mode()
    if mode == "python" or (mode == "auto" and sum(len(records) for _, records, _ in curves) < 128):
        return None

    def run(binary):
        metadata, values = [], []
        for _, records, field in curves:
            keys, blocks = [], []
            for record in records:
                block = record.get(field) or []
                if not record.get("date") or len(block) != 96:
                    continue
                day = str(record["date"])
                if field == "loadVal":
                    keys.append((day, str(record.get("versionDate") or ""), int(record.get("versionNo") or -1)))
                else:
                    keys.append((day[:10], "", 0))
                blocks.append(block)
            metadata.append(keys)
            values.append(blocks)
        payload = dict(days=days, curves=metadata)
        plans = call(binary, "forecast_increment", "", payload=payload)["plans"]
        result = []
        for plan, keys, blocks, (_, _, field) in zip(plans, metadata, values, curves, strict=True):
            if plan is None:
                result.append(None)
                continue
            selected = {}
            for day, index in plan:
                if (type(day) is not int or type(index) is not int or not 0 <= day < len(days)
                        or not 0 <= index < len(keys) or days[day] != keys[index][0][:10] or day in selected):
                    raise ValueError("无效的预测曲线位置")
                selected[day] = blocks[index]
            if {days[day] for day in selected} != {key[0][:10] for key in keys}:
                raise ValueError("预测曲线日期不完整")
            # Prices are assigned sequentially. Even an overwritten text price can
            # change the pandas dtype. Load versions are filtered before assignment.
            check = blocks if field == "avgNodePrice" else selected.values()
            numeric = all(value is None or type(value) in (int, float) for block in check for value in block)
            result.append(selected if numeric else None)
        return result

    return optional_kernel(mode, "预测曲线版本筛选", run)


def forecast_days(dates, present, slots=None):
    """Count rows, usable values and distinct standard quarters per observed date."""
    import numpy as np
    import pandas as pd
    from .node_prices import QUARTER_SLOTS

    mode = feature_mode()
    # Process launch outweighs aggregation on short histories.
    threshold = 48 if slots is not None else 150
    if mode == "python" or (mode == "auto" and len(dates) < 96 * threshold):
        return None
    if dates.empty or dates.isna().any():
        return None

    def run(binary):
        codes, days = pd.factorize(dates, sort=True)
        records = np.empty(len(dates), dtype=[("day", "<u4"), ("slot", "u1"), ("present", "u1")])
        records["day"] = codes
        if slots is None:
            records["slot"] = 96
        else:
            positions = pd.Index(QUARTER_SLOTS).get_indexer(slots)
            records["slot"] = np.where(positions < 0, 96, positions)
        records["present"] = present()
        payload = dict(count=len(days), records=base64.b64encode(records.tobytes()).decode("ascii"))
        response = call(binary, "forecast_days", "", payload=payload)
        stats = np.asarray(response["stats"])
        if stats.shape != (len(days), 3) or stats.dtype.kind not in "iu":
            raise ValueError("无效的预测日期统计")
        rows, valid, quarters = stats.T
        if (rows.sum() != len(dates) or (rows <= 0).any() or (valid < 0).any() or (valid > rows).any()
                or (quarters < 0).any() or (quarters > np.minimum(rows, 96)).any()):
            raise ValueError("预测日期统计越界")
        return days, rows, valid, quarters

    return optional_kernel(mode, "预测日期统计", run)


def forecast_calendar(days):
    import numpy as np
    from datetime import date
    from .china_calendar import ADJUSTED_WORKDAYS, HOLIDAY_PERIODS

    mode = feature_mode()
    if mode == "auto" and len(days) < 150:
        return None

    def run(binary):
        epoch = date(1970, 1, 1)
        payload = dict(days=days.to_numpy(dtype="datetime64[D]").astype("int64").tolist(),
                       periods=[(kind, (start - epoch).days, (end - epoch).days) for kind, start, end in HOLIDAY_PERIODS],
                       adjusted=sorted((day - epoch).days for day in ADJUSTED_WORKDAYS))
        result = call(binary, "forecast_calendar", "", payload=payload)
        rows = np.asarray(result["rows"])
        if rows.shape != (len(days), 10) or rows.dtype.kind not in "iu" or (rows < 0).any():
            raise ValueError("无效的预测日历特征")
        return rows

    return optional_kernel(mode, "预测日历特征", run)


def forecast_history(mode, dates, slots, prices, lag_days):
    import tempfile
    from pathlib import Path
    import numpy as np
    import pandas as pd

    def run(binary):
        if dates.dt.tz is not None or dates.isna().any() or slots.isna().any():
            raise ValueError("历史特征需要有效的本地日期和时刻")
        days = dates.to_numpy(dtype="datetime64[D]").astype("int64")
        keys = np.ascontiguousarray(np.column_stack((days, pd.factorize(slots)[0])), dtype="<i4")
        price_arr = np.ascontiguousarray(prices.to_numpy(dtype="<f8", na_value=np.nan), dtype="<f8")
        n = len(dates)
        if n >= 4096:
            with tempfile.TemporaryDirectory(prefix="toolbox-hist-") as tmp_dir:
                root = Path(tmp_dir)
                keys_path = root / "keys.i32"
                prices_path = root / "prices.f64"
                keys.tofile(keys_path)
                price_arr.tofile(prices_path)
                payload = dict(
                    lags=lag_days,
                    keys_path=str(keys_path),
                    prices_path=str(prices_path),
                    output_dir=tmp_dir,
                )
                result = call(binary, "forecast_history", "", payload=payload)
                positions = np.fromfile(result["positions_path"], dtype="<i4").reshape(len(lag_days), n)
                rolling = np.fromfile(result["rolling_path"], dtype="<f8").reshape(9, n)
        else:
            payload = dict(
                lags=lag_days,
                keys=base64.b64encode(keys.tobytes()).decode("ascii"),
                prices=base64.b64encode(price_arr.tobytes()).decode("ascii"),
            )
            result = call(binary, "forecast_history", "", payload=payload)
            positions = np.frombuffer(base64.b64decode(result["positions"], validate=True), "<i4").reshape(len(lag_days), n)
            rolling = np.frombuffer(base64.b64decode(result["rolling"], validate=True), "<f8").reshape(9, n)
        if np.any(positions < -1) or np.any(positions >= n):
            raise ValueError("历史特征行号越界")
        return dict(zip(lag_days, positions, strict=True)), rolling

    return optional_kernel(mode, "电价历史特征计算", run)


def _chart_kernel(operation, pixels, decode, *, write_masks_path=False, **params):
    import tempfile
    from pathlib import Path
    import numpy as np
    mode = compute_mode()
    if _session.get() is False or mode == "python":
        return None

    def run(binary):
        if pixels.dtype != np.uint8 or pixels.ndim != 3 or pixels.shape[2] != 3:
            raise ValueError("图表必须是 RGB 图像")
        contiguous = np.ascontiguousarray(pixels)
        if contiguous.nbytes >= 65536:
            with tempfile.TemporaryDirectory(prefix="toolbox-chart-") as tmp_dir:
                root = Path(tmp_dir)
                rgb_path = root / "rgb.bin"
                contiguous.tofile(rgb_path)
                payload = dict(width=contiguous.shape[1], height=contiguous.shape[0],
                               pixels_path=str(rgb_path), **params)
                if write_masks_path:
                    payload["masks_path"] = str(root / "masks.bin")
                return decode(_request(binary, operation, payload))
        payload = dict(width=contiguous.shape[1], height=contiguous.shape[0],
                       pixels=base64.b64encode(contiguous.tobytes()).decode("ascii"), **params)
        return decode(_request(binary, operation, payload))

    return optional_kernel(mode, "报价图识别", run)


def chart_scan(pixels):
    import numpy as np

    def decode(response):
        if "masks_path" in response:
            flags = np.fromfile(response["masks_path"], dtype=np.uint8).reshape(pixels.shape[:2])
        else:
            flags = np.frombuffer(base64.b64decode(response["masks"], validate=True), np.uint8).reshape(pixels.shape[:2])
        blue, red, green, gray, dark = ((flags & bit) != 0 for bit in (1, 2, 4, 8, 32))
        if "grid_counts" in response:
            grid_counts = np.asarray(response["grid_counts"], dtype=np.int64)
        else:
            grid_counts = ((flags & 16) != 0).sum(axis=1)
        return dict(blue=blue, red=red, green=green, green_raw=green, gray_raw=gray,
                    presence=blue | red | green, dark=dark), grid_counts

    return _chart_kernel("chart_scan", pixels, decode, write_masks_path=True)


def chart_score(pixels):
    import math

    def decode(response):
        value = float(response["score"])
        if not math.isfinite(value):
            raise ValueError("无效的报价图评分")
        return value

    return _chart_kernel("chart_score", pixels, decode)


def chart_bars(pixels, **geometry):
    import numpy as np

    def decode(response):
        counts = np.asarray(response["counts"], dtype=float)
        if counts.shape != (geometry["count"], 3) or not np.isfinite(counts).all() or (counts < 0).any():
            raise ValueError("无效的报价图柱高")
        return [tuple(row) for row in counts.tolist()]

    return _chart_kernel("chart_bars", pixels, decode, geometry=geometry)
