#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import uuid
import zipfile
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.datetime import from_excel, to_excel
from playwright.sync_api import sync_playwright


SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = next(p for p in SCRIPT_DIR.parents if (p / "toolbox_shared" / "storage.py").is_file())
if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))
from toolbox_shared.task_progress import report_progress
from toolbox_shared.task_cancellation import cancellation_checkpoint
from toolbox_shared.auth_loader import load_login_module, standalone_login
from toolbox_shared.dates import parse_date_input, select_dated_record
from toolbox_shared.credentials import apply_credentials
from toolbox_shared.excel_columns import read_columns
from toolbox_shared.excel_read import load_snapshot_workbook, read_cell_snapshots
from toolbox_shared.excel_template import load_template
from toolbox_shared.workbook_commit import (
    FileFingerprint, assert_workbook_unchanged, commit_workbooks, workbook_fingerprint,
)

BASE_URL = "https://xhxt.chng.com.cn"
APP_URL = f"{BASE_URL}/gdfire/PublicDataManage/SpotReport"
LOAD_API_URL = f"{BASE_URL}/gdfire/api/data/net/load"
from toolbox_shared.storage import tool_data_dir

PROFILE_DIR = tool_data_dir("transaction-info", ".browser-profile")
AUTH_STATE_PATH = tool_data_dir("transaction-info", "auth_state.json")
AUTH_LOCK_PATH = Path(str(AUTH_STATE_PATH) + ".lock")
CONFIG_PATH = tool_data_dir("transaction-info", "config.json")
FALLBACK_CONFIG_PATH = tool_data_dir("online-energy", "config.json")

SHEET_NAME = "Sheet1"
DEFAULT_PROVINCE_AREA_ID = "044"
DATE_OFFSET_DAYS = 3
GROUP_HEIGHT = 7
CATEGORY_ORDER = ("统调", "B类", "西电", "A类", "地方电", "粤港联络线")
LOAD_TYPE_BY_CATEGORY = {
    "统调": "1",
    "B类": "6",
    "西电": "4",
    "A类": "2",
    "地方电": "3",
    "粤港联络线": "5",
}
DAY_AHEAD_REQUIRED = ("统调", "B类", "A类", "地方电", "粤港联络线")
INPUT_CELL_COUNT = (len(DAY_AHEAD_REQUIRED) + len(CATEGORY_ORDER)) * 4


@dataclass(frozen=True, slots=True)
class Config:
    username: str = ""
    password: str = ""
    headless: bool = True


@dataclass(frozen=True, slots=True)
class DailyLoadPair:
    day_ahead_date: date
    actual_date: date
    day_ahead: dict[str, tuple[int | float, ...]]
    actual: dict[str, tuple[int | float, ...]]


@dataclass(frozen=True, slots=True)
class WorkbookTail:
    start_row: int
    day_ahead_date: date
    actual_date: date


@dataclass(frozen=True, slots=True)
class PreparedWorkbook:
    original: Path
    temporary: Path
    source_fingerprint: FileFingerprint
    first_row: int
    last_row: int
    pairs: tuple[DailyLoadPair, ...]
    group_rows: tuple[int, ...] = ()
    preserved_cells: dict[str, tuple[Any, str]] = field(default_factory=dict)
    appended_formulas: dict[str, str] = field(default_factory=dict)


def log(message: str) -> None:
    print(message, flush=True)


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def load_config() -> Config:
    raw = apply_credentials({**_load_json(FALLBACK_CONFIG_PATH), **_load_json(CONFIG_PATH)})
    return Config(
        username=str(raw.get("username") or ""),
        password=str(raw.get("password") or ""),
        headless=bool(raw.get("headless", True)),
    )


def load_auth_module():
    return load_login_module(
        WORKSPACE_DIR,
        module_name="transaction_info_auth",
        state_dir=tool_data_dir("transaction-info"),
        config_path=CONFIG_PATH,
        app_url=APP_URL,
    )


def validate_date(value: str) -> date:
    return parse_date_input(value)


def date_range(start_date: date, end_date: date) -> tuple[date, ...]:
    if end_date < start_date:
        raise ValueError("结束日期不能早于开始日期。")
    return tuple(
        start_date + timedelta(days=offset)
        for offset in range((end_date - start_date).days + 1)
    )


def _number(value: Any, *, label: str) -> int | float:
    if value in (None, "", "-") or isinstance(value, bool):
        raise RuntimeError(f"{label}为空。")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"{label}不是有效数值：{value!r}") from exc
    if not math.isfinite(number):
        raise RuntimeError(f"{label}不是有限数值：{value!r}")
    rounded = round(number, 10)
    if rounded.is_integer():
        return int(rounded)
    return rounded


