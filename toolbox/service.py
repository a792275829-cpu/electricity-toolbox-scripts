"""Headless application service, shared task engine and bounded event journal."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from collections import deque
from dataclasses import asdict
from pathlib import Path

from toolbox_shared.credentials import CredentialStore
from toolbox_shared.redaction import redact
from toolbox_shared.storage import tool_data_dir, tool_data_root
from toolbox_shared.task_progress import PROGRESS_PREFIX
from toolbox_shared.storage import data_path
from toolbox_shared.wps_config import WRITE_CONFIRMATION
from .runtime import ToolPaths, TaskRegistry, python_executable, utf8_environment
from .service_catalog import desktop_catalog
from .tasks import ProcessRunner, ProcessExecutionError, TaskEvent, TaskEventKind
from .workflows import FieldValidationError, validate
from .tasks.errors import RemoteTaskError, error_detail

PROTOCOL_VERSION = 3
RESULT_PREFIX = "TOOLBOX_RESULT="
ERROR_PREFIX = "TOOLBOX_ERROR="


class ToolboxService:
    def __init__(self, workspace: Path):
        self.paths = ToolPaths(workspace)
        self.registry = TaskRegistry(event_capacity=2000)
        self.closed = threading.Event()
        self.maintenance = False
        self._lock = threading.RLock()
        self._power_adjust_lock = threading.Lock()
        self._power_adjust_process = None
        self._sequence = 0
        self._journal = deque(maxlen=2000)
        self._dropped = 0
        self._tasks = {}
        self._requests = {}
        self._task_inputs = {}
        self._tools = {t["id"]: t for t in desktop_catalog(self.paths)}

    def collect_events(self):
        with self._lock:
            dropped = self.registry.events.dropped_count
            if dropped > self._dropped:
                self._sequence += dropped - self._dropped
                self._journal.clear()
                self._dropped = dropped
            for event in self.registry.events.drain(limit=500):
                self._sequence += 1
                self._journal.append(dict(sequence=self._sequence, task_id=event.task_id,
                    kind=event.kind.value, message=redact(event.message)[:16000], progress=event.progress))

    def snapshots(self):
        return [dict(id=s.task_id, tool_id=self._tasks.get(s.task_id, ""), name=s.name, action=self._task_inputs.get(s.task_id, {}).get("action"),
                     state=s.state.value, cancellable=s.cancellable, message=redact(s.message),
                     created_at=s.created_at.isoformat(), started_at=s.started_at.isoformat() if s.started_at else None,
                     progress=s.progress,
                     result=s.result, error=redact(str(s.error)) if s.error else None,
                     error_detail=error_detail(s.error, tool_id=self._tasks.get(s.task_id, ""), stage="worker") if s.error else None)
                for s in self.registry.snapshots()]

    def task_finished(self, snapshot, action):
        """Hook for hosts that deliver terminal-state events."""

    def start(self, params):
        with self._lock:
            if self.closed.is_set():
                raise ValueError("工具箱正在退出")
            if self.maintenance:
                raise ValueError("工具箱正在更新，请等待更新完成")
            tool_id, action = params.get("tool_id"), params.get("action", "run")
            request_id = params.get("request_id")
            if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
                raise ValueError("任务缺少有效请求标识")
            # A timed-out invocation can be retried with the same id without a
            # second upload or workbook write.
            fingerprint = json.dumps([tool_id, action, params.get("values", {})], sort_keys=True, ensure_ascii=False)
            if request_id in self._requests:
                previous, task_id = self._requests[request_id]
                if previous != fingerprint:
                    raise ValueError("同一请求标识不能用于不同参数")
                return task_id
            p = validate(self.paths, tool_id, action, params.get("values", {}))
            if any(self._tasks.get(s.task_id) == tool_id for s in self.registry.active_snapshots()):
                raise ValueError("该工具已有任务运行，请等待完成")
            if self.confirmation(tool_id, action, p) and params.get("confirmed") is not True:
                raise ValueError("请先确认上传、覆盖或文件归类操作")
            cooperative = (tool_id == "power-adjust" and action == "fetch") or action in {"run", "update", "preview"} and tool_id in {
                "market-table", "transaction-info", "power-benefit", "spot-price",
                "group-upload", "private-batch-upload", "summary-upload", "daily-pdf-parser",
                "guangdong-price", "trade-analysis",
            } or (tool_id == "wps-writer" and action == "run")
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="toolbox-task-", suffix=".json", delete=False) as stream:
                request_path = Path(stream.name)
                json.dump(dict(tool_id=tool_id, action=action, values=p), stream, ensure_ascii=False)

            def worker(token, emit):
                result = None
                no_data = None
                first_trace = []
                trace_size = 0
                failure_detail = None
                def output(line):
                    nonlocal result, no_data, trace_size, failure_detail
                    if line.startswith(RESULT_PREFIX):
                        result = json.loads(line[len(RESULT_PREFIX):])
                    elif line.startswith(PROGRESS_PREFIX):
                        try:
                            progress = float(line[len(PROGRESS_PREFIX):])
                        except ValueError:
                            return
                        if 0 <= progress <= 1:
                            emit(TaskEvent("", TaskEventKind.PROGRESS, progress=progress))
                    elif line.startswith(ERROR_PREFIX):
                        incoming = json.loads(line[len(ERROR_PREFIX):])
                        if not failure_detail or not failure_detail.get("login_kind"):
                            failure_detail = incoming
                    else:
                        safe_line = redact(line)
                        if (first_trace or "Traceback (most recent call last)" in line) and trace_size < 16000:
                            first_trace.append(safe_line[:16000 - trace_size])
                            trace_size += len(first_trace[-1])
                        if line.startswith("无数据："):
                            no_data = line.strip()
                        emit(TaskEvent("", TaskEventKind.LOG, message=safe_line[:16000]))
                try:
                    ProcessRunner().run([python_executable(), "-u", "-B",
                        str(Path(__file__).resolve().parents[1] / "desktop/python/task_worker.py"), "--workspace", str(self.paths.workspace),
                        "--request", str(request_path)], cwd=self.paths.workspace,
                        env={**utf8_environment(), "TOOLBOX_TASK_PROGRESS": "1"},
                        token=token, on_output=output, cooperative=cooperative)
                    if result is None:
                        raise RuntimeError("业务进程未返回完成结果，请核对日志")
                    if no_data:
                        result = dict(message=no_data, outputs=[])
                    return result
                except ProcessExecutionError as exc:
                    if getattr(exc, "error_detail", {}).get("login_kind"):
                        failure_detail = {**exc.error_detail, "tool_id": tool_id, "action": action}
                    if failure_detail:
                        failure_detail["exit_code"] = exc.returncode
                        raise RemoteTaskError(f"{exc}\n{''.join(first_trace)}".rstrip(), details=failure_detail) from exc
                    if first_trace:
                        raise RuntimeError(f"{exc}\n{''.join(first_trace)}") from exc
                    raise
                finally:
                    request_path.unlink(missing_ok=True)
            def finished(snapshot):
                request_path.unlink(missing_ok=True)
                self.task_finished(snapshot, action)

            try:
                task_id = self.registry.start_callable(self._tools[tool_id]["name"], worker, cooperative=cooperative,
                    on_done=finished)
            except BaseException:
                request_path.unlink(missing_ok=True)
                raise
            self._tasks[task_id] = tool_id
            self._task_inputs[task_id] = dict(tool_id=tool_id, action=action, values={
                field["key"]: p[field["key"]] for field in self._tools[tool_id]["fields"]
            })
            self._requests[request_id] = (fingerprint, task_id)
            return task_id

    @staticmethod
    def confirmation(tool_id, action, p):
        if tool_id == "wps-writer" and action == "run":
            from .wps_recovery import describe_write
            return (describe_write(p) + "\n\n" + WRITE_CONFIRMATION).strip()
        if tool_id == "private-batch-upload" and action == "run":
            return f"确认将 {len(p.get('files') or [])} 个文件上传到「{p.get('unit', '')}」？"
        if tool_id == "group-upload" and action == "run":
            return "确认上传当前选择的数据文件？"
        if tool_id == "summary-upload":
            return "混放的日前、实时文件会先移入六个单元文件夹。确认继续归类" + ("并上传？" if action == "run" and p["mode"] != "summary" else "？")
        if tool_id == "daily-pdf-parser" and p["mode"] != "upload" and Path(p["output_path"]).exists():
            return "输出 Excel 已存在，确认覆盖？"
        return ""

    def _stop_power_adjust(self):
        process, self._power_adjust_process = self._power_adjust_process, None
        if process is None:
            return
        process.stdin.close()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        finally:
            process.stdout.close()

    def _call_power_adjust(self, method, params):
        from toolbox_shared.native_excel import native_binary
        from toolbox_shared.workbook_commit import workbook_commit_lock

        config = tool_data_dir("power-adjust", "config.json", workspace=self.paths.workspace)
        config.parent.mkdir(parents=True, exist_ok=True)
        with self._power_adjust_lock, workbook_commit_lock([config]):
            if self.closed.is_set() or self.maintenance:
                raise ValueError("工具箱正在退出或更新")
            process = self._power_adjust_process
            if process is None or process.poll() is not None:
                self._stop_power_adjust()
                binary = native_binary()
                if binary is None:
                    raise ValueError("未找到原生工作簿引擎 toolbox-price-xlsx")
                process = subprocess.Popen(
                    [str(binary), "--power-adjust", str(tool_data_root(self.paths.workspace)),
                     str(self.paths.workspace), python_executable()],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    cwd=self.paths.workspace, env=utf8_environment(), text=True, encoding="utf-8",
                )
                self._power_adjust_process = process
            request = json.dumps(dict(method=method, params=params), ensure_ascii=False, allow_nan=False)
            try:
                process.stdin.write(request + "\n")
                process.stdin.flush()
                reply = json.loads(process.stdout.readline())
            except (OSError, ValueError) as error:
                self._stop_power_adjust()
                raise ValueError("功率调整助手原生内核连接中断") from error
            if "error" in reply:
                raise ValueError(redact(reply["error"]))
            return reply["result"]

    def call(self, method, params):
        if not isinstance(params, dict):
            raise ValueError("请求参数必须是对象")
        if method.startswith("power_adjust."):
            return self._call_power_adjust(method, params)
        if method.startswith("ui."):
            with self._lock:
                if self.closed.is_set():
                    raise ValueError("工具箱正在退出")
                if not hasattr(self, "_desktop_ui"):
                    from .desktop_ui import DesktopUI
                    self._desktop_ui = DesktopUI(self)
            return self._desktop_ui.call(method, params)
        if method == "ping":
            return dict(protocol=PROTOCOL_VERSION, ui="headless", workspace=str(self.paths.workspace), pid=os.getpid())
        if method == "catalog":
            return list(self._tools.values())
        if method == "online_energy.settings":
            output = self.paths.online_energy_output_dir
            return dict(output_dir=str(output), output_exists=output.is_dir())
        if method == "auto_match":
            from datetime import date, timedelta
            from toolbox_shared.dates import parse_date_input
            from . import file_rules
            tool = params.get("tool_id")
            if tool == "trade-analysis":
                return dict(files=[str(p) for p in file_rules.find_clearing_files_for_dates(date.today())])
            if tool == "report":
                day = parse_date_input(str(params.get("report_date", "")))
                result = {}
                for key, target in zip(("online_workbook", "day_ahead_workbook", "daily_workbook"), (day-timedelta(days=1), day, day-timedelta(days=2))):
                    path = file_rules.find_workbook_for_day(target)
                    if path:
                        result[key] = str(path)
                return result
            if tool == "group-upload":
                path = file_rules.find_latest_energy_file_for_date(date.today(), tool_data_dir("group-upload", workspace=self.paths.workspace))
                return dict(files=[str(path)] if path else [])
            raise ValueError("该工具不支持自动匹配")
        if method == "prepare_task":
            tool, action = params.get("tool_id"), params.get("action", "run")
            try:
                values = validate(self.paths, tool, action, params.get("values", {}))
            except FieldValidationError as error:
                if params.get("field_feedback") is not True:
                    raise
                field = next((item for item in self._tools[tool]["fields"] if item["key"] == error.field), None)
                if field is None:
                    raise
                message = f"{field['label']}：{error}"
                if str(error) == f"请选择或填写：{error.field}":
                    message = f"请选择或填写{field['label']}。"
                return dict(field_error=dict(field=error.field, message=redact(message)))
            # Internal derived paths belong to the worker, not the public form
            # contract. Returning them makes the subsequent start reject its own
            # prepared request (e.g. summary-upload's output_file).
            public_values = {field["key"]: values[field["key"]] for field in self._tools[tool]["fields"]}
            if tool == "power-adjust" and action == "fetch" and "fetch_dates" in values:
                public_values["fetch_dates"] = values["fetch_dates"]
            return dict(values=public_values, confirmation=self.confirmation(tool, action, values))
        if method == "start":
            return self.start(params)
        if method == "task.retry":
            with self._lock:
                task_id = params.get("task_id")
                original = self._task_inputs.get(task_id)
                if original and original.get("tool_id") == "wps-writer" and original.get("action", "run") == "run":
                    raise ValueError("不能整批重试，请返回 WPS 写入工具核对各目标结果。")
                if not original or self.registry.snapshot(task_id).state.value != "failed":
                    raise ValueError("只能重试有原始参数的失败任务")
                return original
        if method == "tasks":
            return self.snapshots()
        if method == "events":
            self.collect_events()
            cursor = params.get("after", 0)
            if type(cursor) is not int or cursor < 0:
                raise ValueError("事件游标无效")
            with self._lock:
                oldest = self._journal[0]["sequence"] if self._journal else self._sequence + 1
                return dict(cursor=self._sequence, truncated=cursor < oldest - 1,
                            pending=self.registry.events.pending_count,
                            events=[e for e in self._journal if e["sequence"] > cursor])
        if method == "cancel":
            return self.registry.cancel(str(params.get("task_id", "")))
        if method == "credentials.get":
            saved = CredentialStore(self.paths.workspace).load()
            return dict(username=saved.get("username", ""), configured=bool(saved.get("password")))
        if method == "credentials.save":
            store = CredentialStore(self.paths.workspace)
            store.save(params.get("username", ""), params.get("password") or store.load().get("password", ""))
            return True
        if method == "wps.recovery":
            from .wps_recovery import recovery_view
            return recovery_view(self.paths, params["config"])
        if method == "wps.review":
            from .wps_recovery import finish_pending
            with self._lock:
                if any(self._tasks.get(s.task_id) == "wps-writer" for s in self.registry.active_snapshots()):
                    raise ValueError("写入任务尚未结束。")
                if params.get("reviewed") is not True:
                    raise ValueError("请先核对在线表格。")
                finish_pending(self.paths, params.get("revision"))
                return True
        if method == "wps.get":
            from toolbox_shared.wps_config import load_runtime_config, normalize_runtime_config
            local_path = tool_data_dir("wps-writer", "wps_excel_to_kdocs_config.json", workspace=self.paths.workspace)
            default_path = self.paths.wps_writer_dir / "wps_excel_to_kdocs_config.defaults.json"
            return normalize_runtime_config(load_runtime_config(local_path, default_path))
        if method == "wps.save":
            config = params.get("config")
            if not isinstance(config, dict) or not isinstance(config.get("configs"), list):
                raise ValueError("WPS 配置格式无效")
            from toolbox_shared.credentials import write_private_json
            write_private_json(tool_data_dir("wps-writer", "wps_excel_to_kdocs_config.json", workspace=self.paths.workspace), config)
            return True
        if method in {"wps.import", "wps.export"}:
            from toolbox_shared.wps_config import load_config_export, save_config_export
            path = Path(str(params.get("path", ""))).expanduser()
            if path.suffix.lower() != ".json":
                raise ValueError("请选择 JSON 配置文件")
            if method == "wps.import":
                return load_config_export(path)
            if path.exists() and params.get("overwrite") is not True:
                raise ValueError("输出文件已存在，请选择新的文件名")
            save_config_export(path, params["config"])
            return True
        if method == "diagnostics":
            from .diagnostics import diagnose_environment
            report = diagnose_environment(self.paths)
            return dict(ok=report.ok, summary=report.summary())
        if method in {"activate", "prepare_update", "abort_update"}:
            with self._lock:
                if method == "prepare_update":
                    if self.registry.has_running_tasks():
                        raise ValueError("请等待正在运行的任务完成后更新")
                    self.maintenance = True
                elif method == "abort_update":
                    self.maintenance = False
            return True
        if method in {"request_close", "shutdown", "installer_close", "finish_update"}:
            with self._lock:
                active = self.registry.active_snapshots()
                if active and (method != "shutdown" or params.get("cancel") is not True):
                    raise ValueError("仍有任务运行，请先结束任务或确认取消")
                if any(not s.cancellable for s in active):
                    raise ValueError("仍有不可安全中断的写入任务，请等待完成")
                remaining = self.registry.terminate_all()
                if remaining:
                    names = "、".join(getattr(task, "name", "后台任务") for task in remaining)
                    raise ValueError(f"{names}尚未退出，请等待当前操作收尾后重试")
                if hasattr(self, "_desktop_ui"):
                    self._desktop_ui.close()
                self.closed.set()
                with self._power_adjust_lock:
                    self._stop_power_adjust()
                return True
        raise ValueError("不支持的服务操作")
