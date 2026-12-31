"""Report date read from the D workbook, shared by the page and service worker.

Kept free of Tk imports because ``workflows`` also uses it while running a
headless service task.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from toolbox_shared.storage import WORKSPACE_ROOT


_REPORT_MODULES = WORKSPACE_ROOT / "tools/reporting/market_report/gd_power_report"


def manual_market_module():
    from .runtime import load_module
    return load_module("toolbox_manual_market", _REPORT_MODULES / "manual_market.py")


def report_dates_module():
    from .runtime import load_module
    return load_module(
        "toolbox_market_report_dates",
        _REPORT_MODULES / "report_dates.py",
    )


def report_date_from_day_report(path: str | Path) -> date:
    return report_dates_module().infer_report_date(Path(path))
