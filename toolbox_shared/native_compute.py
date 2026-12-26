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


def forecast_history(mode, dates, slots, prices, lag_days):
    import numpy as np
    import pandas as pd

    def run(binary):
        if dates.dt.tz is not None or dates.isna().any() or slots.isna().any():
            raise ValueError("历史特征需要有效的本地日期和时刻")
        days = dates.to_numpy(dtype="datetime64[D]").astype("int64")
        keys = np.column_stack((days, pd.factorize(slots)[0])).astype("<i4")
        payload = dict(lags=lag_days, keys=base64.b64encode(keys.tobytes()).decode("ascii"),
                       prices=base64.b64encode(prices.to_numpy(dtype="<f8", na_value=np.nan).tobytes()).decode("ascii"))
        result = call(binary, "forecast_history", "", payload=payload)
        n = len(dates)
        positions = np.frombuffer(base64.b64decode(result["positions"], validate=True), "<i4").reshape(len(lag_days), n)
        if np.any(positions < -1) or np.any(positions >= n):
            raise ValueError("历史特征行号越界")
        rolling = np.frombuffer(base64.b64decode(result["rolling"], validate=True), "<f8").reshape(9, n)
        return dict(zip(lag_days, positions, strict=True)), rolling

    return optional_kernel(mode, "电价历史特征计算", run)


def _chart_kernel(operation, pixels, decode, **params):
    import numpy as np
    mode = compute_mode()
    if _session.get() is False or mode == "python":
        return None

    def run(binary):
        if pixels.dtype != np.uint8 or pixels.ndim != 3 or pixels.shape[2] != 3:
            raise ValueError("图表必须是 RGB 图像")
        payload = dict(width=pixels.shape[1], height=pixels.shape[0],
                       pixels=base64.b64encode(pixels.tobytes()).decode("ascii"), **params)
        return decode(_request(binary, operation, payload))

    return optional_kernel(mode, "报价图识别", run)


def chart_scan(pixels):
    import numpy as np

    def decode(response):
        flags = np.frombuffer(base64.b64decode(response["masks"], validate=True), np.uint8).reshape(pixels.shape[:2])
        blue, red, green, gray, grid, dark = ((flags & bit) != 0 for bit in (1, 2, 4, 8, 16, 32))
        return dict(blue=blue, red=red, green=green, green_raw=green, gray_raw=gray,
                    presence=blue | red | green, dark=dark), grid.sum(axis=1)

    return _chart_kernel("chart_scan", pixels, decode)


def chart_bars(pixels, **geometry):
    import numpy as np

    def decode(response):
        counts = np.asarray(response["counts"], dtype=float)
        if counts.shape != (geometry["count"], 3) or not np.isfinite(counts).all() or (counts < 0).any():
            raise ValueError("无效的报价图柱高")
        return [tuple(row) for row in counts.tolist()]

    return _chart_kernel("chart_bars", pixels, decode, geometry=geometry)
