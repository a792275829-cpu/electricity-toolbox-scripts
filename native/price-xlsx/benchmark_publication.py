"""Compare local workbook workflows with a previous source tree and its built helper."""
import argparse
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    with ZipFile(path) as book:
        return {name: hashlib.sha256(book.read(name)).hexdigest() for name in book.namelist()
                if name.startswith("xl/worksheets/") or name in ("xl/styles.xml", "xl/workbook.xml")}


def trial(root, folder):
    import numpy as np
    import pandas as pd
    from openpyxl import Workbook

    sys.path[:0] = [str(root / name) for name in ("", "广东电价预测", "交易系统信息更新", "现货价格更新", "市场表更新")]
    import update_gdfire_data as forecast
    import update_market_table as market
    import update_spot_prices as spot
    import update_transaction_info as tx
    from toolbox_shared.native_excel import native_binary

    if not native_binary() or not native_binary().resolve().is_relative_to(root):
        raise RuntimeError("Build the Rust helper in both source trees first")
    times = {}
    outputs = {}

    def measure(stage, fn):
        start = perf_counter()
        result = fn()
        times[stage] = (perf_counter() - start) * 1000
        return result

    rng = np.random.default_rng(123)
    frame = pd.DataFrame({"日期": pd.date_range("2024-01-01", periods=365).repeat(96),
                          "时刻": list(forecast.QUARTER_SLOTS) * 365})
    for name in ["全省日前平均电价", "全省实时平均电价", *forecast.FORECAST_LOAD_COLUMNS.values(),
                 *forecast.ACTUAL_LOAD_COLUMNS.values()]:
        frame[name] = rng.normal(300, 50, len(frame))
    frame.iloc[::51, 4] = np.nan
    source = folder / "template.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "整合数据"
    sheet.append(list(frame.columns))
    sheet.append(list(frame.iloc[1]))
    for cell in sheet[2][2:]:
        cell.number_format = "0.000"
    sheet["A2"].number_format = "yyyy-mm-dd"
    book.save(source)
    book.close()
    output = folder / "master.xlsx"
    measure("forecast_export", lambda: forecast.write_large_xlsx(frame, output, "整合数据", format_source=source))
    outputs["forecast"] = digest(output)

    history = folder / "history.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = tx.SHEET_NAME
    days = [date(2024, 1, 1) + timedelta(days=i) for i in range(720)]
    for day in days:
        for i, label in enumerate(tx.CATEGORY_ORDER):
            left = [None] * 4 if label == "西电" else list(range(4))
            sheet.append([None, None, day if not i else None, label, *left, None,
                          day - timedelta(days=3) if not i else None, label, *range(4)])
        sheet.append([])
    book.save(history)
    book.close()
    values = {label: (1, 2, 3, 4) for label in tx.CATEGORY_ORDER}
    pair = tx.DailyLoadPair(days[-1], days[-4], {k: v for k, v in values.items() if k != "西电"}, values)
    result = measure("transaction_prepare", lambda: tx.prepare_workbook(history, (pair,), overwrite=True))
    outputs["transaction"] = digest(result.temporary)

    template = folder / "prices.xlsx"
    book = Workbook()
    book.remove(book.active)
    for title in (spot.DAY_AHEAD_SHEET, spot.REAL_TIME_SHEET):
        sheet = book.create_sheet(title)
        sheet.append(["日期", *range(24)])
        for i, day in enumerate(days):
            sheet.append([day, *(i + j / 10 for j in range(24))])
    book.save(template)
    book.close()
    points = {days[-1]: tuple(map(float, range(24)))}
    prices = spot.TargetPrices(spot.TargetSpec("测试", template, (), ()), "", "", "", points, points)
    result = measure("spot_prepare", lambda: spot.prepare_workbook(prices, overwrite=True))
    outputs["spot"] = digest(result.temporary)

    target = folder / "market.xlsx"
    book = Workbook()
    for day in days:
        book.active.append([day, *range(48)])
    book.save(target)
    book.close()
    session = market.WorkbookWriteSession(target)
    book = session.get_workbook()
    cell = book.active["V720"]
    cell.value = 0.125
    cell.number_format = "0.00%"
    session.record(cell)
    measure("market_commit", session.commit)
    book.close()
    outputs["market"] = digest(target)
    return dict(shape=list(frame.shape), times=times, outputs=outputs)


