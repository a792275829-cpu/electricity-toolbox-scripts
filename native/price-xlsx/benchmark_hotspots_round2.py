"""Compare forecast binary frame I/O, power-benefit update, and market-report styled reads."""
import argparse
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]


def _make_synthetic_benefit(path: Path) -> Path:
    import openpyxl
    from openpyxl.styles import Border, Side

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for month in range(3, 13):
        ws = wb.create_sheet(f"{month}月份")
        for col, label in {"C": "功率预测", "R": "功率预测", "L": "日前电量", "N": "上网电量", "M": "日前电价", "O": "实时电价"}.items():
            ws[f"{col}2"] = label
        row = 4
        for day_num in range(1, 29):
            ws.cell(row, 1, datetime(2026, month, day_num)).number_format = "yyyy-mm-dd"
            ws.merge_cells(start_row=row, start_column=1, end_row=row + 23, end_column=1)
            ws.cell(row + 23, 1).border = Border(bottom=Side(style="thin", color="000000"))
            for hour in range(24):
                r = row + hour
                ws.cell(r, 2, f"{hour}:00")
                for col in ("C", "R", "L", "N", "M", "O"):
                    ws[f"{col}{r}"] = float(day_num + hour)
                    ws[f"{col}{r}"].number_format = "0.0000"
                for extra_col in ("D", "E", "F", "G", "H", "I", "J", "K", "P", "Q", "S", "T"):
                    ws[f"{extra_col}{r}"] = f"=C{r}+1"
            row += 25
    wb.save(path)
    wb.close()
    return path


def _make_synthetic_clearing(path: Path) -> Path:
    import openpyxl
    from openpyxl.styles import Border, Font, PatternFill, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "新"
    ws["A4"] = "日前市场简析：测试"
    ws["A6"] = datetime(2026, 9, 22)
    ws["A6"].number_format = "yyyy-mm-dd"
    ws["A7"] = "单位"
    ws["B7"] = "日前出清"
    ws.merge_cells("B7:C7")
    ws["B8"] = "电量"
    ws["C8"] = "电价"
    ws["A9"] = "分公司"
    ws["B9"] = 1234.5
    ws["C9"] = 345.67
    ws["B7"].font = Font(bold=True)
    ws["C7"].border = Border(right=Side(style="thin", color="000000"))
    ws["B9"].fill = PatternFill("solid", fgColor="FFF2CC")
    ws["A68"] = "实时市场简析：测试"
    ws.row_dimensions[10].hidden = True
    for idx in range(25):
        extra = wb.create_sheet(f"中长期附表{idx}")
        for r in range(1, 200):
            extra.append([r, f"机组{idx}", *(r * 0.5 + j for j in range(12))])
    wb.save(path)
    wb.close()
    return path


