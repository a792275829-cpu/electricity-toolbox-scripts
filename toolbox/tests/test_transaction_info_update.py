from __future__ import annotations

import tempfile
import subprocess
import sys
import unittest
from unittest import mock
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

from toolbox.runtime import ToolPaths, load_module


class TransactionInfoUpdateTests(unittest.TestCase):
    def test_skip_existing_fetches_only_dates_that_need_changes_and_historical_revision_reads_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'transaction.xlsx'; self._build_fixture(path)
            first = date(2026, 9, 10)
            pairs = [self.module.build_daily_load_pair(day, self._payload(day), self._payload(day - timedelta(days=3)))
                     for day in (first, first + timedelta(days=1), first + timedelta(days=2))]
            prepared = self.module.prepare_workbook(path, pairs, overwrite=True)
            self.module.commit_prepared_workbook(prepared, create_backup=False)
            book = openpyxl.load_workbook(path); book['Sheet1']['E8'] = None; book.save(path); book.close()
            with mock.patch.object(self.module, 'collect_pairs', return_value=(pairs[1],)) as fetch:
                self.module.update_workbook(path, first, first + timedelta(days=2), overwrite=False, create_backup=False)
            self.assertEqual(fetch.call_args.kwargs['dates'], (first + timedelta(days=1),))
            with mock.patch.object(self.module, 'collect_pairs') as fetch:
                self.assertIsNone(self.module.update_workbook(path, first, first + timedelta(days=2), overwrite=False))
                fetch.assert_not_called()
            revised = self.module.DailyLoadPair(first, first - timedelta(days=3),
                {key: (9, 8, 7, 6) for key in self.module.DAY_AHEAD_REQUIRED},
                {key: (5, 4, 3, 2) for key in self.module.CATEGORY_ORDER})
            with mock.patch.object(self.module, 'collect_pairs', return_value=(revised,)):
                self.module.update_workbook(path, first, first, overwrite=True, create_backup=False)
            book = openpyxl.load_workbook(path)
            try:
                self.assertEqual(book['Sheet1']['E1'].value, 9)
                self.assertEqual(book['Sheet1']['L1'].value, 5)
                self.assertEqual(book['Sheet1']['C1'].value.date(), first)
                self.assertEqual(book['Sheet1']['J1'].value.date(), first - timedelta(days=3))
            finally: book.close()


    def test_omitted_blank_inputs_are_inserted_and_read_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transaction.xlsx"
            self._build_fixture(path)
            book = openpyxl.load_workbook(path)
            sheet = book["Sheet1"]
            for coordinate in ("E1", "G1", "O6"):
                sheet[coordinate].value = None
                sheet[coordinate]._style = None
            sheet["P1"] = "=1+1"
            book.save(path)
            book.close()
            before = path.read_bytes()
            day = date(2026,9,10)
            pair = self.module.build_daily_load_pair(
                day, self._payload(day), self._payload(day - timedelta(days=3))
            )
            item = self.module.prepare_workbook(path, (pair,))
            self.assertEqual(path.read_bytes(), before)
            self.module.commit_prepared_workbook(item, create_backup=False)
            book = openpyxl.load_workbook(path)
            try:
                sheet = book["Sheet1"]
                self.assertEqual(sheet["E1"].value, 1000)
                self.assertEqual(sheet["G1"].value, 500.125)
                self.assertEqual(sheet["O6"].value, 72018)
                self.assertEqual(sheet["E1"].number_format, "General")
                self.assertEqual(sheet["F1"].value, 16)
                self.assertEqual(sheet["F1"].number_format, "0.0000")
                self.assertEqual(sheet["P1"].value, "=1+1")
                self.assertEqual(book["保留工作表"]["A1"].value, "不应改动")
            finally:
                book.close()

    def test_append_reuses_styled_blank_rows_without_duplicate_rows(self):
        import zipfile
        from xml.etree import ElementTree as ET
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transaction.xlsx"; self._build_fixture(path)
            book = openpyxl.load_workbook(path); sheet = book["Sheet1"]
            sheet["E8"].number_format = "0.00%"; sheet["E20"].number_format = "0.00%"
            book.save(path); book.close()
            before = path.read_bytes(); day = date(2026,9,11)
            pair = self.module.build_daily_load_pair(day, self._payload(day), self._payload(day - timedelta(days=3)))
            item = self.module.prepare_workbook(path, (pair,))
            self.assertEqual(path.read_bytes(), before)
            self.module.commit_prepared_workbook(item, create_backup=False)
            with zipfile.ZipFile(path) as archive:
                root = ET.fromstring(archive.read(self.module.xlsx_sheet_paths(path)["Sheet1"]))
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            rows = [int(row.attrib["r"]) for row in root.find(ns + "sheetData")]
            self.assertEqual(rows, sorted(set(rows)))
            book = openpyxl.load_workbook(path)
            try:
                self.assertEqual(book["Sheet1"]["C8"].value.date(), day)
                self.assertEqual(book["Sheet1"]["E20"].number_format, "0.00%")
                self.assertEqual(book["Sheet1"]["E8"].number_format, "0.00%")
                self.assertEqual(book["Sheet1"]["E8"].value, pair.day_ahead["统调"][0])
            finally: book.close()

    def test_empty_and_partial_groups_are_filled_before_appending(self):
        for partial in (False, True):
            with self.subTest(partial=partial), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "transaction.xlsx"; self._build_fixture(path)
                first = date(2026,9,11)
                pair = self.module.build_daily_load_pair(first, self._payload(first), self._payload(first - timedelta(days=3)))
                item = self.module.prepare_workbook(path, (pair,))
                self.module.commit_prepared_workbook(item, create_backup=False)
                book = openpyxl.load_workbook(path); sheet = book["Sheet1"]
                for row in range(8,14):
                    for column in (*range(5,9), *range(12,16)):
                        sheet.cell(row,column).value = None
                if partial:
                    sheet["E8"] = 0; sheet["F8"] = "=1+1"; sheet["F8"].number_format = "0.00%"
                sheet["P8"] = "保留"; book.save(path); book.close()
                self.assertEqual(self.module.resolve_start_date(path, None), first)
                second = first + timedelta(days=1)
                next_pair = self.module.build_daily_load_pair(second, self._payload(second), self._payload(second - timedelta(days=3)))
                item = self.module.prepare_workbook(path, (pair, next_pair))
                self.module.commit_prepared_workbook(item, create_backup=False)
                book = openpyxl.load_workbook(path)
                try:
                    sheet = book["Sheet1"]
                    self.assertEqual(sheet["C8"].value.date(), first)
                    self.assertEqual(sheet["C15"].value.date(), second)
                    self.assertEqual(sheet["L8"].value, pair.actual["统调"][0])
                    self.assertEqual(sheet["P8"].value, "保留")
                    if partial:
                        self.assertEqual(sheet["E8"].value, 0)
                        self.assertEqual(sheet["F8"].value, "=1+1")
                        self.assertEqual(sheet["F8"].number_format, "0.00%")
                finally: book.close()
                self.assertEqual(self.module.resolve_start_date(path, None), second + timedelta(days=1))

    def test_append_refuses_occupied_tail_without_changing_original(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transaction.xlsx"; self._build_fixture(path)
            book = openpyxl.load_workbook(path); book["Sheet1"]["P8"] = "已有汇总"; book.save(path); book.close()
            before = path.read_bytes(); day = date(2026,9,11)
            pair = self.module.build_daily_load_pair(day, self._payload(day), self._payload(day - timedelta(days=3)))
            with self.assertRaisesRegex(RuntimeError, "已有其他内容"):
                self.module.prepare_workbook(path, (pair,))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(folder).glob(".*.tmp.xlsx")), [])

    def test_legacy_layout_is_left_untouched_and_new_groups_keep_merges(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transaction.xlsx"; self._build_fixture(path)
            day = date(2026,9,11)
            pair = self.module.build_daily_load_pair(day, self._payload(day), self._payload(day - timedelta(days=3)))
            item = self.module.prepare_workbook(path, (pair,))
            self.module.commit_prepared_workbook(item, create_backup=False)
            book = openpyxl.load_workbook(path); sheet = book["Sheet1"]
            sheet["D5"] = "旧字段"; sheet.merge_cells("C8:C13"); sheet.merge_cells("J8:J13")
            book.save(path); book.close()
            next_day = day + timedelta(days=1)
            self.assertEqual(self.module.resolve_start_date(path, None), next_day)
            pair = self.module.build_daily_load_pair(next_day, self._payload(next_day), self._payload(next_day - timedelta(days=3)))
            item = self.module.prepare_workbook(path, (pair,))
            self.module.commit_prepared_workbook(item, create_backup=False)
            book = openpyxl.load_workbook(path)
            try:
                sheet = book["Sheet1"]
                self.assertEqual(sheet["D5"].value, "旧字段")
                self.assertTrue({"C8:C13", "J8:J13", "C15:C20", "J15:J20"} <= {str(area) for area in sheet.merged_cells.ranges})
                self.assertEqual(sheet["C15"].value.date(), next_day)
            finally: book.close()

    def test_commit_rejects_external_save_and_preserves_other_sheet(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "transaction.xlsx"
            self._build_fixture(path)
            day = date(2026, 9, 11)
            pair = self.module.build_daily_load_pair(day, self._payload(day), self._payload(day - timedelta(days=3)))
            prepared = self.module.prepare_workbook(path, (pair,))
            book = openpyxl.load_workbook(path)
            book["保留工作表"]["A1"] = "外部保存"
            book["保留工作表"]["B1"] = 0.125
            book["保留工作表"]["B1"].number_format = "0.00%"
            book.save(path)
            book.close()
            original = path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "工作簿被修改"):
                self.module.commit_prepared_workbook(prepared, create_backup=False)
            self.assertEqual(path.read_bytes(), original)
            saved = openpyxl.load_workbook(path)
            try:
                self.assertEqual(saved["保留工作表"]["A1"].value, "外部保存")
                self.assertEqual(saved["保留工作表"]["B1"].value, 0.125)
                self.assertEqual(saved["保留工作表"]["B1"].number_format, "0.00%")
                self.assertIsNone(saved["Sheet1"]["C8"].value)
            finally:
                saved.close()
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_tail_streaming_keeps_latest_group_and_rejects_truncated_labels(self) -> None:
        from openpyxl.worksheet._read_only import ReadOnlyWorksheet
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.xlsx"
            self._build_fixture(path)
            workbook = openpyxl.load_workbook(path)
            sheet = workbook["Sheet1"]
            for row in range(1, 7):
                sheet.cell(row + 100, 4, sheet.cell(row, 4).value)
                sheet.cell(row + 100, 11, sheet.cell(row, 11).value)
            sheet["C101"] = date(2026, 9, 11)
            sheet["J101"] = date(2026, 9, 8)
            workbook.save(path)
            with mock.patch.object(ReadOnlyWorksheet, "cell", side_effect=AssertionError("random access")):
                tail = self.module.inspect_workbook_tail(path)
            self.assertEqual(tail.start_row, 101)
            self.assertEqual(tail.day_ahead_date, date(2026, 9, 11))
            sheet["K106"] = None
            workbook.save(path)
            workbook.close()
            with self.assertRaisesRegex(RuntimeError, "最后一组字段顺序异常"):
                self.module.inspect_workbook_tail(path)

    @classmethod
    def setUpClass(cls) -> None:
        cls.paths = ToolPaths(Path(__file__).resolve().parents[2])
        cls.module = load_module(
            "transaction_info_update_tests", cls.paths.transaction_info_update
        )

    @staticmethod
    def _payload(target_date: date) -> dict:
        rows = []
        for index, load_type in enumerate(("1", "6", "4", "2", "3", "5"), start=1):
            values = {
                "date": target_date.isoformat(),
                "max": 1000 * index,
                "min": 100 * index,
                "avg": 500.125 * index,
                "sum": 0.12003 * index,
            }
            rows.append(
                {
                    "loadType": load_type,
                    "forecastPeriodList": [values],
                    "actualPeriodList": [values],
                }
            )
        return {"data": {"dataNetLoadDTOList": rows}}

    @staticmethod
    def _build_fixture(path: Path) -> None:
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Sheet1"
        day_date = date(2026, 9, 10)
        actual_date = day_date - timedelta(days=3)
        categories = ("统调", "B类", "西电", "A类", "地方电", "粤港联络线")
        for offset, category in enumerate(categories, start=1):
            if offset == 1:
                sheet.cell(offset, 3, datetime.combine(day_date, datetime.min.time()))
                sheet.cell(offset, 10, datetime.combine(actual_date, datetime.min.time()))
                sheet.cell(offset, 3).number_format = "yyyy/m/d"
                sheet.cell(offset, 10).number_format = "yyyy/m/d"
            sheet.cell(offset, 4, category)
            sheet.cell(offset, 11, category)
            if category != "西电":
                for column in range(5, 9):
                    sheet.cell(offset, column, 10 * offset + column)
                    sheet.cell(offset, column).number_format = "0.0000"
            for column in range(12, 16):
                sheet.cell(offset, column, 20 * offset + column)
                sheet.cell(offset, column).number_format = "0.0000"
        workbook.create_sheet("保留工作表")["A1"] = "不应改动"
        workbook.save(path)
        workbook.close()

    def test_parse_load_dataset_distinguishes_day_ahead_and_actual(self) -> None:
        target_date = date(2026, 9, 11)
        payload = self._payload(target_date)
        day_ahead = self.module.parse_load_dataset(
            payload, target_date, day_ahead=True
        )
        actual = self.module.parse_load_dataset(payload, target_date, day_ahead=False)

        self.assertNotIn("西电", day_ahead)
        self.assertEqual(day_ahead["统调"], (1000, 100, 500.125, 12003))
        self.assertEqual(actual["西电"], (3000, 300, 1500.375, 36009))
        self.assertEqual(actual["粤港联络线"], (6000, 600, 3000.75, 72018))

    def test_build_pair_keeps_day_ahead_b_without_subtracting_actual_west(self) -> None:
        day_ahead_date = date(2026, 9, 11)
        actual_date = day_ahead_date - timedelta(days=3)

        pair = self.module.build_daily_load_pair(
            day_ahead_date,
            self._payload(day_ahead_date),
            self._payload(actual_date),
        )

        self.assertEqual(pair.actual_date, actual_date)
        self.assertEqual(pair.day_ahead["B类"], (2000, 200, 1000.25, 24006))
        self.assertEqual(pair.actual["西电"], (3000, 300, 1500.375, 36009))
        self.assertEqual(pair.day_ahead["统调"], (1000, 100, 500.125, 12003))

    def test_prepare_and_commit_append_group_preserve_styles_and_other_parts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workbook_path = Path(directory) / "交易系统信息收集.xlsx"
            self._build_fixture(workbook_path)
            original = openpyxl.load_workbook(workbook_path)
            original["Sheet1"]["P1"] = '=IF(E1>L1,"A1",E$1+$L1+$L$1)'
            original.save(workbook_path)
            original.close()
            target_date = date(2026, 9, 11)
            actual_date = target_date - timedelta(days=3)
            pair = self.module.build_daily_load_pair(
                target_date,
                self._payload(target_date),
                self._payload(actual_date),
            )

            prepared = self.module.prepare_workbook(workbook_path, (pair,))
            backup = self.module.commit_prepared_workbook(
                prepared, create_backup=True
            )

            workbook = openpyxl.load_workbook(workbook_path, data_only=True)
            try:
                sheet = workbook["Sheet1"]
                self.assertEqual(sheet["C8"].value.date(), target_date)
                self.assertEqual(sheet["J8"].value.date(), actual_date)
                self.assertEqual(sheet["D10"].value, "西电")
                self.assertIsNone(sheet["E10"].value)
                self.assertIsNone(sheet["H10"].value)
                self.assertEqual(sheet["L10"].value, 3000)
                self.assertEqual(sheet["O10"].value, 36009)
                self.assertEqual(sheet["E9"].value, 2000)
                self.assertEqual(sheet["H9"].value, 24006)
                self.assertEqual(sheet["E8"].number_format, sheet["E1"].number_format)
                self.assertIsNone(sheet["P8"].value)
                self.assertEqual(workbook["保留工作表"]["A1"].value, "不应改动")
            finally:
                workbook.close()
            self.assertIsNotNone(backup)
            self.assertTrue(backup.is_file())
            formulas = openpyxl.load_workbook(workbook_path, data_only=False)
            try:
                self.assertEqual(formulas["Sheet1"]["P1"].value, '=IF(E1>L1,"A1",E$1+$L1+$L$1)')
                self.assertEqual(formulas["Sheet1"]["P8"].value, '=IF(E8>L8,"A1",E$1+$L8+$L$1)')
            finally:
                formulas.close()

    def test_appended_cell_drops_cached_value_and_rejects_shared_formulas(self):
        source = '<row r="1"><c r="P1"><f>E1-L1</f><v>42</v></c></row>'
        self.assertEqual(
            self.module._renumber_row(source, 1, 8),
            '<row r="8"><c r="P8"><f>E8-L8</f></c></row>',
        )
        for formula in ('<f t="shared" si="0"/>', '<f t="shared" si="0" ref="P1:P6">E1-L1</f>'):
            with self.subTest(formula=formula), self.assertRaisesRegex(RuntimeError, "共享"):
                self.module._renumber_row(source.replace("<f>E1-L1</f>", formula), 1, 8)

    def test_resolve_start_date_requires_contiguous_append(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workbook_path = Path(directory) / "fixture.xlsx"
            self._build_fixture(workbook_path)
            self.assertEqual(
                self.module.resolve_start_date(workbook_path, None),
                date(2026, 9, 11),
            )
            with self.assertRaisesRegex(ValueError, "开始日期必须是 2026-09-11"):
                self.module.resolve_start_date(workbook_path, date(2026, 9, 12))

    def test_already_updated_date_is_successful_no_op(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workbook_path = Path(directory) / "fixture.xlsx"
            self._build_fixture(workbook_path)
            original = workbook_path.read_bytes()
            result = subprocess.run(
                [
                    sys.executable,
                    str(self.paths.transaction_info_update),
                    "--workbook",
                    str(workbook_path),
                    "--end-date",
                    "2026-09-10",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("无需更新", result.stdout)
            self.assertEqual(workbook_path.read_bytes(), original)
            self.assertEqual(list(workbook_path.parent.glob("*.备份-*.xlsx")), [])


if __name__ == "__main__":
    unittest.main()
