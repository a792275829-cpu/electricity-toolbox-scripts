"""Compare Round-5 Rust migrations: chart_score + file-backed RGB/masks transport,
and single-pass XML cells.rs + parallel read_cells_many."""
from __future__ import annotations

import argparse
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

ROOT = Path(__file__).resolve().parents[2]


def _make_synthetic_inputs(folder: Path) -> dict[str, object]:
    import numpy as np
    import openpyxl
    from PIL import Image

    # 1. Synthetic 1800x950 RGB quote chart (~5.1 MB raw RGB)
    width, height = 1800, 950
    arr = np.full((height, width, 3), 255, dtype=np.uint8)
    for i in range(11):
        y = 80 + i * 75
        arr[y, 120 : width - 120] = (200, 200, 200)
    baseline = 80 + 10 * 75
    for b in range(28):
        x0 = 150 + b * 52
        if x0 + 22 >= width - 120:
            break
        top = max(90, baseline - 520 + (b * 17) % 380)
        mid = min(baseline, top + 180)
        arr[top:mid, x0 : x0 + 22] = (25, 65, 215)
        arr[mid:baseline, x0 : x0 + 22] = (210, 45, 50)
        if b < 10:
            arr[max(85, top - 60) : top, x0 : x0 + 22] = (45, 175, 65)
    chart_png = folder / "chart_synth.png"
    Image.fromarray(arr, mode="RGB").save(chart_png)

    # 2. 6 multi-sheet clearing-style workbooks (each ~4 sheets x 400 rows x 15 cols)
    books: list[Path] = []
    for bi in range(6):
        p = folder / f"clearing_{bi}.xlsx"
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for si in range(4):
            ws = wb.create_sheet(f"机组表{si + 1}")
            ws.append(["日期", "时刻", *[f"指标{c}" for c in range(1, 14)]])
            for r in range(2, 402):
                ws.append([
                    f"2026-10-{(bi % 28) + 1:02d}",
                    f"{(r % 24):02d}:{(r % 4) * 15:02d}",
                    *[round(200.0 + bi + si + r * 0.1 + c * 0.25, 2) for c in range(13)],
                ])
        wb.save(p)
        wb.close()
        books.append(p)
    return {"chart_png": chart_png, "books": books}


