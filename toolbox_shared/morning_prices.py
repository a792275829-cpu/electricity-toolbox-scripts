"""Read province market prices from the clearing workbook's brief analysis."""
from __future__ import annotations

import re
from datetime import date
from math import isfinite
from pathlib import Path
from unicodedata import normalize

from openpyxl import load_workbook


NUMBER = r"[-+]?\d+(?:\.\d+)?"
UP = "上涨|上升|增加|增长|升高|上行"
DOWN = "下降|下跌|减少|降低|下行|回落"
PRE_PRICE = rf"全省日前(?:发电侧)?(?:出清)?均价\s*(?:为|[:：])?\s*({NUMBER})\s*"
UNIT = r"(?:元\s*/\s*(?:兆瓦时|MWh)|厘\s*/\s*(?:千瓦时|kWh))"


def workbook_filename_date(path: Path) -> str | None:
    token = re.search(r"(?<!\d)(\d{4})\.(\d{1,2})\.(\d{1,2})(?!\d)", path.stem)
    try:
        return date(*map(int, token.groups())).isoformat() if token else None
    except ValueError:
        return None


def _brief_sheet(book, path: Path, *, day_ahead: bool, expected_date: str | None):
    actual = workbook_filename_date(path)
    if expected_date is not None and actual is not None and actual != expected_date:
        raise ValueError(f"{path.name} 文件名日期与 {expected_date} 不符")
    sheet = next((s for s in book if
                  re.sub(r"\s+", "", s.title).replace("（", "(").replace("）", ")")
                  == ("快报(日前)" if day_ahead else "快报")), None)
    if sheet is None:
        raise ValueError(f"{path.name} 未找到{'快报（日前）' if day_ahead else '快报'}工作表")
    return sheet


def read_brief_prices(path: Path, *, day_ahead: bool, expected_date: str | None = None,
                      a41_only: bool = False) -> dict:
    """Find the labelled paragraph in column A, including shifted A41/A42."""
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = _brief_sheet(book, path, day_ahead=day_ahead, expected_date=expected_date)
        prices = {}
        for row in sheet.iter_rows(min_row=41 if a41_only else 1,
                                   max_row=41 if a41_only else 80, min_col=1, max_col=1):
            cell = row[0]
            if not isinstance(cell.value, str) or (not a41_only and "简析" not in cell.value):
                continue
            kind = "PRE" if day_ahead else "RT"
            text = _normalize_brief(cell.value)
            parsed = parse_province_price(text, realtime=not day_ahead)
            if parsed:
                prices[kind] = dict(parsed, workbook=str(path), sheet=sheet.title, cell=cell.coordinate)
                if day_ahead:
                    prices[kind].update(_startup_metrics(text))
        if not prices:
            location = "A41" if a41_only else "A1:A80"
            raise ValueError(f"{path.name} {sheet.title} {location} 简析中缺少全省出清均价")
        return prices
    finally:
        book.close()


def valid_points(values):
    result = []
    for value in values or []:
        if isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if isfinite(number):
            result.append(number)
    return result


def parse_province_price(text, *, realtime):
    pattern = (rf"(?:全省(?:全天)?|全天|(?<![\w]))实时(?:发电侧)?(?:出清)?均价\s*(?:为|:)?\s*({NUMBER})\s*"
               if realtime else PRE_PRICE)
    text = _normalize_brief(text)
    match = re.search(pattern + UNIT, text, re.I)
    if not match or not isfinite(float(match[1])):
        return None
    tail = text[match.end():]
    prefix = "较日前" if realtime and re.match(r"[,：:\s(]*较日前", tail) else "环比"
    difference = _narrative_difference(tail, UNIT, prefix)
    return {"price": float(match[1]), "difference": difference, "differenceLabel": prefix}


def apply_brief_prices(payload: dict, *, day_ahead_workbook: Path | None,
                       daily_clearing_workbook: Path | None,
                       previous_day_workbook: Path | None = None, log=print) -> list[dict]:
    """Resolve each side independently, keeping the website row for audit."""
    sources = []

    def read(path, ahead, day):
        if not path:
            return None
        try:
            return read_brief_prices(Path(path), day_ahead=ahead, expected_date=day)["PRE" if ahead else "RT"]
        except (OSError, ValueError) as exc:
            log(f"工作簿市场均价未取数，保留网站价格：{exc}")
            return None

    for path, board, ahead in (
        (day_ahead_workbook, payload["priceBoard"], True),
        (daily_clearing_workbook, payload["marketAnalysisData"]["priceBoard"], False),
    ):
        source = read(path, ahead, board["selectedDate"])
        baseline = read(previous_day_workbook, True, board.get("compareDate")) if ahead else None
        if not source and not baseline:
            continue
        for row in board["rows"]:
            if row["dataType"] != ("PRE" if ahead else "RT"):
                continue
            previous = dict(row)
            if source:
                row.update(selectedDailyAvgPrice=source["price"], selectedPointCount=None)
                if ahead and source["startupCount"] is not None and "operationPublicData" in payload:
                    _apply_startup_metrics(payload, dict(source, date=row["selectedDate"]))
            if baseline:
                row.update(compareDailyAvgPrice=baseline["price"], comparePointCount=None)
            current = row.get("selectedDailyAvgPrice")
            comparison = row.get("compareDailyAvgPrice") if ahead and board.get("compareDate") else None
            if ahead and current is None:
                row["difference"] = None
            elif current is not None and comparison is not None:
                row["difference"] = round(current - comparison, 4)
            else:
                delta = source.get("difference") if source else None
                row.update(difference=delta, compareDailyAvgPrice=round(current - delta, 4)
                           if delta is not None else None, comparePointCount=None)
            detail = dict(source or {"price": current, "source": "website"}, difference=row["difference"])
            if baseline:
                detail["compareSource"] = dict(baseline, date=board.get("compareDate"))
            row["priceSource"] = detail
            sources.append(dict(detail, date=row["selectedDate"], dataType=row["dataType"], website=previous))
        board["source"] = "工作簿简析优先，网站价格看板补缺"
    return sources


