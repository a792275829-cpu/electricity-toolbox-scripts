"""Formula-mode rows for update planning. Independent readback stays with openpyxl."""
from dataclasses import dataclass
from xml.etree import ElementTree

from openpyxl import load_workbook
from openpyxl.cell.read_only import EMPTY_CELL, ReadOnlyCell
from openpyxl.utils.datetime import from_excel
from openpyxl.worksheet._reader import WorkSheetParser, _cast_number
from openpyxl.xml.constants import SHEET_MAIN_NS

from .native_compute import optional_kernel
from .native_excel import backend_mode, call


@dataclass(slots=True)
class _Cell:
    value: object
    number_format: str
    has_style: bool


class _TemplateSheet:
    def __init__(self, sheet, records):
        self.title = sheet.title
        self.max_row = sheet.max_row
        self.max_column = sheet.max_column
        self.rows = {}
        book = sheet.parent
        parser = WorkSheetParser(None, sheet._shared_strings, epoch=book.epoch,
                                 date_formats=book._date_formats, timedelta_formats=book._timedelta_formats)
        formats = [ReadOnlyCell(sheet, 1, 1, None, style_id=i).number_format for i in range(len(book._cell_styles))]
        previous = 0
        for row, cells in records:
            if type(row) is not int or not previous < row <= 1048576 or not isinstance(cells, list):
                raise ValueError("无效的模板行")
            previous = row
            values = self.rows[row] = {}
            last = 0
            items = iter(cells)
            for col, style, kind, raw in zip(items, items, items, items, strict=True):
                if (type(col) is not int or not last < col <= 16384 or not isinstance(raw, str)
                        or type(style) is not int or not 0 <= style < len(formats)):
                    raise ValueError("无效的模板单元格")
                last = col
                if kind == "xml":
                    try:
                        element = ElementTree.fromstring(f'<row xmlns="{SHEET_MAIN_NS}">{raw}</row>')[0]
                    except ElementTree.ParseError as exc:
                        raise ValueError("无法解析模板单元格") from exc
                    parsed = parser.parse_cell(element)
                    if (parsed["row"], parsed["column"], parsed["style_id"]) != (row, col, style):
                        raise ValueError("模板单元格坐标或格式不符")
                    value = parsed["value"]
                elif kind == "blank" or (kind in ("s", "n") and not raw):
                    value = None
                elif kind == "n":
                    value = _cast_number(raw)
                    if style in book._date_formats:
                        try:
                            value = from_excel(value, book.epoch, timedelta=style in book._timedelta_formats)
                        except (ValueError, OverflowError):
                            value = "#VALUE!"
                elif kind == "s":
                    value = sheet._shared_strings[int(raw)]
                elif kind == "text":
                    value = raw
                else:
                    raise ValueError("未知模板单元格类型")
                values[col] = _Cell(value, formats[style], bool(style))
        self.last_row = previous

    def iter_rows(self, min_row=1, max_row=None, min_col=1, *, max_col):
        last = min(max_row or self.max_row or self.last_row, self.last_row)
        columns = range(min_col, max_col + 1)
        for row in range(min_row, last + 1):
            values = self.rows.get(row, {})
            yield tuple(values.get(col, EMPTY_CELL) for col in columns)


class _TemplateWorkbook:
    def __init__(self, book, sheets):
        self.epoch = book.epoch
        self.sheetnames = book.sheetnames
        self._book = book
        self._sheets = sheets

    def __getitem__(self, name):
        if name not in self._sheets:
            return self._book[name]
        return self._sheets[name]

    def close(self):
        self._book.close()


def _use_native(book, parts):
    # Small sheets cost less to stream in-process. Bound the memory used by
    # the XML, JSON response and materialized cells for unusually large files.
    size = sum(book._archive.getinfo(part).file_size for part in parts)
    return 96 * 1024 <= size <= 32 * 1024 * 1024


def load_template(path, names, *, columns=(1, 16384)):
    """Load only named sheets and the inclusive column range needed by the planner."""
    book = load_workbook(path, read_only=True, data_only=False)

    def run(binary):
        sheets = [book[name] for name in names if name in book.sheetnames]
        if not all(hasattr(sheet, "_worksheet_path") for sheet in sheets):
            raise ValueError("模板必须是普通工作表")
        parts = [sheet._worksheet_path for sheet in sheets]
        if mode == "auto" and not _use_native(book, parts):
            return None
        records = call(binary, "read_template", path, selected=parts, payload=columns)["sheets"]
        if not isinstance(records, list) or not all(isinstance(rows, list) for rows in records):
            raise ValueError("无效的模板工作表")
        return _TemplateWorkbook(book, {
            sheet.title: _TemplateSheet(sheet, rows) for sheet, rows in zip(sheets, records, strict=True)
        })

    try:
        mode = backend_mode()
        return optional_kernel(mode, "模板检查", run) or book
    except BaseException:
        book.close()
        raise
