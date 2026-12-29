"""Read requested cell values and formats with one scan per worksheet."""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from openpyxl.utils.cell import coordinate_to_tuple


def read_cell_snapshots(
    workbook, requests: Iterable[tuple[str, str]],
) -> dict[tuple[str, str], tuple[Any, str | None]]:
    grouped = defaultdict(lambda: defaultdict(dict))
    result = {}
    for sheet_name, coordinate in requests:
        row, column = coordinate_to_tuple(coordinate)
        grouped[sheet_name][row][column] = coordinate
        result[(sheet_name, coordinate)] = (None, None)
    for sheet_name, requested_rows in grouped.items():
        columns = [column for row in requested_rows.values() for column in row]
        first_column, last_column = min(columns), max(columns)
        rows = workbook[sheet_name].iter_rows(
            min_row=min(requested_rows), max_row=max(requested_rows),
            min_col=first_column, max_col=last_column,
        )
        for row_number, cells in enumerate(rows, start=min(requested_rows)):
            for column, coordinate in requested_rows.get(row_number, {}).items():
                cell = cells[column - first_column]
                result[(sheet_name, coordinate)] = (cell.value, cell.number_format)
    return result


def read_cell_style_snapshots(
    workbook, requests: Iterable[tuple[str, str]],
) -> dict[tuple[str, str], tuple[Any, str | None, int]]:
    from openpyxl.styles.cell_style import StyleArray

    grouped = defaultdict(lambda: defaultdict(dict))
    result: dict[tuple[str, str], tuple[Any, str | None, int]] = {}
    for sheet_name, coordinate in requests:
        row, column = coordinate_to_tuple(coordinate)
        grouped[sheet_name][row][column] = coordinate
        result[(sheet_name, coordinate)] = (None, None, 0)
    styles = getattr(workbook, "_cell_styles", None)
    for sheet_name, requested_rows in grouped.items():
        columns = [column for row in requested_rows.values() for column in row]
        first_column, last_column = min(columns), max(columns)
        rows = workbook[sheet_name].iter_rows(
            min_row=min(requested_rows), max_row=max(requested_rows),
            min_col=first_column, max_col=last_column,
        )
        for row_number, cells in enumerate(rows, start=min(requested_rows)):
            for column, coordinate in requested_rows.get(row_number, {}).items():
                cell = cells[column - first_column]
                raw_style_id = getattr(cell, "_style_id", None)
                if raw_style_id is not None and styles is not None:
                    style_id = styles.add(styles[raw_style_id])
                elif hasattr(cell, "style_id"):
                    style_id = cell.style_id
                elif styles is not None:
                    style_id = styles.add(StyleArray())
                else:
                    style_id = 0
                result[(sheet_name, coordinate)] = (cell.value, cell.number_format, int(style_id))
    return result


def load_snapshot_workbook(path, requests, *, data_only=False):
    """Open just the requested rows for independent post-save checks.

    Rust filters worksheet XML. openpyxl still decodes actual saved values,
    cached results, shared formulas, formats and the workbook date epoch.
    """
    from io import BytesIO
    from openpyxl import load_workbook
    from openpyxl.reader.excel import ExcelReader
    from openpyxl.styles.stylesheet import apply_stylesheet
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet
    from toolbox_shared.native_compute import optional_kernel
    from toolbox_shared.native_excel import backend_mode, call

    mode = backend_mode()

    def run(binary):
        wanted = defaultdict(set)
        for title, coordinate in requests:
            wanted[title].add(coordinate_to_tuple(coordinate)[0])
        if not wanted:
            return None
        reader = ExcelReader(path, read_only=True, data_only=data_only, keep_links=False)
        try:
            reader.read_manifest()
            reader.read_workbook()
            parts = {sheet.name: rel.target for sheet, rel in reader.parser.find_sheets()
                     if sheet.name in wanted and "chartsheet" not in rel.Type}
            if wanted.keys() != parts.keys():
                raise KeyError("回读工作表不存在")
            if mode == "auto" and sum(reader.archive.getinfo(p).file_size for p in parts.values()) < 96 * 1024:
                return None
            payload = [dict(part=part, rows=sorted(wanted[title])) for title, part in parts.items()]
            response = call(binary, "snapshot_rows", path, payload=payload)
            sources = {}
            for expected, (part, xml) in zip(parts.values(), response["sheets"], strict=True):
                if part != expected or not isinstance(xml, str) or not xml:
                    raise ValueError("无效的回读工作表")
                sources[part] = xml.encode("utf-8")

            class SnapshotSheet(ReadOnlyWorksheet):
                def _get_source(self):
                    return BytesIO(sources[self._worksheet_path])

            reader.read_strings()
            book = reader.wb
            apply_stylesheet(reader.archive, book)
            for title, part in parts.items():
                book._sheets.append(SnapshotSheet(book, title, part, reader.shared_strings))
            return book
        finally:
            reader.archive.close()

    return optional_kernel(mode, "保存后回读", run) or load_workbook(path, read_only=True, data_only=data_only)