def _payload_rows(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    data = dataset.get("data")
    if isinstance(data, dict):
        rows = data.get("dataNetLoadDTOList") or []
    else:
        rows = []
    if not isinstance(rows, list):
        raise RuntimeError("市场负荷接口返回格式异常。")
    return [row for row in rows if isinstance(row, dict)]


def _period_date(value: Any) -> date | None:
    text = str(value or "")[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def summarize_load_type(
    dataset: dict[str, Any],
    load_type: str,
    run_date: date,
    *,
    period_list_key: str,
    label: str,
) -> tuple[int | float, ...]:
    series = next(
        (row for row in _payload_rows(dataset) if str(row.get("loadType") or "") == load_type),
        None,
    )
    if series is None:
        available = "、".join(
            sorted({str(row.get("loadType")) for row in _payload_rows(dataset) if row.get("loadType") is not None})
        )
        raise RuntimeError(
            f"{run_date.isoformat()} {label}缺少 loadType={load_type}，"
            f"可用类型：{available or '无'}"
        )
    periods = series.get(period_list_key) or []
    if not isinstance(periods, list):
        periods = []
    summary = select_dated_record(periods, run_date, label=f"loadType={load_type} {label}")
    values = tuple(
        _number(summary.get(field), label=f"{run_date.isoformat()} {label} loadType={load_type} {field}")
        for field in ("max", "min", "avg", "sum")
    )
    # 网页的总电量单位是亿 kWh，目标工作簿按 MWh 存储。
    return (*values[:3], _number(values[3] * 100_000, label=f"{run_date.isoformat()} {label} 总电量"))


def parse_load_dataset(
    dataset: dict[str, Any],
    run_date: date,
    *,
    day_ahead: bool,
) -> dict[str, tuple[int | float, ...]]:
    categories = DAY_AHEAD_REQUIRED if day_ahead else CATEGORY_ORDER
    period_key = "forecastPeriodList" if day_ahead else "actualPeriodList"
    label = "日前" if day_ahead else "实际"
    return {
        category: summarize_load_type(
            dataset,
            LOAD_TYPE_BY_CATEGORY[category],
            run_date,
            period_list_key=period_key,
            label=label,
        )
        for category in categories
    }


def build_daily_load_pair(
    day_ahead_date: date,
    day_payload: dict[str, Any],
    actual_payload: dict[str, Any],
) -> DailyLoadPair:
    actual_date = day_ahead_date - timedelta(days=DATE_OFFSET_DAYS)
    actual = parse_load_dataset(actual_payload, actual_date, day_ahead=False)
    day_ahead = parse_load_dataset(day_payload, day_ahead_date, day_ahead=True)
    return DailyLoadPair(
        day_ahead_date=day_ahead_date,
        actual_date=actual_date,
        day_ahead=day_ahead,
        actual=actual,
    )


def fetch_load_dataset(context, auth, run_date: date, *, day_ahead: bool) -> dict[str, Any]:
    params: dict[str, Any] = {
        "startDate": run_date.isoformat(),
        "endDate": run_date.isoformat(),
        "provinceAreaId": DEFAULT_PROVINCE_AREA_ID,
        "timeSegment": 2,
    }
    if day_ahead:
        params["type"] = 1
    response = context.request.get(LOAD_API_URL, params=params, timeout=60_000)
    return auth.parse_json_response(
        response,
        f"读取{'日前' if day_ahead else '实际'}市场负荷 {run_date.isoformat()}",
    )


def collect_pairs(
    start_date: date,
    end_date: date,
    *,
    config: Config | None = None,
    dates: Iterable[date] | None = None,
) -> tuple[DailyLoadPair, ...]:
    selected_dates = tuple(date_range(start_date, end_date) if dates is None else dates)
    if not selected_dates:
        return ()
    config = config or load_config()
    auth = load_auth_module()
    pairs: list[DailyLoadPair] = []
    with auth.AuthStateLock():
        with sync_playwright() as playwright:
            context = auth.launch_context(playwright, headless=config.headless)
            try:
                auth.ensure_login(context, config)
                for day_ahead_date in selected_dates:
                    cancellation_checkpoint()
                    actual_date = day_ahead_date - timedelta(days=DATE_OFFSET_DAYS)
                    log(
                        f"正在读取：日前 {day_ahead_date.isoformat()} / "
                        f"实际 {actual_date.isoformat()}"
                    )
                    day_payload = fetch_load_dataset(
                        context, auth, day_ahead_date, day_ahead=True
                    )
                    actual_payload = fetch_load_dataset(
                        context, auth, actual_date, day_ahead=False
                    )
                    pairs.append(
                        build_daily_load_pair(
                            day_ahead_date, day_payload, actual_payload
                        )
                    )
                    report_progress(len(pairs), len(selected_dates))
                auth.save_auth_state(context)
            finally:
                context.close()
    return tuple(pairs)


def _as_date(value: Any, *, epoch) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            converted = from_excel(value, epoch)
        except (TypeError, ValueError, OverflowError):
            return None
        return converted.date() if isinstance(converted, datetime) else converted
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                return datetime.strptime(value.strip(), fmt).date()
            except ValueError:
                pass
    return None


def inspect_workbook_tail(path: Path) -> WorkbookTail:
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Excel 文件不存在：{path}")
    if path.suffix.lower() != ".xlsx":
        raise ValueError(f"仅支持 .xlsx 工作簿：{path}")
    epoch, sheets = read_columns(path, (3, 4, 10, 11), sheet=SHEET_NAME)
    if SHEET_NAME not in sheets:
        raise RuntimeError(f"工作簿中没有工作表 {SHEET_NAME}。")
    rows = sheets[SHEET_NAME]
    for row in reversed(rows):
        day, left, actual, right = rows[row]
        if left != "统调" or right != "统调":
            continue
        day_ahead_date = _as_date(day, epoch=epoch)
        actual_date = _as_date(actual, epoch=epoch)
        if day_ahead_date and actual_date:
            tail = WorkbookTail(row, day_ahead_date, actual_date)
            break
    else:
        raise RuntimeError(f"{SHEET_NAME} 中未找到可接续的日前/实际数据组。")
    if tail.day_ahead_date - tail.actual_date != timedelta(days=DATE_OFFSET_DAYS):
        raise RuntimeError(
            f"最后一组日期不符合 D / D-{DATE_OFFSET_DAYS}："
            f"日前 {tail.day_ahead_date} / 实际 {tail.actual_date}"
        )
    group = [rows.get(tail.start_row + i, (None,) * 4) for i in range(len(CATEGORY_ORDER))]
    labels = tuple(values[1] for values in group)
    right_labels = tuple(values[3] for values in group)
    if labels != CATEGORY_ORDER or right_labels != CATEGORY_ORDER:
        raise RuntimeError(
            f"最后一组字段顺序异常：日前 {labels} / 实际 {right_labels}"
        )
    return tail


def inspect_workbook_groups(path: Path) -> dict[date, tuple[WorkbookTail, dict[str, tuple[Any, str]]]]:
    """Keep dated template groups separate from completed input values."""
    book = load_template(path, (SHEET_NAME,), columns=(3, 15))
    groups = {}
    active = None
    try:
        for row, cells in enumerate(book[SHEET_NAME].iter_rows(min_col=3, max_col=15), 1):
            values = [cell.value for cell in cells]
            if values[1] == "统调" and values[8] == "统调":
                day, actual = (_as_date(values[index], epoch=book.epoch) for index in (0, 7))
                if day and actual:
                    if day in groups:
                        raise RuntimeError("日期组重复，停止写入。")
                    active = (WorkbookTail(row, day, actual), {})
            if active is None:
                continue
            tail, populated = active
            offset = row - tail.start_row
            category = CATEGORY_ORDER[offset]
            if values[1] != category or values[8] != category:
                # Older report sections may use a different category layout.
                # Only complete groups matching today's contract can be backfilled;
                # inspect_workbook_tail still validates the latest group strictly.
                active = None
                continue
            if tail.day_ahead_date - tail.actual_date != timedelta(days=DATE_OFFSET_DAYS):
                active = None
                continue
            columns = (*(() if category == "西电" else (5, 6, 7, 8)), 12, 13, 14, 15)
            for column in columns:
                cell = cells[column - 3]
                if cell.value not in (None, ""):
                    populated[f"{get_column_letter(column)}{row}"] = (cell.value, cell.number_format)
            if offset == len(CATEGORY_ORDER) - 1:
                groups[tail.day_ahead_date] = (tail, populated)
                active = None
        if active is not None:
            raise RuntimeError("日期组字段不完整，停止写入。")
        return groups
    finally:
        book.close()


def resolve_start_date(path: Path, requested: date | None) -> date:
    tail = inspect_workbook_tail(path)
    groups = inspect_workbook_groups(path)
    pending = [day for day, (_, cells) in groups.items() if len(cells) < INPUT_CELL_COUNT]
    expected = min(pending) if pending else tail.day_ahead_date + timedelta(days=1)
    if requested is not None:
        if requested <= tail.day_ahead_date and requested not in groups:
            raise ValueError("指定历史日期没有完整日期组，停止修订。")
        if requested > tail.day_ahead_date + timedelta(days=1):
            raise ValueError(f"开始日期必须是 {tail.day_ahead_date + timedelta(days=1)} 或已有历史日期。")
        return requested
    return expected


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def xlsx_sheet_paths(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as archive:
        workbook_root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        rels_root = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    relationships = {
        rel.attrib["Id"]: rel.attrib["Target"]
        for rel in rels_root.findall(f"{{{PACKAGE_REL_NS}}}Relationship")
    }
    result: dict[str, str] = {}
    sheets = workbook_root.find(f"{{{MAIN_NS}}}sheets")
    if sheets is None:
        return result
    for sheet in sheets.findall(f"{{{MAIN_NS}}}sheet"):
        rel_id = sheet.attrib.get(f"{{{REL_NS}}}id")
        target = relationships.get(str(rel_id), "").lstrip("/")
        if target:
            result[str(sheet.attrib.get("name") or "")] = (
                target if target.startswith("xl/") else f"xl/{target}"
            )
    return result


def _row_xml(xml_text: str, row_number: int) -> str:
    pattern = re.compile(
        rf'<row\b(?=[^>]*\br="{row_number}")[^>]*>.*?</row>', re.DOTALL
    )
    match = pattern.search(xml_text)
    if match is None:
        raise RuntimeError(f"工作表 XML 未找到模板第 {row_number} 行。")
    return match.group(0)


def _renumber_row(
    row_xml: str, source_row: int, target_row: int, formulas: dict[str, str] | None = None,
) -> str:
    row_xml = re.sub(
        rf'(<row\b[^>]*\br="){source_row}("[^>]*>)',
        rf'\g<1>{target_row}\2',
        row_xml,
        count=1,
    )

    def move_cell(match: re.Match[str]) -> str:
        opening, separator, body = match[0].partition(">")
        column = match[1]
        source = f"{column}{source_row}"
        target = f"{column}{target_row}"
        if formula_match := re.search(r'<f\b[^>]*?(?:/>|>.*?</f>)', body, re.S):
            formula = ElementTree.fromstring(formula_match[0])
            if formula.get("t", "normal") != "normal" or not formula.text:
                raise RuntimeError(f"模板 {source} 含共享或特殊公式，停止接续。")
            translated = Translator("=" + formula.text, origin=source).translate_formula(target)
            formula_opening = formula_match[0].partition(">")[0]
            body = (body[:formula_match.start()] + f"{formula_opening}>{escape(translated[1:])}</f>"
                    + body[formula_match.end():])
            body = re.sub(r'<v\b[^>]*?(?:/>|>.*?</v>)', '', body, count=1, flags=re.S)
            opening = re.sub(r'\s+t="[^"]+"', '', opening, count=1)
            if formulas is not None:
                formulas[target] = translated
        opening = re.sub(rf'(\br="){source}"', rf'\g<1>{target}"', opening, count=1)
        return opening + separator + body

    return re.sub(
        rf'<c\b(?=[^>]*\br="([A-Z]+){source_row}")[^>]*?(?:/>|>.*?</c>)',
        move_cell, row_xml, flags=re.S,
    )


def _cell_pattern(cell_ref: str) -> re.Pattern[str]:
    return re.compile(
        rf'<c\b(?=[^>]*\br="{re.escape(cell_ref)}")[^>]*?(?:/>|>.*?</c>)',
        re.DOTALL,
    )


def _replace_numeric_cell(row_xml: str, cell_ref: str, value: int | float) -> str:
    pattern = _cell_pattern(cell_ref)
    match = pattern.search(row_xml)
    if match is None:
        # Excel omits unstyled empty cells from XML. Insert only the requested
        # input in column order, preserving the row and all its other cells.
        column = column_index_from_string(re.match(r"[A-Z]+", cell_ref)[0])
        insertion = row_xml.rfind("</row>")
        for existing in re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"', row_xml):
            if column_index_from_string(existing[1]) > column:
                insertion = existing.start()
                break
        replacement = f'<c r="{cell_ref}"><v>{format(float(value), ".15g")}</v></c>'
        return row_xml[:insertion] + replacement + row_xml[insertion:]
    style_match = re.search(r'\bs="([^"]+)"', match.group(0))
    style = f' s="{style_match.group(1)}"' if style_match else ""
    replacement = f'<c r="{cell_ref}"{style}><v>{format(float(value), ".15g")}</v></c>'
    return row_xml[: match.start()] + replacement + row_xml[match.end() :]


def _build_group_rows(
    xml_text: str,
    *,
    template_start: int,
    target_start: int,
    pair: DailyLoadPair,
    epoch,
) -> str:
    rows: list[str] = []
    for offset, category in enumerate(CATEGORY_ORDER):
        source_row = template_start + offset
        target_row = target_start + offset
        row_xml = _renumber_row(_row_xml(xml_text, source_row), source_row, target_row)
        if offset == 0:
            row_xml = _replace_numeric_cell(
                row_xml, f"C{target_row}", to_excel(pair.day_ahead_date, epoch)
            )
            row_xml = _replace_numeric_cell(
                row_xml, f"J{target_row}", to_excel(pair.actual_date, epoch)
            )
        if category != "西电":
            for column, value in zip(("E", "F", "G", "H"), pair.day_ahead[category]):
                row_xml = _replace_numeric_cell(row_xml, f"{column}{target_row}", value)
        for column, value in zip(("L", "M", "N", "O"), pair.actual[category]):
            row_xml = _replace_numeric_cell(row_xml, f"{column}{target_row}", value)
        rows.append(row_xml)
    return "".join(rows)


def patch_sheet_xml(
    xml_bytes: bytes,
    *,
    template_start: int,
    pairs: tuple[DailyLoadPair, ...],
    epoch,
    group_rows: tuple[int, ...] = (),
    preserved_cells: dict[str, tuple[Any, str]] | None = None,
    appended_formulas: dict[str, str] | None = None,
) -> tuple[bytes, int, int]:
    xml_text = xml_bytes.decode("utf-8")
    row_pattern = re.compile(r'<row\b[^>]*?\br="(\d+)"[^>]*?(?:/>|>.*?</row>)', re.S)
    sheet_data = re.search(r'(<sheetData\b[^>]*>)(.*?)(</sheetData>)', xml_text, re.S)
    if sheet_data is None:
        raise RuntimeError("工作表 XML 缺少 sheetData。")
    existing = {int(match[1]): match[0] for match in row_pattern.finditer(sheet_data[2])}
    if len(existing) != len(list(row_pattern.finditer(sheet_data[2]))):
        raise RuntimeError("工作表 XML 行号重复，停止写入。")
    starts = group_rows or tuple(template_start + (index + 1) * GROUP_HEIGHT for index in range(len(pairs)))
    first_row = min(starts)
    preserved_cells = preserved_cells or {}
    new_starts = []
    for index, pair in enumerate(pairs):
        target_start = starts[index]
        for offset, category in enumerate(CATEGORY_ORDER):
            row = target_start + offset
            original = existing.get(row)
            if original:
                occupied = [cell[1] for cell in re.finditer(
                    r'<c\b(?=[^>]*\br="([A-Z]+\d+)")[^>]*?(?:/>|>.*?</c>)', original, re.S)
                    if re.search(r'<(?:f|is)\b|<v\b[^>]*>[^<]+</v>', cell[0])]
                # Existing dated groups are reused. A styled but empty row is a new template row.
                dated_group = f"D{row}" in occupied
                if occupied and not dated_group:
                    raise RuntimeError(f"第 {row} 行已有其他内容，停止接续，未覆盖原数据。")
            else:
                dated_group = False
            if offset == 0 and not dated_group:
                new_starts.append(target_start)
            if dated_group:
                row_xml = original
            else:
                row_xml = _renumber_row(
                    _row_xml(xml_text, template_start + offset), template_start + offset, row, appended_formulas,
                )
                if original:
                    # An empty formatted tail row may already have deliberate cell styles.
                    for blank in re.finditer(r'<c\b(?=[^>]*\br="([A-Z]+\d+)")[^>]*?(?:/>|>.*?</c>)', original, re.S):
                        target = _cell_pattern(blank[1]).search(row_xml)
                        style = re.search(r'\bs="([^"]+)"', blank[0])
                        if target and style:
                            cell_xml = re.sub(r'\s+s="[^"]+"', '', target[0], count=1)
                            cell_xml = cell_xml.replace('<c ', f'<c s="{style[1]}" ', 1)
                            row_xml = row_xml[:target.start()] + cell_xml + row_xml[target.end():]
                        elif target is None:
                            row_xml = row_xml.replace('</row>', blank[0] + '</row>', 1)
            values = {}
            if offset == 0 and not dated_group:
                values.update({f"C{row}": to_excel(pair.day_ahead_date, epoch), f"J{row}": to_excel(pair.actual_date, epoch)})
            if category != "西电":
                values.update({f"{column}{row}": value for column, value in zip("EFGH", pair.day_ahead[category])})
            values.update({f"{column}{row}": value for column, value in zip("LMNO", pair.actual[category])})
            for coordinate, value in values.items():
                if coordinate in preserved_cells:
                    continue
                if appended_formulas is not None:
                    appended_formulas.pop(coordinate, None)
                if not _cell_pattern(coordinate).search(row_xml):
                    source_cell = _cell_pattern(re.sub(r'\d+$', str(template_start + offset), coordinate)).search(
                        _row_xml(xml_text, template_start + offset))
                    style = re.search(r'\bs="([^"]+)"', source_cell[0]) if source_cell else None
                    attribute = f' s="{style[1]}"' if style else ''
                    cell_xml = f'<c r="{coordinate}"{attribute}><v>{format(float(value), ".15g")}</v></c>'
                    # Keep native cell order, including unrelated columns after O.
                    column = openpyxl.utils.cell.coordinate_from_string(coordinate)[0]
                    number = openpyxl.utils.column_index_from_string(column)
                    next_cell = next((cell for cell in re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"', row_xml)
                                      if openpyxl.utils.column_index_from_string(cell[1]) > number), None)
                    position = next_cell.start() if next_cell else row_xml.index('</row>')
                    row_xml = row_xml[:position] + cell_xml + row_xml[position:]
                else:
                    row_xml = _replace_numeric_cell(row_xml, coordinate, value)
            existing[row] = row_xml
    xml_text = (xml_text[:sheet_data.start(2)] + ''.join(existing[row] for row in sorted(existing))
                + xml_text[sheet_data.end(2):])
    merge_block = re.search(r'<mergeCells\b[^>]*>(.*?)</mergeCells>', xml_text, re.S)
    if merge_block and new_starts:
        from openpyxl.worksheet.cell_range import CellRange
        ranges = [CellRange(reference) for reference in re.findall(r'<mergeCell\b[^>]*\bref="([^"]+)"', merge_block[1])]
        templates = [area for area in ranges if template_start <= area.min_row
                     and area.max_row < template_start + len(CATEGORY_ORDER)]
        additions = []
        for start in new_starts:
            for area in templates:
                translated = CellRange(str(area))
                translated.shift(row_shift=start - template_start)
                if translated in ranges:
                    continue
                if any(not translated.isdisjoint(other) for other in ranges):
                    raise RuntimeError(f"接续日期组与合并单元格冲突：{translated}")
                additions.append(f'<mergeCell ref="{translated}"/>')
                ranges.append(translated)
        if additions:
            opening = re.sub(r'\s+count="\d+"', '', merge_block[0].split('>', 1)[0])
            replacement = f'{opening} count="{len(ranges)}">{merge_block[1]}{"".join(additions)}</mergeCells>'
            xml_text = xml_text[:merge_block.start()] + replacement + xml_text[merge_block.end():]
    last_row = max(starts) + len(CATEGORY_ORDER) - 1
    dimension = re.search(r'<dimension\s+ref="([^"]+)"', xml_text)
    if dimension is None:
        raise RuntimeError("工作表 XML 缺少 dimension。")
    old_ref = dimension.group(1)
    old_max_row = openpyxl.utils.cell.range_boundaries(old_ref)[3]
    new_ref = re.sub(r"\d+$", str(max(last_row, old_max_row)), old_ref)
    xml_text = xml_text[: dimension.start(1)] + new_ref + xml_text[dimension.end(1) :]
    return xml_text.encode("utf-8"), first_row, last_row


def verify_package_preservation(original: Path, patched: Path, changed_part: str) -> None:
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(patched) as result:
        if source.namelist() != result.namelist():
            raise RuntimeError(f"XLSX 包结构发生变化：{original.name}")
        for name in source.namelist():
            if name == changed_part:
                continue
            if source.read(name) != result.read(name):
                raise RuntimeError(f"XLSX 非目标部件被改动：{original.name} / {name}")


def _workbook_epoch_fast(path: Path):
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

    with zipfile.ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    pr = root.find(f"{{{MAIN_NS}}}workbookPr")
    if pr is not None and pr.attrib.get("date1904") in {"1", "true"}:
        return CALENDAR_MAC_1904
    return CALENDAR_WINDOWS_1900


def _write_patched_workbook_native(
    original: Path,
    temporary: Path,
    *,
    template_start: int,
    pairs: tuple[DailyLoadPair, ...],
    group_rows: tuple[int, ...] = (),
    preserved_cells: dict[str, tuple[Any, str]] | None = None,
    appended_formulas: dict[str, str] | None = None,
) -> tuple[int, int] | None:
    import subprocess
    from toolbox_shared import native_excel

    mode = native_excel.backend_mode()
    if mode == "python":
        return None
    binary = native_excel.native_binary()
    if binary is None:
        if mode == "rust":
            raise RuntimeError("未安装 Rust Excel 补丁后端")
        return None

    epoch = _workbook_epoch_fast(original)
    starts = group_rows or tuple(
        template_start + (index + 1) * GROUP_HEIGHT for index in range(len(pairs))
    )
    groups_payload = []
    for index, pair in enumerate(pairs):
        rows_payload = []
        for offset, category in enumerate(CATEGORY_ORDER):
            date_values = (
                [
                    ["C", float(to_excel(pair.day_ahead_date, epoch))],
                    ["J", float(to_excel(pair.actual_date, epoch))],
                ]
                if offset == 0
                else []
            )
            numeric_values = []
            if category != "西电":
                for col, val in zip("EFGH", pair.day_ahead[category]):
                    numeric_values.append([col, float(val)])
            for col, val in zip("LMNO", pair.actual[category]):
                numeric_values.append([col, float(val)])
            rows_payload.append(
                {"date_values": date_values, "numeric_values": numeric_values}
            )
        groups_payload.append({"target_start": int(starts[index]), "rows": rows_payload})

    payload = {
        "output_path": str(temporary),
        "sheet_name": SHEET_NAME,
        "template_start": int(template_start),
        "groups": groups_payload,
        "preserved_cells": sorted(preserved_cells.keys()) if preserved_cells else [],
    }
    try:
        response = native_excel.call(binary, "patch_transaction", original, payload=payload)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        detail = (exc.stderr or "").strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        if any(
            marker in detail
            for marker in (
                "XLSX 包内未找到工作表",
                "工作表 XML",
                "已有其他内容，停止接续",
                "含共享或特殊公式，停止接续",
                "接续日期组与合并单元格冲突",
            )
        ):
            raise RuntimeError(detail) from exc
        if mode == "rust":
            raise
        return None
    if response.get("fallback") is True:
        return None
    if response.get("written") is not True:
        if mode == "rust":
            raise RuntimeError("Rust 交易信息补丁未确认完成")
        return None
    if appended_formulas is not None and isinstance(response.get("appended_formulas"), dict):
        appended_formulas.update(response["appended_formulas"])
    sheet_part = str(response["sheet_part"])
    verify_package_preservation(original, temporary, sheet_part)
    return int(response["first_row"]), int(response["last_row"])


def _write_patched_workbook(
    original: Path,
    temporary: Path,
    *,
    template_start: int,
    pairs: tuple[DailyLoadPair, ...],
    group_rows: tuple[int, ...] = (),
    preserved_cells: dict[str, tuple[Any, str]] | None = None,
    appended_formulas: dict[str, str] | None = None,
) -> tuple[int, int]:
    native_bounds = _write_patched_workbook_native(
        original,
        temporary,
        template_start=template_start,
        pairs=pairs,
        group_rows=group_rows,
        preserved_cells=preserved_cells,
        appended_formulas=appended_formulas,
    )
    if native_bounds is not None:
        return native_bounds
    sheet_part = xlsx_sheet_paths(original).get(SHEET_NAME)
    if not sheet_part:
        raise RuntimeError(f"XLSX 包内未找到工作表：{SHEET_NAME}")
    workbook = openpyxl.load_workbook(original, data_only=False, read_only=True)
    try:
        epoch = workbook.epoch
    finally:
        workbook.close()
    bounds: tuple[int, int] | None = None
    with zipfile.ZipFile(original, "r") as source, zipfile.ZipFile(temporary, "w") as output:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == sheet_part:
                data, first_row, last_row = patch_sheet_xml(
                    data,
                    template_start=template_start,
                    pairs=pairs,
                    epoch=epoch,
                    group_rows=group_rows,
                    preserved_cells=preserved_cells,
                    appended_formulas=appended_formulas,
                )
                bounds = (first_row, last_row)
            output.writestr(info, data)
    if bounds is None:
        raise RuntimeError(f"未改动目标工作表：{SHEET_NAME}")
    verify_package_preservation(original, temporary, sheet_part)
    return bounds


def _values_equal(actual: Any, expected: int | float) -> bool:
    if isinstance(actual, bool):
        return False
    try:
        return math.isclose(float(actual), float(expected), rel_tol=0, abs_tol=1e-7)
    except (TypeError, ValueError):
        return False


def verify_workbook(path: Path, prepared: PreparedWorkbook) -> None:
    columns = (3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15)
    keys = [
        (SHEET_NAME, f"{get_column_letter(column)}{row}")
        for start in (prepared.group_rows or tuple(prepared.first_row + index * GROUP_HEIGHT for index in range(len(prepared.pairs))))
        for row in range(start, start + len(CATEGORY_ORDER))
        for column in columns
    ]
    keys.extend((SHEET_NAME, coordinate) for coordinate in prepared.appended_formulas)
    workbook = load_snapshot_workbook(path, keys, data_only=True)
    try:
        snapshots = read_cell_snapshots(workbook, keys)
        for coordinate in prepared.appended_formulas:
            if snapshots[(SHEET_NAME, coordinate)][0] is not None:
                raise RuntimeError(f"接续公式保留了旧缓存：{coordinate}")

        def value(row, column):
            return snapshots[(SHEET_NAME, f"{get_column_letter(column)}{row}")][0]

        for index, pair in enumerate(prepared.pairs):
            start = prepared.group_rows[index] if prepared.group_rows else prepared.first_row + index * GROUP_HEIGHT
            day_date = _as_date(value(start, 3), epoch=workbook.epoch)
            actual_date = _as_date(value(start, 10), epoch=workbook.epoch)
            if day_date != pair.day_ahead_date or actual_date != pair.actual_date:
                raise RuntimeError(
                    f"日期回读失败：第 {start} 行，"
                    f"日前 {day_date} / 实际 {actual_date}"
                )
            for offset, category in enumerate(CATEGORY_ORDER):
                row = start + offset
                if value(row, 4) != category or value(row, 11) != category:
                    raise RuntimeError(f"字段顺序回读失败：第 {row} 行。")
                left = tuple(value(row, column) for column in range(5, 9))
                if category == "西电":
                    if any(value not in (None, "") for value in left):
                        raise RuntimeError(f"日前西电应留空：第 {row} 行。")
                elif not all(
                    _values_equal(actual, expected)
                    for column, actual, expected in zip("EFGH", left, pair.day_ahead[category])
                    if f"{column}{row}" not in prepared.preserved_cells
                ):
                    raise RuntimeError(f"日前数值回读失败：第 {row} 行。")
                right = tuple(value(row, column) for column in range(12, 16))
                if not all(
                    _values_equal(actual, expected)
                    for column, actual, expected in zip("LMNO", right, pair.actual[category])
                    if f"{column}{row}" not in prepared.preserved_cells
                ):
                    raise RuntimeError(f"实际数值回读失败：第 {row} 行。")
    finally:
        workbook.close()
    if prepared.preserved_cells or prepared.appended_formulas:
        coordinates = prepared.preserved_cells.keys() | prepared.appended_formulas.keys()
        references = [(SHEET_NAME, coordinate) for coordinate in coordinates]
        raw = load_snapshot_workbook(path, references)
        try:
            actual = read_cell_snapshots(raw, references)
            for coordinate, expected in prepared.preserved_cells.items():
                if actual[(SHEET_NAME, coordinate)] != expected:
                    raise RuntimeError(f"已有单元格回读失败：{coordinate}")
            for coordinate, expected in prepared.appended_formulas.items():
                if actual[(SHEET_NAME, coordinate)][0] != expected:
                    raise RuntimeError(f"接续公式回读失败：{coordinate}")
        finally:
            raw.close()


def preserved_cell_snapshot(groups, pairs, *, overwrite: bool) -> dict[str, tuple[Any, str]]:
    """Cells left untouched in existing date groups.

    覆盖非空时普通数值会被网站数据替换，公式仍留在保留集内：只替换 <v> 会让公式
    结果与公式体不一致。
    """
    preserved: dict[str, tuple[Any, str]] = {}
    for pair in pairs:
        for coordinate, snapshot in groups.get(pair.day_ahead_date, (None, {}))[1].items():
            value = snapshot[0]
            if overwrite and not (isinstance(value, str) and value.startswith("=")):
                continue
            preserved[coordinate] = snapshot
    return preserved


def prepare_workbook(
    path: Path,
    pairs: Iterable[DailyLoadPair],
    *,
    overwrite: bool = False,
) -> PreparedWorkbook:
    original = Path(path).expanduser().resolve()
    pair_tuple = tuple(pairs)
    if not pair_tuple:
        raise ValueError("没有可写入的日期数据。")
    source_fingerprint = workbook_fingerprint(original)
    tail = inspect_workbook_tail(original)
    groups = inspect_workbook_groups(original)
    days = [pair.day_ahead_date for pair in pair_tuple]
    if days != sorted(set(days)):
        raise ValueError("待写入的日前日期必须递增且不能重复。")
    if any(day <= tail.day_ahead_date and day not in groups for day in days):
        raise ValueError("指定历史日期没有完整日期组，停止修订。")
    appended = [day for day in days if day > tail.day_ahead_date]
    if appended and appended != list(date_range(tail.day_ahead_date + timedelta(days=1), appended[-1])):
        raise ValueError("新增日前日期必须从表尾连续接续。")
    for pair in pair_tuple:
        if pair.day_ahead_date - pair.actual_date != timedelta(days=DATE_OFFSET_DAYS):
            raise ValueError("每组数据必须满足日前 D、实际 D-3。")
    temporary = original.with_name(f".{original.stem}.{uuid.uuid4().hex}.tmp.xlsx")
    group_rows = tuple(groups[pair.day_ahead_date][0].start_row if pair.day_ahead_date in groups
                       else tail.start_row + (pair.day_ahead_date - tail.day_ahead_date).days * GROUP_HEIGHT
                       for pair in pair_tuple)
    preserved_cells = preserved_cell_snapshot(groups, pair_tuple, overwrite=overwrite)
    appended_formulas: dict[str, str] = {}
    try:
        first_row, last_row = _write_patched_workbook(
            original,
            temporary,
            template_start=tail.start_row,
            pairs=pair_tuple,
            group_rows=group_rows,
            preserved_cells=preserved_cells,
            appended_formulas=appended_formulas,
        )
        prepared = PreparedWorkbook(
            original=original,
            temporary=temporary,
            source_fingerprint=source_fingerprint,
            first_row=first_row,
            last_row=last_row,
            pairs=pair_tuple,
            group_rows=group_rows,
            preserved_cells=preserved_cells,
            appended_formulas=appended_formulas,
        )
        verify_workbook(temporary, prepared)
        assert_workbook_unchanged(original, source_fingerprint)
        return prepared
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def commit_prepared_workbook(
    prepared: PreparedWorkbook,
    *,
    create_backup: bool = True,
) -> Path | None:
    return commit_workbooks(
        (prepared,), lambda path, item: verify_workbook(path, item),
        create_backup=create_backup,
    )[prepared.original]


def needed_update_dates(path: Path, start: date, end: date, *, overwrite: bool) -> tuple[date, ...]:
    groups = inspect_workbook_groups(path)
    return tuple(day for day in date_range(start, end)
                 if overwrite or day not in groups or len(groups[day][1]) < INPUT_CELL_COUNT)


def update_workbook(
    workbook_path: Path,
    start_date: date | None,
    end_date: date,
    *,
    config: Config | None = None,
    create_backup: bool = True,
    overwrite: bool = True,
) -> PreparedWorkbook | None:
    start = resolve_start_date(workbook_path, start_date)
    if end_date < start:
        raise ValueError(
            f"结束日期 {end_date.isoformat()} 早于待接续日期 "
            f"{start.isoformat()}，无需更新。"
        )
    needed = needed_update_dates(workbook_path, start, end_date, overwrite=overwrite)
    if not needed:
        log("所选日期均已有完整数据，无需抓取或写入。")
        return None
    pairs = collect_pairs(start, end_date, config=config, dates=needed)
    cancellation_checkpoint()
    prepared = prepare_workbook(workbook_path, pairs, overwrite=overwrite)
    backup = commit_prepared_workbook(prepared, create_backup=create_backup)
    log(
        f"已更新 {prepared.original}：日前 {start.isoformat()} 至 "
        f"{end_date.isoformat()}，实际 {(start - timedelta(days=3)).isoformat()} 至 "
        f"{(end_date - timedelta(days=3)).isoformat()}；写入第 {prepared.first_row}-{prepared.last_row} 行。"
    )
    if backup:
        log(f"备份：{backup}")
    return prepared


def interactive_login(config: Config | None = None) -> None:
    standalone_login(
        load_auth_module(),
        config or load_config(),
        app_url=APP_URL,
        log=log,
        label="交易系统信息更新模块的独立",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="抓取现货运行日报市场负荷信息并接续更新交易系统信息收集表"
    )
    parser.add_argument("--workbook", type=Path)
    parser.add_argument("--start-date", help="日前开始日期；不填时优先补已有日期组空值，再从表尾接续")
    parser.add_argument(
        "--end-date",
        default=(date.today() - timedelta(days=1)).isoformat(),
        help="日前结束日期 YYYY-MM-DD，默认昨日",
    )
    parser.add_argument("--no-backup", action="store_true", help="不保留时间戳备份")
    parser.add_argument("--skip-existing", action="store_true", help="已有非空单元格时跳过，不覆盖")
    parser.add_argument("--headed", action="store_true", help="显示抓取浏览器")
    parser.add_argument("--dry-run", action="store_true", help="只抓取并校验，不写入 Excel")
    parser.add_argument("--login", action="store_true", help="登录并保存本模块独立会话")
    args = parser.parse_args()
    try:
        config = replace(load_config(), headless=not args.headed)
        if args.login:
            interactive_login(config)
            return 0
        if args.workbook is None:
            parser.error("请通过 --workbook 指定目标工作簿")
        requested_start = validate_date(args.start_date) if args.start_date else None
        start_date = resolve_start_date(args.workbook, requested_start)
        end_date = validate_date(args.end_date)
        if end_date < start_date:
            log(
                f"无需更新：工作簿已接续至日前 "
                f"{(start_date - timedelta(days=1)).isoformat()}，"
                f"所选结束日期为 {end_date.isoformat()}。"
            )
            return 0
        if args.dry_run:
            needed = needed_update_dates(args.workbook, start_date, end_date, overwrite=not args.skip_existing)
            pairs = collect_pairs(start_date, end_date, config=config, dates=needed)
            log(
                f"校验通过：{len(pairs)} 组，日前 {start_date} 至 {end_date}，"
                f"实际 {start_date - timedelta(days=3)} 至 {end_date - timedelta(days=3)}。"
            )
            return 0
        update_workbook(
            args.workbook,
            start_date,
            end_date,
            config=config,
            create_backup=not args.no_backup,
            overwrite=not args.skip_existing,
        )
        return 0
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return 130
    except Exception as exc:
        from toolbox_shared.cli_login import emit_login_error
        emit_login_error(exc)
        print(f"失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
