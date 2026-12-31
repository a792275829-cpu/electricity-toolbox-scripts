"""Compare Round-4 Rust migrations: WPS sheet/range streaming read, spot-price &
transaction-info sparse XML patching, 24MB forecast frame/feature optimizations,
and 500kV streaming deduplication filter."""
from __future__ import annotations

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


def _make_synthetic_inputs(folder: Path) -> dict[str, Path]:
    import numpy as np
    import openpyxl
    import pandas as pd

    sys.path[:0] = [str(ROOT), str(ROOT / "tools/analysis/guangdong_price"), str(ROOT / "tools/collection/transaction_info")]
    import update_gdfire_data as ug
    import update_transaction_info as uti

    # 1. Forecast master (365 days x 96 slots = 35,040 rows x 26 cols)
    rng = np.random.default_rng(2026)
    dates = pd.date_range("2025-01-01", periods=365)
    slots = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]
    src_df = pd.DataFrame({
        "日期": dates.repeat(96),
        "时刻": slots * 365,
        "全省日前平均电价": np.round(rng.normal(320, 45, 365 * 96), 2),
        "日前统调负荷(MW)": np.round(rng.normal(95000, 8000, 365 * 96), 2),
        "日前风电出力(MW)": np.round(rng.uniform(500, 5000, 365 * 96), 2),
        "日前光伏出力(MW)": np.round(rng.uniform(0, 6000, 365 * 96), 2),
        "日前B类竞价空间(MW)": np.round(rng.normal(60000, 5000, 365 * 96), 2),
    })
    for col_idx in range(18):
        src_df[f"指标{col_idx}"] = np.round(rng.normal(300, 50, len(src_df)), 2)
    master = folder / "master_synth.xlsx"
    ug.write_large_xlsx(src_df, master, "整合数据")

    # 2. Spot price workbook
    spot = folder / "spot_synth.xlsx"
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    start = date(2026, 1, 1)
    for title in ("日前价格", "实时价格"):
        ws = wb.create_sheet(title)
        ws.append(["日期", *[f"{h}时" for h in range(1, 25)]])
        for offset in range(250):
            r = offset + 2
            ws.cell(r, 1, start + timedelta(days=offset)).number_format = "yyyy-mm-dd"
            for col in range(2, 26):
                c = ws.cell(r, col, round(250.0 + (offset + col) * 0.25, 2))
                c.number_format = "0.00"
    extra = wb.create_sheet("价格特性分析")
    for r in range(1, 300):
        extra.append([r, f"分析{r}", *(r * 0.5 + j for j in range(12))])
    wb.save(spot)
    wb.close()

    # 3. Transaction info workbook (60 groups x 10 rows)
    tx = folder / "tx_synth.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    cats = uti.CATEGORY_ORDER
    ws.append(["序号", "备注", "日前日期", "类别", "峰", "谷", "平", "均", "", "实际日期", "类别", "峰", "谷", "平", "均", "差值"])
    row_cursor = 2
    for g in range(60):
        da_d = date(2026, 7, 1) + timedelta(days=g)
        ac_d = da_d - timedelta(days=3)
        for off, cat in enumerate(cats):
            r = row_cursor + off
            if off == 0:
                ws.cell(r, 3, da_d).number_format = "yyyy-mm-dd"
                ws.cell(r, 10, ac_d).number_format = "yyyy-mm-dd"
            ws.cell(r, 4, cat)
            ws.cell(r, 11, cat)
            if cat != "西电":
                for ci in range(5, 9):
                    ws.cell(r, ci, float(1000 + g + ci))
            for ci in range(12, 16):
                ws.cell(r, ci, float(1010 + g + ci))
            ws.cell(r, 16, f"=L{r}-E{r}" if cat != "西电" else f"=L{r}")
        ws.merge_cells(start_row=row_cursor, start_column=3, end_row=row_cursor + 9, end_column=3)
        ws.merge_cells(start_row=row_cursor, start_column=10, end_row=row_cursor + 9, end_column=10)
        row_cursor += 10
    wb.save(tx)
    wb.close()

    # 4. 500kV topology + prices (1500 non-500kV + 30 matched)
    topo = folder / "500kV节点拓扑.md"
    topo.write_text(
        "## 1. 节点\n### 佛山片\n凤城，广南，顺德\n### 东莞片\n水乡，横沥\n"
        "## 2. 线路\n### 佛山片 - 东莞片\n凤城-水乡\n凤城-广南\n顺德-横沥\n",
        encoding="utf-8",
    )
    sec_prices = folder / "日前节点电价查询(2026-10-12).xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "日前节点电价查询"
    ws.append(["节点名称", "数据项", *slots])
    for name in ("其他凤城站500kV", "其他水乡站500kV", "其他广南站500kV", "顺德开关站(500kV)", "其他横沥变500kV"):
        ws.append([name, "电价(元/MWh)", *(round(220.0 + (i % 9) * 1.25, 2) for i in range(96))])
    for idx in range(1500):
        ws.append([f"非500kV节点_{idx}220kV", "电价(元/MWh)", *(250.0 + (idx % 10) for _ in range(96))])
    wb.save(sec_prices)
    wb.close()

    return {"master": master, "spot": spot, "tx": tx, "topo": topo, "sec_prices": sec_prices}


