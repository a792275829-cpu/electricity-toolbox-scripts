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


def compare(baseline, repeats):
    reference = None
    timings = {}
    roots = {"before": baseline, "after": ROOT}
    for i in range(repeats + 1):
        for label in (("before", "after") if i % 2 == 0 else ("after", "before")):
            # Separate module caches, shared code and binary discovery by revision.
            result = json.loads(subprocess.check_output(
                [sys.executable, "-W", "error::RuntimeWarning", __file__, "--worker", str(roots[label])],
                env=dict(os.environ, TOOLBOX_XLSX_BACKEND="auto"), text=True))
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
    return dict(repeats=repeats, forecast_shape=result["shape"], other_days=720, stages=report,
                parity="worksheet, styles and workbook XML identical")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    paths = parser.add_mutually_exclusive_group(required=True)
    paths.add_argument("--baseline-dir", type=Path)
    paths.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    if args.worker:
        with TemporaryDirectory(prefix="toolbox-publication-") as directory:
            print(json.dumps(trial(args.worker.resolve(), Path(directory))))
    else:
        print(json.dumps(compare(args.baseline_dir.resolve(), args.repeats), indent=2))
