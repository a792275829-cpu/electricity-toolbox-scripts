"""Compare Round-3 Rust migrations: market-table sparse patch, daily-report readers,
500kV workbook stats/pipeline, and fast snapshot_rows readback."""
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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def _make_synthetic_market_table(path: Path) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    market = wb.active
    market.title = "2026年市场情况"
    cost = wb.create_sheet("2026年运行方式及成本")
    start = date(2026, 1, 1)
    for ws, cols in ((market, 87), (cost, 37)):
        ws.append(["日期", *[f"字段{i}" for i in range(1, cols)]])
        for offset in range(300):
            day = start + timedelta(days=offset)
            ws.append([day, *(float(offset + c * 0.5) for c in range(1, cols))])
            ws.cell(offset + 2, 1).number_format = "yyyy-mm-dd"
    for idx in range(3):
        extra = wb.create_sheet(f"附表{idx}")
        for r in range(1, 500):
            extra.append([r, f"项目{idx}", *(r * 0.25 + j for j in range(20))])
    wb.save(path)
    wb.close()
    return path


def _make_synthetic_clearing(path: Path) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "快报"
    ws["A1"] = "厂名"
    ws["B1"] = "分类"
    rows_spec = [
        (3, "分公司", None),
        (4, "汕头", "合计"),
        (5, None, "#1机组"),
        (6, None, "#2机组"),
        (7, None, "#3机组"),
        (8, "海门", "合计"),
        (9, "东莞", "合计"),
        (10, "清远", "合计"),
        (12, "新能源", None),
        (13, "分公司", None),
        (14, "汕头海风", None),
        (15, "鮀莲光伏", None),
        (16, "归湖光伏", None),
    ]
    for r, a, b in rows_spec:
        ws.cell(r, 1, a)
        ws.cell(r, 2, b)
        for c in range(3, 30):
            ws.cell(r, c, float(r * 10 + c))
    da = wb.create_sheet("快报（日前）")
    da["A2"] = "分公司"
    for c in range(6, 9):
        da.cell(2, c, 320.5 + c)
    comp = wb.create_sheet("分公司")
    comp["A6"] = "分公司火电"
    for c, v in ((2, 500.0), (6, 210.0), (7, 5000.0), (8, 250.0), (11, 100.0), (13, -50.0), (14, 40.0)):
        comp.cell(6, c, v)
    for plant in ("汕头", "海门", "东莞"):
        ps = wb.create_sheet(plant)
        ps["A5"] = "实时最低价"
        ps["B5"] = 120.0
        ps["A6"] = "实时最高价"
        ps["B6"] = 680.0
    for idx in range(20):
        extra = wb.create_sheet(f"冗余表{idx}")
        for r in range(1, 250):
            extra.append([r, f"明细{idx}_{r}", *(r + j * 0.1 for j in range(12))])
    wb.save(path)
    wb.close()
    return path


def _make_synthetic_500kv(folder: Path) -> tuple[Path, Path]:
    import openpyxl

    topo = folder / "500kV节点拓扑.md"
    topo.write_text(
        "## 1. 节点\n### 佛山片\n凤城，广南\n### 东莞片\n水乡\n"
        "## 2. 线路\n### 佛山片 - 东莞片\n凤城-水乡\n凤城-广南\n",
        encoding="utf-8",
    )
    prices = folder / "日前节点电价查询(2026-10-12).xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "日前节点电价查询"
    slots = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]
    ws.append(["节点名称", "数据项", *slots])
    ws.append(["其他凤城站500kV", "电价(元/MWh)", *(200.0 + (i % 5) for i in range(96))])
    ws.append(["其他水乡站500kV", "电价(元/MWh)", *(350.0 + (i % 7) for i in range(96))])
    ws.append(["其他广南站500kV", "电价(元/MWh)", *(220.0 + (i % 3) for i in range(96))])
    for idx in range(1500):
        ws.append([f"非500kV节点_{idx}", "电价(元/MWh)", *(250.0 + (idx % 10) for _ in range(96))])
    wb.save(prices)
    wb.close()
    return topo, prices