def _workbook_cell_digest(path: Path, sheets: tuple[str, ...]) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    h = hashlib.sha256()
    try:
        for name in sheets:
            ws = wb[name]
            for row in ws.iter_rows(values_only=False):
                h.update(repr([(getattr(c, "coordinate", None), c.value, c.number_format) for c in row]).encode())
    finally:
        wb.close()
    return h.hexdigest()


def run_worker(
    root: Path,
    folder: Path,
    mode: str,
    master: Path,
    spot: Path,
    tx: Path,
    topo: Path,
    sec_prices: Path,
    clearing: Path | None,
):
    sys.path[:0] = [
        str(root),
        str(root / "tools/analysis/guangdong_price"),
        str(root / "tools/collection/spot_price"),
        str(root / "tools/collection/transaction_info"),
        str(root / "tools/analysis/section_500kv"),
        str(root / "tools/analysis/section_500kv/src"),
    ]
    os.environ["TOOLBOX_XLSX_BACKEND"] = mode
    os.environ["TOOLBOX_500KV_BACKEND"] = mode
    os.environ["TOOLBOX_FEATURE_BACKEND"] = mode

    import re
    import openpyxl
    from toolbox_shared import wps_service as wps, native_excel
    import update_gdfire_data as ug
    from gd_price_forecast import features as gd_features
    import update_spot_prices as usp
    import update_transaction_info as uti
    import deduplicate_500kv_prices as d500

    times: dict[str, float] = {}
    digests: dict[str, object] = {}

    # 1. WPS sheet names + range read on large master (and 1MB clearing if available)
    t0 = perf_counter()
    master_sheets = wps.read_excel_sheet_names(master)
    times["wps_sheet_names_large"] = (perf_counter() - t0) * 1000
    t0 = perf_counter()
    master_range = wps.read_excel_ranges(master, [("整合数据", "A1:Z500")])
    times["wps_read_ranges_large"] = (perf_counter() - t0) * 1000
    digests["wps_large"] = hashlib.sha256(
        json.dumps({"sheets": master_sheets, "range": master_range}, ensure_ascii=False, default=str).encode()
    ).hexdigest()

    if clearing is not None and clearing.exists():
        reqs = [("快报", "A1:Z30"), ("分公司", "A1:P30"), ("汕头", "A1:P30"), ("海门", "A1:P30")]
        t0 = perf_counter()
        cl_res = wps.read_excel_ranges(clearing, reqs)
        times["wps_read_ranges_1mb"] = (perf_counter() - t0) * 1000
        digests["wps_1mb"] = hashlib.sha256(
            json.dumps(cl_res, ensure_ascii=False, default=str).encode()
        ).hexdigest()

    # 2. Spot price update: extend 10 new dates + patch values
    spot_sheets = usp.xlsx_sheet_paths(spot)
    target_sheet = "日前价格" if "日前价格" in spot_sheets else list(spot_sheets.keys())[0]
    with ZipFile(spot) as zf:
        row_nums = [int(m) for m in re.findall(rb'<row\b[^>]*\br="(\d+)"', zf.read(spot_sheets[target_sheet]))]
        last_r = max(row_nums)
    wb_ep = openpyxl.load_workbook(spot, read_only=True, data_only=False)
    epoch = wb_ep.epoch
    wb_ep.close()
    ext = {target_sheet: {last_r + 1 + i: date(2026, 12, 1) + timedelta(days=i) for i in range(10)}}
    ch = {target_sheet: {last_r + 1 + i: tuple(300.0 + j * 0.5 for j in range(24)) for i in range(10)}}
    spot_out = folder / f"spot_{mode}.xlsx"
    t0 = perf_counter()
    usp.patch_xlsx_values(spot, spot_out, ch, date_extensions=ext, epoch=epoch)
    times["spot_patch_extend_10d"] = (perf_counter() - t0) * 1000
    digests["spot_patch"] = _workbook_cell_digest(spot_out, (target_sheet,))

    # 3. Transaction info update: append 10 days (100 rows + formulas + merges)
    tail = uti.inspect_workbook_tail(tx)
    pairs10 = tuple(
        uti.DailyLoadPair(
            day_ahead_date=tail.day_ahead_date + timedelta(days=i + 1),
            actual_date=tail.actual_date + timedelta(days=i + 1),
            day_ahead={c: (1000.0 + i, 2000.0, 1500.0, 100.0) for c in uti.CATEGORY_ORDER if c != "西电"},
            actual={c: (1010.0 + i, 2010.0, 1510.0, 105.0) for c in uti.CATEGORY_ORDER},
        )
        for i in range(10)
    )
    tx_out = folder / f"tx_{mode}.xlsx"
    appended_formulas: dict[str, str] = {}
    t0 = perf_counter()
    bounds = uti._write_patched_workbook(
        tx, tx_out, template_start=tail.start_row, pairs=pairs10, appended_formulas=appended_formulas
    )
    times["tx_patch_append_10d"] = (perf_counter() - t0) * 1000
    digests["tx_patch"] = {
        "bounds": list(bounds),
        "formulas": sorted(appended_formulas.items()),
        "cells": _workbook_cell_digest(tx_out, (uti.SHEET_NAME,)),
    }

    # 4. 500kV deduplication filter
    dedup_out = folder / f"500kv_{mode}.xlsx"
    t0 = perf_counter()
    dres = d500.process_workbook(sec_prices, dedup_out, topo)
    times["500kv_deduplicate"] = (perf_counter() - t0) * 1000
    digests["500kv"] = {
        "kept": dres.kept_rows,
        "removed": dres.removed_rows,
        "sheets": dres.processed_sheets,
        "cells": _workbook_cell_digest(dedup_out, tuple(openpyxl.load_workbook(dedup_out, read_only=True).sheetnames)),
    }

    # 5. Forecast master read + write + features
    t0 = perf_counter()
    df = native_excel.read_model_frame(master)
    times["forecast_read"] = (perf_counter() - t0) * 1000
    out_master = folder / f"master_{mode}.xlsx"
    t0 = perf_counter()
    ug.write_large_xlsx(df, out_master, "整合数据", format_source=master)
    times["forecast_write"] = (perf_counter() - t0) * 1000
    t0 = perf_counter()
    X, y, _ = gd_features.build_features(df, exogenous_mode="lagged", supply=True, holidays=True)
    times["forecast_features"] = (perf_counter() - t0) * 1000
    digests["forecast"] = {
        "shape": list(df.shape),
        "feat_shape": list(X.shape),
        "feat_sum": round(float(X.select_dtypes("number").sum().sum()), 4),
        "y_sum": round(float(y.sum()), 4),
    }

    return {"times": times, "digests": digests}