def run_worker(
    root: Path,
    mode: str,
    chart_path: Path | None,
    pdf_path: Path | None,
    single_book: Path,
    many_books: list[Path],
    frame_book: Path,
):
    sys.path[:0] = [str(root), str(root / "tools/collection/daily_pdf_parser")]
    os.environ["TOOLBOX_XLSX_BACKEND"] = mode
    os.environ["TOOLBOX_COMPUTE_BACKEND"] = mode

    import numpy as np
    from PIL import Image
    from gd_pdf_tool import parser
    from toolbox_shared import native_compute as compute
    from toolbox_shared import native_excel as native

    timings: dict[str, float] = {}
    digests: dict[str, str] = {}

    if pdf_path is not None and pdf_path.is_file():
        # Extract the real chart image once outside timing for kernel-level benchmarks
        chart_img, _ = parser.extract_quote_chart_image(pdf_path)
    else:
        assert chart_path is not None
        chart_img = Image.open(chart_path).convert("RGB")
    arr = np.array(chart_img)

    # 1. chart_score (candidate scoring)
    with compute.native_session():
        t0 = perf_counter()
        score = parser._score_quote_chart_candidate(chart_img)
        timings["chart_score"] = (perf_counter() - t0) * 1000
    digests["chart_score"] = f"{score:.10f}"

    # 2. chart_scan
    with compute.native_session():
        t0 = perf_counter()
        masks, top_y, baseline_y, spacing = parser._chart_inputs(arr)
        timings["chart_scan"] = (perf_counter() - t0) * 1000
    digests["chart_scan"] = hashlib.sha256(
        f"{top_y},{baseline_y},{spacing:.6f},{int(masks['blue'].sum())},{int(masks['red'].sum())},{int(masks['green'].sum())}".encode()
    ).hexdigest()

    # 3. chart_bars (via _detect_category_geometry + _measure_pixel_counts)
    first_c, x_sp, half_w, _, cat_cnt, _ = parser._detect_category_geometry(arr, masks, top_y, baseline_y)
    with compute.native_session():
        t0 = perf_counter()
        counts = parser._measure_pixel_counts(arr, masks, top_y, baseline_y, first_c, x_sp, half_w, cat_cnt)
        timings["chart_bars"] = (perf_counter() - t0) * 1000
    digests["chart_bars"] = hashlib.sha256(
        repr([(round(a, 6), round(b, 6), round(c, 6)) for a, b, c in counts]).encode()
    ).hexdigest()

    # 4. End-to-end PDF parse (when real PDF is supplied)
    if pdf_path is not None and pdf_path.is_file():
        t0 = perf_counter()
        parsed = parser.parse_pdf(pdf_path)
        timings["pdf_parse_e2e"] = (perf_counter() - t0) * 1000
        digests["pdf_parse_e2e"] = hashlib.sha256(
            repr([(r.interval, r.coal, r.gas, r.renewable) for r in parsed.rows]).encode()
        ).hexdigest()

    # 5. read_cells (single workbook)
    t0 = perf_counter()
    wb = native.load_value_workbook(single_book, data_only=True, read_only=True)
    h = hashlib.sha256()
    for ws in wb.worksheets:
        h.update(ws.title.encode())
        for row in ws.iter_rows(values_only=True):
            h.update(repr(row).encode())
    wb.close()
    timings["read_cells_single"] = (perf_counter() - t0) * 1000
    digests["read_cells_single"] = h.hexdigest()

    # 6. read_cells_many (batch prefetch)
    t0 = perf_counter()
    h = hashlib.sha256()
    with native.prefetch_workbooks(many_books):
        for path in many_books:
            wb = native.load_value_workbook(path, data_only=True, read_only=True)
            for ws in wb.worksheets:
                h.update(ws.title.encode())
                for row in ws.iter_rows(values_only=True):
                    h.update(repr(row).encode())
            wb.close()
    timings["read_cells_many"] = (perf_counter() - t0) * 1000
    digests["read_cells_many"] = h.hexdigest()

    # 7. read_frame (pipe transport -> cells::frame single-pass path)
    old_transport = os.environ.get("TOOLBOX_FRAME_TRANSPORT")
    os.environ["TOOLBOX_FRAME_TRANSPORT"] = "pipe"
    try:
        t0 = perf_counter()
        df = native.read_model_frame(frame_book)
        timings["read_frame_cells"] = (perf_counter() - t0) * 1000
        digests["read_frame_cells"] = hashlib.sha256(
            f"{df.shape}:{list(df.columns)}:{df.head(5).to_json()}".encode()
        ).hexdigest()
    finally:
        if old_transport is None:
            os.environ.pop("TOOLBOX_FRAME_TRANSPORT", None)
        else:
            os.environ["TOOLBOX_FRAME_TRANSPORT"] = old_transport

    print(json.dumps({"timings": timings, "digests": digests}, ensure_ascii=False))