def report_trial(root, folder):
    import random
    from openpyxl import Workbook

    sys.path[:0] = [str(root / name) for name in ("", "500kV断面分析", "tools/analysis/trade_analysis")]
    import find_output_range_deviation_days as trade
    from src.analyze_500kv_section_gaps import analyze_section_gaps
    from toolbox_shared.native_excel import native_binary
    from toolbox_shared.node_prices import QUARTER_SLOTS

    if not native_binary() or not native_binary().resolve().is_relative_to(root):
        raise RuntimeError("Build the Rust helper in both source trees first")
    days = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(365)]
    rows = [trade.HourDeviation(market, day, f"机组{unit}", f"{hour:02d}:00",
                                310.854 + hour, 421.2, 366.11 + hour, "300-350MW",
                                16.11 + hour, f"出清情况{day}.xlsx")
            for day in days for market in ("日前", "实时") for unit in range(4) for hour in range(24)]
    scores, excluded = trade.rank_plant_days_with_exclusions(rows, 10)
    start = perf_counter()
    output = trade.write_results(folder / "deviations.xlsx", scores, excluded, rows)
    times = {"deviation_export": (perf_counter() - start) * 1000}

    topology = folder / "topology.md"
    topology.write_text("## 2. 线路\n### 片区\n" + "\n".join(f"节点{i}-节点{i+1}" for i in range(249)))
    rng = random.Random(123)
    prices = folder / "prices.xlsx"
    book = Workbook()
    book.active.append(["节点名称", "数据项", *QUARTER_SLOTS])
    for i in range(250):
        book.active.append([f"节点{i}", "电价(元/MWh)", *[rng.gauss(300, 100) for _ in range(96)]])
    book.save(prices)
    book.close()
    start = perf_counter()
    result = analyze_section_gaps(topology, prices, folder)
    times["section_analysis_and_export"] = (perf_counter() - start) * 1000
    return dict(shape=dict(deviation_rows=len(rows), intervals=result.flagged_intervals), times=times,
                outputs=dict(deviation=digest(output), section=digest(result.output_path)))


def compare(baseline, repeats, reports_only=False):
    reference = None
    timings = {}
    roots = {"before": baseline, "after": ROOT}
    for i in range(repeats + 1):
        for label in (("before", "after") if i % 2 == 0 else ("after", "before")):
            # Separate module caches, shared code and binary discovery by revision.
            result = json.loads(subprocess.check_output(
                [sys.executable, "-W", "error::RuntimeWarning", __file__, "--worker", str(roots[label]),
                 *(["--reports-only"] if reports_only else [])],
                env=dict(os.environ, TOOLBOX_XLSX_BACKEND="auto", TOOLBOX_500KV_BACKEND="auto"), text=True))
            if reference is None:
                reference = result["outputs"]
            if reference != result["outputs"]:
                raise AssertionError(f"{label}: worksheet, styles or workbook XML differs")
            if i:
                for stage, ms in result["times"].items():
                    timings.setdefault(stage, {"before": [], "after": []})[label].append(ms)
    report = {}
    for stage, values in timings.items():
        before, after = (median(values[label]) for label in ("before", "after"))
        report[stage] = dict(before_ms=round(before, 2), after_ms=round(after, 2), speedup=round(before / after, 2))
    sizes = result["shape"] if reports_only else dict(forecast_shape=result["shape"], other_days=720)
    return dict(repeats=repeats, **sizes, stages=report,
                parity="worksheet, styles and workbook XML identical")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    paths = parser.add_mutually_exclusive_group(required=True)
    paths.add_argument("--baseline-dir", type=Path)
    paths.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--reports-only", action="store_true", help="Compare deviation and section reports")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    if args.worker:
        with TemporaryDirectory(prefix="toolbox-publication-") as directory:
            run = report_trial if args.reports_only else trial
            print(json.dumps(run(args.worker.resolve(), Path(directory))))
    else:
        print(json.dumps(compare(args.baseline_dir.resolve(), args.repeats, args.reports_only), indent=2))
