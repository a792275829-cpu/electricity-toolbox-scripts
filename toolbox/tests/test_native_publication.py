from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from toolbox_shared import native_excel, native_write
from toolbox_shared.excel_read import load_snapshot_workbook, read_cell_snapshots


class PublicationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "book.xlsx"

    def snapshots(self, keys, mode, data_only=False):
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
            book = load_snapshot_workbook(self.path, iter(keys), data_only=data_only)
            try:
                return book.epoch, read_cell_snapshots(book, keys)
            finally:
                book.close()

    def test_small_auto_skips_helper_and_bad_response_only_falls_back_in_auto(self):
        book = Workbook()
        book.active["B2"] = "保留"
        book.save(self.path)
        keys = [("Sheet", "B2")]
        expected = self.snapshots(keys, "python")
        with patch("toolbox_shared.native_compute.native_binary", return_value="old"), patch.object(
            native_excel, "call", return_value={"sheets": [["wrong", "bad"]]}
        ) as call:
            self.assertEqual(self.snapshots(keys, "auto"), expected)
            call.assert_not_called()
            with self.assertRaises(ValueError):
                self.snapshots(keys, "rust")
            for i in range(2000):
                book.active.append([i, i, i])
            book.save(self.path)
            with self.assertWarns(RuntimeWarning):
                self.assertEqual(self.snapshots(keys, "auto"), expected)
        book.close()

    @unittest.skipUnless(native_excel.native_binary(), "build native/price-xlsx first")
    def test_selected_rows_preserve_shared_formulas_cache_epoch_and_formats(self):
        book = Workbook()
        book.epoch = CALENDAR_MAC_1904
        sheet = book.active
        sheet["A2"] = "=B2+1"
        sheet["B2"] = 5
        sheet["A7"] = "=B7+1"
        sheet["B7"] = 0.125
        sheet["B7"].number_format = "0.00%"
        sheet["D7"].number_format = "0.0000"
        sheet["F7"] = datetime(2026, 11, 30, 10, 45)
        sheet["G7"] = timedelta(hours=31)
        other = book.create_sheet("补充")
        other["C9"] = " 广东 <&> \r\n"
        other["D9"] = "#DIV/0!"
        book.save(self.path)
        book.close()
        with ZipFile(self.path) as source:
            parts = {name: source.read(name) for name in source.namelist()}
        key = "xl/worksheets/sheet1.xml"
        parts[key] = parts[key].replace(b"<f>B2+1</f>", b'<f t="shared" si="0" ref="A2:A7">B2+1</f>')
        parts[key] = parts[key].replace(b"<f>B7+1</f><v></v>", b'<f t="shared" si="0"/><v>1.125</v>')
        with ZipFile(self.path, "w") as target:
            for name, content in parts.items():
                target.writestr(name, content)
        keys = [("Sheet", c) for c in ("A7", "B7", "D7", "F7", "G7", "A9")]
        keys.extend([("补充", "C9"), ("补充", "D9")])
        for cached in (False, True):
            result = self.snapshots(keys, "rust", cached)
            self.assertEqual(result, self.snapshots(keys, "python", cached))
            self.assertEqual(result[0], CALENDAR_MAC_1904)
            self.assertEqual(result[1][("Sheet", "A7")][0], 1.125 if cached else "=B7+1")
            self.assertEqual(result[1][("Sheet", "D7")], (None, "0.0000"))

    @unittest.skipUnless(native_excel.native_binary(), "build native/price-xlsx first")
    def test_numeric_stream_matches_previous_writer_across_blocks(self):
        rng = np.random.default_rng(27)
        values = rng.bytes(8 * 4101)
        data = np.frombuffer(values, dtype="<f8").copy()
        data[:10] = [np.nan, -0., np.inf, -np.inf, 1e-4, 1e-5, 1e16, 1.0625, 0.12345678901234567, 1e-320]
        frame = pd.DataFrame({"电价": data, "负荷": rng.normal(size=len(data)).astype("float32"),
                              "数量": np.arange(len(data), dtype="uint64") + 2**63})
        for mixed in (False, True):
            if mixed:
                frame.insert(1, "时刻", ["00:00"] * len(data))
                frame["公式"] = "=B2"
                frame["标记"] = True
            original = native_write.call
            def legacy(binary, operation, path, **params):
                if operation == "capabilities":
                    return {"operations": ["write_frame"]}
                return original(binary, operation, path, **params)

            def export():
                self.assertTrue(native_write.save_frame(frame, self.path, "整合数据", {}))
                with ZipFile(self.path) as book:
                    return [book.read(part) for part in ("xl/worksheets/sheet1.xml", "xl/styles.xml")]

            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
                with patch.object(native_write, "call", side_effect=legacy):
                    previous = export()
                with patch.object(native_write, "call", wraps=original) as called:
                    current = export()
                self.assertEqual(called.call_args.args[1], "write_frame_numeric")
                self.assertTrue(previous == current, "numeric serialization changed XML")

    @unittest.skipUnless(native_excel.native_binary(), "build native/price-xlsx first")
    def test_truncated_numeric_stream_is_not_published(self):
        from subprocess import SubprocessError
        original = native_write.call

        def truncate(binary, operation, path, **params):
            if operation == "write_frame_numeric":
                Path(params["payload"]["numeric_path"]).write_bytes(b"")
            return original(binary, operation, path, **params)

        self.path.write_bytes(b"original")
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"), patch.object(native_write, "call", side_effect=truncate):
            with self.assertRaises((ValueError, SubprocessError)):
                native_write.save_frame(pd.DataFrame({"电价": [0., 1.]}), self.path, "数据", {})
        self.assertEqual(self.path.read_bytes(), b"original")

    @unittest.skipUnless(native_excel.native_binary(), "build native/price-xlsx first")
    def test_binary_frame_reader_matches_python_across_dates_strings_and_fallbacks(self):
        from pandas.testing import assert_frame_equal

        # Case 1: fast path (midnight dates, int64, float64 with NaN, plain strings with NA, all-empty col)
        for use_mac in (False, True):
            book = Workbook()
            if use_mac:
                book.epoch = CALENDAR_MAC_1904
            sheet = book.active
            sheet.title = "整合数据"
            sheet.append(["日期", "时刻", "整数负荷", "电价", "来源", "全空列"])
            sheet.append([datetime(2026, 10, 20), "00:00", 100, 312.5, "文件<&>A", None])
            sheet.append([datetime(2026, 10, 20), "00:15", 200, None, "NA", None])
            sheet.append([datetime(2026, 10, 21), "00:30", 300, -0.25, None, None])
            book.save(self.path)
            book.close()
            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="python"):
                expected = native_excel.read_model_frame(self.path, "整合数据")
            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust", TOOLBOX_FRAME_TRANSPORT="file"):
                actual = native_excel.read_model_frame(self.path, "整合数据")
            assert_frame_equal(expected, actual, check_exact=True)

        # Case 2: numeric-looking strings, booleans, fractional dates, and errors stay exact via fallback
        book = Workbook()
        sheet = book.active
        sheet.title = "整合数据"
        sheet.append(["日期时间", "前导零", "开关", "文本"])
        sheet.append([datetime(2026, 10, 20, 12, 30), "001", "true", "正常"])
        sheet.append([datetime(2026, 10, 21, 0, 15), "002", "false", None])
        book.save(self.path)
        book.close()
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="python"):
            expected = native_excel.read_model_frame(self.path, "整合数据")
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust", TOOLBOX_FRAME_TRANSPORT="file"):
            actual = native_excel.read_model_frame(self.path, "整合数据")
        assert_frame_equal(expected, actual, check_exact=True)

    @unittest.skipUnless(native_excel.native_binary(), "build native/price-xlsx first")
    def test_streaming_zip_frame_writer_matches_legacy_for_dates_strings_and_nulls(self):
        frame = pd.DataFrame({
            "日期": pd.date_range("2026-01-01", periods=5, freq="D"),
            "时刻": ["00:00", "00:15", "00:30", "00:45", "01:00"],
            "电价": [300.0, np.nan, -0.0, 412.125, 1e-5],
            "备注": ["甲<&>乙", None, "丙\r\n丁", "", "甲<&>乙"],
        })
        original = native_write.call

        def legacy(binary, operation, path, **params):
            if operation == "capabilities":
                return {"operations": ["write_frame"]}
            return original(binary, operation, path, **params)

        def export():
            self.assertTrue(native_write.save_frame(frame, self.path, "整合数据", {}))
            with ZipFile(self.path) as book:
                return [book.read(part) for part in ("xl/worksheets/sheet1.xml", "xl/styles.xml", "xl/workbook.xml")]

        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
            with patch.object(native_write, "call", side_effect=legacy):
                previous = export()
            current = export()
        self.assertEqual(previous, current)

        # Truncated string stream must not overwrite target workbook
        from subprocess import SubprocessError
        def truncate_str(binary, operation, path, **params):
            if operation == "write_frame_numeric" and "string_path" in params.get("payload", {}):
                Path(params["payload"]["string_path"]).write_bytes(b"")
            return original(binary, operation, path, **params)

        self.path.write_bytes(b"original")
        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"), patch.object(native_write, "call", side_effect=truncate_str):
            with self.assertRaises((ValueError, SubprocessError)):
                native_write.save_frame(frame, self.path, "整合数据", {})
        self.assertEqual(self.path.read_bytes(), b"original")
