from __future__ import annotations

import gc
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from toolbox_shared.dates import normalize_date_input, parse_date_input
from toolbox.runtime import TaskRegistry, ToolPaths, load_module


ROOT = Path(__file__).resolve().parents[2]
DATE_VARIANTS = (
    "2026-5-3", "2026-05-3", "2026-5-03", "2026-05-03",
    " 2026-5-3\n", "2026/5/3", "2026.05.3", "2026年5月3日", "20260503",
    "２０２６－５－３",
)


class DateParsingTests(unittest.TestCase):
    def test_common_formats_normalize_to_same_day(self):
        for value in DATE_VARIANTS:
            with self.subTest(value=value):
                self.assertEqual(parse_date_input(value), date(2026, 5, 3))
                self.assertEqual(normalize_date_input(value), "2026-05-03")

    def test_calendar_validation_and_unambiguous_year_first_order(self):
        self.assertEqual(parse_date_input("2024-2-29"), date(2024, 2, 29))
        for value in ("", "2026-2-29", "2026-4-31", "2026-0-1", "2026-13-1",
                      "2026-1-0", "26-5-3", "05/03/2026", "2026-5/3",
                      "2026-05-03 12:00:00", "2026-5-003"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_date_input(value)

    def test_backends_keep_their_existing_return_types_and_normalize(self):
        for index, (name, as_date) in enumerate((
            ("tools/collection/online_energy/export_online_energy.py", False),
            ("tools/publishing/group_upload/upload_daily_report.py", False),
            ("tools/collection/wind_forecast/wind_forecast_screenshot.py", False),
            ("tools/collection/spot_price/update_spot_prices.py", True),
            ("tools/collection/transaction_info/update_transaction_info.py", True),
            ("tools/collection/market_table/update_market_table.py", False),
            ("tools/reporting/morning_report/scripts/generate_red_marked_report.py", False),
            ("tools/reporting/morning_report/scripts/export_online_energy.py", False),
        )):
            module = load_module(f"test_dates_backend_{index}", ROOT / name)
            for value in DATE_VARIANTS:
                with self.subTest(module=name, value=value):
                    expected = date(2026, 5, 3) if as_date else "2026-05-03"
                    self.assertEqual(module.validate_date(value), expected)
            with self.subTest(module=name), self.assertRaises(ValueError):
                module.validate_date("2026-2-29")

    def test_market_report_cli_accepts_unpadded_and_chinese_dates(self):
        from types import SimpleNamespace

        with patch.object(sys, "path", [str(ROOT / "tools/reporting/market_report"), *sys.path]):
            module = load_module("test_date_market_report_cli", ROOT / "tools/reporting/market_report/run_market_report.py")
        for value in DATE_VARIANTS:
            args = ["run_market_report.py", value, "--day-report", "d.xlsx",
                    "--previous-report", "d1.xlsx", "--d2-report", "d2.xlsx"]
            with self.subTest(value=value), patch.object(sys, "argv", args), \
                    patch.object(module, "validate_report_workbook", side_effect=lambda path: path), \
                    patch.object(module, "validate_day_ahead_comparison_workbook", side_effect=lambda path: path), \
                    patch.object(module, "infer_report_date", side_effect=(date(2026, 5, 3), date(2026, 5, 1))), \
                    patch.object(module, "infer_day_ahead_comparison_date", return_value=date(2026, 5, 2)), \
                    patch.object(module.AppConfig, "from_workspace", return_value=object()), \
                    patch.object(module, "run_pipeline", return_value=SimpleNamespace(preview_pdf_path="preview.pdf", print_pdf_path="print.pdf")) as run, \
                    patch("builtins.print"):
                self.assertEqual(module.main(), 0)
                self.assertEqual(run.call_args.args[1], date(2026, 5, 3))




if __name__ == "__main__":
    unittest.main()