def run_worker(
    root: Path,
    folder: Path,
    mode: str,
    market: Path,
    clearing: Path,
    topo: Path,
    sec_prices: Path,
    master: Path | None,
):
    sys.path[:0] = [
        str(root),
        str(root / "tools/collection/market_table"),
        str(root / "tools/reporting/morning_report/scripts"),
        str(root / "tools/analysis/section_500kv"),
        str(root / "tools/analysis/section_500kv/src"),
    ]
    os.environ["TOOLBOX_XLSX_BACKEND"] = mode
    os.environ["TOOLBOX_500KV_BACKEND"] = mode

    import update_market_table as umt
    import generate_red_marked_report as grmr
    import build_500kv_map_html as b500
    import run_500kv_analysis as r500
    from toolbox_shared.excel_read import load_snapshot_workbook, read_cell_snapshots

    times = {}
    digests = {}

    # 1. Market table 1-day full batch write + commit + readback
    mt_copy = folder / f"market_{mode}.xlsx"
    shutil.copy2(market, mt_copy)
    t0 = perf_counter()
    with umt.workbook_write_session(mt_copy):
        umt.write_day_ahead_load_values(mt_copy, date(2026, 9, 22), [100.25] * 20, overwrite=True)
        umt.write_day_ahead_market_values(mt_copy, date(2026, 9, 21), [200.5] * 12, overwrite=True)
        umt.write_realtime_market_values(mt_copy, date(2026, 9, 20), [300.75] * 4, overwrite=True)
        umt.write_generation_settlement_values(mt_copy, date(2026, 9, 16), [0.1234] * 12, overwrite=True)
        umt.write_user_settlement_values(mt_copy, date(2026, 9, 16), [500.0] * 7, overwrite=True)
        umt.write_actual_load_values(mt_copy, date(2026, 9, 20), [600.0] * 20, overwrite=True)
        umt.write_unit_cost_price_values(mt_copy, date(2026, 9, 22), [350.5] * 11, overwrite=True)
        umt.write_market_board_online_unit_values(mt_copy, date(2026, 9, 22), [120, 5000.0], overwrite=True)
        umt.write_spot_clearing_unit_count_values(mt_copy, date(2026, 9, 22), [80, 40], overwrite=True)
        umt.copy_previous_day_unit_operation_mode(mt_copy, date(2026, 9, 22), overwrite=True)
    times["market_table_write_commit"] = (perf_counter() - t0) * 1000
    check_cells = [
        ("2026年市场情况", "B266"),
        ("2026年市场情况", "V265"),
        ("2026年运行方式及成本", "N266"),
        ("2026年运行方式及成本", "AA266"),
    ]
    snap = load_snapshot_workbook(mt_copy, check_cells)
    try:
        digests["market_table"] = repr(read_cell_snapshots(snap, check_cells))
    finally:
        snap.close()

    # 2. Daily report clearing inputs + day-ahead summary
    t0 = perf_counter()
    daily = grmr.load_daily_clearing_inputs("2026-09-20", workbook_path=clearing)
    times["report_daily_clearing"] = (perf_counter() - t0) * 1000
    t0 = perf_counter()
    da = grmr.load_day_ahead_clearing_summary("2026-09-20", workbook_path=clearing)
    times["report_day_ahead"] = (perf_counter() - t0) * 1000
    digests["daily_report"] = hashlib.sha256(
        json.dumps({"daily": daily, "da": da}, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()

    # 3. 500kV workbook stats + full pipeline
    t0 = perf_counter()
    st = b500._workbook_stats(sec_prices)
    times["500kv_workbook_stats"] = (perf_counter() - t0) * 1000
    t0 = perf_counter()
    res = r500.generate_blockage_map(topo, sec_prices, folder / f"500kv_{mode}")
    times["500kv_full_pipeline"] = (perf_counter() - t0) * 1000
    digests["500kv"] = {
        "stats": st,
        "kept": res.kept_rows,
        "removed": res.removed_rows,
        "edges": res.flagged_edges,
        "intervals": res.flagged_intervals,
    }

    # 4. Snapshot readback on large forecast master (when provided)
    if master is not None and master.exists():
        reqs = [("整合数据", "A1"), ("整合数据", "A2"), ("整合数据", "C50000"), ("整合数据", "BC97441")]
        t0 = perf_counter()
        wb = load_snapshot_workbook(master, reqs)
        vals = read_cell_snapshots(wb, reqs)
        wb.close()
        times["forecast_snapshot_readback"] = (perf_counter() - t0) * 1000
        digests["snapshot"] = repr(sorted(vals.items()))

    return dict(times=times, digests=digests)


def compare(baseline: Path | None, repeats: int, real: bool):
    with TemporaryDirectory(prefix="toolbox-r3-inputs-") as input_tmp:
        input_dir = Path(input_tmp)
        if real:
            samples = ROOT / ".toolbox/migration-sample-source"
            market = samples / "market-table/现货统调市场出清、结算数据2026.xlsx"
            clearing = samples / "report/出清情况（分公司2026.9.20).xlsx"
            topo = samples / "section-analysis/500kV节点拓扑.md"
            sec_prices = samples / "section-analysis/日前节点电价查询(2026-10-12).xlsx"
            master = ROOT / "tools/analysis/guangdong_price/输出/广东电价数据总表.xlsx"
        else:
            market = _make_synthetic_market_table(input_dir / "market_synth.xlsx")
            clearing = _make_synthetic_clearing(input_dir / "clearing_synth.xlsx")
            topo, sec_prices = _make_synthetic_500kv(input_dir)
            master = None

        specs = (
            {"before": (baseline, "auto"), "after": (ROOT, "auto")}
            if baseline is not None
            else {"before": (ROOT, "python"), "after": (ROOT, "rust")}
        )
        reference = None
        timings = {}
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
                    "--market",
                    str(market),
                    "--clearing",
                    str(clearing),
                    "--topo",
                    str(topo),
                    "--sec-prices",
                    str(sec_prices),
                    *(["--master", str(master)] if master else []),
                ]
                result = json.loads(subprocess.check_output(cmd, text=True))
                if reference is None:
                    reference = result["digests"]
                elif reference != result["digests"]:
                    raise AssertionError(f"{label}: output parity mismatch\n{reference}\n!=\n{result['digests']}")
                if i > 0:
                    for stage, ms in result["times"].items():
                        timings.setdefault(stage, {"before": [], "after": []})[label].append(ms)
        stages = {}
        for stage, vals in timings.items():
            b, a = median(vals["before"]), median(vals["after"])
            stages[stage] = dict(before_ms=round(b, 1), after_ms=round(a, 1), speedup=round(b / a, 2))
        return dict(
            repeats=repeats,
            mode="real" if real else "synthetic",
            comparison="baseline_dir(auto)" if baseline else "python_vs_rust",
            stages=stages,
            parity="100% identical",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=None)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--mode", default="auto", help=argparse.SUPPRESS)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--market", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--clearing", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--topo", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--sec-prices", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--master", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        import contextlib, io

        with TemporaryDirectory(prefix="toolbox-r3-bench-") as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                payload = run_worker(
                    args.worker.resolve(),
                    Path(tmp),
                    args.mode,
                    args.market,
                    args.clearing,
                    args.topo,
                    args.sec_prices,
                    args.master,
                )
            print(json.dumps(payload))
    else:
        print(
            json.dumps(
                compare(args.baseline_dir.resolve() if args.baseline_dir else None, args.repeats, args.real),
                indent=2,
                ensure_ascii=False,
            )
        )
