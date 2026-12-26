"""Offline parity and median wall time for business workflows."""
import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd
from openpyxl import Workbook
from pandas.testing import assert_frame_equal, assert_series_equal

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / folder) for folder in ("", "电力工具箱", "500kV断面分析", "广东电价预测", "广东运行日报PDF解析")]

from gd_pdf_tool.parser import analyze_chart_image
from gd_price_forecast.features import TARGET, build_features
from src.analyze_500kv_section_gaps import analyze_section_gaps
from tests.test_daily_pdf_parser import sample_chart
from toolbox.runtime import load_module
from toolbox_shared.morning_prices import read_brief_prices, read_day_ahead_market_deltas
from toolbox_shared.native_excel import excel_session
from toolbox_shared.section_maintenance import workbook_trade_date
from toolbox_shared.node_prices import QUARTER_SLOTS, read_node_prices


def compare_features(a, b):
    assert_frame_equal(a[0], b[0], check_exact=True)
    assert_series_equal(a[1], b[1], check_exact=True)
    assert_frame_equal(a[2], b[2], check_exact=True)


def measure(function, repeats, compare=None):
    times = {"python": [], "rust": []}
    for iteration in range(repeats + 1):
        results = {}
        for mode in (("python", "rust") if iteration % 2 == 0 else ("rust", "python")):
            env = {f"TOOLBOX_{key}_BACKEND": mode for key in ("XLSX", "500KV", "FEATURE", "COMPUTE")}
            with patch.dict(os.environ, env):
                start = perf_counter()
                results[mode] = function()
                elapsed = perf_counter() - start
                if iteration:
                    times[mode].append(elapsed * 1000)
        if compare:
            compare(results["python"], results["rust"])
        elif results["python"] != results["rust"]:
            raise AssertionError("Rust and Python results differ")
    python_ms, rust_ms = median(times["python"]), median(times["rust"])
    return dict(python_ms=round(python_ms, 2), rust_ms=round(rust_ms, 2), speedup=round(python_ms / rust_ms, 2))


def run(folder, repeats):
    rng = np.random.default_rng(20261226)
    frame = pd.DataFrame({
        "日期": pd.date_range("2024-01-01", periods=360).repeat(96),
        "时刻": list(QUARTER_SLOTS) * 360,
        TARGET: rng.normal(300, 100, 360 * 96),
    })
    frame.loc[::51, TARGET] = np.nan
    image = sample_chart([(60, 20, 300), *rng.uniform(0, 60, (50, 3))], gray=True, grid_overlay=True)
    topology = folder / "topology.md"
    topology.write_text("## 2. 线路\n### 片区\n" + "\n".join(f"节点{i}-节点{i+1}" for i in range(249)))
    prices = folder / "日前节点电价查询.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "日前节点电价查询(2026-11-12)"
    sheet.append(["节点名称", "数据项", *QUARTER_SLOTS])
    for i in range(250):
        sheet.append([f"节点{i}", "电价(元/MWh)", *rng.normal(300, 100, 96)])
    for i in range(10):
        sheet.append([f"海风{i}", "电价(元/MWh)", *rng.normal(400, 50, 96)])
    book.save(prices)
    book.close()

    transaction = load_module("bench_transaction", ROOT / "交易系统信息更新/update_transaction_info.py")
    history = folder / "history.xlsx"
    book = Workbook(write_only=True)
    sheet = book.create_sheet(transaction.SHEET_NAME)
    for i in range(720):
        day = date(2024, 1, 1) + timedelta(days=i)
        for index, label in enumerate(transaction.CATEGORY_ORDER):
            sheet.append([None, None, day if not index else None, label, *range(4), None,
                          day - timedelta(days=3) if not index else None, label, *range(4)])
        sheet.append([])
    book.save(history)
    book.close()

    report = load_module("bench_morning", ROOT / "每日生产经营情况汇报自动生成工具/scripts/generate_red_marked_report.py")
    clearing = [folder / f"clearing-{i}.xlsx" for i in range(3)]
    book = Workbook()
    book.active.title = "基础信息"
    book.create_sheet("快报（日前）")["A41"] = "日前简析：全省日前均价为345.67元/兆瓦时"
    sheet = book.create_sheet("快报")
    for label in ("汕头", "海门", "东莞", "分公司", "新能源", "汕头海风", "鮀莲", "归湖"):
        sheet.append([label, *range(1, 9), 450 if label == "分公司" else 100, 20])
    for i in range(12):
        book.create_sheet(f"其他工作表{i}")["A1"] = "忽略"
    sheet["A42"] = "实时简析：全省实时均价为310元/兆瓦时"
    for i, path in enumerate(clearing):
        book.active["A2"] = date(2026, 11, 12) - timedelta(days=i)
        book.save(path)
    book.close()

    @excel_session()
    def morning():
        return ([report.read_workbook_run_date(path) for path in clearing],
                read_brief_prices(clearing[0], day_ahead=True),
                read_brief_prices(clearing[1], day_ahead=True),
                read_brief_prices(clearing[2], day_ahead=False),
                read_day_ahead_market_deltas(clearing[2], expected_date="2026-11-10"),
                report.load_online_energy_summary("2026-11-11", clearing[1]))

    return dict(
        repeats=repeats,
        transaction_tail=measure(lambda: transaction.inspect_workbook_tail(history), repeats),
        morning=measure(morning, repeats),
        maintenance_date=measure(lambda: workbook_trade_date(prices), repeats),
        node_prices=measure(lambda: read_node_prices(prices), repeats),
        sections=measure(lambda: analyze_section_gaps(topology, prices, folder, export_workbook=False).data, repeats),
        features=measure(lambda: build_features(frame), repeats, compare_features),
        chart=measure(lambda: analyze_chart_image(image, 38000), repeats),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    with TemporaryDirectory(prefix="toolbox-kernels-") as tmp:
        print(json.dumps(run(Path(tmp), args.repeats), indent=2))
