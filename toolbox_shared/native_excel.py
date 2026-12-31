"""Shared optional Rust value/number-format reader for immutable XLSX inputs.

This is deliberately not a replacement for styled template editing.
TOOLBOX_XLSX_BACKEND=auto|python|rust controls new consumers.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import warnings

from openpyxl import load_workbook as python_load_workbook
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format, is_timedelta_format
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel, from_ISO8601
from openpyxl.worksheet._reader import _cast_number

from .storage import WORKSPACE_ROOT

ROOT = WORKSPACE_ROOT
_prefetched = ContextVar("native_excel_prefetched", default=None)
_excel_session = ContextVar("native_excel_session", default=None)


def native_binary():
    for path in (ROOT / "tools/analysis/section_500kv/bin/toolbox-price-xlsx",
                 ROOT / "native/price-xlsx/target/release/toolbox-price-xlsx"):
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def _oneshot_call(binary, operation, path, **params):
    request = json.dumps(dict(protocol=1, operation=operation, path=str(path), **params),
                         ensure_ascii=False, allow_nan=False)
    transport = os.environ.get("TOOLBOX_FRAME_TRANSPORT", "file") if operation == "read_frame" else "pipe"
    if transport not in {"pipe", "file"}:
        raise ValueError(f"未知大表传输方式: {transport}")
    if transport == "file":
        with tempfile.TemporaryFile() as output:
            subprocess.run([str(binary)], input=request, stdout=output, stderr=subprocess.PIPE,
                           text=True, encoding="utf-8", check=True)
            output.seek(0)
            response = json.load(output)
    else:
        result = subprocess.run([str(binary)], input=request, capture_output=True,
                                text=True, encoding="utf-8", check=True)
        response = json.loads(result.stdout)
    if not isinstance(response, dict) or response.get("protocol") != 1:
        raise ValueError("Rust Excel 协议不匹配")
    return response


class _ExcelSession:
    def __init__(self, cache):
        self.process = None
        self.binary = None
        self.supported = None
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.enable_cache = cache
        self.lock = threading.RLock()

    def request(self, binary, operation, path, params):
        with self.lock:
            if self.supported is None:
                try:
                    response = _oneshot_call(binary, "capabilities", "")
                    self.supported = response.get("stream") is True
                except (OSError, ValueError, subprocess.SubprocessError):
                    self.supported = False
            if not self.supported:
                return _oneshot_call(binary, operation, path, **params)
            if self.process is None:
                self.binary = str(binary)
                self.process = subprocess.Popen([str(binary), "--serve"], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
            if str(binary) != self.binary:
                return _oneshot_call(binary, operation, path, **params)
            key = None
            if self.enable_cache and operation in {"read", "read_cells", "read_columns"}:
                try:
                    source = Path(path).resolve()
                    stat = source.stat()
                    identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                    key = (operation, str(source), identity, json.dumps(params, sort_keys=True))
                except OSError:
                    pass
            if key in self.cache:
                self.cache.move_to_end(key)
                return json.loads(self.cache[key][0])
            request = dict(protocol=1, operation=operation, path=str(path), **params)
            self.process.stdin.write(json.dumps(request, ensure_ascii=False, allow_nan=False) + "\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline()
            if not line:
                raise ValueError("Rust Excel 会话意外退出")
            response = json.loads(line)
            if not isinstance(response, dict):
                raise ValueError("Rust Excel 会话协议不匹配")
            if response.get("protocol") != 1 or "error" in response:
                raise ValueError(response.get("error", "Rust Excel 会话协议不匹配"))
            if key is not None:
                stat = source.stat()
                after = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                size = len(line.encode("utf-8"))
                if identity == after and size <= 16 * 1024 * 1024:
                    while self.cache and (len(self.cache) >= 4 or self.cache_bytes + size > 16 * 1024 * 1024):
                        _, (_, removed) = self.cache.popitem(last=False)
                        self.cache_bytes -= removed
                    self.cache[key] = (line, size)
                    self.cache_bytes += size
            return response

    def close(self):
        self.cache.clear()
        if self.process is not None:
            process = self.process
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


@contextmanager
def excel_session(*, cache=True, enabled=True):
    """A lazy, task-local native process and bounded immutable-response cache."""
    mode = os.environ.get("TOOLBOX_EXCEL_SESSION", "auto")
    if mode not in {"auto", "oneshot", "session"}:
        raise ValueError(f"未知 Excel 会话模式：{mode}")
    if mode == "oneshot" or (mode == "auto" and not enabled) or _excel_session.get() is not None or backend_mode() == "python":
        yield
        return
    session = _ExcelSession(cache)
    token = _excel_session.set(session)
    try:
        yield
    finally:
        _excel_session.reset(token)
        session.close()


def call(binary, operation, path, **params):
    # Large frames keep their selected standalone transport; small batch reads
    # can reuse a process without retaining data beyond the explicit scope.
    session = _excel_session.get()
    if session is not None and operation != "read_frame":
        return session.request(binary, operation, path, params)
    return _oneshot_call(binary, operation, path, **params)


def price_backend_mode():
    mode = os.environ.get("TOOLBOX_500KV_BACKEND", "auto")
    if mode not in {"auto", "python", "rust"}:
        raise ValueError(f"未知 500kV Excel 后端: {mode}")
    return mode


def read_price_sheets(binary, path, *, topology=False):
    operation = "read_topology" if topology else "read"
    sheets = call(binary, operation, path).get("sheets")
    if not isinstance(sheets, list) or any(
        not isinstance(sheet, dict) or not isinstance(sheet.get("name"), str)
        or not isinstance(sheet.get("rows"), list)
        or any(not isinstance(row, list) for row in sheet["rows"])
        or (topology and (
            type(sheet.get("row_offset")) is not int
            or not 0 <= sheet["row_offset"] < 1_048_576
        ))
        for sheet in sheets
    ):
        raise ValueError("500kV Rust Excel 返回格式不正确")
    return sheets


def backend_mode():
    mode = os.environ.get("TOOLBOX_XLSX_BACKEND", "auto")
    if mode not in {"auto", "python", "rust"}:
        raise ValueError(f"未知 Excel 后端: {mode}")
    return mode


def fallback_warning(exc):
    detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
    warnings.warn(f"Rust Excel 读取不可用，改用 Python: {detail}", RuntimeWarning)


@dataclass(frozen=True, slots=True)
class ValueCell:
    value: object
    number_format: str | None
    coordinate: str
    data_type: str = "n"


class ValueSheet:
    def __init__(self, data, book, read_only):
        self.title = data["name"]
        self._data = data
        self._formats = book.formats
        self._date_formats = book.date_formats
        self._duration_formats = book.duration_formats
        self._epoch = book.epoch
        self._styles = data["styles"]
        self._style_grid = data.get("style_grid")
        self._style_row_offset = data.get("style_row_offset", 0)
        self._style_col_offset = data.get("style_col_offset", 0)
        self._raw_numbers = data["raw_numbers"]
        self._types = data["types"]
        self._read_only = read_only
        self._merges = [range_boundaries(ref) for ref in data["merges"]] if not read_only else []
        self.max_row = data["max_row"]
        self.max_column = data["max_column"]
        if not read_only:
            self.max_row = max([data["actual_max_row"], *[r[3] for r in self._merges]], default=1)
            self.max_column = max([data["actual_max_column"], *[r[2] for r in self._merges]], default=1)
        if self._style_grid is not None:
            if data.get("max_style", 0) >= len(book.formats):
                raise ValueError("无效的 Excel 样式索引")
        elif any(index >= len(book.formats) for index in self._styles.values()):
            raise ValueError("无效的 Excel 样式索引")
        self._special_rows: set[int] | None = None
        if self._style_grid is not None and book._potential_dates_cover_all:
            special = set(data.get("special_rows", ()))
            for _, top, _, bottom in self._merges:
                special.update(range(top, bottom + 1))
            self._special_rows = special

    def reset_dimensions(self):
        self.max_row = self._data["actual_max_row"]
        self.max_column = self._data["actual_max_column"]

    def cell(self, row, column):
        if row < 1 or column < 1:
            raise ValueError("Row or column values must be at least 1")
        coordinate = f"{get_column_letter(column)}{row}"
        if self._style_grid is not None:
            sr = row - 1 - self._style_row_offset
            sc = column - 1 - self._style_col_offset
            sg = self._style_grid
            raw_style = sg[sr][sc] if 0 <= sr < len(sg) and 0 <= sc < len(sg[sr]) else -1
            if raw_style < 0:
                style = 0
                fmt = None if self._read_only else self._formats[0]
            else:
                style = raw_style
                fmt = self._formats[style]
        else:
            style = self._styles.get(coordinate, 0)
            fmt = self._formats[style]
            if self._read_only and coordinate not in self._styles:
                fmt = None
        rr, cc = row - 1 - self._data["row_offset"], column - 1 - self._data["col_offset"]
        rows = self._data["rows"]
        value = rows[rr][cc] if 0 <= rr < len(rows) and 0 <= cc < len(rows[rr]) else None
        if self._raw_numbers and coordinate in self._raw_numbers:
            value = _cast_number(self._raw_numbers[coordinate])
        kind = self._types.get(coordinate, "n") if self._types else "n"
        if isinstance(value, dict):
            if "error" in value:
                value, kind = value["error"], "e"
            elif "iso_date" in value:
                value, kind = from_ISO8601(value["iso_date"]), "d"
            elif "excel_date" in value:
                value = value["excel_date"]
            else:
                raise ValueError("不支持的 Rust Excel 单元格类型")
        if type(value) in (int, float) and self._date_formats[style]:
            value = from_excel(value, epoch=self._epoch, timedelta=self._duration_formats[style])
            kind = "d"
        elif isinstance(value, bool):
            kind = "b"
        elif isinstance(value, str) and kind != "e":
            kind = "s"
        if self._merges:
            for left, top, right, bottom in self._merges:
                if left <= column <= right and top <= row <= bottom and (row, column) != (top, left):
                    value, fmt, kind = None, "General", "n"
                    break
        return ValueCell(value, fmt, coordinate, kind)

    def __getitem__(self, coordinate):
        row, column = coordinate_to_tuple(coordinate)
        return self.cell(row, column)

    def iter_rows(self, min_row=1, max_row=None, min_col=1, max_col=None, values_only=False):
        max_row = self.max_row if max_row is None else max_row
        max_col = self.max_column if max_col is None else max_col
        if values_only and self._special_rows is not None:
            if min_row > max_row or min_col > max_col:
                return
            if min_row < 1 or min_col < 1:
                raise ValueError("Row or column values must be at least 1")
            rows = self._data["rows"]
            row_offset = self._data["row_offset"]
            col_offset = self._data["col_offset"]
            nrows = len(rows)
            ncols = max_col - min_col + 1
            empty_row = (None,) * ncols
            c0 = min_col - 1 - col_offset
            c1 = max_col - col_offset
            special = self._special_rows
            no_merges_no_raw = not self._merges and not self._raw_numbers
            sg = self._style_grid
            s_row_off = self._style_row_offset
            s_col_off = self._style_col_offset
            date_formats = self._date_formats
            duration_formats = self._duration_formats
            epoch = self._epoch
            for row in range(min_row, max_row + 1):
                if row in special:
                    if no_merges_no_raw:
                        rr = row - 1 - row_offset
                        src = rows[rr] if 0 <= rr < nrows else None
                        slen = len(src) if src is not None else 0
                        sr = row - 1 - s_row_off
                        srow = sg[sr] if sg is not None and 0 <= sr < len(sg) else None
                        srow_len = len(srow) if srow is not None else 0
                        out = []
                        for col in range(min_col, max_col + 1):
                            cc = col - 1 - col_offset
                            val = src[cc] if src is not None and 0 <= cc < slen else None
                            if val is None:
                                out.append(None)
                                continue
                            vtype = type(val)
                            if vtype is dict:
                                if "error" in val:
                                    out.append(val["error"])
                                    continue
                                if "iso_date" in val:
                                    out.append(from_ISO8601(val["iso_date"]))
                                    continue
                                if "excel_date" in val:
                                    val = val["excel_date"]
                                    vtype = type(val)
                                else:
                                    raise ValueError("不支持的 Rust Excel 单元格类型")
                            if vtype is int or vtype is float:
                                sc = col - 1 - s_col_off
                                st = srow[sc] if srow is not None and 0 <= sc < srow_len else -1
                                if st >= 0 and date_formats[st]:
                                    val = from_excel(val, epoch=epoch, timedelta=duration_formats[st])
                            out.append(val)
                        yield tuple(out)
                    else:
                        yield tuple(self.cell(row, col).value for col in range(min_col, max_col + 1))
                    continue
                rr = row - 1 - row_offset
                if 0 <= rr < nrows:
                    src = rows[rr]
                    slen = len(src)
                    if c0 >= 0 and c1 <= slen:
                        yield tuple(src[c0:c1])
                    elif c1 <= 0 or c0 >= slen:
                        yield empty_row
                    else:
                        left_pad = (None,) * (-c0) if c0 < 0 else ()
                        right_pad = (None,) * (c1 - slen) if c1 > slen else ()
                        yield left_pad + tuple(src[max(0, c0):min(slen, c1)]) + right_pad
                else:
                    yield empty_row
            return
        for row in range(min_row, max_row + 1):
            cells = tuple(self.cell(row, col) for col in range(min_col, max_col + 1))
            yield tuple(cell.value for cell in cells) if values_only else cells

    @property
    def rows(self):
        return self.iter_rows()


class ValueWorkbook:
    def __init__(self, response, read_only=True):
        self.read_only = read_only
        self.epoch = CALENDAR_MAC_1904 if response["epoch1904"] else CALENDAR_WINDOWS_1900
        custom = response["custom_formats"]
        self.formats = [custom.get(str(fid), BUILTIN_FORMATS.get(fid, "General"))
                        for fid in response["format_ids"]]
        if any(fid >= 164 and str(fid) not in custom for fid in response["format_ids"]):
            raise ValueError("缺失的 Excel 数字格式")
        self.date_formats = [is_date_format(fmt) for fmt in self.formats]
        self.duration_formats = [is_timedelta_format(fmt) for fmt in self.formats]
        pot = response.get("potential_dates")
        self._potential_dates_cover_all = (
            isinstance(pot, list)
            and len(pot) == len(self.date_formats)
            and all(pot[i] for i, is_d in enumerate(self.date_formats) if is_d)
        )
        self.worksheets = [ValueSheet(data, self, read_only) for data in response["sheets"]]

    @property
    def sheetnames(self):
        return [sheet.title for sheet in self.worksheets]

    @property
    def active(self):
        return self.worksheets[0]

    def __getitem__(self, name):
        for sheet in self.worksheets:
            if sheet.title == name:
                return sheet
        raise KeyError(f"Worksheet {name} does not exist.")

    def close(self):
        pass


def _try_read_binary_frame(binary, source, preferred):
    """Attempt single-pass Rust columnar binary read with exact pandas parity."""
    import numpy as np
    import pandas as pd
    from pandas._libs.parsers import STR_NA_VALUES

    with tempfile.TemporaryDirectory(prefix="toolbox-frame-read-") as tmp_dir:
        response = call(
            binary,
            "read_frame_binary",
            source,
            selected=[preferred],
            payload={"output_dir": tmp_dir},
        )
        if not response.get("fast"):
            return None
        epoch1904 = bool(response["epoch1904"])
        epoch = CALENDAR_MAC_1904 if epoch1904 else CALENDAR_WINDOWS_1900
        custom = response["custom_formats"]
        format_ids = response["format_ids"]
        formats = [
            custom.get(str(fid), BUILTIN_FORMATS.get(fid, "General"))
            for fid in format_ids
        ]
        if any(fid >= 164 and str(fid) not in custom for fid in format_ids):
            raise ValueError("缺失的 Excel 数字格式")
        date_formats = [is_date_format(fmt) for fmt in formats]
        duration_formats = [is_timedelta_format(fmt) for fmt in formats]

        nrows = int(response["nrows"])
        headers = response["headers"]
        col_specs = response["columns"]
        if len(headers) != len(col_specs):
            return None

        f64_path = Path(response["f64_path"])
        i32_path = Path(response["i32_path"])
        f64_all = np.fromfile(f64_path, dtype="<f8") if f64_path.stat().st_size else np.empty(0, dtype="<f8")
        i32_all = np.fromfile(i32_path, dtype="<i4") if i32_path.stat().st_size else np.empty(0, dtype="<i4")

        data = {}
        for name, spec in zip(headers, col_specs, strict=True):
            kind = spec["kind"]
            if kind == "empty":
                data[name] = np.full(nrows, np.nan, dtype=np.float64)
            elif kind == "numeric":
                offset = int(spec["offset"])
                arr = f64_all[offset : offset + nrows]
                if len(arr) != nrows:
                    raise ValueError("Rust 二进制数值列长度不匹配")
                style_ids = spec["style_ids"]
                if any(sid >= len(date_formats) for sid in style_ids):
                    raise ValueError("无效的 Excel 样式索引")
                if any(duration_formats[sid] for sid in style_ids):
                    return None
                has_date = any(date_formats[sid] for sid in style_ids)
                has_non_date = any(not date_formats[sid] for sid in style_ids)
                if has_date and has_non_date:
                    return None
                if has_date:
                    finite = arr[np.isfinite(arr)]
                    if len(finite) == 0:
                        data[name] = pd.Series(pd.NaT, index=range(nrows), dtype="datetime64[ns]")
                    elif (
                        (epoch1904 or np.all(finite >= 60.0))
                        and np.all(np.floor(finite) == finite)
                    ):
                        origin = "1904-01-01" if epoch1904 else "1899-12-30"
                        data[name] = pd.to_datetime(arr, unit="D", origin=origin)
                    else:
                        # Fractional times or pre-1900-03-01 serials: exact openpyxl conversion on unique values.
                        uniq, inv = np.unique(finite, return_inverse=True)
                        converted = np.array(
                            [pd.Timestamp(from_excel(float(v), epoch=epoch)) for v in uniq],
                            dtype="datetime64[ns]",
                        )
                        out = np.full(nrows, np.datetime64("NaT", "ns"), dtype="datetime64[ns]")
                        out[np.isfinite(arr)] = converted[inv]
                        data[name] = out
                else:
                    if spec["all_int"] and not spec["has_empty"]:
                        data[name] = arr.astype(np.int64)
                    else:
                        data[name] = arr.copy()
            elif kind == "string":
                offset = int(spec["offset"])
                codes = i32_all[offset : offset + nrows]
                if len(codes) != nrows:
                    raise ValueError("Rust 二进制文本列长度不匹配")
                vocab = spec["vocab"]
                mapped = []
                non_na = 0
                for text in vocab:
                    if text in STR_NA_VALUES:
                        mapped.append(np.nan)
                        continue
                    stripped = text.strip()
                    if stripped.lower() in {"true", "false"}:
                        return None
                    try:
                        float(stripped)
                        return None
                    except ValueError:
                        pass
                    non_na += 1
                    mapped.append(text)
                if non_na == 0:
                    data[name] = np.full(nrows, np.nan, dtype=np.float64)
                else:
                    lookup = np.empty(len(mapped) + 1, dtype=object)
                    lookup[0] = np.nan
                    for idx, val in enumerate(mapped, start=1):
                        lookup[idx] = val
                    data[name] = lookup[codes + 1]
            else:
                return None
        return pd.DataFrame(data)


def read_model_frame(path, preferred="整合数据"):
    """Retain pandas' own Excel header/NA/dtype inference with native values."""
    import pandas as pd
    if backend_mode() == "python" or (backend_mode() == "auto" and native_binary() is None):
        with pd.ExcelFile(path) as excel:
            return pd.read_excel(excel, sheet_name=preferred if preferred in excel.sheet_names else excel.sheet_names[0])
    binary = native_binary()
    transport = os.environ.get("TOOLBOX_FRAME_TRANSPORT", "file")
    if transport not in {"pipe", "file"}:
        raise ValueError(f"未知大表传输方式: {transport}")
    if binary is not None and transport == "file":
        try:
            fast = _try_read_binary_frame(binary, path, preferred)
            if fast is not None:
                return fast
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            if backend_mode() == "rust":
                raise
            fallback_warning(exc)
            with pd.ExcelFile(path) as excel:
                return pd.read_excel(excel, sheet_name=preferred if preferred in excel.sheet_names else excel.sheet_names[0])
    from pandas.io.excel._openpyxl import OpenpyxlReader
    from pandas.io.common import IOHandles
    class NativeReader(OpenpyxlReader):
        def __init__(self, source):
            binary = native_binary()
            try:
                self.book = ValueWorkbook(call(binary, "read_frame", source, selected=[preferred]))
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                if backend_mode() == "rust":
                    raise
                fallback_warning(exc)
                self.book = python_load_workbook(source, read_only=True, data_only=True)
            self.handles = IOHandles(self.book, compression={"method": None})
        def get_sheet_data(self, sheet, file_rows_needed=None):
            if not isinstance(sheet, ValueSheet):
                return super().get_sheet_data(sheet, file_rows_needed)
            import numpy as np
            data = sheet._data
            special = {}
            for coordinate, style in data["styles"].items():
                if sheet._date_formats[style]:
                    special[coordinate_to_tuple(coordinate)] = True
            overrides = {coordinate_to_tuple(c): _cast_number(v) for c,v in data["raw_numbers"].items()}
            if data.get("prepared_frame"):
                # The helper has already normalized ordinary numbers/blank cells.
                # Only date/error/ISO cells and exact numeric overrides need Python.
                result = [[] for _ in range(data["row_offset"])]
                # This private reader owns the read_frame response. Reuse its
                # row lists instead of retaining two additional full matrices.
                for values in data["rows"]:
                    result.append([""] * data["col_offset"] + values if data["col_offset"] else values)
                    if file_rows_needed is not None and len(result) >= file_rows_needed:
                        break
                positions = set(special) | {tuple(pos) for pos in data.get("object_cells", [])} | set(overrides)
                for rr, cc in positions:
                    if not (0 < rr <= len(result) and 0 < cc <= len(result[rr - 1])):
                        continue
                    value = overrides.get((rr, cc), result[rr - 1][cc - 1])
                    if (rr, cc) in special or isinstance(value, dict):
                        cell = sheet.cell(rr, cc)
                        value = np.nan if cell.data_type == "e" else cell.value
                    if value is None:
                        value = ""
                    elif type(value) in (int, float) and not pd.isna(value):
                        integer = int(value)
                        value = integer if integer == value else float(value)
                    result[rr - 1][cc - 1] = value
                for row in result:
                    while row and row[-1] == "":
                        row.pop()
                while result and not result[-1]:
                    result.pop()
                width = max(map(len, result), default=0)
                for row in result:
                    row.extend([""] * (width - len(row)))
                return result
            result = [[] for _ in range(data["row_offset"])]
            for rr, values in enumerate(data["rows"], 1 + data["row_offset"]):
                row = [""] * data["col_offset"]
                for cc, value in enumerate(values, 1 + data["col_offset"]):
                    value = overrides.get((rr,cc), value)
                    if (rr,cc) in special or isinstance(value, dict):
                        cell = sheet.cell(rr,cc)
                        value = np.nan if cell.data_type == "e" else cell.value
                    if value is None:
                        value = ""
                    elif type(value) in (int,float) and not pd.isna(value):
                        integer = int(value)
                        value = integer if integer == value else float(value)
                    row.append(value)
                while row and row[-1] == "":
                    row.pop()
                result.append(row)
                if file_rows_needed is not None and len(result) >= file_rows_needed:
                    break
            while result and not result[-1]:
                result.pop()
            width = max(map(len, result), default=0)
            return [row + [""] * (width-len(row)) for row in result]
    reader = NativeReader(path)
    try:
        sheet = preferred if preferred in reader.sheet_names else reader.sheet_names[0]
        return reader.parse(sheet_name=sheet)
    finally:
        reader.close()


