"""JSON-lines transport for the headless Python business layer (protocol 3)."""
from __future__ import annotations
import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "电力工具箱")]
from toolbox.desktop_history import DesktopHistory
from toolbox.service import ToolboxService
from toolbox.tasks import TaskEvent, TaskEventKind
from toolbox_shared.redaction import redact
from github_update import GitHubUpdater


READ_ONLY_IO = frozenset({
    "ui.local.sheets", "ui.diagnostics", "ui.group.inspect", "ui.daily.date", "ui.daily.context",
    "ui.wps.login_status",
})


class DesktopService(ToolboxService):
    def __init__(self, workspace, emit):
        super().__init__(workspace)
        self.emit = emit
        self.history = None
        self.history_error = False
        self.history_lock = threading.Lock()
        if root := os.environ.get("TOOLBOX_DATA_ROOT"):
            try:
                self.history = DesktopHistory(root)
            except Exception:
                self.history_error = True
                print("无法打开任务历史", file=sys.stderr)
        self.updater = GitHubUpdater(os.environ.get("TOOLBOX_APP_VERSION", "0.0.0"))
        self.release = None
        self.update_task = None
        self.update_checking = False
        self.update_error = None
        self.install_task = None

    def archive(self):
        if self.history is None:
            return
        try:
            with self.history_lock:
                with self._lock:
                    events = list(self._journal)
                    tasks = self.snapshots()
                self.history.save(tasks, events)
        except Exception:
            if not self.history_error:
                self.history_error = True
                self.emit(dict(event=dict(kind="history-error")))
            print("任务历史保存失败", file=sys.stderr)

    def task_finished(self, snapshot, action):
        if action in {"run", "update", "predict", "preview"}:
            self.emit(dict(event=dict(kind="task-finished", name=snapshot.name, state=snapshot.state.value)))

    def call(self, method, params):
        if method.startswith("history.") and self.history is None and self.history_error:
            raise RuntimeError("无法打开任务历史，请检查存储空间和数据目录权限")
        if method == "history.list":
            return self.history.load() if self.history else []
        if method == "history.logs":
            return self.history.logs(params["id"]) if self.history else []
        if method == "history.clear":
            if self.history:
                with self.history_lock:
                    self.history.clear([t["id"] for t in self.snapshots()])
            return True
        if method == "start":
            task = super().call(method, params)
            self.archive()
            return task
        if method == "health.startup":
            return {"version": self.updater.current}
        if method == "updates.reserve":
            self.updater.prepare_update()
            return super().call('prepare_update', {})
        if method == "updates.abort":
            self.updater.abort_update()
            with self._lock:
                self.install_task = None
            return super().call('abort_update', {})
        if method == "updates.commit_install":
            if not self.maintenance:
                raise ValueError("工具箱尚未进入更新状态")
            return self.updater.commit_install()
        if method == "updates.prepare_install":
            with self._lock:
                if not self.maintenance or self.updater.downloaded is None:
                    raise ValueError("请先下载并校验更新")
                version, path, _ = self.updater.downloaded
                if params.get('version') != version or str(path) != params.get('path'):
                    raise ValueError("安装包与已下载版本不一致")
                if self.install_task and self.registry.snapshot(self.install_task).state.value != 'failed':
                    return self.install_task
                if self.registry.has_running_tasks():
                    raise ValueError("请等待正在运行的任务完成后安装")
                from github_update import Release
                self.install_task = self.registry.start_callable('准备自动安装',
                    lambda token, emit: self.updater.prepare_install(Release(version, '', '', None), path),
                    cancellable=False)
                return self.install_task
        if method in {"check_updates", "updates.check"}:
            with self._lock:
                if self.update_checking:
                    return True
                self.update_checking = True
                self.update_error = None

            def check():
                try:
                    release = self.updater.check()
                    event = dict(kind="update-available", release=asdict(release) if release else None)
                    error = None
                except Exception as exc:
                    release = None
                    error = redact(str(exc))
                    event = dict(kind="update-error", message=error)
                with self._lock:
                    self.release = release
                    self.update_error = error
                    self.update_checking = False
                    self.emit(dict(event=event))

            threading.Thread(target=check, daemon=True).start()
            return True
        if method == "updates.status":
            with self._lock:
                return dict(checking=self.update_checking, error=self.update_error,
                            release=asdict(self.release) if self.release else None)
        if method == "updates.download":
            with self._lock:
                if self.closed.is_set():
                    raise ValueError("工具箱正在退出")
                if self.update_task and any(s.task_id == self.update_task for s in self.registry.active_snapshots()):
                    return self.update_task
                release = self.release
                if release is None:
                    raise ValueError("请先检查更新")
                if params.get("version") and params["version"] != release.version:
                    raise ValueError("版本信息已变化，请重新检查更新")
                def download(token, emit):
                    class CancelEvent:
                        def is_set(self):
                            return token.cancelled
                    path = self.updater.download(release, CancelEvent(),
                        lambda fraction: emit(TaskEvent("", TaskEventKind.PROGRESS, progress=fraction)))
                    return dict(message="更新镜像已准备并校验，即将自动安装。", outputs=[str(path)])
                self.update_task = self.registry.start_callable("下载并准备更新", download)
                return self.update_task
        return super().call(method, params)


def serve(workspace):
    output = sys.stdout
    sys.stdout = sys.stderr
    lock = threading.Lock()
    def send(row):
        with lock:
            output.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            output.flush()
    service = DesktopService(workspace, send)
    wake = threading.Event()
    stop_events = threading.Event()
    service.registry.events.wake = wake.set

    def push_task_changes():
        while not stop_events.is_set():
            if not wake.wait(timeout=3600):
                service.archive()
                continue
            wake.clear()
            if stop_events.is_set():
                break
            # Batch bursts of log lines and progress without polling when idle.
            if stop_events.wait(0.06):
                break
            service.collect_events()
            service.archive()
            send(dict(event=dict(kind="tasks-changed")))
            if service.registry.events.pending_count:
                wake.set()

    event_thread = threading.Thread(target=push_task_changes, daemon=True, name="toolbox-events")
    event_thread.start()
    send(dict(event=dict(kind="service-ready", protocol=3)))
    def reply(request):
        try:
            result = service.call(request["method"], request.get("params", {}))
            send(dict(id=request.get("id"), result=result))
        except Exception as exc:
            send(dict(id=request.get("id"), error=redact(str(exc))))

    # Only read-only UI work leaves the transport thread. Mutations and
    # lifecycle commands retain their serialized ordering.
    slots = threading.BoundedSemaphore(16)

    def reply_in_worker(request):
        try:
            reply(request)
        finally:
            slots.release()

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="toolbox-ui") as workers:
        for line in sys.stdin:
            request = None
            try:
                request = json.loads(line)
                if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                    raise ValueError("请求格式无效")
                if request["method"] in READ_ONLY_IO:
                    if not slots.acquire(blocking=False):
                        raise ValueError("正在读取多个文件，请稍后重试")
                    workers.submit(reply_in_worker, request)
                else:
                    reply(request)
            except Exception as exc:
                send(dict(id=request.get("id") if isinstance(request, dict) else None, error=redact(str(exc))))
            if service.closed.is_set():
                break
    # Parent disconnect never causes a write to be killed halfway through.
    while service.registry.has_running_tasks():
        service.registry.shutdown(timeout=0.2)
        service.collect_events()
    stop_events.set()
    wake.set()
    event_thread.join()
    while service.registry.events.pending_count:
        service.collect_events()
        service.archive()
    service.archive()
    send(dict(event=dict(kind="service-closed")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=ROOT)
    serve(parser.parse_args().workspace)