def run_worker(root: Path, folder: Path, master: Path, benefit: Path, clearing: Path, real_mode: bool):
    import openpyxl

    sys.path[:0] = [
        str(root),
        str(root / "tools/analysis/guangdong_price"),
        str(root / "tools/collection/power_benefit"),
        str(root / "tools/collection/spot_price"),
        str(root / "tools/reporting/market_report"),
    ]
    os.environ["TOOLBOX_XLSX_BACKEND"] = "auto"

    from toolbox_shared.native_excel import native_binary, read_model_frame
    from toolbox_shared.native_write import read_table_layout
    import update_gdfire_data as ug
    import update_power_benefit as pb
    from gd_power_report import company_clearing_xlsx as cc, full_day_clearing_xlsx as fdc, workbook_reader as wr

    if not native_binary() or not native_binary().resolve().is_relative_to(root):
        raise RuntimeError("Build the Rust helper in both source trees first")

    times = {}
    digests = {}

    # 1. Forecast master read + write
    t0 = perf_counter()
    df = read_model_frame(master)
    times["forecast_read"] = (perf_counter() - t0) * 1000
    out_master = folder / "master_out.xlsx"
    t0 = perf_counter()
    ug.write_large_xlsx(df, out_master, "整合数据", format_source=master)
    times["forecast_write"] = (perf_counter() - t0) * 1000
    with ZipFile(out_master) as zf:
        digests["forecast"] = {
            n: hashlib.sha256(zf.read(n)).hexdigest()
            for n in ("xl/worksheets/sheet1.xml", "xl/styles.xml", "xl/workbook.xml")
        }

    # 2. Power benefit inspect + prepare
    benefit_copy = folder / "海风博弈收益统计-新-run.xlsx"
    shutil.copy2(benefit, benefit_copy)
    target_day = date(2026, 9, 20)
    t0 = perf_counter()
    plan = pb.inspect_workbook(benefit_copy, start_date=target_day, end_date=target_day, overwrite=True)
    times["benefit_inspect"] = (perf_counter() - t0) * 1000
    series = {target_day: {k: tuple(float(i + 1.25) for i in range(24)) for k in pb.FIELDS}}
    t0 = perf_counter()
    prep = pb.prepare_workbook(plan, series)
    times["benefit_prepare"] = (perf_counter() - t0) * 1000
    with ZipFile(prep.temporary) as zf:
        digests["benefit"] = {n: hashlib.sha256(zf.read(n)).hexdigest() for n in zf.namelist()}
    prep.temporary.unlink(missing_ok=True)

    # 3. Market report styled read
    if real_mode:
        t0 = perf_counter()
        daily = cc.parse_daily_report_workbook(clearing)
        times["report_daily"] = (perf_counter() - t0) * 1000
        t0 = perf_counter()
        full_day = fdc.read_full_day_clearing_table(clearing, date(2026, 9, 22))
        times["report_full_day"] = (perf_counter() - t0) * 1000
        digests["report"] = hashlib.sha256(
            json.dumps({"daily": daily, "full_day": full_day}, ensure_ascii=False, sort_keys=True, default=str).encode()
        ).hexdigest()
    else:
        t0 = perf_counter()
        wb = wr.load_workbook(clearing, data_only=True, read_only=False)
        model = cc._table_model(wb["新"], "A6:C10", cc._theme_colors(wb))
        wb.close()
        times["report_styled_open"] = (perf_counter() - t0) * 1000
        digests["report"] = hashlib.sha256(json.dumps(model, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    return dict(times=times, digests=digests)


def compare(baseline: Path, repeats: int, real: bool):
    with TemporaryDirectory(prefix="toolbox-r2-inputs-") as input_tmp:
        input_dir = Path(input_tmp)
        if real:
            master = ROOT / "tools/analysis/guangdong_price/输出/广东电价数据总表.xlsx"
            benefit = ROOT / "tools/collection/power_benefit/输出/海风博弈收益统计-新-验证副本.xlsx"
            clearing = ROOT / ".toolbox/migration-sample-source/market-report/出清情况（分公司2026.9.22).xlsx"
        else:
            import numpy as np
            import pandas as pd
            sys.path[:0] = [str(ROOT), str(ROOT / "tools/analysis/guangdong_price")]
            import update_gdfire_data as ug

            rng = np.random.default_rng(2026)
            dates = pd.date_range("2025-01-01", periods=365)
            slots = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]
            src_df = pd.DataFrame({"日期": dates.repeat(96), "时刻": slots * 365})
            for col_idx in range(24):
                src_df[f"指标{col_idx}"] = rng.normal(300, 50, len(src_df))
            master = input_dir / "master_synth.xlsx"
            ug.write_large_xlsx(src_df, master, "整合数据")
            benefit = _make_synthetic_benefit(input_dir / "海风博弈收益统计-新.xlsx")
            clearing = _make_synthetic_clearing(input_dir / "出清情况（分公司2026.9.22).xlsx")

        roots = {"before": baseline, "after": ROOT}
        reference = None
        timings = {}
        for i in range(repeats + 1):
            for label in (("before", "after") if i % 2 == 0 else ("after", "before")):
                cmd = [
                    sys.executable, __file__, "--worker", str(roots[label]),
                    "--master", str(master),
                    "--benefit", str(benefit),
                    "--clearing", str(clearing),
                    *(["--real"] if real else []),
                ]
                result = json.loads(subprocess.check_output(cmd, text=True))
                if reference is None:
                    reference = result["digests"]
                elif reference != result["digests"]:
                    raise AssertionError(f"{label}: output parity mismatch")
                if i > 0:
                    for stage, ms in result["times"].items():
                        timings.setdefault(stage, {"before": [], "after": []})[label].append(ms)
        stages = {}
        for stage, vals in timings.items():
            b, a = median(vals["before"]), median(vals["after"])
            stages[stage] = dict(before_ms=round(b, 1), after_ms=round(a, 1), speedup=round(b / a, 2))
        return dict(repeats=repeats, mode="real" if real else "synthetic", stages=stages, parity="100% SHA-256 identical")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--baseline-dir", type=Path)
    group.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--real", action="store_true", help="Use real local workbooks when available")
    parser.add_argument("--master", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--benefit", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--clearing", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        with TemporaryDirectory(prefix="toolbox-r2-bench-") as tmp:
            print(json.dumps(run_worker(args.worker.resolve(), Path(tmp), args.master, args.benefit, args.clearing, args.real)))
    else:
        print(json.dumps(compare(args.baseline_dir.resolve(), args.repeats, args.real), indent=2, ensure_ascii=False))
