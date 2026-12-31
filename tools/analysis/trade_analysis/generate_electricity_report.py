import argparse
import pathlib
import sys


WORKSPACE = next(p for p in pathlib.Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))
from toolbox_shared.native_excel import load_value_workbook
from toolbox_shared.trade_batch import iter_batch_reports
from toolbox_shared.trade_report import (
    THERMAL_COMPANIES,
    RENEWABLE_UNITS,
    POINT_TYPE_ORDER,
    num,
    fmt,
    esc,
    normalize_pair_label,
    merge_offer_segments,
    to_hour_number,
    classify_point,
    iter_row_windows,
    read_cell_values,
    ReportBuilder,
)
DEFAULT_OUTPUT_NAME = "electricity_clearing_report.html"
DEFAULT_OUTPUT_DIR = pathlib.Path.home() / "Downloads"


def generate_report(xlsx_path, out_path=None):
    return ReportBuilder(xlsx_path, out_path=out_path).build()


def batch_reports(xlsx_paths, output_dir, *, continue_on_error=False):
    return iter_batch_reports(xlsx_paths, output_dir, generate_report,
                              continue_on_error=continue_on_error)


def generate_batch(xlsx_paths, output_dir):
    return [result for _, _, result, _ in batch_reports(xlsx_paths, output_dir)]


def parse_args():
    parser = argparse.ArgumentParser(description="电力交易出清分析报告生成器")
    parser.add_argument("xlsx", nargs="*", help="一个或多个 Excel 文件路径")
    parser.add_argument("--output-dir", help="批量输出目录")
    parser.add_argument("--output", help="单文件输出 HTML 路径")
    parser.add_argument("--no-gui", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def main():
    args = parse_args()
    if not args.xlsx:
        raise SystemExit("命令行模式下至少传入一个 Excel 文件。")
    if len(args.xlsx) == 1:
        out_path = pathlib.Path(args.output) if args.output else DEFAULT_OUTPUT_DIR / DEFAULT_OUTPUT_NAME
        result = generate_report(args.xlsx[0], out_path=out_path)
        print(result)
        return
    output_dir = pathlib.Path(args.output_dir) if args.output_dir else DEFAULT_OUTPUT_DIR
    for result in generate_batch(args.xlsx, output_dir):
        print(result)


if __name__ == "__main__":
    main()
