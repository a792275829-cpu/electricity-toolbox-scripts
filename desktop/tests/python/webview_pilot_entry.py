"""Offline pilot: real JSON transport, task engine, subprocess and XLSX writer.

Only website calls are replaced with sample responses.
The desktop prototypes select this entry with an isolated data directory.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "电力工具箱"), str(ROOT / "desktop/python")]

from toolbox.runtime import load_module
from toolbox.service import ProcessRunner, PROGRESS_PREFIX, RESULT_PREFIX
from toolbox_shared.storage import WORKSPACE_ROOT, data_path
from service_bridge import DesktopService, serve


def output_directory():
    if os.environ.get("TOOLBOX_WEBVIEW_PILOT_FIXTURE") != "1" or not os.environ.get("TOOLBOX_DATA_ROOT"):
        raise RuntimeError("WebView 样例服务必须使用隔离数据目录。")
    return data_path(WORKSPACE_ROOT / "上网电量抓取/输出")


class FixtureRunner(ProcessRunner):
    def run(self, command, **kwargs):
        command = list(command)
        original = str(ROOT / "desktop/python/task_worker.py")
        if original not in command:
            raise ValueError("样例服务只允许运行隔离任务。")
        command[command.index(original)] = str(Path(__file__).resolve())
        return super().run(command, **kwargs)


class FixtureService(DesktopService):
    def call(self, method, params):
        if method in {"ui.section.editor", "ui.updates.page"}:
            raise ValueError("样例模式不支持此操作。")
        if method == "auto_match":
            return {"files": []}
        if method == "ui.credentials.verify":
            return dict(text="样例模式不联网验证",kind="neutral",running=False,retry=False)
        if method == "ui.requires_credentials":
            return False
        if method.startswith("ui.") or method in {"wps.get","wps.save","wps.import","wps.export","wps.recovery","wps.review"}:
            return super().call(method, params)
        if method == "online_energy.settings":
            output = output_directory()
            output.mkdir(parents=True, exist_ok=True)
            return dict(output_dir=str(output), output_exists=True)
        if method in {"start", "prepare_task"}:
            if params.get("tool_id") not in {"online-energy", "market-report"} or params.get("action", "run") != "run":
                raise ValueError("样例模式仅支持导出上网电量和生成日报，不连接网站。")
        elif method not in {"ping", "catalog", "tasks", "events", "task.retry", "cancel", "shutdown", "request_close"}:
            raise ValueError("样例模式不支持此操作。")
        return super().call(method, params)


def sample_rows(module, day, value):
    companies = [
        dict(tenantId="shantou", name="汕头电厂"),
        dict(tenantId="qingyuan", name="清远电厂"),
    ]

    def fetch(_context, run_date, _tenant_id, *, metric="onlineEle"):
        first_hour = value if metric == "onlineEle" else 2.5
        return [dict(unitId="sample-unit", runDate=run_date, onlineEle=[first_hour] + [None] * 23)]

    with patch.multiple(
        module,
        switch_company=lambda *_: None,
        get_units=lambda _: [dict(id="sample-unit", unitName="#1")],
        fetch_fire_rows=fetch,
        fetch_qingyuan_rows=fetch,
    ):
        return module.collect_date_rows(day, None, companies, module.Config(request_delay_seconds=0))


def worker(request_path):
    request = json.loads(request_path.read_text())
    if request["action"] != "run":
        raise ValueError("样例任务类型错误。")
    if request["tool_id"] == "market-report":
        from market_report_pilot import run_worker
        return run_worker()
    if request["tool_id"] != "online-energy":
        raise ValueError("样例任务类型错误。")
    module = load_module("webview_pilot_online_energy", ROOT / "上网电量抓取/export_online_energy.py")
    days = module.range_dates(request["values"]["start_date"], request["values"]["end_date"])
    if len(days) > 3:
        raise ValueError("样例模式每次最多导出 3 天。")
    output = output_directory() / uuid4().hex[:12]
    for step in range(12):
        print(f"样例数据准备 {step + 1}/12", flush=True)
        print(f"{PROGRESS_PREFIX}{(step + 1) / 13}", flush=True)
        time.sleep(0.2)
    if os.environ.get("TOOLBOX_COMPARISON_INTERACTIONS"):
        for index in range(120):
            print(f"离线日志滚动样例 {index + 1:03d}/120", flush=True)
    import openpyxl
    outputs = []
    for index, day in enumerate(days):
        value = 12.5 + index
        path = module.save_excel(day, sample_rows(module, day, value), output)
        book = openpyxl.load_workbook(path)
        try:
            sheet = book["汇总"]
            if [sheet["A1"].value, sheet["A2"].value, sheet["A3"].value, sheet["A3"].number_format] != [
                "汕头 实际上网电量（万千瓦时）", "1号机", value, "General"
            ]:
                raise RuntimeError("样例工作簿回读不一致。")
            if [sheet["A30"].value, sheet["B30"].value, sheet["A31"].value, sheet["B31"].value] != [
                value * 10, 25, None, None
            ]:
                raise RuntimeError("清远样例电量回读不一致。")
        finally:
            book.close()
        print(f"已保存并回读：{path}", flush=True)
        outputs.append(str(path))
    print(RESULT_PREFIX + json.dumps(dict(message=f"已生成 {len(outputs)} 个样例工作簿，回读验证通过。", outputs=outputs), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--request", type=Path)
    args = parser.parse_args()
    output_directory()  # Fail before starting if isolation is missing.
    if args.request:
        worker(args.request)
    else:
        import toolbox.service
        import service_bridge
        toolbox.service.ProcessRunner = FixtureRunner
        service_bridge.DesktopService = FixtureService
        if os.environ.get("TOOLBOX_WEBVIEW_PILOT") == "1" or os.environ.get("TOOLBOX_WEBVIEW_UI") == "1":
            receipt = ROOT / ("logs/webview-ui-process.json" if os.environ.get("TOOLBOX_WEBVIEW_UI") == "1" else "logs/webview-pilot-process.json")
            receipt.parent.mkdir(exist_ok=True)
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(dict(ui_pid=os.getppid(), service_pid=os.getpid()), indent=2))
            temporary.replace(receipt)
        serve(args.workspace)
