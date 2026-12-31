from __future__ import annotations
import re
from datetime import date, timedelta
from pathlib import Path

from toolbox_shared.dates import parse_date_input
from toolbox_shared.clearing_files import clearing_file_date, find_workbook_for_day


def default_output_for_pdf(pdf_path: str | Path) -> Path:
    source = Path(pdf_path).expanduser()
    year = re.search(r"(20\d{2})", source.name)
    month_day = re.search(r"[\(（](\d{2})\.(\d{2})[\)）]", source.name)
    if year and month_day:
        suffix = f"{year.group(1)}{month_day.group(1)}{month_day.group(2)}"
    else:
        suffix = source.stem
    return source.parent / f"现货运行日报报价容量区间{suffix}.xlsx"


def find_clearing_files_for_dates(
    today: date,
    downloads_dir: Path | None = None,
    ) -> list[Path]:
    downloads = downloads_dir or (Path.home() / "Downloads")
    wanted_dates = [today, today - timedelta(days=2)]
    matches: list[Path] = []
    for wanted in wanted_dates:
        candidates = [
            path
            for path in downloads.glob("*.xlsx")
            if not path.name.startswith("~$")
            and "出清情况" in path.name
            and clearing_file_date(path) == wanted
        ]
        if candidates:
            matches.append(max(candidates, key=lambda path: path.stat().st_mtime))
    return matches


def find_latest_energy_file_for_date(
    today: date,
    upload_dir: Path,
    ) -> Path | None:
    target_day = today - timedelta(days=2)
    candidates = [
        path
        for path in upload_dir.glob("*.xls*")
        if not path.name.startswith("~$")
        and "能销" in path.name
        and clearing_file_date(path) == target_day
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def review_folder_for_day(day: date) -> Path:
    review = day + timedelta(days=1)
    return Path.home() / "Desktop/日常工作/复盘" / f"{review.month}-{review.day}"


def daily_clearing_context(value, files, downloads_dir=None):
    day = parse_date_input(str(value))
    if not isinstance(files, dict) or any(key not in {"d", "d1", "d2"} for key in files):
        raise ValueError("清分文件须对应 D、D-1 或 D-2")
    dates = {key: day - timedelta(days=offset) for offset, key in enumerate(("d", "d1", "d2"))}
    matched = {}
    for key, target in dates.items():
        explicit = files.get(key)
        if explicit:
            path = Path(explicit).expanduser().resolve()
            if path.name.startswith("~$") or path.suffix.lower() != ".xlsx" or not path.is_file():
                raise ValueError(f"{target}：请选择有效的清分 Excel")
            if clearing_file_date(path) != target:
                raise ValueError(f"{path.name}：文件名日期应为 {target}")
        else:
            path = find_workbook_for_day(target, downloads_dir)
        matched[key] = str(path) if path else ""
    return dict(dates={key: target.isoformat() for key, target in dates.items()},
                files=matched, review_dir=str(review_folder_for_day(day)))
