"""Native sheet-data serialization with openpyxl's unchanged style/package XML."""
import os
import warnings
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook
from openpyxl.cell._writer import _set_attributes
from openpyxl.compat.strings import safe_string
from openpyxl.drawing.spreadsheet_drawing import SpreadsheetDrawing
from openpyxl.worksheet._writer import WorksheetWriter
from openpyxl.writer.excel import ExcelWriter

from .native_excel import backend_mode, native_binary, call


class SkeletonWriter(WorksheetWriter):
    def write_rows(self):
        xf = self.xf.send(True)
        with xf.element("sheetData"):
            pass
        self.xf.send(None)


def save_workbook(workbook, path):
    mode = backend_mode()
    binary = native_binary() if mode != "python" else None
    if not isinstance(workbook, Workbook) or mode == "python" or (binary is None and mode == "auto"):
        return workbook.save(path)
    if binary is None:
        raise RuntimeError("未安装 Rust 写表后端")
    prepared = {}
    writers = []
    try:
        if workbook.write_only:
            raise ValueError("Rust 写表不支持 write_only 工作簿")
        for ws in workbook.worksheets:
            if ws._charts or ws._images or ws._tables or ws._pivots or ws.legacy_drawing:
                raise ValueError("复杂工作簿使用原 Python 写入")
            writer = SkeletonWriter(ws)
            writers.append(writer)
            writer.write_top()
            rows = []
            for row_number, cells in writer.rows():
                attrs = {"r": str(row_number)}
                attrs.update(dict(ws.row_dimensions.get(row_number, {})))
                row = []
                for cell in cells:
                    if cell._comment or cell.hyperlink or (cell.value is not None and not isinstance(cell.value, (str,int,float,bool))):
                        raise ValueError("特殊单元格使用 Python 写入")
                    if cell._value is None and not cell.has_style:
                        continue
                    value, cell_attrs = _set_attributes(cell, cell.has_style)
                    if value is not None:
                        value = str(value)[1:] if cell.data_type == "f" else safe_string(value)
                    row.append(dict(attrs=cell_attrs, value=value, kind=cell.data_type))
                rows.append(dict(attrs=attrs, cells=row))
            writer.write_rows()
            writer.write_tail()
            writer.close()
            prepared[id(ws)] = (writer, dict(path=writer.out, rows=rows))
        response = call(binary, "sheet_data", "", payload=[item[1] for item in prepared.values()])
        if response.get("written") is not True:
            raise ValueError("Rust 写表未确认完成")
        class NativeExcelWriter(ExcelWriter):
            def write_worksheet(self, ws):
                ws._drawing = SpreadsheetDrawing()
                writer = prepared[id(ws)][0]
                ws._rels = writer._rels
                self._archive.write(writer.out, ws.path[1:])
                self.manifest.append(ws)
        with ZipFile(path, "w", ZIP_DEFLATED, allowZip64=True) as archive:
            NativeExcelWriter(workbook, archive).write_data()
    except Exception as exc:
        if mode == "rust":
            raise
        warnings.warn(f"Rust 写表不可用，改用 Python: {exc}", RuntimeWarning)
        workbook.save(path)
    finally:
        for writer in writers:
            try:
                writer.close()
            except Exception:
                pass
            if os.path.exists(writer.out):
                writer.cleanup()


def read_table_layout(path, preferred="整合数据"):
    """Read only two rows plus column metadata, never instantiate historical cells."""
    from copy import copy
    from xml.etree.ElementTree import iterparse
    from openpyxl.cell.cell import Cell
    from openpyxl.reader.excel import ExcelReader
    from openpyxl.styles.stylesheet import apply_stylesheet
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet

    class HeaderSheet(ReadOnlyWorksheet):
        def _get_size(self):
            # openpyxl's dimension probe otherwise reads all of sheetData when
            # the optional dimension element is absent. Only two rows are needed.
            pass

    reader = ExcelReader(path, read_only=True, data_only=False, keep_links=False)
    try:
        reader.read_manifest()
        reader.read_strings()
        reader.read_workbook()
        workbook = reader.wb
        apply_stylesheet(reader.archive, workbook)
        sheets = [(descriptor, relation) for descriptor, relation in reader.parser.find_sheets()
                  if "chartsheet" not in relation.Type and relation.target in reader.valid_files]
        descriptor, relation = next((item for item in sheets if item[0].name == preferred), sheets[0])
        sheet = HeaderSheet(workbook, descriptor.name, relation.target, reader.shared_strings)
        widths = {}
        with workbook._archive.open(sheet._worksheet_path) as source:
            for event, element in iterparse(source, events=("start",)):
                tag = element.tag.rsplit("}", 1)[-1]
                if tag == "sheetData":
                    break
                if tag == "col":
                    # Match ColumnDimension's keyed lookup, including grouped columns.
                    widths[int(element.attrib["min"])] = float(element.attrib.get("width", 13))
        rows = list(sheet.iter_rows(min_row=1, max_row=2))
        layout = {}
        for index, cell in enumerate(rows[0], 1):
            if cell.value is None:
                continue
            def style(source):
                result = {name: copy(getattr(source, name)) for name in (
                    "font", "fill", "border", "alignment", "protection", "number_format")}
                array = getattr(source, "style_array", getattr(source, "_style", None))
                for name in ("quotePrefix", "pivotButton"):
                    result[name] = bool(getattr(array, name, False))
                return result
            data_cell = rows[1][index - 1] if index <= len(rows[1]) else None
            if not hasattr(data_cell, "style_array"):
                data_cell = Cell(sheet, row=2, column=index)
            layout[str(cell.value)] = {
                "width": widths.get(index, 13),
                "header_style": style(cell), "data_style": style(data_cell),
            }
        return layout
    finally:
        reader.archive.close()


