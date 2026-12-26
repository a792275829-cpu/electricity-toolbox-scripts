"""Atomic export of rectangular reports with General cells and auto-sized columns."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.compat.strings import safe_string
from openpyxl.utils.cell import get_column_letter
from openpyxl.worksheet._reader import _cast_number

from .native_compute import optional_kernel
from .native_excel import call


def _layout(tables, min_width, freeze):
    book = Workbook()
    book.remove(book.active)
    for name, rows in tables:
        sheet = book.create_sheet(name)
        if not rows:
            continue
        widths = [0] * len(rows[0])
        for row in rows:
            if len(row) != len(widths):
                raise ValueError("报表列数不一致")
            for i, value in enumerate(row):
                if value is not None:
                    length = len(str(value))
                    if length > widths[i]:
                        widths[i] = length
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = min(max(width + 2, min_width), 80)
        sheet.freeze_panes = freeze
    return book


def _native(binary, book, tables, output):
    template = output.parent / "template.xlsx"
    sheets = []
    for index, (sheet, (_, rows)) in enumerate(zip(book, tables, strict=True)):
        columns = len(rows[0]) if rows else 0
        if rows:
            # Set the dimension without allocating a full grid of Cell objects.
            sheet.cell(1, 1)
            sheet.cell(len(rows), columns)
        source = output.parent / f"{index}.jsonl"
        with source.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        sheets.append(dict(source=str(source), rows=len(rows), columns=columns))
    book.save(template)
    response = call(binary, "write_report", output, payload=dict(template=str(template), sheets=sheets))
    if (not isinstance(response, dict) or response.get("written") is not True
            or response.get("rows") != [len(rows) for _, rows in tables]):
        raise ValueError("Rust 报表写入行数不一致")


def _saved_value(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        text = safe_string(value)
        return _cast_number(text) if text else None
    if isinstance(value, str):
        return value[:32767] or None
    return value


def _verify(path, tables):
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        if book.sheetnames != [name for name, _ in tables]:
            raise ValueError("报表工作表顺序不一致")
        for sheet, (_, rows) in zip(book, tables, strict=True):
            shape = (len(rows), len(rows[0])) if rows else (1, 1)
            if (sheet.max_row, sheet.max_column) != shape:
                raise ValueError(f"{sheet.title} 报表范围回读不一致")
            if rows:
                saved = sheet.iter_rows(max_row=min(2, len(rows)))
                for actual, expected in zip(saved, rows[:2], strict=True):
                    for cell, value in zip(actual, expected, strict=True):
                        if cell.value != _saved_value(value) or cell.number_format not in (None, "General"):
                            raise ValueError(f"{sheet.title} 表头或首行回读不一致")
    finally:
        book.close()


def save_report(path, tables, *, mode, min_width=0, freeze=None):
    """Write ordered (title, rows) pairs. Empty sheets have no header or panes."""
    path = Path(path)
    if mode == "auto" and sum(len(rows) * len(rows[0]) for _, rows in tables if rows) < 2048:
        mode = "python"
    with TemporaryDirectory(dir=path.parent, prefix=".report-") as folder:
        output = Path(folder) / "report.xlsx"

        def run(binary):
            book = _layout(tables, min_width, freeze)
            try:
                _native(binary, book, tables, output)
                _verify(output, tables)
                return True
            except BadZipFile as exc:
                raise ValueError("Rust 报表文件损坏") from exc
            finally:
                book.close()

        if not optional_kernel(mode, "明细报表导出", run):
            book = _layout(tables, min_width, freeze)
            try:
                for sheet, (_, rows) in zip(book, tables, strict=True):
                    for row in rows:
                        sheet.append(row)
                book.save(output)
            finally:
                book.close()
            _verify(output, tables)
        output.replace(path)
