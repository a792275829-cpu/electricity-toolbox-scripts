"""Selective styled read-only workbook backed by Rust worksheet parsing and openpyxl styles."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import warnings

from openpyxl.cell.cell import MergedCell
from openpyxl.reader.excel import ExcelReader
from openpyxl.styles import Border
from openpyxl.styles.numbers import BUILTIN_FORMATS, BUILTIN_FORMATS_MAX_SIZE, is_date_format, is_timedelta_format
from openpyxl.styles.stylesheet import apply_stylesheet
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel, from_ISO8601
from openpyxl.worksheet._reader import _cast_number
from openpyxl.worksheet.cell_range import CellRange

from .native_excel import backend_mode, call as native_call, fallback_warning, native_binary


@dataclass(frozen=True, slots=True)
class _RowDim:
    hidden: bool = False
    height: float | None = None


@dataclass(frozen=True, slots=True)
class _ColDim:
    width: float | None = 13
    min: int | None = None
    max: int | None = None
    hidden: bool = False


class _MergedCellCollection:
    __slots__ = ("ranges",)

    def __init__(self, ranges: list[CellRange]):
        self.ranges = ranges


class _StyledCell:
    __slots__ = ("value", "coordinate", "number_format", "font", "fill", "border", "alignment", "data_type")

    def __init__(self, value, coordinate, number_format, font, fill, border, alignment, data_type):
        self.value = value
        self.coordinate = coordinate
        self.number_format = number_format
        self.font = font
        self.fill = fill
        self.border = border
        self.alignment = alignment
        self.data_type = data_type


class _StyledMergedCell(MergedCell):
    """Lightweight MergedCell preserving isinstance(..., MergedCell) and styled borders."""

    __slots__ = ("_coord", "_fmt", "_font", "_fill", "_border", "_alignment")

    def __init__(self, coordinate, number_format, font, fill, border, alignment):
        self._coord = coordinate
        self._fmt = number_format
        self._font = font
        self._fill = fill
        self._border = border
        self._alignment = alignment

    @property
    def value(self):
        return None

    @property
    def coordinate(self):
        return self._coord

    @property
    def number_format(self):
        return self._fmt

    @property
    def font(self):
        return self._font

    @property
    def fill(self):
        return self._fill

    @property
    def border(self):
        return self._border

    @property
    def alignment(self):
        return self._alignment

    @property
    def data_type(self):
        return "n"


class _StyledWorksheet:
    def __init__(self, workbook: _StyledWorkbook, title: str, data: dict[str, Any] | None = None):
        self._workbook = workbook
        self.title = title
        self._loaded = False
        self._cells: dict[tuple[int, int], tuple[Any, int, str]] = {}
        self._anchor_borders: dict[tuple[int, int], Border] = {}
        self._merged_children: set[tuple[int, int]] = set()
        self._merged_cells = _MergedCellCollection([])
        self._row_dimensions: dict[int, _RowDim] = defaultdict(_RowDim)
        self._column_dimensions: dict[str, _ColDim] = defaultdict(_ColDim)
        self._max_row = 1
        self._max_column = 1
        if data is not None:
            self._populate(data)

    @property
    def parent(self) -> _StyledWorkbook:
        return self._workbook

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            data = self._workbook._fetch_sheet(self.title)
            self._populate(data)

    def _populate(self, data: dict[str, Any]) -> None:
        wb = self._workbook
        self._max_row = int(data["max_row"])
        self._max_column = int(data["max_column"])

        for row_num, hidden, height in data["rows"]:
            self._row_dimensions[int(row_num)] = _RowDim(bool(hidden), height)
        for min_col, width, *visibility in data["cols"]:
            max_col, hidden = visibility or (min_col, False)
            self._column_dimensions[get_column_letter(min_col)] = _ColDim(width, min_col, max_col, hidden)

        raw_cells: dict[tuple[int, int], tuple[Any, int, str]] = {}
        for row, col, style_opt, kind_code, raw_val in data["cells"]:
            sid = 0 if style_opt is None else int(style_opt)
            if sid >= len(wb._cell_styles):
                sid = 0
            if kind_code == 0:
                val, dt = None, "n"
            elif kind_code == 1:
                val, dt = raw_val, "n"
                if wb._date_formats[sid]:
                    val = from_excel(val, epoch=wb.epoch, timedelta=wb._duration_formats[sid])
                    dt = "d"
            elif kind_code == 2:
                val, dt = raw_val, "s"
            elif kind_code == 3:
                val, dt = raw_val, "b"
            elif kind_code == 4:
                val, dt = raw_val, "e"
            elif kind_code == 5:
                val, dt = from_ISO8601(raw_val), "d"
            elif kind_code == 6:
                val = _cast_number(raw_val)
                dt = "n"
                if type(val) in (int, float) and wb._date_formats[sid]:
                    val = from_excel(val, epoch=wb.epoch, timedelta=wb._duration_formats[sid])
                    dt = "d"
            else:
                val, dt = raw_val, "n"
            raw_cells[(int(row), int(col))] = (val, sid, dt)

        ranges: list[CellRange] = []
        for ref in data["merges"]:
            cr = CellRange(ref)
            ranges.append(cr)
            anchor = (cr.min_row, cr.min_col)
            end = (cr.max_row, cr.max_col)
            end_item = raw_cells.get(end)
            if end_item is not None:
                start_item = raw_cells.get(anchor)
                start_sid = start_item[1] if start_item is not None else 0
                start_border = self._anchor_borders.get(anchor) or wb._borders[wb._cell_styles[start_sid].borderId]
                end_border = wb._borders[wb._cell_styles[end_item[1]].borderId]
                self._anchor_borders[anchor] = start_border + Border(
                    right=end_border.right, bottom=end_border.bottom,
                )
            for r in range(cr.min_row, cr.max_row + 1):
                for c in range(cr.min_col, cr.max_col + 1):
                    if (r, c) != anchor:
                        self._merged_children.add((r, c))
                        if (r, c) in raw_cells:
                            _, child_sid, _ = raw_cells[(r, c)]
                            raw_cells[(r, c)] = (None, child_sid, "n")

        self._cells = raw_cells
        self._merged_cells = _MergedCellCollection(ranges)
        self._loaded = True

    @property
    def max_row(self) -> int:
        self._ensure_loaded()
        return self._max_row

    @property
    def max_column(self) -> int:
        self._ensure_loaded()
        return self._max_column

    @property
    def merged_cells(self) -> _MergedCellCollection:
        self._ensure_loaded()
        return self._merged_cells

    @property
    def row_dimensions(self) -> dict[int, _RowDim]:
        self._ensure_loaded()
        return self._row_dimensions

    @property
    def column_dimensions(self) -> dict[str, _ColDim]:
        self._ensure_loaded()
        return self._column_dimensions

    def cell(self, row: int, column: int) -> _StyledCell | _StyledMergedCell:
        self._ensure_loaded()
        if row < 1 or column < 1:
            raise ValueError("Row or column values must be at least 1")
        wb = self._workbook
        key = (row, column)
        coordinate = f"{get_column_letter(column)}{row}"
        item = self._cells.get(key)
        if item is None:
            val, sid, dt = None, 0, "n"
        else:
            val, sid, dt = item
        style = wb._cell_styles[sid]
        fmt = wb._formats[sid]
        font = wb._fonts[style.fontId]
        fill = wb._fills[style.fillId]
        border = self._anchor_borders.get(key) or wb._borders[style.borderId]
        alignment = wb._alignments[style.alignmentId]
        if key in self._merged_children:
            return _StyledMergedCell(coordinate, fmt, font, fill, border, alignment)
        return _StyledCell(val, coordinate, fmt, font, fill, border, alignment, dt)

    def __getitem__(self, coordinate: str) -> _StyledCell | _StyledMergedCell:
        row, col = coordinate_to_tuple(coordinate)
        return self.cell(row, col)

    def iter_rows(self, min_row=1, max_row=None, min_col=1, max_col=None, values_only=False):
        self._ensure_loaded()
        end_row = self._max_row if max_row is None else max_row
        end_col = self._max_column if max_col is None else max_col
        for row in range(min_row, end_row + 1):
            cells = tuple(self.cell(row, col) for col in range(min_col, end_col + 1))
            yield tuple(c.value for c in cells) if values_only else cells


class _StyledWorkbook:
    def __init__(self, path: Path, binary: Path, initial_response: dict[str, Any]):
        self._path = path
        self._binary = binary
        self.epoch = CALENDAR_MAC_1904 if initial_response["epoch1904"] else CALENDAR_WINDOWS_1900

        # Load only styles.xml and theme1.xml via openpyxl so every Font/Fill/Border/Alignment/Theme object is exact.
        reader = ExcelReader(path, read_only=True, data_only=True, keep_links=False)
        try:
            reader.read_manifest()
            reader.read_workbook()
            apply_stylesheet(reader.archive, reader.wb)
            reader.read_theme()
            wb = reader.wb
            self.loaded_theme = wb.loaded_theme
            self._cell_styles = wb._cell_styles
            self._fonts = wb._fonts
            self._fills = wb._fills
            self._borders = wb._borders
            self._alignments = wb._alignments
            self._formats = [
                BUILTIN_FORMATS.get(style.numFmtId, "General")
                if style.numFmtId < BUILTIN_FORMATS_MAX_SIZE
                else wb._number_formats[style.numFmtId - BUILTIN_FORMATS_MAX_SIZE]
                for style in wb._cell_styles
            ]
            self._date_formats = [is_date_format(fmt) for fmt in self._formats]
            self._duration_formats = [is_timedelta_format(fmt) for fmt in self._formats]
        finally:
            reader.archive.close()

        self.sheetnames: list[str] = list(initial_response["sheetnames"])
        prefetched = {item["name"]: item for item in initial_response["sheets"]}
        self._sheet_map: dict[str, _StyledWorksheet] = {
            name: _StyledWorksheet(self, name, prefetched.get(name))
            for name in self.sheetnames
        }
        self.worksheets: list[_StyledWorksheet] = [self._sheet_map[name] for name in self.sheetnames]

    def _fetch_sheet(self, name: str) -> dict[str, Any]:
        response = native_call(self._binary, "read_styled", self._path, selected=[name], payload={})
        for item in response["sheets"]:
            if item["name"] == name:
                return item
        raise KeyError(f"Worksheet {name} does not exist.")

    @property
    def active(self) -> _StyledWorksheet:
        return self.worksheets[0]

    def __getitem__(self, name: str) -> _StyledWorksheet:
        if name not in self._sheet_map:
            raise KeyError(f"Worksheet {name} does not exist.")
        return self._sheet_map[name]

    def close(self) -> None:
        pass


def load_styled_workbook(
    path: Path | str,
    *,
    selected: tuple[str, ...] = (),
    prefixes: tuple[str, ...] = (),
    eager_limit: int = 8,
) -> _StyledWorkbook | None:
    mode = backend_mode()
    if mode == "python":
        return None
    binary = native_binary()
    if binary is None:
        if mode == "rust":
            raise RuntimeError("未安装 Rust Excel 后端，请运行 native/price-xlsx/build.py")
        return None
    source = Path(path).expanduser().resolve()
    try:
        response = native_call(
            binary,
            "read_styled",
            source,
            selected=list(selected),
            payload={"prefixes": list(prefixes), "eager_limit": eager_limit},
        )
        return _StyledWorkbook(source, binary, response)
    except Exception as exc:
        if mode == "rust":
            raise
        fallback_warning(exc)
        return None
