"""Read cached values from a few XLSX columns, preserving sheet order and Excel row numbers."""
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel, from_ISO8601

from .native_compute import optional_kernel
from .native_excel import backend_mode, call


def _decode(value, epoch):
    if isinstance(value, dict):
        if "excel_date" in value:
            return from_excel(value["excel_date"], epoch=epoch)
        if "duration" in value:
            return from_excel(value["duration"], timedelta=True)
        if "iso_date" in value:
            return from_ISO8601(value["iso_date"])
        return value["error"]
    if isinstance(value, list):
        raise ValueError("无效的单元格值")
    return value


def read_columns(path, columns, *, sheet=None, contains=None, max_row=None, mode=None):
    """Return (epoch, {title: {one_based_row: tuple(values)}}), omitting empty rows."""
    # Preserve FileNotFoundError for consumers that fall back to website data.
    Path(path).stat()
    columns = tuple(columns)
    if (not columns or columns != tuple(sorted(set(columns))) or columns[0] < 1 or columns[-1] > 16384
            or (max_row is not None and not 1 <= max_row <= 1048576)):
        raise ValueError("无效的 Excel 行列范围")

    def matches(name):
        return (sheet is None or name == sheet) and (contains is None or contains in "".join(name.split()))

    def run(binary):
        payload = dict(columns=columns, sheet=sheet, contains=contains, max_row=max_row)
        response = call(binary, "read_columns", path, payload=payload)
        if type(response["epoch1904"]) is not bool or not isinstance(response["sheets"], list):
            raise ValueError("无效的工作簿列数据")
        epoch = CALENDAR_MAC_1904 if response["epoch1904"] else CALENDAR_WINDOWS_1900
        sheets = {}
        for name, records in response["sheets"]:
            if not isinstance(name, str) or not matches(name) or name in sheets or not isinstance(records, list):
                raise ValueError("无效的工作表")
            rows = sheets[name] = {}
            previous = 0
            for number, values in records:
                if (type(number) is not int or not previous < number <= (max_row or 1048576)
                        or not isinstance(values, list) or len(values) != len(columns)):
                    raise ValueError("无效的工作表行")
                rows[number] = tuple(_decode(value, epoch) for value in values)
                previous = number
        return epoch, sheets

    result = optional_kernel(mode or backend_mode(), "Excel 选列读取", run)
    if result is not None:
        return result
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = {}
        for ws in book.worksheets:
            if not matches(ws.title):
                continue
            rows = sheets[ws.title] = {}
            source = ws.iter_rows(min_col=columns[0], max_col=columns[-1], max_row=max_row, values_only=True)
            for number, row in enumerate(source, 1):
                values = tuple(row[col - columns[0]] for col in columns)
                if any(value is not None for value in values):
                    rows[number] = values
        return book.epoch, sheets
    finally:
        book.close()
