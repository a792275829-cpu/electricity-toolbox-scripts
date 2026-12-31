from datetime import date, datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

from toolbox.runtime import load_module
from toolbox_shared import excel_columns as columns
from toolbox_shared.morning_prices import read_brief_prices, read_day_ahead_market_deltas
from toolbox_shared.native_excel import excel_session, native_binary
from toolbox_shared.section_maintenance import workbook_trade_date


class ColumnTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "input.xlsx"
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.sheet = self.book.active

    def test_bad_protocol_falls_back_only_in_auto(self):
        self.sheet["A4"] = "原始内容"
        self.book.save(self.path)
        with patch("toolbox_shared.native_compute.native_binary", return_value="old"), patch.object(
            columns, "call", return_value={"epoch1904": False, "sheets": [["Sheet", [[4, []]]]]}
        ):
            with self.assertWarns(RuntimeWarning):
                _, sheets = columns.read_columns(self.path, (1,), mode="auto")
            self.assertEqual(sheets, {"Sheet": {4: ("原始内容",)}})
            with self.assertRaises(ValueError):
                columns.read_columns(self.path, (1,), mode="rust")

    def test_missing_file_and_invalid_selection(self):
        with self.assertRaises(FileNotFoundError):
            columns.read_columns(self.path, (1,), mode="rust")
        self.book.save(self.path)
        for invalid in ((), (0,), (2, 1), (1, 1), (16385,)):
            with self.assertRaises(ValueError):
                columns.read_columns(self.path, invalid, mode="python")

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_sparse_rows_dates_formula_cache_and_bounds(self):
        self.sheet.title = "快　报（日前）"
        self.sheet["A2"] = datetime(2026, 11, 10, 12, 30)
        self.sheet["C2"] = timedelta(hours=49)
        self.sheet["F3"] = "未选列"
        self.sheet["A41"] = "=1+1"
        self.sheet["C41"] = False
        self.sheet["A42"] = "文本 & <1>"
        self.sheet["C42"] = "#DIV/0!"
        self.sheet["A80"] = 0
        self.sheet["A81"] = "越界"
        self.book.create_sheet("其他")["A1"] = "忽略"
        for epoch in (CALENDAR_WINDOWS_1900, CALENDAR_MAC_1904):
            self.book.epoch = epoch
            self.book.save(self.path)
            with ZipFile(self.path) as source:
                files = {name: source.read(name) for name in source.namelist()}
            part = "xl/worksheets/sheet1.xml"
            files[part] = files[part].replace(b"<f>1+1</f><v></v>", b"<f>1+1</f><v>2</v>")
            with ZipFile(self.path, "w") as output:
                for name, data in files.items():
                    output.writestr(name, data)
            def read(mode):
                return columns.read_columns(self.path, (1, 3), contains="快报", max_row=80, mode=mode)
            reference = read("python")
            with patch.object(columns, "load_workbook", side_effect=AssertionError("unexpected fallback")):
                result = read("rust")
            self.assertEqual(result, reference)
            self.assertEqual(result[0], epoch)
            rows = result[1][self.sheet.title]
            self.assertEqual(list(rows), [2, 41, 42, 80])
            self.assertEqual(rows[41], (2, False))

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_session_reuses_brief_and_refreshes_after_save(self):
        self.sheet.title = " 快 报 （日前）"
        self.sheet["A41"] = "日前简析：全省日前均价为123元/兆瓦时"
        self.sheet["A42"] = "日前简析：全省日前均价为234元/兆瓦时"
        self.book.save(self.path)
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust", TOOLBOX_EXCEL_SESSION="session"), excel_session():
            self.assertEqual(read_brief_prices(self.path, day_ahead=True)["PRE"]["cell"], "A42")
            self.assertEqual(read_day_ahead_market_deltas(self.path, expected_date="2026-11-10")["price"], 123)
            self.sheet["A41"] = "日前简析：全省日前均价为456.78元/兆瓦时"
            self.book.save(self.path)
            self.assertEqual(read_brief_prices(self.path, day_ahead=True, a41_only=True)["PRE"]["price"], 456.78)

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_maintenance_date_ignores_data_rows_and_unselected_cells(self):
        self.book.epoch = CALENDAR_MAC_1904
        self.sheet["H29"] = date(2026, 11, 10)
        self.sheet["I1"] = "2026-11-09"
        self.sheet["A30"] = "节点名称"
        self.sheet["C30"] = "00:00"
        self.sheet["A31"] = "2026-11-08"
        other = self.book.create_sheet("第二张")
        other.append(["节点名称", "00:15"])
        other.append(["2026-11-07", 100])
        self.book.save(self.path)
        for mode in ("python", "rust"):
            with patch.dict(os.environ, TOOLBOX_500KV_BACKEND=mode):
                self.assertEqual(workbook_trade_date(self.path), date(2026, 11, 10))

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_latest_dated_group_preserves_gaps_and_both_label_columns(self):
        root = Path(__file__).resolve().parents[2]
        module = load_module("column_tail", root / "tools/collection/transaction_info/update_transaction_info.py")
        self.book.epoch = CALENDAR_MAC_1904
        self.sheet.title = module.SHEET_NAME
        for start in (2, 100, 200):
            self.sheet.cell(start, 3, date(2026, 11, 10))
            self.sheet.cell(start, 10, date(2026, 11, 7) if start != 200 else "无日期")
            for offset, label in enumerate(module.CATEGORY_ORDER):
                self.sheet.cell(start + offset, 4, label)
                self.sheet.cell(start + offset, 11, label)
        self.book.save(self.path)
        for mode in ("python", "rust"):
            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                tail = module.inspect_workbook_tail(self.path)
                self.assertEqual((tail.start_row, tail.actual_date), (100, date(2026, 11, 7)))
        self.sheet["D102"] = self.sheet["K102"] = None
        self.book.save(self.path)
        for mode in ("python", "rust"):
            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                with self.assertRaisesRegex(RuntimeError, "最后一组字段顺序异常"):
                    module.inspect_workbook_tail(self.path)