def load_value_workbook(path, *, data_only=True, read_only=True, selected=(), native_in_auto=True):
    if not data_only:
        raise ValueError("数值读取器仅接受 data_only=True")
    mode = backend_mode()
    # Some existing streaming workflows outperform whole-sheet native transport.
    # Keep their measured fast path in auto; strict rust still permits comparison.
    use_native = mode == "rust" or (mode == "auto" and native_in_auto)
    binary = native_binary() if use_native else None
    if mode == "rust" and binary is None:
        raise RuntimeError("未安装 Rust Excel 后端，请运行 native/price-xlsx/build.py")
    if binary is not None:
        try:
            cached = _prefetched.get()
            key = Path(path).resolve()
            if cached is not None and key in cached:
                response = cached[key]
                if response is not None:
                    return ValueWorkbook(response, read_only)
                return python_load_workbook(path, data_only=True, read_only=read_only)
            response = call(binary, "read_cells", path, selected=list(selected))
            return ValueWorkbook(response, read_only)
        except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as exc:
            if mode == "rust":
                raise
            fallback_warning(exc)
    return python_load_workbook(path, data_only=True, read_only=read_only)


@contextmanager
def prefetch_workbooks(paths):
    mode = backend_mode()
    binary = native_binary() if mode != "python" else None
    books = {}
    if binary is not None:
        paths = list(dict.fromkeys(Path(path).resolve() for path in paths))
        if paths:
            try:
                response = call(binary, "read_cells_many", "", paths=[str(p) for p in paths])
                if len(response["books"]) != len(paths):
                    raise ValueError("Rust Excel 批量读取结果数量不匹配")
                for path, item in zip(paths, response["books"]):
                    if "error" in item:
                        raise ValueError(item["error"])
                    books[path] = item
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                if mode == "rust":
                    raise
                fallback_warning(exc)
                books = {path: None for path in paths}
    token = _prefetched.set(books)
    try:
        yield
    finally:
        _prefetched.reset(token)
