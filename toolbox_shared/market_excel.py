"""Rust-backed sparse inspection and XML patching adapter for market-table workbooks."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import re
import subprocess
from typing import Any

from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import (
    CALENDAR_MAC_1904,
    CALENDAR_WINDOWS_1900,
    from_excel,
    to_excel,
)

from toolbox_shared.native_excel import backend_mode, call, fallback_warning, native_binary

NATIVE_MIN_BYTES = 96 * 1024
_FORMULA_DATE_RE = re.compile(r"^=\$?A\$?(\d+)\s*([+-])\s*(\d+)$", re.IGNORECASE)
_MONTH_SEPARATOR_RE = re.compile(r"\d+月|合计|汇总|小计")


class NativeMarketFallback(Exception):
    """Signal that an edge case should fall back to openpyxl in auto mode."""


def should_use_native_market(path: Path) -> tuple[str, Path | None]:
    mode = backend_mode()
    if mode == "python":
        return mode, None
    binary = native_binary()
    if mode == "rust":
        if binary is None:
            raise RuntimeError("未安装 Rust Excel 后端，请运行 native/price-xlsx/build.py")
        return mode, binary
    if binary is None:
        return mode, None
    try:
        if path.stat().st_size < NATIVE_MIN_BYTES:
            return mode, None
    except OSError:
        return mode, None
    return mode, binary


def _parse_text_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y年%m月%d日"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


class NativeMarketSheet:
    def __init__(self, workbook: NativeMarketWorkbook, title: str, data: dict[str, Any]):
        self.workbook = workbook
        self.title = title
        self.part: str = data["part"]
        self.max_row: int = int(data["max_row"])
        self.max_col: int = int(data["max_col"])
        self.max_non_empty_row: int = int(data["max_non_empty_row"])
        self.merges: list[tuple[int, int, int, int]] = [tuple(r) for r in data["merges"]]
        self.formula_ranges: list[tuple[int, int, int, int]] = [
            tuple(r) for r in data["formula_ranges"]
        ]
        # Keep rows lazy so opening a 40k-cell sheet doesn't unpack untouched rows.
        self._raw_rows: dict[int, list[list[Any]]] = {
            int(row_str): row_cells for row_str, row_cells in data["rows"].items()
        }
        self._unpacked_rows: set[int] = set()
        # Map (row, col) -> [style_id, kind, raw_value] for unpacked/mutated rows.
        self.cells: dict[tuple[int, int], list[Any]] = {}
        self.pending_extend: dict[str, Any] | None = None
        self.pending_writes: dict[tuple[int, int], dict[str, Any]] = {}

    def _ensure_row(self, row: int) -> None:
        if row in self._unpacked_rows:
            return
        self._unpacked_rows.add(row)
        raw = self._raw_rows.pop(row, None)
        if raw is not None:
            cells = self.cells
            for col_num, style_id, kind, val in raw:
                cells[(row, int(col_num))] = [int(style_id), str(kind), val]

    def _col_a_entry(self, row: int) -> list[Any] | None:
        if row in self._unpacked_rows:
            return self.cells.get((row, 1))
        raw = self._raw_rows.get(row)
        if not raw:
            return None
        first = raw[0]
        if first[0] == 1:
            return [int(first[1]), str(first[2]), first[3]]
        for item in raw:
            if item[0] == 1:
                return [int(item[1]), str(item[2]), item[3]]
        return None

    def cell_style(self, row: int, col: int) -> int:
        self._ensure_row(row)
        entry = self.cells.get((row, col))
        return int(entry[0]) if entry is not None else 0

    def cell_is_non_empty(self, row: int, col: int) -> bool:
        self._ensure_row(row)
        entry = self.cells.get((row, col))
        if entry is None:
            return False
        _, kind, val = entry
        if kind == "empty":
            return False
        return val not in (None, "")

    def cell_holds_formula(self, row: int, col: int) -> bool:
        self._ensure_row(row)
        entry = self.cells.get((row, col))
        if entry is not None:
            _, kind, val = entry
            if kind == "f":
                return True
            if kind == "s" and isinstance(val, str) and val.startswith("="):
                return True
        for min_col, min_row, max_col, max_row in self.formula_ranges:
            if min_row <= row <= max_row and min_col <= col <= max_col:
                return True
        return False

    def _resolve_col_a_date(self, entry: list[Any], resolved_dates: dict[int, date]) -> date | None:
        style_id, kind, val = entry
        if kind == "n" and isinstance(val, (int, float)) and self.workbook.is_date_style(style_id):
            converted = from_excel(val, epoch=self.workbook.epoch)
            if isinstance(converted, datetime):
                return converted.date()
            if isinstance(converted, date):
                return converted
            return None
        if kind in ("s", "d"):
            return _parse_text_date(val)
        if kind == "f" and isinstance(val, str):
            match = _FORMULA_DATE_RE.match(val.strip())
            if match:
                ref_row = int(match.group(1))
                delta = int(match.group(3))
                if match.group(2) == "-":
                    delta = -delta
                ref_date = resolved_dates.get(ref_row)
                if ref_date is not None:
                    return ref_date + timedelta(days=delta)
        return None

    def find_date_row(
        self,
        target: date,
        *,
        extend: bool = False,
        expected_cells: dict[tuple[str, str], tuple[Any, str]] | None = None,
        logger=None,
    ) -> int:
        resolved_dates: dict[int, date] = {}
        all_rows = sorted(set(self._raw_rows) | self._unpacked_rows)
        col_a_entries: list[tuple[int, list[Any]]] = []
        for row in all_rows:
            entry = self._col_a_entry(row)
            if entry is not None:
                col_a_entries.append((row, entry))
                parsed = self._resolve_col_a_date(entry, resolved_dates)
                if parsed is not None:
                    resolved_dates[row] = parsed

        matches = [row for row, day in resolved_dates.items() if day == target]
        if len(matches) > 1:
            raise RuntimeError(f"{self.title} 日期重复：{target.isoformat()}")
        if matches:
            return matches[0]

        if extend and resolved_dates:
            last_row = max(resolved_dates)
            last_date = resolved_dates[last_row]
            year_match = re.match(r"^(\d{4})年", self.title)
            if year_match and target.year != int(year_match[1]):
                raise RuntimeError(
                    f"{self.title} 不支持写入 {target.year} 年，请选择对应年度模板。"
                )
            if target > max(resolved_dates.values()) and last_date == max(resolved_dates.values()):
                if target.month != last_date.month and any(
                    entry[1] == "s"
                    and isinstance(entry[2], str)
                    and _MONTH_SEPARATOR_RE.search(entry[2])
                    for _, entry in col_a_entries
                ):
                    raise RuntimeError(
                        f"{self.title} 跨月接续涉及月份汇总，请先补齐对应月份模板。"
                    )
                if self.max_non_empty_row > last_row:
                    raise RuntimeError(
                        f"{self.title} 表尾存在汇总或其他内容，请先补齐日期模板，未执行写入。"
                    )
                final_row = last_row + (target - last_date).days
                if final_row > 1_048_576:
                    raise RuntimeError(f"{self.title} 接续日期将超出 Excel 行数限制。")
                if any(
                    min_row <= final_row and max_row > last_row
                    for _, min_row, _, max_row in self.merges
                ):
                    raise RuntimeError(
                        f"{self.title} 接续区域存在合并单元格，请先补齐日期模板。"
                    )

                self._ensure_row(last_row)
                template_styles = [
                    (col, int(entry[0]))
                    for (r, col), entry in self.cells.items()
                    if r == last_row and int(entry[0]) > 0
                ]
                last_a_style = self.cell_style(last_row, 1)
                if self.workbook.is_date_style(last_a_style):
                    date_style = last_a_style
                else:
                    date_style = self.workbook.allocate_style(
                        base_style=last_a_style,
                        num_fmt_id=None,
                        custom_format_code="yyyy-mm-dd h:mm:ss",
                    )

                if self.pending_extend is None:
                    self.pending_extend = {
                        "template_row": last_row,
                        "template_styles": [[c, s] for c, s in template_styles],
                        "rows": [],
                    }

                for row in range(last_row + 1, final_row + 1):
                    self._ensure_row(row)
                    for col, sid in template_styles:
                        self.cells[(row, col)] = [sid, "empty", None]
                    day = last_date + timedelta(days=row - last_row)
                    dt_val = datetime.combine(day, datetime.min.time())
                    serial = float(to_excel(dt_val, self.workbook.epoch))
                    self.cells[(row, 1)] = [date_style, "n", serial]
                    self.pending_extend["rows"].append(
                        {"row": row, "date_serial": serial, "date_style": date_style}
                    )
                    if expected_cells is not None:
                        expected_cells[(self.title, f"A{row}")] = (
                            dt_val,
                            self.workbook.format_for(date_style),
                        )
                self.max_row = max(self.max_row, final_row)
                self.max_non_empty_row = max(self.max_non_empty_row, final_row)
                if logger is not None:
                    logger(
                        f"{self.title}：接续 {last_date + timedelta(days=1)} 至 {target} 的日期行。"
                    )
                return final_row

        raise RuntimeError(f"{self.title} 未找到日期行：{target.isoformat()}")

    def resolve_numeric_style(self, style_row: int | None, target_row: int, col: int) -> int:
        target_sid = self.cell_style(target_row, col)
        if style_row is None:
            return target_sid
        source_sid = self.cell_style(style_row, col)
        if not self.workbook.is_date_style(source_sid):
            return source_sid
        # Source has a date format: keep source font/fill/border/alignment/protection,
        # but preserve target's non-date number format (or General).
        if not self.workbook.is_date_style(target_sid):
            target_num_fmt_id = self.workbook.num_fmt_id_for(target_sid)
        else:
            target_num_fmt_id = 0
        return self.workbook.allocate_style(
            base_style=source_sid,
            num_fmt_id=target_num_fmt_id,
            custom_format_code=None,
        )

    def write_numeric(
        self,
        row: int,
        col: int,
        value: int | float,
        style_id: int,
        expected_cells: dict[tuple[str, str], tuple[Any, str]],
    ) -> None:
        self._ensure_row(row)
        self.cells[(row, col)] = [style_id, "n", value]
        self.max_row = max(self.max_row, row)
        self.max_col = max(self.max_col, col)
        self.max_non_empty_row = max(self.max_non_empty_row, row)
        self.pending_writes[(row, col)] = {
            "row": row,
            "col": col,
            "kind": "n",
            "value": value,
            "style": style_id,
        }
        coord = f"{get_column_letter(col)}{row}"
        expected_cells[(self.title, coord)] = (value, self.workbook.format_for(style_id))

    def copy_cell_from(
        self,
        source_sheet: NativeMarketSheet,
        source_row: int,
        target_row: int,
        col: int,
        expected_cells: dict[tuple[str, str], tuple[Any, str]],
    ) -> None:
        source_sheet._ensure_row(source_row)
        self._ensure_row(target_row)
        entry = source_sheet.cells.get((source_row, col))
        if entry is None:
            src_sid, src_kind, src_val = 0, "empty", None
        else:
            src_sid, src_kind, src_val = int(entry[0]), str(entry[1]), entry[2]

        coord = f"{get_column_letter(col)}{target_row}"
        fmt = self.workbook.format_for(src_sid)

        if src_kind == "empty" or src_val is None:
            self.cells[(target_row, col)] = [src_sid, "empty", None]
            self.pending_writes[(target_row, col)] = {
                "row": target_row,
                "col": col,
                "kind": "null",
                "value": None,
                "style": src_sid,
            }
            expected_cells[(self.title, coord)] = (None, fmt)
        elif src_kind == "n":
            self.cells[(target_row, col)] = [src_sid, "n", src_val]
            self.max_non_empty_row = max(self.max_non_empty_row, target_row)
            self.pending_writes[(target_row, col)] = {
                "row": target_row,
                "col": col,
                "kind": "n",
                "value": src_val,
                "style": src_sid,
            }
            expected_val = (
                from_excel(src_val, epoch=self.workbook.epoch)
                if self.workbook.is_date_style(src_sid)
                else src_val
            )
            expected_cells[(self.title, coord)] = (expected_val, fmt)
        elif src_kind in ("s", "b", "f"):
            self.cells[(target_row, col)] = [src_sid, src_kind, src_val]
            if src_val not in (None, ""):
                self.max_non_empty_row = max(self.max_non_empty_row, target_row)
            self.pending_writes[(target_row, col)] = {
                "row": target_row,
                "col": col,
                "kind": src_kind,
                "value": src_val,
                "style": src_sid,
            }
            expected_cells[(self.title, coord)] = (src_val, fmt)
        else:
            raise NativeMarketFallback(f"不支持的源单元格类型：{src_kind}")

        self.max_row = max(self.max_row, target_row)
        self.max_col = max(self.max_col, col)

    def to_patch_spec(self) -> dict[str, Any] | None:
        if self.pending_extend is None and not self.pending_writes:
            return None
        spec: dict[str, Any] = {
            "part": self.part,
            "writes": list(self.pending_writes.values()),
        }
        if self.pending_extend is not None:
            spec["extend"] = self.pending_extend
        return spec


class NativeMarketWorkbook:
    def __init__(self, path: Path, binary: Path, initial_sheets: tuple[str, ...] = ()):
        self.path = path
        self.binary = binary
        response = call(binary, "inspect_market", path, payload={"sheets": list(initial_sheets)})
        self.epoch = CALENDAR_MAC_1904 if response["epoch1904"] else CALENDAR_WINDOWS_1900
        self.sheetnames: list[str] = list(response["sheetnames"])
        self._format_ids: list[int] = [int(x) for x in response["format_ids"]]
        self._custom_formats: dict[str, str] = dict(response["custom_formats"])
        self._formats: list[str] = [
            self._custom_formats.get(str(fid), BUILTIN_FORMATS.get(fid, "General"))
            for fid in self._format_ids
        ]
        self._date_flags: list[bool] = [bool(is_date_format(fmt)) for fmt in self._formats]
        self._new_styles: list[dict[str, Any]] = []
        self._new_style_cache: dict[tuple[int, int | None, str | None], int] = {}
        self._sheets: dict[str, NativeMarketSheet] = {
            name: NativeMarketSheet(self, name, data)
            for name, data in response["sheets"].items()
        }

    def is_date_style(self, style_id: int) -> bool:
        if 0 <= style_id < len(self._date_flags):
            return self._date_flags[style_id]
        return False

    def format_for(self, style_id: int) -> str:
        if 0 <= style_id < len(self._formats):
            return self._formats[style_id]
        return "General"

    def num_fmt_id_for(self, style_id: int) -> int:
        if 0 <= style_id < len(self._format_ids):
            return self._format_ids[style_id]
        return 0

    def allocate_style(
        self,
        *,
        base_style: int,
        num_fmt_id: int | None,
        custom_format_code: str | None,
    ) -> int:
        key = (base_style, num_fmt_id, custom_format_code)
        cached = self._new_style_cache.get(key)
        if cached is not None:
            return cached
        new_sid = len(self._formats)
        self._new_styles.append(
            {
                "base_style": base_style,
                "num_fmt_id": num_fmt_id,
                "custom_format_code": custom_format_code,
            }
        )
        if custom_format_code is not None:
            fmt = custom_format_code
            fid = -1
        else:
            fid = 0 if num_fmt_id is None else int(num_fmt_id)
            fmt = self._custom_formats.get(str(fid), BUILTIN_FORMATS.get(fid, "General"))
        self._format_ids.append(fid)
        self._formats.append(fmt)
        self._date_flags.append(bool(is_date_format(fmt)))
        self._new_style_cache[key] = new_sid
        return new_sid

    def get_sheet(self, name: str) -> NativeMarketSheet:
        if name not in self.sheetnames:
            raise RuntimeError(f"Excel 中未找到工作表：{name}")
        sheet = self._sheets.get(name)
        if sheet is None:
            response = call(self.binary, "inspect_market", self.path, payload={"sheets": [name]})
            sheet = NativeMarketSheet(self, name, response["sheets"][name])
            self._sheets[name] = sheet
        return sheet

    def save_patched(self, output_path: Path) -> None:
        sheet_specs = [
            spec
            for sheet in self._sheets.values()
            if (spec := sheet.to_patch_spec()) is not None
        ]
        if not sheet_specs:
            return
        response = call(
            self.binary,
            "patch_market",
            self.path,
            payload={
                "output": str(output_path),
                "new_styles": self._new_styles,
                "sheets": sheet_specs,
            },
        )
        if response.get("written") is not True:
            raise RuntimeError("Rust 市场表补丁写入未确认")


def open_native_market_workbook(
    path: Path,
    initial_sheets: tuple[str, ...] = (),
) -> tuple[str, NativeMarketWorkbook | None]:
    mode, binary = should_use_native_market(path)
    if binary is None:
        return mode, None
    try:
        return mode, NativeMarketWorkbook(path, binary, initial_sheets=initial_sheets)
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as exc:
        if mode == "rust":
            raise
        fallback_warning(exc)
        return mode, None
