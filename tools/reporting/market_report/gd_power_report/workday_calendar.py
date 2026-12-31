"""Report title wording for China's official holiday calendar."""

from datetime import date

from toolbox_shared.china_calendar import date_status, is_workday

WEEKDAYS = "一二三四五六日"


def format_date_status(value: date) -> str:
    status = date_status(value) or "日历待更新"
    return f"{value.month}月{value.day}日，周{WEEKDAYS[value.weekday()]}，{status}"