def compare(baseline: Path | None, repeats: int, real: bool):
    with TemporaryDirectory(prefix="toolbox-r4-inputs-") as input_tmp:
        input_dir = Path(input_tmp)
        if real:
            samples = ROOT / ".toolbox/migration-sample-source"
            master = ROOT / "tools/analysis/guangdong_price/输出/广东电价数据总表.xlsx"
            spot = samples / "spot-price/2026年现货价格分析-海风.xlsx"
            tx = samples / "transaction-info/交易系统信息收集20260901.xlsx"
            topo = samples / "section-analysis/500kV节点拓扑.md"
            sec_prices = samples / "section-analysis/日前节点电价查询(2026-10-12).xlsx"
            clearing = samples / "market-report/出清情况（分公司2026.9.22).xlsx"
        else:
            synth = _make_synthetic_inputs(input_dir)
            master = synth["master"]
            spot = synth["spot"]
            tx = synth["tx"]
            topo = synth["topo"]
            sec_prices = synth["sec_prices"]
            clearing = None

        specs = (
            {"before": (baseline, "auto"), "after": (ROOT, "auto")}
            if baseline is not None
            else {"before": (ROOT, "python"), "after": (ROOT, "rust")}
        )
        reference = None
        timings: dict[str, dict[str, list[float]]] = {}
        for i in range(repeats + 1):
            for label in (("before", "after") if i % 2 == 0 else ("after", "before")):
                root_dir, mode = specs[label]
                cmd = [
                    sys.executable,
                    __file__,
                    "--worker",
                    str(root_dir),
                    "--mode",
                    mode,
                    "--master",
                    str(master),
                    "--spot",
                    str(spot),
                    "--tx",
                    str(tx),
                    "--topo",
                    str(topo),
                    "--sec-prices",
                    str(sec_prices),
                    *(["--clearing", str(clearing)] if clearing else []),
                ]
                result = json.loads(subprocess.check_output(cmd, text=True))
                if reference is None:
                    reference = result["digests"]
                elif reference != result["digests"]:
                    raise AssertionError(
                        f"{label}: output parity mismatch\n{reference}\n!=\n{result['digests']}"
                    )
                if i > 0:
                    for stage, ms in result["times"].items():
                        timings.setdefault(stage, {"before": [], "after": []})[label].append(ms)
        stages = {}
        for stage, vals in timings.items():
            b, a = median(vals["before"]), median(vals["after"])
            stages[stage] = {
                "before_ms": round(b, 1),
                "after_ms": round(a, 1),
                "speedup": round(b / a, 2),
            }
        return {
            "repeats": repeats,
            "mode": "real" if real else "synthetic",
            "comparison": "baseline_dir(auto)" if baseline else "python_vs_rust",
            "stages": stages,
            "parity": "100% identical",
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=None)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--mode", default="auto", help=argparse.SUPPRESS)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--master", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--spot", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--tx", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--topo", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--sec-prices", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--clearing", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        import contextlib, io

        with TemporaryDirectory(prefix="toolbox-r4-bench-") as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                payload = run_worker(
                    args.worker.resolve(),
                    Path(tmp),
                    args.mode,
                    args.master,
                    args.spot,
                    args.tx,
                    args.topo,
                    args.sec_prices,
                    args.clearing,
                )
            print(json.dumps(payload))
    else:
        print(
            json.dumps(
                compare(
                    args.baseline_dir.resolve() if args.baseline_dir else None,
                    args.repeats,
                    args.real,
                ),
                indent=2,
                ensure_ascii=False,
            )
        )
