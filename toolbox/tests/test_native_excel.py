from datetime import datetime, time, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from toolbox_shared import native_excel as native


def snapshot(book):
    return [(s.title, [[(c.value, c.number_format, c.data_type) for c in row]
                       for row in s.iter_rows(max_row=10, max_col=3)]) for s in book.worksheets]


class NativeFallbackTests(unittest.TestCase):
    def test_unavailable_and_invalid_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.xlsx"
            Workbook().save(path)
            with patch.object(native, "native_binary", return_value=None):
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="auto"):
                    book = native.load_value_workbook(path)
                    book.close()
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
                    with self.assertRaisesRegex(RuntimeError, "未安装"):
                        native.load_value_workbook(path)
            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="invalid"):
                with self.assertRaises(ValueError):
                    native.load_value_workbook(path)


@unittest.skipUnless(native.native_binary(), "build native/price-xlsx first")
class NativeReadParityTests(unittest.TestCase):
    def test_cells_formats_dates_epochs_errors_and_cached_formulas(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mac_epoch in (False, True):
                path = Path(tmp) / f"{mac_epoch}.xlsx"
                book = Workbook()
                if mac_epoch:
                    book.epoch = CALENDAR_MAC_1904
                sheet = book.active
                sheet.title = "中文与格式"
                sheet.append(["字段", "数值", "备注"])
                sheet.append(["价格", 711.47, "001.2300"])
                sheet["B2"].number_format = '0.00"元"'
                sheet.append(["百分比", .125, False])
                sheet["B3"].number_format = "0.00%"
                sheet.append(["日期", datetime(2026, 10, 20, 1, 2, 3), ""])
                sheet.append(["时间", time(3, 4, 5), "#DIV/0!"])
                sheet.append(["时长", timedelta(hours=49, seconds=4), None])
                sheet["B6"].number_format = "[h]:mm:ss"
                sheet.append(["公式", "=1+1", None])
                sheet["C8"].number_format = "0.0000"
                sheet.merge_cells("A9:C9")
                sheet["A9"] = "合并标题"
                book.save(path)
                # Inject cached formula and an integer above binary64's exact
                # integer range; an ordinary Excel writer rounds the latter.
                with zipfile.ZipFile(path) as source:
                    files = {name: source.read(name) for name in source.namelist()}
                xml = files["xl/worksheets/sheet1.xml"].decode()
                xml = xml.replace("<f>1+1</f><v></v>", "<f>1+1</f><v>2</v>")
                # Add a non-date numeric cell while preserving the range.
                xml = xml.replace('</sheetData>', '<row r="10"><c r="A10" t="n"><v>9007199254740993</v></c></row></sheetData>')
                xml = xml.replace('ref="A1:C9"', 'ref="A1:C10"')
                files["xl/worksheets/sheet1.xml"] = xml.encode()
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
                    for name, data in files.items():
                        target.writestr(name, data)
                for read_only in (True, False):
                    with self.subTest(mac_epoch=mac_epoch, read_only=read_only):
                        reference = load_workbook(path, data_only=True, read_only=read_only)
                        with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
                            actual = native.load_value_workbook(path, read_only=read_only)
                        try:
                            if read_only:
                                reference.active.reset_dimensions()
                                actual.active.reset_dimensions()
                            self.assertEqual(snapshot(reference), snapshot(actual))
                        finally:
                            reference.close()
                            actual.close()

    def test_batch_uses_one_process_and_scope_does_not_leak(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
            paths = [Path(tmp) / f"{i}.xlsx" for i in range(3)]
            for i, path in enumerate(paths):
                book = Workbook()
                book.active.append(["时刻", i])
                book.save(path)
            with patch.object(native, "call", wraps=native.call) as called:
                with native.prefetch_workbooks(paths):
                    for i, path in enumerate(paths):
                        book = native.load_value_workbook(path)
                        self.assertEqual(book.active["B1"].value, i)
                        book.close()
                self.assertEqual(called.call_count, 1)
                self.assertIsNone(native._prefetched.get())

    def test_failed_batch_falls_back_without_restarting_per_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="auto"):
            paths = [Path(tmp) / f"{i}.xlsx" for i in range(2)]
            for path in paths:
                book = Workbook()
                book.active["B2"] = .125
                book.active["B2"].number_format = "0.00%"
                book.save(path)
            with patch.object(native, "call", side_effect=ValueError("unsupported workbook")) as called:
                with self.assertWarns(RuntimeWarning):
                    with native.prefetch_workbooks(paths):
                        for path in paths:
                            book = native.load_value_workbook(path)
                            self.assertEqual(book.active["B2"].value, .125)
                            self.assertEqual(book.active["B2"].number_format, "0.00%")
                            book.close()
                self.assertEqual(called.call_count, 1)
                self.assertIsNone(native._prefetched.get())

    def test_stale_dimensions_are_ignored_after_reset(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
            path = Path(tmp) / "input.xlsx"
            book = Workbook()
            book.active.append(["时刻", "电量", "结算电价"])
            book.active.append(["00:00", 1.125, 711.47])
            book.save(path)
            with zipfile.ZipFile(path) as source:
                files = {name: source.read(name) for name in source.namelist()}
            files["xl/worksheets/sheet1.xml"] = files["xl/worksheets/sheet1.xml"].replace(b'ref="A1:C2"', b'ref="A1:A1"')
            with zipfile.ZipFile(path, "w") as target:
                for name, data in files.items():
                    target.writestr(name, data)
            actual = native.load_value_workbook(path)
            self.assertEqual(actual.active.max_row, 1)
            actual.active.reset_dimensions()
            self.assertEqual(actual.active["C2"].value, 711.47)
            self.assertEqual(len(list(actual.active.iter_rows())), 2)

    def test_existing_styled_report_cache_is_reused(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/reporting/market_report"))
        from gd_power_report import workbook_reader
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.xlsx"
            Workbook().save(path)
            @workbook_reader.reuse_workbook_inputs
            def parse():
                full = workbook_reader.load_workbook(path, data_only=True, read_only=False)
                with patch.object(workbook_reader, "_load_value_workbook", side_effect=AssertionError("duplicate open")):
                    self.assertIs(workbook_reader.load_value_workbook(path, data_only=True, read_only=False), full)
            parse()

    def test_realtime_payload_and_validation_errors_match(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/reporting/market_report"))
        from gd_power_report.realtime_unit_xlsx import EXPECTED_UNITS, parse_realtime_unit_workbook
        target = datetime(2026, 10, 18).date()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "units.xlsx"
            book = Workbook()
            book.active.title = "基础信息"
            book.active["A2"] = target
            for plant, units in EXPECTED_UNITS.items():
                sheet = book.create_sheet(plant)
                for index, unit in enumerate(units):
                    base = 1 + index * 30
                    sheet.cell(base, 1, unit)
                    for col, label in enumerate(("时刻", "日前出清", "实时出清", "实际上网电量"), 1):
                        sheet.cell(base + 1, col, label)
                    for hour in range(24):
                        row = base + 3 + hour
                        sheet.cell(row, 1, time(hour))
                        for col in range(2, 5):
                            sheet.cell(row, col, (hour + col) * .125)
            book.save(path)
            results = []
            for mode in ("python", "rust"):
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                    results.append(parse_realtime_unit_workbook(path, target))
            self.assertEqual(results[0], results[1])
            book["汕头"]["A23"] = time(18)  # duplicate hour in the first unit
            book.save(path)
            errors = []
            for mode in ("python", "rust"):
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                    with self.assertRaises(ValueError) as caught:
                        parse_realtime_unit_workbook(path, target)
                    errors.append(str(caught.exception))
            self.assertEqual(errors[0], errors[1])
            self.assertIn("重复小时", errors[0])

    def test_wps_sheet_names_and_ranges_parity_with_dates_and_formula_caches(self):
        from toolbox_shared import wps_service as wps
        from toolbox.review_classification import identify_station

        with tempfile.TemporaryDirectory() as tmp:
            for mac_epoch in (False, True):
                path = Path(tmp) / f"wps_{mac_epoch}.xlsx"
                book = Workbook()
                if mac_epoch:
                    book.epoch = CALENDAR_MAC_1904
                ws1 = book.active
                ws1.title = "主表"
                ws1.append(["日期", "时间", "整数", "小数", "自定义非日期", "布尔", "文本", "缓存公式"])
                ws1.append([
                    datetime(2026, 10, 20, 8, 30, 0),
                    time(9, 15, 0),
                    42,
                    312.45,
                    15,
                    True,
                    "广东现货",
                    "=1+2",
                ])
                ws1["A2"].number_format = "yyyy-mm-dd hh:mm:ss"
                ws1["B2"].number_format = "hh:mm:ss"
                ws1["E2"].number_format = '0"days"'
                ws2 = book.create_sheet("汕头机组")
                ws2["A1"] = "空公式"
                ws2["B1"] = "=SUM(A2:A5)"
                book.save(path)

                # Inject cached value for H2 while keeping B1 on ws2 uncached.
                with zipfile.ZipFile(path) as src:
                    parts = {n: src.read(n) for n in src.namelist()}
                s1 = parts["xl/worksheets/sheet1.xml"].decode()
                s1 = s1.replace("<f>1+2</f><v></v>", "<f>1+2</f><v>3</v>").replace("<f>1+2</f>", "<f>1+2</f><v>3</v>")
                if "<f>1+2</f><v>3</v><v>3</v>" in s1:
                    s1 = s1.replace("<f>1+2</f><v>3</v><v>3</v>", "<f>1+2</f><v>3</v>")
                parts["xl/worksheets/sheet1.xml"] = s1.encode()
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as dst:
                    for n, d in parts.items():
                        dst.writestr(n, d)

                results = {}
                for mode in ("python", "rust"):
                    with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                        sheets = wps.read_excel_sheet_names(path)
                        ranges = wps.read_excel_ranges(path, [("主表", "A1:H3")])
                        station = identify_station(path)
                        with self.assertRaises(ValueError) as missing_sheet_err:
                            wps.read_excel_ranges(path, [("不存在表", "A1:B2")])
                        with self.assertRaises(ValueError) as uncached_err:
                            wps.read_excel_ranges(path, [("汕头机组", "A1:B2")])
                        results[mode] = (sheets, ranges, station, str(missing_sheet_err.exception), str(uncached_err.exception))
                self.assertEqual(results["python"], results["rust"])

    def test_spot_price_patch_and_extend_dates_parity(self):
        import sys
        from datetime import date

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/collection/spot_price"))
        import update_spot_prices as usp

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "spot.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "日前价格"
            ws.append(["日期", *[f"{h}时" for h in range(1, 25)]])
            ws.cell(2, 1, date(2026, 10, 1)).number_format = "yyyy-mm-dd"
            for c in range(2, 26):
                ws.cell(2, c, 200.0 + c).number_format = "0.00"
            extra = wb.create_sheet("附表")
            extra["A1"] = "保留不变"
            wb.save(src)
            epoch = wb.epoch
            wb.close()

            changes = {
                "日前价格": {
                    2: tuple(300.5 + i for i in range(24)),
                    3: tuple(310.25 + i for i in range(24)),
                    4: tuple(320.75 + i for i in range(24)),
                }
            }
            exts = {"日前价格": {3: date(2026, 10, 2), 4: date(2026, 10, 3)}}
            snaps = {}
            for mode in ("python", "rust"):
                out = root / f"out_{mode}.xlsx"
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                    usp.patch_xlsx_values(src, out, changes, date_extensions=exts, epoch=epoch)
                bk = load_workbook(out, data_only=False)
                try:
                    snaps[mode] = [
                        (s.title, [[(c.value, c.number_format) for c in row] for row in s.iter_rows()])
                        for s in bk.worksheets
                    ]
                finally:
                    bk.close()
            self.assertEqual(snaps["python"], snaps["rust"])

            # Merge conflict must raise RuntimeError in both modes
            wb = load_workbook(src)
            wb["日前价格"].merge_cells("A3:B3")
            wb.save(src)
            wb.close()
            for mode in ("python", "rust"):
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                    with self.assertRaisesRegex(RuntimeError, "合并单元格"):
                        usp.patch_xlsx_values(src, root / f"bad_{mode}.xlsx", changes, date_extensions=exts, epoch=epoch)

    def test_transaction_info_patch_parity_with_formulas_and_merges(self):
        import sys
        from datetime import date

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/collection/transaction_info"))
        import update_transaction_info as uti

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "tx.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = uti.SHEET_NAME
            ws.append(["序号", "备注", "日前日期", "类别", "峰", "谷", "平", "均", "", "实际日期", "类别", "峰", "谷", "平", "均", "差"])
            for off, cat in enumerate(uti.CATEGORY_ORDER):
                r = 2 + off
                if off == 0:
                    ws.cell(r, 3, date(2026, 10, 1)).number_format = "yyyy-mm-dd"
                    ws.cell(r, 10, date(2026, 9, 28)).number_format = "yyyy-mm-dd"
                ws.cell(r, 4, cat)
                ws.cell(r, 11, cat)
                if cat != "西电":
                    for ci in range(5, 9):
                        ws.cell(r, ci, float(100 + off + ci))
                for ci in range(12, 16):
                    ws.cell(r, ci, float(200 + off + ci))
                ws.cell(r, 16, f"=L{r}-E{r}" if cat != "西电" else f"=L{r}")
            ws.merge_cells("C2:C11")
            ws.merge_cells("J2:J11")
            wb.save(src)
            wb.close()

            pair = uti.DailyLoadPair(
                day_ahead_date=date(2026, 10, 2),
                actual_date=date(2026, 9, 29),
                day_ahead={c: (111.0, 222.0, 333.0, 444.0) for c in uti.CATEGORY_ORDER if c != "西电"},
                actual={c: (555.0, 666.0, 777.0, 888.0) for c in uti.CATEGORY_ORDER},
            )
            outputs = {}
            for mode in ("python", "rust"):
                out = root / f"tx_{mode}.xlsx"
                formulas = {}
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode):
                    bounds = uti._write_patched_workbook(
                        src, out, template_start=2, pairs=(pair,),
                        preserved_cells={"E12": (999.0, "General")},
                        appended_formulas=formulas,
                    )
                bk = load_workbook(out, data_only=False)
                try:
                    s = bk[uti.SHEET_NAME]
                    cells = [[(c.coordinate, c.value, c.number_format) for c in row] for row in s.iter_rows()]
                    merges = sorted(str(m) for m in s.merged_cells.ranges)
                    outputs[mode] = (bounds, sorted(formulas.items()), merges, cells)
                finally:
                    bk.close()
            self.assertEqual(outputs["python"], outputs["rust"])

    def test_500kv_deduplicate_filter_parity(self):
        import sys

        root_dir = Path(__file__).resolve().parents[2]
        sys.path[:0] = [str(root_dir / "tools/analysis/section_500kv"), str(root_dir / "tools/analysis/section_500kv/src")]
        import deduplicate_500kv_prices as d500

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            topo = root / "topo.md"
            topo.write_text("## 1. 节点\n### 佛山片\n凤城，广南\n## 2. 线路\n### 佛山片\n凤城-广南\n", encoding="utf-8")
            src = root / "prices.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "节点电价"
            ws.append(["节点名称", "数据项", "00:00", "00:15", "00:30"])
            ws.append(["其他凤城站500kV#1", "电价", 210.5, 220.25, 230.75])
            ws.append(["其他凤城站500kV#2", "电价", 211.5, 221.25, 231.75])
            ws.append(["广南变220kV", "电价", 100.0, 100.0, 100.0])
            ws.append(["广南", "电价", 240.0, 250.0, 260.0])
            ws.append(["无关站220kV", "电价", 300.0, 300.0, 300.0])
            ws.append(["", "", "", "", ""])
            wb.save(src)
            wb.close()

            for use_topo in (True, False):
                results = {}
                for mode in ("python", "rust"):
                    out = root / f"dedup_{use_topo}_{mode}.xlsx"
                    with patch.dict(os.environ, TOOLBOX_500KV_BACKEND=mode):
                        res = d500.process_workbook(src, out, topo if use_topo else None)
                    bk = load_workbook(out, data_only=True)
                    try:
                        rows = [(s.title, list(s.iter_rows(values_only=True))) for s in bk.worksheets]
                    finally:
                        bk.close()
                    results[mode] = (res.kept_rows, res.removed_rows, res.processed_sheets, rows)
                self.assertEqual(results["python"], results["rust"])

    def test_forecast_fast_frame_and_features_parity(self):
        import sys
        import numpy as np
        import pandas as pd
        from pandas.testing import assert_frame_equal, assert_series_equal

        root_dir = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(root_dir / "tools/analysis/guangdong_price"))
        import update_gdfire_data as ug
        from gd_price_forecast import features as gd_f

        rng = np.random.default_rng(7)
        days = pd.date_range("2026-01-01", periods=50)
        slots = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]
        n = len(days) * 96
        df = pd.DataFrame({
            "日期": days.repeat(96),
            "时刻": slots * len(days),
            "全省日前平均电价": np.round(rng.normal(320, 40, n), 4),
            "日前统调负荷(MW)": np.round(rng.normal(90000, 5000, n), 2),
            "日前风电出力(MW)": np.round(rng.uniform(0, 4000, n), 2),
            "日前光伏出力(MW)": np.round(rng.uniform(0, 5000, n), 2),
            "日前B类竞价空间(MW)": np.round(rng.normal(55000, 4000, n), 2),
        })
        df.loc[5, "全省日前平均电价"] = np.nan
        df.loc[10, "日前统调负荷(MW)"] = 1e-5
        df.loc[11, "日前统调负荷(MW)"] = 123456789012345.0

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = {}
            feats = {}
            for mode in ("python", "rust"):
                out = root / f"m_{mode}.xlsx"
                with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND=mode, TOOLBOX_FEATURE_BACKEND=mode):
                    ug.write_large_xlsx(df, out, "整合数据")
                    loaded = native.read_model_frame(out)
                    frames[mode] = loaded
                    feats[mode] = gd_f.build_features(loaded, exogenous_mode="lagged", supply=True, holidays=True, daily_context=True)
            assert_frame_equal(frames["python"], frames["rust"], check_exact=True)
            assert_frame_equal(feats["python"][0], feats["rust"][0], check_exact=True)
            assert_series_equal(feats["python"][1], feats["rust"][1], check_exact=True)
            assert_frame_equal(feats["python"][2], feats["rust"][2], check_exact=True)

    def test_chart_score_and_file_backed_rgb_transport_parity(self):
        import sys
        import numpy as np
        from PIL import Image

        root_dir = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(root_dir / "tools/collection/daily_pdf_parser"))
        from gd_pdf_tool import parser
        from toolbox_shared import native_compute as compute

        def make_chart(width: int, height: int, *, gray_renewable: bool = False, grid_lines: int = 10) -> np.ndarray:
            arr = np.full((height, width, 3), 255, dtype=np.uint8)
            for i in range(grid_lines):
                y = 60 + i * 50
                if y < height - 55:
                    arr[y, 60 : width - 60] = (200, 200, 200)
            baseline = 60 + (grid_lines - 1) * 50
            for b in range(8):
                x0 = 90 + b * 45
                if x0 + 14 >= width:
                    break
                top = max(65, baseline - 220 + b * 15)
                mid = min(baseline, top + 90)
                arr[top:mid, x0 : x0 + 14] = (25, 65, 215)  # blue
                arr[mid:baseline, x0 : x0 + 14] = (210, 45, 50)  # red
                if gray_renewable and b < 3:
                    arr[max(62, top - 40) : top, x0 : x0 + 14] = (140, 140, 140)
                elif not gray_renewable and b < 3:
                    arr[max(62, top - 40) : top, x0 : x0 + 14] = (45, 175, 65)
            return arr

        cases = [
            ("regular_green_wide", make_chart(900, 620, gray_renewable=False, grid_lines=10)),
            ("regular_gray_narrow", make_chart(600, 620, gray_renewable=True, grid_lines=11)),
            ("fallback_grid", make_chart(800, 500, gray_renewable=False, grid_lines=6)),
            ("blank_non_chart", np.full((500, 800, 3), 250, dtype=np.uint8)),
        ]
        for label, arr in cases:
            with self.subTest(case=label):
                img = Image.fromarray(arr, mode="RGB")
                with patch.dict(os.environ, TOOLBOX_COMPUTE_BACKEND="python"):
                    py_score = parser._score_quote_chart_candidate(img)
                with patch.dict(os.environ, TOOLBOX_COMPUTE_BACKEND="rust"), compute.native_session():
                    rs_score = parser._score_quote_chart_candidate(img)
                self.assertAlmostEqual(py_score, rs_score, places=12)

        # Verify file-backed chart_scan (>= 64 KiB) matches numpy exactly
        big = cases[0][1]
        self.assertGreaterEqual(big.nbytes, 65536)
        with patch.dict(os.environ, TOOLBOX_COMPUTE_BACKEND="rust"), compute.native_session():
            native_masks, native_grid = compute.chart_scan(big)
        py_masks = parser._make_color_masks(big)
        for key, expected in py_masks.items():
            np.testing.assert_array_equal(native_masks[key], expected)
        hi, lo = big.max(axis=2), big.min(axis=2)
        np.testing.assert_array_equal(native_grid, ((hi - lo < 18) & (lo > 145) & (hi < 245)).sum(axis=1))

    def test_single_pass_cells_and_parallel_prefetch_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for idx in range(4):
                p = root / f"book_{idx}.xlsx"
                wb = Workbook()
                wb.save(p)
                wb.close()
                with zipfile.ZipFile(p) as src:
                    parts = {n: src.read(n) for n in src.namelist()}
                parts["xl/sharedStrings.xml"] = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">'
                    f'<si><t>标题_{idx}&amp;&lt;ok&gt;</t></si>'
                    '<si><r><t>rich </t></r><r><t>text</t></r><rPh sb="0" eb="1"><t>RUBY</t></rPh></si>'
                    '<si><t>a_x005F_b</t></si>'
                    '</sst>'
                ).encode()
                parts["xl/_rels/workbook.xml.rels"] = parts["xl/_rels/workbook.xml.rels"].replace(
                    b"</Relationships>",
                    b'<Relationship Id="rId99" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>',
                )
                parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
                    b"</Types>",
                    b'<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>',
                )
                parts["xl/worksheets/sheet1.xml"] = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<dimension ref="A1:H2"/>'
                    '<sheetData>'
                    '<row r="1">'
                    '<c r="A1" t="s"><v>0</v></c>'
                    '<c r="B1" t="s"><v>1</v></c>'
                    '<c r="C1" t="s"><v>2</v></c>'
                    '<c r="D1" t="inlineStr"><is><r><t>hi </t></r><r><t>there</t></r><rPh sb="0" eb="1"><t>PH</t></rPh></is></c>'
                    '<c r="E1" t="str"><f>"x"</f><v></v></c>'
                    '<c r="F1" t="b"><v>1</v></c>'
                    '<c r="G1" t="b"/>'
                    '<c r="H1" t="e"><v>#N/A</v></c>'
                    '</row>'
                    '<row r="2">'
                    f'<c r="A2" t="n"><v>{idx + 1}</v></c>'
                    '<c r="B2" t="n"><v>1.0</v></c>'
                    '<c r="C2" t="n"><v>9007199254740993</v></c>'
                    '<c r="D2" t="d"><v>2026-10-20T01:02:03</v></c>'
                    '<c r="E2"><f>1+1</f><v/></c>'
                    '<c r="F2" t="inlineStr"><is><t></t></is></c>'
                    '<c r="G2" t="inlineStr"/>'
                    '<c r="H2" t="n"><v>-0.0</v></c>'
                    '</row>'
                    '</sheetData>'
                    '</worksheet>'
                ).encode()
                with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as dst:
                    for n, d in parts.items():
                        dst.writestr(n, d)
                paths.append(p)

            with patch.dict(os.environ, TOOLBOX_XLSX_BACKEND="rust"):
                with native.prefetch_workbooks(paths):
                    for p in paths:
                        for ro in (True, False):
                            ref = load_workbook(p, data_only=True, read_only=ro)
                            act = native.load_value_workbook(p, data_only=True, read_only=ro)
                            try:
                                ref_rows = [[(c.value, type(c.value).__name__, c.number_format, c.data_type) for c in row] for row in ref.active.iter_rows()]
                                act_rows = [[(c.value, type(c.value).__name__, c.number_format, c.data_type) for c in row] for row in act.active.iter_rows()]
                                self.assertEqual(ref_rows, act_rows)
                            finally:
                                ref.close()
                                act.close()
