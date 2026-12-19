"""Local release-to-release desktop comparison using synthetic data only."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time
import unicodedata

from openpyxl import load_workbook
from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from toolbox_shared.storage import WORKSPACE_ROOT as ROOT

sys.path[:0] = [str(ROOT / "电力工具箱"), str(ROOT / "desktop/tests/python")]
from toolbox.file_dialogs import FileDialogState
from market_report_pilot import make_workbooks

RUNS = ROOT / "logs/gpui-comparison"
GPUI = RUNS / "gpui-target/release/toolbox-gpui-pilot"
TAURI = ROOT / "desktop/src-tauri/target/release/electricity-toolbox"
CONTROL = RUNS / "control"
SHELL = ROOT / "00_启动/GPUI离线原型.command"
COMMAND_FLAG = 1 << 20
SHIFT_FLAG = 1 << 17

def control(action, pid, *args):
    return subprocess.check_output([CONTROL, action, str(pid), *map(str, args)], text=True)


def wait_until(predicate, timeout, what):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = predicate()
        if result:
            return result
        time.sleep(0.005)
    raise TimeoutError(what)


def process_table():
    lines = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss=,comm="], text=True)
    return {int(pid): {"pid": int(pid), "parent": int(parent), "rss_kib": int(rss), "command": name}
            for pid, parent, rss, name in (line.split(None, 3) for line in lines.splitlines())}


def descendants(table, parent):
    children = {pid for pid, row in table.items() if row["parent"] == parent}
    return children.union(*(descendants(table, child) for child in children))


def measure_memory(pid, baseline, host):
    after = process_table()
    local = {pid, *descendants(after, pid)}
    webkit = {key for key in after.keys() - baseline.keys()
              if "/WebKit.framework/" in after[key]["command"]} if host == "tauri" else set()
    included = [after[key] for key in sorted(local | webkit) if key in after]
    return {"rss_kib": sum(row["rss_kib"] for row in included), "processes": included,
            "descendants": sorted(local - {pid}), "new_webkit": sorted(webkit)}


def set_workbooks(data, files):
    settings = FileDialogState(data / "电力工具箱/file_dialog_settings.json")
    for key, path in files.items():
        settings.remember_file(f"market-report.{key}", path)


@contextmanager
def launch(host, folder, files, *, theme="light", interactions=False):
    folder.mkdir(parents=True)
    data = folder / "data"
    data.mkdir()
    set_workbooks(data, files)
    ready = folder / "ready"
    common = {**os.environ, "TOOLBOX_COMPARISON_READY": str(ready),
              "TOOLBOX_COMPARISON_THEME": theme, "TOOLBOX_WORKSPACE": str(ROOT),
              "TOOLBOX_DATA_ROOT": str(data)}
    common.pop("TOOLBOX_UPDATE_HEALTH_FILE", None)
    common.pop("TOOLBOX_COMPARISON_INTERACTIONS", None)
    if interactions:
        common["TOOLBOX_COMPARISON_INTERACTIONS"] = str(folder / "interactions.jsonl")
    if host == "tauri":
        command = [TAURI]
        common["TOOLBOX_DESKTOP_COMPARISON"] = "1"
    else:
        command = [GPUI, ROOT, data]
    baseline = process_table()
    with (folder / "process.log").open("wb") as log:
        started = time.perf_counter()
        proc = subprocess.Popen(command, env=common, stdout=log, stderr=log)
        try:
            def ready_or_exited():
                if proc.poll() is not None:
                    raise RuntimeError(f"{host} 已退出，退出码 {proc.returncode}，日志 {log.name}")
                return ready.exists()
            wait_until(ready_or_exited, 15, f"{host} 首页未就绪")
            sample = {"startup_ms": (time.perf_counter() - started) * 1000, "pid": proc.pid}
            if int(ready.read_text()) != proc.pid:
                raise RuntimeError(f"{host} 首页就绪记录 PID 不匹配")
            time.sleep(0.65)
            sample.update(measure_memory(proc.pid, baseline, host))
            yield proc.pid, sample
        except Exception:
            if proc.poll() is None:
                try:
                    screenshot(proc.pid, folder, "failure")
                except (subprocess.CalledProcessError, KeyError, ValueError):
                    pass
            raise
        finally:
            if proc.poll() is None:
                run_failed = sys.exc_info()[0] is not None
                owned = descendants(process_table(), proc.pid)
                forced_exit = False
                try:
                    if host == "gpui":
                        control("click", proc.pid, 18, 15)
                    else:
                        control("close", proc.pid)
                    proc.wait(timeout=10)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=6)
                        forced_exit = True
                wait_until(lambda: not (owned & process_table().keys()), 5, f"{host} 有遗留工作进程")
                if forced_exit and not run_failed:
                    raise RuntimeError(f"{host} 窗口未能正常退出，已终止本次样例进程")


def screenshot(pid, folder, name):
    window = json.loads(control("window", pid))
    path = folder / f"{name}.png"
    subprocess.run(["screencapture", "-x", "-o", "-l", str(window["id"]), path], check=True)
    return window["bounds"]


def business_readback(data):
    results = {}
    excel = list(data.glob("上网电量抓取/输出/*/*.xlsx"))
    if len(excel) != 1:
        raise AssertionError(f"预计生成 1 个工作簿，实际 {len(excel)}")
    book = load_workbook(excel[0])
    try:
        sheet = book["汇总"]
        coordinates = ["A1","A2","A3","A4","A28","B28","A29","B29","A30","B30","A31","B31"]
        cells = {key: [sheet[key].value, sheet[key].number_format] for key in coordinates}
        assert cells["A1"][0] == "汕头 实际上网电量（万千瓦时）"
        assert cells["A28"][0] == "清远 实际上网电量（万千瓦时）"
        filename = re.fullmatch(r"上网电量汇总_(\d{4}-\d{2}-\d{2})\.xlsx", excel[0].name)
        assert filename, excel[0].name
        plan_date = date.fromisoformat(filename.group(1)) + timedelta(days=2)
        assert cells["B28"][0] == f"清远 {plan_date} 计划电量（万千瓦时）"
        assert [cells[key][0] for key in ("A2", "A29", "B29")] == ["1号机"] * 3
        assert [cells[key] for key in ("A3", "A30", "B30")] == [[12.5, "General"], [125, "General"], [25, "General"]]
        assert all(cells[key][0] is None for key in ("A4", "A31", "B31"))
        results["excel"] = {"file": excel[0].name, "cells": cells}
    finally:
        book.close()
    pdfs = sorted(data.glob("南方分公司电力市场日报/输出/2026-11-08/*.pdf"))
    assert len(pdfs) == 2, f"预计生成 2 个 PDF，实际 {len(pdfs)}"
    results["pdf"] = {}
    for path in pdfs:
        pdf = PdfReader(path)
        content = unicodedata.normalize("NFKC", "\n".join(page.extract_text() for page in pdf.pages))
        for expected in ("2026年11月8日", "11月6日", "15,700", "431.25", "-52.5", "264", "煤机\n123\n环比 ▲ 23", "待补充"):
            assert expected in content, (path.name, expected)
        assert "999" not in content, path.name
        results["pdf"][path.name] = {"pages": len(pdf.pages), "text": content}
    return results


def switch_tool(pid, report):
    control("click", pid, 92, 434 if report else 83)
    time.sleep(0.16)


def run_interactions(pid, host, folder, *, screenshots=False, generate_report=True):
    data = folder / "data"
    control("front", pid)
    control("click", pid, 436, 793)
    wait_until(lambda: list(data.glob("上网电量抓取/输出/*/*.xlsx")), 15, f"{host} 上网电量样例未生成")
    time.sleep(0.75)
    # Coordinates follow the corresponding release layout. A receipt is
    # produced only when the application's real wheel handler sees the input.
    if screenshots:
        screenshot(pid, folder, "online-completed")
    receipts = folder / "interactions.jsonl"
    for _ in range(2):
        control("click", pid, 1376, 747)
        time.sleep(0.25)
        control("scroll", pid, 540, 655)
        if receipts.is_file() and '"scroll_frame"' in receipts.read_text():
            break
    else:
        raise AssertionError(f"{host} 日志抽屉没有收到滚动事件")
    if screenshots:
        screenshot(pid, folder, "online-log")
    switch_tool(pid, True)
    if screenshots:
        screenshot(pid, folder, "report-filled")
    control("click", pid, 304, 793)
    time.sleep(0.55)
    if screenshots:
        screenshot(pid, folder, "manual-empty")
    control("click", pid, 750, 304)
    paste = "\n".join(["999\t998"] + ["\t"] * 5 + ["123\t100", "\t", "\t"])
    control("paste", pid, paste)
    control("key", pid, 6, COMMAND_FLAG)  # Z
    control("key", pid, 125)  # Down
    control("key", pid, 36, SHIFT_FLAG)  # Shift-return moves up again
    control("paste", pid, paste)
    if screenshots:
        screenshot(pid, folder, "manual-pasted")
    control("key", pid, 36, COMMAND_FLAG)
    time.sleep(0.30)
    if screenshots:
        screenshot(pid, folder, "manual-after-save")
    if generate_report:
        control("click", pid, 542, 793)
        wait_until(lambda: len(list(data.glob("南方分公司电力市场日报/输出/*/*.pdf"))) == 2,
                   35, f"{host} 日报样例未生成")
        time.sleep(0.2)
        if screenshots:
            screenshot(pid, folder, "report-completed")
        return business_readback(data)
    return None


def collect_visuals(folder, files):
    for theme in ("light", "dark"):
        for host in ("tauri", "gpui"):
            with launch(host, folder / theme / host, files, theme=theme) as (pid, _):
                for width, height in ((1440, 820), (900, 600), (960, 820), (961, 820)):
                    target = folder / theme / host / f"{width}x{height}"
                    target.mkdir()
                    control("resize", pid, width, height)
                    switch_tool(pid, False)
                    bounds = screenshot(pid, target, "online")
                    assert (bounds["Width"], bounds["Height"]) == (width, height), bounds
                    switch_tool(pid, True)
                    screenshot(pid, target, "report")
                    control("click", pid, 274, height - 27)
                    time.sleep(0.3)
                    screenshot(pid, target, "manual")
                    control("key", pid, 53)  # Escape
                control("resize", pid, 1440, 820)
                target = folder / theme / host / "states"
                target.mkdir()
                control("click", pid, 304, 793)
                time.sleep(0.3)
                matrix = "\n".join(f"{index * 10}\t{index * 9}" for index in range(1, 10))
                for period, tab_x in (("day-ahead", 360), ("realtime", 480)):
                    control("click", pid, tab_x, 167)
                    control("click", pid, 750, 304)
                    screenshot(pid, target, f"{period}-focus")
                    control("paste", pid, matrix)
                    screenshot(pid, target, f"{period}-18-values")
                    control("key", pid, 6, COMMAND_FLAG)
                    screenshot(pid, target, f"{period}-undone")
                control("key", pid, 53)
                switch_tool(pid, False)
                control("click", pid, 436, 793)
                time.sleep(0.40)
                screenshot(pid, target, "running-disabled")
                data = folder / theme / host / "data"
                wait_until(lambda: list(data.glob("上网电量抓取/输出/*/*.xlsx")), 12,
                           f"{host} 未生成视觉验收样例")
                time.sleep(0.5)
                control("click", pid, 390, 112)
                control("key", pid, 53)
                control("key", pid, 0, COMMAND_FLAG)  # A
                control("paste", pid, "2026-02-30")
                control("click", pid, 436, 793)
                time.sleep(0.25)
                screenshot(pid, target, "invalid-date")
    compare_visuals(folder)


def compare_visuals(folder):
    from PIL import Image, ImageChops

    def image(name, width, height):
        with Image.open(name) as source:
            return source.convert("RGB").resize((width, height), Image.Resampling.BOX)

    def geometry(online, report, manual):
        width, height = online.size
        pixels = online.load()
        sample_x = width - 90
        body = pixels[sample_x, height // 2]
        sidebar = next((x for x in range(150, 250) if pixels[x, height // 2] == body), None)
        header = next((y for y in range(55, 88) if pixels[sample_x, y] != body), None)
        dock = next((y for y in range(height - 60, height - 45) if pixels[sample_x, y] != body), None)
        report_top = next((y for y in range(405, 458)
                           if report.getpixel((170, y)) != pixels[170, y]), None)
        field_x = 278 if width <= 960 else 390
        date_top = next((y for y in range(90, 147) if pixels[field_x, y] != body), None)
        left = next((x for x in range(10, width // 2)
                     if manual.getpixel((x, height // 2)) == body), None)
        top = next((y for y in range(20, height // 2)
                    if manual.getpixel((width // 2, y)) == body), None)
        return {"sidebar_right_x": sidebar, "header_rule_y": header, "dock_rule_y": dock,
                "report_selected_top_y": report_top, "date_input_top_y": date_top,
                "manual_left_x": left, "manual_top_y": top}

    measurements = {}
    for theme in ("light", "dark"):
        for width, height in ((1440, 820), (900, 600), (960, 820), (961, 820)):
            size = f"{width}x{height}"
            target = folder / "diff" / theme / size
            target.mkdir(parents=True, exist_ok=True)
            frames = {host: {scene: image(folder / theme / host / size / f"{scene}.png", width, height)
                             for scene in ("online", "report", "manual")}
                      for host in ("tauri", "gpui")}
            layout = {host: geometry(images["online"], images["report"], images["manual"])
                      for host, images in frames.items()}
            layout["gpui_minus_tauri"] = {
                name: values[1] - values[0] if None not in values else None
                for name in layout["tauri"]
                for values in [(layout["tauri"][name], layout["gpui"][name])]
            }
            measurements[f"{theme}/{size}"] = layout
            for scene in frames["tauri"]:
                first, second = frames["tauri"][scene], frames["gpui"][scene]
                result = Image.new("RGB", (3 * width, height))
                for index, shot in enumerate((first, second, ImageChops.difference(first, second))):
                    result.paste(shot, (index * width, 0))
                result.save(target / f"{scene}.png")
    (folder / "geometry.json").write_text(json.dumps(measurements, indent=2))


def describe(values):
    ordered = sorted(values)
    return {"n": len(values), "median": statistics.median(values),
            "p95": ordered[math.ceil(len(values) * 0.95) - 1],
            "min": ordered[0], "max": ordered[-1]}


def summarize(folder, samples, interactions):
    summary = {}
    for host in ("tauri", "gpui"):
        runs = [x for x in samples if x["host"] == host]
        summary[host] = {
            metric: describe([run[metric] for run in runs]) for metric in ("startup_ms", "rss_kib")
        }
        if not interactions:
            continue
        metrics = {}
        for run in runs:
            source = folder / f'{run["round"]:02d}-{host}' / "interactions.jsonl"
            actions = {}
            for line in source.read_text().splitlines():
                record = json.loads(line)
                actions.setdefault(record["action"], []).append(record["ms"])
            assert actions.keys() == {"switch", "scroll", "scroll_frame", "paste", "undo", "navigate"}, (source, actions.keys())
            for action, values in actions.items():
                metrics.setdefault(action, []).extend(values)
        summary[host]["scroll_frame_interval_ms"] = describe(metrics.pop("scroll_frame"))
        summary[host]["event_to_frame_ms"] = {action: describe(values) for action, values in metrics.items()}
    (folder / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--skip-build", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--startup-only", action="store_true")
    modes.add_argument("--visuals", action="store_true", help="截取两版的浅色与深色布局")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats 必须大于等于 1")
    RUNS.mkdir(parents=True, exist_ok=True)
    if not args.skip_build:
        subprocess.run([SHELL, "--build-only"], check=True)
        env = {**os.environ, "PATH": f"{Path.home() / '.cargo/bin'}:{os.environ['PATH']}",
               "MACOSX_DEPLOYMENT_TARGET": "14.0"}
        subprocess.run(["npm", "run", "build", "--", "--no-bundle", "--config",
                        "src-tauri/tauri.gpui-comparison.conf.json", "--features", "gpui-comparison"],
                       cwd=ROOT / "desktop", env=env, check=True)
    subprocess.run(["swiftc", ROOT / "desktop/tests/macos/comparison.swift", "-o", CONTROL], check=True)
    folder = RUNS / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir()
    files = make_workbooks(folder / "workbooks")
    initial_front = int(control("frontmost", 0))
    samples, business = [], {}
    try:
        if args.visuals:
            collect_visuals(folder, files)
            print(folder)
            return
        for repeat in range(args.repeats + 1):
            hosts = ("tauri", "gpui") if repeat % 2 == 0 else ("gpui", "tauri")
            for host in hosts:
                run_dir = folder / f"{repeat:02d}-{host}"
                with launch(host, run_dir, files, interactions=not args.startup_only and repeat > 0) as (pid, sample):
                    if repeat > 0:
                        samples.append({"round": repeat, "host": host, **sample})
                        (folder / "samples.json").write_text(json.dumps(samples, indent=2, ensure_ascii=False))
                        if not args.startup_only:
                            result = run_interactions(pid, host, run_dir, screenshots=repeat == 1, generate_report=repeat == 1)
                            if result:
                                business[host] = result
                                (folder / "business.json").write_text(json.dumps(business, indent=2, ensure_ascii=False))
        if business and business["gpui"] != business["tauri"]:
            raise AssertionError("两版业务输出的回读结果不一致")
    finally:
        if initial_front > 0:
            control("front", initial_front)
    print(folder)
    summarize(folder, samples, not args.startup_only)


if __name__ == "__main__":
    main()
