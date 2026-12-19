"""Synthetic inputs for the two desktop hosts' offline market report task."""
from datetime import date, timedelta
from pathlib import Path
import sys
from unittest.mock import patch

from toolbox_shared.storage import WORKSPACE_ROOT

DAY = date(2026, 11, 8)
WORKBOOK_KEYS = ("day_report", "previous_report", "d2_report")
REPORT_ROOT = WORKSPACE_ROOT / "南方分公司电力市场日报"


def make_workbooks(directory: Path):
    sys.path.insert(0, str(REPORT_ROOT / "tests"))
    from test_company_clearing_template import template
    from gd_power_report.realtime_unit_xlsx import EXPECTED_UNITS

    directory.mkdir(parents=True, exist_ok=True)
    files = {}
    for offset, key in enumerate(WORKBOOK_KEYS):
        day = DAY - timedelta(days=offset)
        book = template(False)
        sheet = book["新"]
        sheet["A6"] = day
        sheet["G10"], sheet["H10"] = 1234.5 - offset * 100, 456.7
        for cell in ("B41", "L41"):
            sheet[cell] = day
        if offset == 0:
            sheet["A4"] = "全省日前出清均价431.25元/兆瓦时。"
        if offset == 1:
            company = book.copy_worksheet(sheet)
            company.title = "分公司"
            company["A2"] = day
            company["A4"] = "全省日前出清均价400元/兆瓦时。"
        if offset == 2:
            sheet["A72"] = day
            # 11 units × 24 hours × 10 MWh, converted to 万千瓦时.
            sheet["F76"], sheet["F85"] = 264, 0
            for plant, units in EXPECTED_UNITS.items():
                hourly = book.create_sheet(plant)
                for index, name in enumerate(units):
                    start = index * 30 + 1
                    hourly.cell(start, 1, name)
                    for col, label in enumerate(("时刻", "日前出清", "实时出清", "实际上网电量"), 1):
                        hourly.cell(start + 1, col, label)
                    for hour in range(24):
                        for col, value in enumerate((f"{hour}:00", 9, 10, 11), 1):
                            hourly.cell(start + 3 + hour, col, value)
        path = directory / f"D{'-' + str(offset) if offset else ''} 日收益表.xlsx"
        book.save(path)
        book.close()
        files[key] = str(path)
    return files


def offline_market(_config, realtime, progress, *, day_ahead_date, **_kwargs):
    progress("已读取离线市场样例。")
    return {
        "market_day_ahead_cards": [
            {"label": "统调负荷峰值", "value": 15700, "comparison_value": 15000}
        ],
        "market_realtime_cards": [
            {"label": "统调实际负荷峰值", "value": 15400, "comparison_value": 15300}
        ],
        "prices": {f"{day_ahead_date}:PRE": 999, f"{realtime}:RT": -52.5,
                   f"{realtime}:PRE": 320},
    }


def run_worker():
    from toolbox import workflows
    from task_worker import main

    sys.path.insert(0, str(REPORT_ROOT))
    from gd_power_report import pipeline
    from run_market_report import main as run_report

    def run_command(command, cwd):
        if cwd != REPORT_ROOT or Path(command[1]) != REPORT_ROOT / "run_market_report.py":
            raise ValueError("样例任务只允许执行离线日报。")
        with patch.object(sys, "argv", command[1:]):
            run_report()

    with patch.object(pipeline, "collect_realtime_market_comparison", offline_market), \
         patch.object(workflows, "run_command", run_command):
        main()


def prepare_samples(data: Path, workbooks: Path):
    """Set isolated first-run file preferences, preserving later selections."""
    from toolbox.file_dialogs import FileDialogState

    files = make_workbooks(workbooks)
    settings = FileDialogState(data / "电力工具箱/file_dialog_settings.json")
    if not settings.settings_path.exists():
        for key, path in files.items():
            settings.remember_file(f"market-report.{key}", path)
    return files


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("workbooks", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(WORKSPACE_ROOT / "电力工具箱"))
    prepare_samples(args.data.resolve(), args.workbooks.resolve())