def _invoke_worker(root: Path, mode: str, args_extra: list[str]) -> dict:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--root",
        str(root),
        "--mode",
        mode,
        *args_extra,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout.strip().splitlines()[-1])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--baseline-dir", type=Path, default=None)
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--mode", default="rust")
    ap.add_argument("--chart", type=Path, default=None)
    ap.add_argument("--pdf", type=Path, default=None)
    ap.add_argument("--single-book", type=Path, default=None)
    ap.add_argument("--many-books", nargs="*", type=Path, default=[])
    ap.add_argument("--frame-book", type=Path, default=None)
    args = ap.parse_args()

    if args.worker:
        run_worker(
            args.root,
            args.mode,
            args.chart,
            args.pdf,
            args.single_book,
            args.many_books,
            args.frame_book,
        )
        return

    with TemporaryDirectory(prefix="bench-r5-") as tmp:
        folder = Path(tmp)
        worker_args: list[str] = []
        if args.real:
            pdf = ROOT / ".toolbox/migration-sample-source/daily-pdf-parser/广东电力现货市场2026年10月运行日报（10.11）.pdf"
            single = ROOT / ".toolbox/migration-sample-source/trade-analysis/出清情况（分公司2026.10.11).xlsx"
            real_three = [
                ROOT / ".toolbox/migration-sample-source/market-report/出清情况（分公司2026.9.20).xlsx",
                ROOT / ".toolbox/migration-sample-source/market-report/出清情况（分公司2026.9.21).xlsx",
                ROOT / ".toolbox/migration-sample-source/market-report/出清情况（分公司2026.9.22).xlsx",
            ]
            # Copy to 9 distinct paths to benchmark a 9-day batch without cache dedup
            many: list[Path] = []
            for rep in range(3):
                for idx, src in enumerate(real_three):
                    dst = folder / f"day_{rep}_{idx}.xlsx"
                    shutil.copy2(src, dst)
                    many.append(dst)
            frame_book = ROOT / ".toolbox/migration-sample-source/market-table/现货统调市场出清、结算数据2026.xlsx"
            worker_args = [
                "--pdf", str(pdf),
                "--single-book", str(single),
                "--many-books", *[str(p) for p in many],
                "--frame-book", str(frame_book),
            ]
        else:
            synth = _make_synthetic_inputs(folder)
            books: list[Path] = synth["books"]  # type: ignore[assignment]
            worker_args = [
                "--chart", str(synth["chart_png"]),
                "--single-book", str(books[0]),
                "--many-books", *[str(p) for p in books],
                "--frame-book", str(books[0]),
            ]

        before_root = args.baseline_dir or ROOT
        before_mode = "rust" if args.baseline_dir else "python"
        after_root = ROOT
        after_mode = "rust"

        before_runs: list[dict] = []
        after_runs: list[dict] = []
        for i in range(args.repeats):
            if i % 2 == 0:
                before_runs.append(_invoke_worker(before_root, before_mode, worker_args))
                after_runs.append(_invoke_worker(after_root, after_mode, worker_args))
            else:
                after_runs.append(_invoke_worker(after_root, after_mode, worker_args))
                before_runs.append(_invoke_worker(before_root, before_mode, worker_args))

        keys = list(after_runs[0]["timings"].keys())
        label_b = "baseline(R4)" if args.baseline_dir else "python"
        label_a = "after(R5)"
        print(f"Benchmark ({'real' if args.real else 'synthetic'}, repeats={args.repeats}): {label_b} vs {label_a}")
        print(f"{'Stage':<22} {label_b:>14} {label_a:>14} {'Speedup':>10} {'Parity':>8}")
        print("-" * 74)
        total_b = 0.0
        total_a = 0.0
        all_ok = True
        for k in keys:
            mb = median(r["timings"][k] for r in before_runs)
            ma = median(r["timings"][k] for r in after_runs)
            ok = before_runs[0]["digests"][k] == after_runs[0]["digests"][k]
            all_ok &= ok
            total_b += mb
            total_a += ma
            print(f"{k:<22} {mb:>11.2f} ms {ma:>11.2f} ms {mb / max(ma, 0.001):>9.2f}x {'OK' if ok else 'DIFF':>8}")
        print("-" * 74)
        print(f"{'TOTAL':<22} {total_b:>11.2f} ms {total_a:>11.2f} ms {total_b / max(total_a, 0.001):>9.2f}x {'OK' if all_ok else 'DIFF':>8}")
        if not all_ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