def apply_table_style(cell, style):
    for name, value in style.items():
        setattr(cell, name, value)


def _write_frame_rows(frame, folder, encode, operations, epoch):
    """Transfer numeric, midnight-date, and plain-string columns in binary blocks."""
    import json
    from itertools import repeat
    import numpy as np
    import pandas as pd
    from openpyxl.cell.cell import ERROR_CODES, ILLEGAL_CHARACTERS_RE
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

    header = [encode(column, i, True) for i, column in enumerate(frame.columns)]
    if "write_frame_numeric" not in operations or len(frame) == 0:
        rows_path = folder / "rows.jsonl"
        with rows_path.open("w", encoding="utf-8") as rows_file:
            rows_file.write(json.dumps(header, ensure_ascii=False) + "\n")
            for row in frame.itertuples(index=False, name=None):
                cells = [encode(value, i) for i, value in enumerate(row)]
                rows_file.write(json.dumps(cells, ensure_ascii=False) + "\n")
        return "write_frame", dict(rows_path=str(rows_path))

    # Register row-0 styles in the exact same column order as the row-wise encoder.
    first = [encode(value, i) for i, value in enumerate(next(frame.itertuples(index=False, name=None)))]

    epoch_offset = (
        24107 if epoch == CALENDAR_MAC_1904
        else 25569 if epoch == CALENDAR_WINDOWS_1900
        else None
    )
    min_ns = (
        pd.Timestamp("1904-01-01").value if epoch == CALENDAR_MAC_1904
        else pd.Timestamp("1900-03-01").value
    )

    f64_cols = []       # (col_idx, kind_tag: "num" | "dt")
    str_cols = []       # (col_idx, codes_i32_array, vocab_list)
    mixed_cols = []
    column_specs = [None] * len(header)

    for i, dtype in enumerate(frame.dtypes):
        if isinstance(dtype, np.dtype) and dtype.kind in "iuf" and dtype.itemsize <= 8:
            style = first[i][2] if first[i] is not None else 0
            f64_cols.append((i, "num"))
            column_specs[i] = dict(kind="f64", style=style, empty_style=style)
            continue
        if (
            epoch_offset is not None
            and isinstance(dtype, np.dtype)
            and dtype == np.dtype("datetime64[ns]")
        ):
            series = frame.iloc[:, i]
            if not series.isna().any():
                ns = series.to_numpy(dtype="int64", copy=False)
                if np.all(ns >= min_ns) and np.all((ns % 86_400_000_000_000) == 0):
                    style = first[i][2] if first[i] is not None else 0
                    f64_cols.append((i, "dt"))
                    column_specs[i] = dict(kind="f64", style=style, empty_style=style)
                    continue
        if dtype == object or isinstance(dtype, pd.StringDtype):
            series = frame.iloc[:, i]
            codes, uniques = pd.factorize(series, sort=False)
            if len(uniques) > 0 and all(isinstance(v, str) for v in uniques):
                cleaned_vocab = []
                plain = True
                for v in uniques:
                    cleaned = ILLEGAL_CHARACTERS_RE.sub("", v)[:32767]
                    if (cleaned.startswith("=") and len(cleaned) > 1) or cleaned in ERROR_CODES:
                        plain = False
                        break
                    cleaned_vocab.append(cleaned)
                if plain:
                    # Ensure style registration matches row-wise encoder for both str and blank.
                    sample_str_cell = encode(cleaned_vocab[0], i)
                    val_style = sample_str_cell[2] if sample_str_cell is not None else 0
                    has_null = bool(np.any(codes < 0))
                    if has_null:
                        sample_empty = encode(None, i)
                        empty_style = sample_empty[2] if sample_empty is not None else 0
                    else:
                        empty_style = val_style
                    str_cols.append((i, codes.astype("<i4", copy=False), cleaned_vocab))
                    column_specs[i] = dict(
                        kind="str",
                        style=val_style,
                        empty_style=empty_style,
                        vocab=cleaned_vocab,
                    )
                    continue
        mixed_cols.append(i)
        column_specs[i] = dict(kind="mixed")

    if not f64_cols and not str_cols:
        rows_path = folder / "rows.jsonl"
        with rows_path.open("w", encoding="utf-8") as rows_file:
            rows_file.write(json.dumps(header, ensure_ascii=False) + "\n")
            for row in frame.itertuples(index=False, name=None):
                cells = [encode(value, i) for i, value in enumerate(row)]
                rows_file.write(json.dumps(cells, ensure_ascii=False) + "\n")
        return "write_frame", dict(rows_path=str(rows_path))

    payload = dict(
        header_cells=header,
        row_count=len(frame),
        column_specs=column_specs,
    )

    if f64_cols:
        num_path = folder / "numbers.f64"
        col_indices = [idx for idx, _ in f64_cols]
        has_dt = any(tag == "dt" for _, tag in f64_cols)
        with num_path.open("wb") as stream:
            if not has_dt:
                for offset in range(0, len(frame), 4096):
                    block = frame.iloc[offset:offset + 4096, col_indices].to_numpy(dtype="<f8")
                    np.ascontiguousarray(block).tofile(stream)
            else:
                dt_positions = [pos for pos, (_, tag) in enumerate(f64_cols) if tag == "dt"]
                num_positions = [pos for pos, (_, tag) in enumerate(f64_cols) if tag == "num"]
                num_col_indices = [f64_cols[pos][0] for pos in num_positions]
                dt_col_indices = [f64_cols[pos][0] for pos in dt_positions]
                width = len(f64_cols)
                for offset in range(0, len(frame), 4096):
                    end = min(offset + 4096, len(frame))
                    block = np.empty((end - offset, width), dtype="<f8")
                    if num_positions:
                        block[:, num_positions] = frame.iloc[offset:end, num_col_indices].to_numpy(dtype="<f8")
                    for pos, col_idx in zip(dt_positions, dt_col_indices, strict=True):
                        ns = frame.iloc[offset:end, col_idx].to_numpy(dtype="int64", copy=False)
                        block[:, pos] = (ns // 86_400_000_000_000 + epoch_offset).astype("<f8")
                    block.tofile(stream)
        payload["numeric_path"] = str(num_path)

    if str_cols:
        str_path = folder / "strings.i32"
        with str_path.open("wb") as stream:
            if len(str_cols) == 1:
                np.ascontiguousarray(str_cols[0][1], dtype="<i4").tofile(stream)
            else:
                stacked = np.column_stack([codes for _, codes, _ in str_cols])
                np.ascontiguousarray(stacked, dtype="<i4").tofile(stream)
        payload["string_path"] = str(str_path)

    if mixed_cols:
        rows_path = folder / "rows.jsonl"
        remaining = frame.iloc[:, mixed_cols]
        with rows_path.open("w", encoding="utf-8") as rows_file:
            for row in remaining.itertuples(index=False, name=None):
                cells = [encode(value, i) for i, value in zip(mixed_cols, row, strict=True)]
                rows_file.write(json.dumps(cells, ensure_ascii=False) + "\n")
        payload["rows_path"] = str(rows_path)

    return "write_frame_numeric", payload


def save_frame(frame, path, sheet_name, layout):
    """Write a fresh dataframe table through a bounded-memory native XML stream.

    Returns False for Python mode or optional-helper failure; the caller retains
    its original streaming writer and atomic replacement policy.
    """
    import tempfile
    from datetime import date, datetime, time, timedelta
    from pathlib import Path
    from uuid import uuid4
    import pandas as pd
    from openpyxl.cell.cell import Cell, ERROR_CODES, ILLEGAL_CHARACTERS_RE
    from openpyxl.utils.datetime import to_excel, time_to_days, timedelta_to_days

    mode = backend_mode()
    if mode == "python":
        return False
    binary = native_binary()
    if binary is None:
        if mode == "rust":
            raise RuntimeError("未安装 Rust 写表后端")
        return False
    writers = []
    staged_output = None
    try:
        operations = call(binary, "capabilities", "").get("operations", [])
        if "write_frame" not in operations:
            raise ValueError("Rust 后端不支持流式表格写入")
        book = Workbook()
        sheet = book.active
        sheet.title = sheet_name
        sheet.freeze_panes = "A2"
        # Register one style per column/type, rather than one Cell per data value.
        samples = {}
        def encode(value, column, header=False):
            if pd.isna(value):
                value = None
            if isinstance(value, pd.Timestamp):
                value = value.to_pydatetime()
            if isinstance(value, str):
                value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32767]
            kind = ("date" if isinstance(value, (datetime, date, time, timedelta)) else
                    "bool" if isinstance(value, bool) else
                    "str" if isinstance(value, str) else "number")
            key = (column, header, kind)
            if key not in samples:
                cell = Cell(sheet, row=1 if header else 2, column=column + 1, value=value)
                column_layout = layout.get(str(frame.columns[column]))
                if column_layout:
                    apply_table_style(cell, column_layout["header_style" if header else "data_style"])
                samples[key] = cell.style_id
            style_id = samples[key]
            if value is None:
                return ["n", "", style_id] if style_id else None
            if kind == "date":
                if isinstance(value, time):
                    value = time_to_days(value)
                elif isinstance(value, timedelta):
                    value = timedelta_to_days(value)
                else:
                    value = to_excel(value, book.epoch)
            if isinstance(value, str):
                if value.startswith("=") and len(value) > 1:
                    return ["n", value[1:], style_id, True]
                return ["e" if value in ERROR_CODES else "inlineStr", value, style_id]
            return ["b" if kind == "bool" else "n", safe_string(value), style_id]
        target_path = Path(path)
        with tempfile.TemporaryDirectory(prefix="toolbox-table-") as directory:
            dir_path = Path(directory)
            operation, payload = _write_frame_rows(frame, dir_path, encode, operations, book.epoch)
            for i, column in enumerate(frame.columns, 1):
                if str(column) in layout:
                    from openpyxl.utils import get_column_letter
                    sheet.column_dimensions[get_column_letter(i)].width = layout[str(column)]["width"]
            writer = SkeletonWriter(sheet)
            writers.append(writer)
            writer.write_top()
            writer.write_rows()
            writer.write_tail()
            writer.close()
            # Match openpyxl write_only: omit dimensions instead of advertising
            # the empty skeleton's A1:A1 or truncating future streaming reads.
            xml = Path(writer.out).read_text()
            xml = xml.replace('<dimension ref="A1:A1"/>', "", 1)
            Path(writer.out).write_text(xml)

            if operation == "write_frame_numeric" and "column_specs" in payload:
                skeleton_zip = dir_path / "skeleton.xlsx"
                class SkeletonPackageWriter(ExcelWriter):
                    def write_worksheet(self, ws):
                        ws._drawing = SpreadsheetDrawing()
                        ws._rels = writer._rels
                        self._archive.write(writer.out, ws.path[1:])
                        self.manifest.append(ws)
                with ZipFile(skeleton_zip, "w", ZIP_DEFLATED, allowZip64=True) as archive:
                    SkeletonPackageWriter(book, archive).write_data()
                staged_output = target_path.with_name(f".{target_path.stem}.{uuid4().hex}.stage.xlsx")
                response = call(
                    binary,
                    operation,
                    "",
                    payload=dict(
                        zip_skeleton_path=str(skeleton_zip),
                        zip_output_path=str(staged_output),
                        sheet_entry_name=sheet.path[1:],
                        **payload,
                    ),
                )
                if response.get("written") is not True or response.get("rows") != len(frame) + 1:
                    raise ValueError("Rust 流式写入行数不匹配")
                os.replace(staged_output, target_path)
                staged_output = None
            else:
                response = call(binary, operation, "", payload=dict(path=writer.out, **payload))
                if response.get("written") is not True or response.get("rows") != len(frame) + 1:
                    raise ValueError("Rust 流式写入行数不匹配")
                class TableWriter(ExcelWriter):
                    def write_worksheet(self, ws):
                        ws._drawing = SpreadsheetDrawing()
                        ws._rels = writer._rels
                        self._archive.write(writer.out, ws.path[1:])
                        self.manifest.append(ws)
                with ZipFile(target_path, "w", ZIP_DEFLATED, allowZip64=True) as archive:
                    TableWriter(book, archive).write_data()
        return True
    except Exception as exc:
        if mode == "rust":
            raise
        warnings.warn(f"Rust 流式写表不可用，改用 Python: {exc}", RuntimeWarning)
        return False
    finally:
        if staged_output is not None:
            try:
                staged_output.unlink(missing_ok=True)
            except OSError:
                pass
        for writer in writers:
            try:
                writer.close()
            except Exception:
                pass
            if os.path.exists(writer.out):
                writer.cleanup()
