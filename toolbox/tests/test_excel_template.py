from datetime import date, datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.styles import PatternFill
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

from toolbox.runtime import load_module
from toolbox_shared import excel_template
from toolbox_shared.native_excel import native_binary

ROOT = Path(__file__).resolve().parents[2]


class TemplateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "template.xlsx"
        self.book = Workbook()
        self.addCleanup(self.book.close)
        self.sheet = self.book.active

    def snapshot(self, mode, columns=(1, 9)):
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
            book = excel_template.load_template(self.path, ("Sheet",), columns=columns)
            try:
                rows = book["Sheet"].iter_rows(min_col=columns[0], max_col=columns[1])
                return [[(c.value, type(c.value), c.number_format, getattr(c, "has_style", False))
                         for c in row] for row in rows]
            finally:
                book.close()

    def test_auto_keeps_small_selected_sheets_in_process(self):
        self.sheet["B2"] = "=1+1"
        self.book.save(self.path)
        with patch("toolbox_shared.native_compute.native_binary", return_value="unused"), patch.object(
            excel_template, "call", side_effect=AssertionError("small worksheet started native process")
        ):
            self.assertEqual(self.snapshot("auto"), self.snapshot("python"))

    @patch.object(excel_template, "_use_native", return_value=True)
    def test_invalid_protocol_only_falls_back_in_auto(self, _use_native):
        self.sheet["B2"] = "=1+1"
        self.book.save(self.path)
        expected = self.snapshot("python")
        with patch("toolbox_shared.native_compute.native_binary", return_value="old"), patch.object(
            excel_template, "call", return_value={"sheets": [[[2, [2, 0, "n"]]]]}
        ):
            with self.assertWarns(RuntimeWarning):
                self.assertEqual(self.snapshot("auto"), expected)
            with self.assertRaises(ValueError):
                self.snapshot("rust")

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_sparse_styles_dates_types_and_formula_cache(self):
        sheet = self.sheet
        sheet.append(["统调 & <实际>", "  空格  ", False, "#N/A", 12.125, 0, -3, "=1+1", ""])
        sheet["B3"] = datetime(2026, 9, 5, 17, 30)
        sheet["C3"] = timedelta(hours=39)
        sheet["D3"].number_format = "0.00%"
        sheet["E3"].fill = PatternFill("solid", fgColor="00FF00")
        sheet["F5"] = 123
        sheet["H6"] = "=B3+C3"
        self.book.create_sheet("忽略")["A1"] = "其他表"
        for epoch in (CALENDAR_WINDOWS_1900, CALENDAR_MAC_1904):
            self.book.epoch = epoch
            self.book.save(self.path)
            self.replace_xml([(b"<f>1+1</f><v></v>", b"<f>1+1</f><v>2</v>"),
                              (b"<v>123</v>", b"<v>9007199254740993</v>")])
            snapshot = self.snapshot("rust")
            self.assertEqual(snapshot, self.snapshot("python"))
            self.assertEqual(snapshot[0][7][0], "=1+1")
            self.assertEqual(snapshot[4][5][0], 9007199254740993)

    def replace_xml(self, replacements):
        with ZipFile(self.path) as source:
            parts = {name: source.read(name) for name in source.namelist()}
        sheet = "xl/worksheets/sheet1.xml"
        for old, new in replacements:
            self.assertIn(old, parts[sheet])
            parts[sheet] = parts[sheet].replace(old, new)
        with ZipFile(self.path, "w") as output:
            for name, data in parts.items():
                output.writestr(name, data)

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_shared_formula_master_outside_selected_columns(self):
        self.sheet["B1"] = "=A1+1"
        self.sheet["C1"] = "=B1+1"
        self.book.save(self.path)
        self.replace_xml([(b"<f>A1+1</f>", b'<f t="shared" si="0" ref="B1:C1">A1+1</f>'),
                          (b"<f>B1+1</f>", b'<f t="shared" si="0"/>')])
        self.assertEqual(self.snapshot("rust", (3, 3)), self.snapshot("python", (3, 3)))
        self.assertEqual(self.snapshot("rust", (3, 3))[0][0][0], "=B1+1")

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_groups_preserve_formulas_and_missing_rows(self):
        tx = load_module("template_transaction", ROOT / "tools/collection/transaction_info/update_transaction_info.py")
        self.sheet.title = tx.SHEET_NAME
        start = date(2026, 9, 10)
        for row, label in enumerate(tx.CATEGORY_ORDER, 3):
            self.sheet.cell(row, 4, label)
            self.sheet.cell(row, 11, label)
        self.sheet["C3"] = start
        self.sheet["J3"] = start - timedelta(days=3)
        self.sheet["E3"] = "=1+2"
        self.sheet["E3"].number_format = "0.00%"
        self.sheet["F3"] = 0
        self.sheet["E5"] = 999
        self.sheet["O8"] = 2.75
        self.book.save(self.path)
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="python"):
            expected = tx.inspect_workbook_groups(self.path)
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
            actual = tx.inspect_workbook_groups(self.path)
        self.assertEqual(actual, expected)
        self.assertEqual(actual[start][1], {"E3": ("=1+2", "0.00%"), "F3": (0, "General"), "O8": (2.75, "General")})

    @unittest.skipUnless(native_binary(), "build native/price-xlsx first")
    def test_spot_rejects_tail_content_outside_24_hours(self):
        spot = load_module("template_spot", ROOT / "tools/collection/spot_price/update_spot_prices.py")
        self.sheet.title = spot.DAY_AHEAD_SHEET
        self.sheet["A2"] = date(2026, 9, 10)
        self.sheet["AA4"] = "=1+1"
        self.book.save(self.path)
        target = spot.TargetSpec("测试", self.path, (), ())
        prices = spot.TargetPrices(target, "", "", "", {date(2026, 9, 11): (0.0,) * 24}, {})
        before = self.path.read_bytes()
        for mode in ("python", "rust"):
            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                with self.assertRaisesRegex(RuntimeError, "日期表尾后存在其他内容"):
                    spot.prepare_workbook(prices, overwrite=False)
        self.assertEqual(self.path.read_bytes(), before)
