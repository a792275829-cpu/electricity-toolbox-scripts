from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import load_workbook

from toolbox_shared import native_excel, report_excel


class ReportExcelTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "明细.xlsx"

    def export(self, tables, mode):
        report_excel.save_report(self.output, tables, mode=mode, min_width=10, freeze="A2")
        with ZipFile(self.output) as book:
            return {name: book.read(name) for name in book.namelist() if name.startswith("xl/")}

    @unittest.skipUnless(native_excel.native_binary(), "build native/price-xlsx first")
    def test_xml_matches_for_unicode_sparse_cells_and_numeric_boundaries(self):
        rows = [
            [f"列{i}" for i in range(28)],
            [" 中文😀<&>\r\n", "空格 ", None, "", True, False, "#N/A", '=A1&"中文"',
             -0.0, 1e-8, 1.25, -123456789.12345678, "高" * 32768, *range(15)],
            [None] * 28,
        ]
        tables = [("空表", []), ("逐小时明细", rows), ("末表", [["头"]])]
        self.assertEqual(self.export(tables, "python"), self.export(tables, "rust"))
        book = load_workbook(self.output)
        try:
            self.assertIsNone(book["空表"].freeze_panes)
            sheet = book["逐小时明细"]
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertEqual(sheet.column_dimensions["M"].width, 80)
            self.assertEqual(sheet.column_dimensions["AB"].width, 10)
            self.assertEqual(sheet["AB2"].value, 14)
            self.assertEqual(sheet["H2"].data_type, "f")
            self.assertEqual(sheet["G2"].data_type, "e")
        finally:
            book.close()

    def test_small_auto_skips_native_and_large_auto_recovers_from_stale_helper(self):
        small = [("明细", [["时刻", "值"]])]
        large = [("明细", [[i, i * 2] for i in range(1100)])]
        expected = self.export(large, "python")
        with patch("toolbox_shared.native_compute.native_binary", return_value="old"), patch.object(
            report_excel, "call", return_value={"written": True, "rows": [1]}
        ) as call:
            self.export(small, "auto")
            call.assert_not_called()
            original = self.output.read_bytes()
            with self.assertRaisesRegex(ValueError, "行数"):
                self.export(large, "rust")
            self.assertEqual(self.output.read_bytes(), original)
            with self.assertWarns(RuntimeWarning):
                self.assertEqual(self.export(large, "auto"), expected)
            self.assertEqual(call.call_count, 2)

    def test_mismatched_readback_does_not_publish_or_leave_staging_files(self):
        tables = [("明细", [["时刻"], ["01:00"]])]
        self.export(tables, "python")
        original = self.output.read_bytes()

        def wrong_data(binary, operation, output, *, payload):
            report_excel.save_report(output, [("明细", [["时刻"], ["02:00"]])], mode="python")
            return {"written": True, "rows": [2]}

        with patch("toolbox_shared.native_compute.native_binary", return_value="helper"), patch.object(
            report_excel, "call", side_effect=wrong_data
        ), self.assertRaisesRegex(ValueError, "回读"):
            self.export(tables, "rust")
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])