def _normalize_brief(text: str) -> str:
    normalized = normalize("NFKC", text).replace("−", "-")
    return re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", normalized)


def _narrative_difference(text: str, unit: str, label="环比") -> float | None:
    # Only the immediately following clause belongs to the matched metric.
    prefix = rf"[,：:\s(]*{label}\s*[:：]?\s*"
    change = re.match(rf"{prefix}(?:小幅|略有|略)?\s*({UP}|{DOWN})\s*({NUMBER})\s*{unit}", text, re.I)
    if change:
        return abs(float(change[2])) * (-1 if change[1] in DOWN.split("|") else 1)
    flat = re.match(rf"{prefix}(?:基本持平|持平|无变化)(?=$|[\s,。.!;、)])", text)
    return 0.0 if flat else None


def _startup_metrics(text: str) -> dict:
    match = re.search(r"市场开机台数\s*(?:为|:)?\s*(\d+)\s*台", text)
    return {
        "startupCount": int(match[1]) if match else None,
        "startupDifference": _narrative_difference(text[match.end():], "台") if match else None,
    }


def _apply_startup_metrics(section: dict, source: dict) -> None:
    startup = section.setdefault("operationPublicData", {}).setdefault("startupCount", {})
    count = source["startupCount"]
    difference = source["startupDifference"]
    startup["selected"] = {"date": source["date"], "maxStartupCount": count,
                           "unit": "台", "unitCount": [] if count is None else [count]}
    startup["compare"] = {
        "maxStartupCount": count - difference if count is not None and difference is not None else None,
    }
    startup["difference"] = difference
    startup["differenceSource"] = dict(source)


def read_day_ahead_market_deltas(path: Path, *, expected_date: str) -> dict:
    """Read only D-2 快报(日前)!A41, never a shifted paragraph or another day."""
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = _brief_sheet(book, path, day_ahead=True, expected_date=expected_date)
        text = sheet["A41"].value
        if not isinstance(text, str):
            raise ValueError(f"{path.name} {sheet.title}!A41 缺少日前市场文字")
        text = _normalize_brief(text)
        price = re.search(PRE_PRICE + UNIT, text, re.I)
        return {
            **_startup_metrics(text),
            "price": float(price[1]) if price else None,
            "priceDifference": _narrative_difference(text[price.end():], UNIT) if price else None,
            "workbook": str(path), "sheet": sheet.title, "cell": "A41", "date": expected_date,
        }
    finally:
        book.close()


def apply_day_ahead_market_deltas(payload: dict, *, workbook: Path | None, log=print) -> dict:
    """Use D-2 A41 for the day-ahead price and both comparisons."""
    market = payload["marketAnalysisData"]
    board = market["priceBoard"]
    source = {"startupCount": None, "startupDifference": None, "price": None, "priceDifference": None,
              "date": board["selectedDate"], "cell": "A41"}
    try:
        if workbook is None:
            raise ValueError("未找到日清分当天出清情况工作簿")
        source = read_day_ahead_market_deltas(Path(workbook), expected_date=board["selectedDate"])
    except (OSError, ValueError) as exc:
        source["error"] = str(exc)
        log(f"日前市场 A41 未取数，标记待补充：{exc}")
    if source["price"] is None and workbook:
        try:
            brief = read_brief_prices(Path(workbook), day_ahead=True, expected_date=board["selectedDate"])["PRE"]
            source.update(price=brief["price"], priceDifference=brief["difference"], priceCell=brief["cell"])
        except (OSError, ValueError):
            pass
    _apply_startup_metrics(market, source)
    for row in board["rows"]:
        if row["dataType"] == "PRE":
            if source["price"] is None:
                source["priceSource"] = "website" if row.get("selectedDailyAvgPrice") is not None else "pending"
                source["price"] = row.get("selectedDailyAvgPrice")
                row["difference"] = None
                row["compareDailyAvgPrice"] = None
                row["comparePointCount"] = None
                continue
            price = source["price"]
            difference = source["priceDifference"]
            row["selectedDailyAvgPrice"] = price
            row["selectedPointCount"] = None
            row["difference"] = difference
            row["priceSource"] = dict(source)
            row["differenceSource"] = dict(source)
            row["compareDailyAvgPrice"] = (
                round(price - difference, 4) if price is not None and difference is not None else None
            )
            row["comparePointCount"] = None
    board["sameDayRealtime"] = True
    pre = next((r for r in board["rows"] if r["dataType"] == "PRE"), {})
    for row in board["rows"]:
        if row["dataType"] == "RT":
            actual, planned = row.get("selectedDailyAvgPrice"), pre.get("selectedDailyAvgPrice")
            row["compareDate"] = board["selectedDate"]
            row["compareDailyAvgPrice"] = planned
            row["comparePointCount"] = pre.get("selectedPointCount")
            row["difference"] = (round(actual - planned, 4) if actual is not None and planned is not None
                                 else row.get("difference") if row.get("priceSource", {}).get("differenceLabel") == "较日前" else None)
            if row.get("priceSource"):
                row["priceSource"].update(difference=row["difference"], differenceLabel="较日前")
    if "note" in board:
        board["note"] += " 日前环比取日前简析，实时均价与同日日前均价比较。"
    market["dayAheadDeltaSource"] = source
    return source
