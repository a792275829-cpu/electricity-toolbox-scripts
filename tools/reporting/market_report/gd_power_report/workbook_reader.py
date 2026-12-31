"""Reuse immutable workbook inputs during one report parse or pipeline run."""
from __future__ import annotations

from contextvars import ContextVar
from functools import wraps
from pathlib import Path
import sys
import warnings

from openpyxl import load_workbook as _openpyxl_load_workbook

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from toolbox_shared.native_excel import excel_session, load_value_workbook as _load_value_workbook
from toolbox_shared.styled_excel import load_styled_workbook as _load_styled_workbook

_workbooks: ContextVar[dict | None] = ContextVar("report_workbooks", default=None)
_REPORT_SELECTED_SHEETS = ("新快报", "新", "分公司", "基础信息", "日报", "日前")
_REPORT_SHEET_PREFIXES = ("快报",)


def _load_workbook(path, **kwargs):
    if kwargs.get("data_only") is True and kwargs.get("read_only") is False:
        styled = _load_styled_workbook(
            path,
            selected=_REPORT_SELECTED_SHEETS,
            prefixes=_REPORT_SHEET_PREFIXES,
        )
        if styled is not None:
            return styled
    return _openpyxl_load_workbook(path, **kwargs)


def _read_report_input(path, **kwargs):
    # Reports consume cells/styles, never embedded Excel charts. Some WPS
    # workbooks contain unsupported chart externalData; openpyxl skips those
    # charts successfully but emits stderr that the desktop host treats as fatal.
    # Keep every other warning and all exceptions visible, and never rewrite
    # the source workbook to repair an unused chart.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", message=r"^Unable to read chart ", category=UserWarning,
            module=r"^openpyxl\.reader\.drawings$",
        )
        return _load_workbook(path, **kwargs)


def load_workbook(path, **kwargs):
    cache = _workbooks.get()
    if cache is None:
        return _read_report_input(path, **kwargs)
    source = Path(path).expanduser().resolve()
    state = source.stat()
    key = (source, state.st_mtime_ns, state.st_size, tuple(sorted(kwargs.items())))
    if key not in cache:
        cache[key] = _read_report_input(source, **kwargs)
    return cache[key]


def reuse_workbook_inputs(function):
    """Nested parsers share their caller's scope; all handles close on exit."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        if _workbooks.get() is not None:
            return function(*args, **kwargs)
        cache = {}
        token = _workbooks.set(cache)
        try:
            with excel_session():
                return function(*args, **kwargs)
        finally:
            _workbooks.reset(token)
            for workbook in cache.values():
                workbook.close()
    return wrapped


def load_value_workbook(path, **kwargs):
    """Reuse an already loaded styled input, otherwise read only unit values."""
    cache = _workbooks.get()
    if cache is None:
        return _load_value_workbook(path, selected=("基础信息", "新", "汕头", "海门", "东莞"), **kwargs)
    source = Path(path).expanduser().resolve()
    state = source.stat()
    key = (source, state.st_mtime_ns, state.st_size, tuple(sorted(kwargs.items())))
    if key in cache:
        return cache[key]
    value_key = (*key, "values")
    if value_key not in cache:
        cache[value_key] = _load_value_workbook(source, selected=("基础信息", "新", "汕头", "海门", "东莞"), **kwargs)
    return cache[value_key]
