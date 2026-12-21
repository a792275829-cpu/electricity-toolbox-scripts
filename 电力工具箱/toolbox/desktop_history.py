"""Local task summaries and redacted logs. Never persist replayable requests."""
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from toolbox_shared.redaction import redact

DAY = 86400
ACTIVE = {"created", "queued", "running", "cancelling"}


class DesktopHistory:
    def __init__(self, root):
        self.path = Path(root) / ".toolbox" / "desktop" / "history.sqlite3"
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        self.cursor = 0
        self.previous = {}
        self.cleaned = 0
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, stamp REAL, summary TEXT);
                CREATE TABLE IF NOT EXISTS logs(task TEXT, stamp REAL, message TEXT);
                CREATE INDEX IF NOT EXISTS by_task ON logs(task);
            """)
            self.prune(db, time.time())

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            yield db

    def prune(self, db, now):
        db.execute("DELETE FROM tasks WHERE stamp <= ?", (now - 30 * DAY,))
        db.execute("DELETE FROM logs WHERE stamp <= ?", (now - 7 * DAY,))
        self.cleaned = now

    def save(self, tasks, events):
        now = time.time()
        changes = {}
        for task in tasks:
            key = task["id"]
            if self.previous.get(key) == task["state"] or not task.get("tool_id"):
                continue
            result = task.get("result")
            result = result if isinstance(result, dict) else {}
            summary = {k: task.get(k) for k in ("id", "tool_id", "action", "state", "created_at", "started_at")}
            # Never carry a multiline traceback into the longer-lived summary.
            error = redact(task.get("error") or "").partition("\n")[0][:500]
            summary.update(archived=True, name=redact(task["name"]), error=error,
                           result=dict(message=redact(str(result.get("message") or ""))[:4000],
                                       outputs=[p for p in result.get("outputs") or []
                                                if isinstance(p, str) and Path(p).is_absolute()]))
            changes[key] = summary
        new = [e for e in events if e["sequence"] > self.cursor]
        logs = [(e["task_id"], now, redact(e["message"])[:16000]) for e in new if e["kind"] == "log"]
        if changes or logs or now - self.cleaned >= 3600:
            with self.connect() as db:
                if now - self.cleaned >= 3600:
                    self.prune(db, now)
                db.executemany("INSERT OR REPLACE INTO tasks VALUES(?,?,?)",
                               ((key, now, json.dumps(row, ensure_ascii=False)) for key, row in changes.items()))
                db.executemany("INSERT INTO logs VALUES(?,?,?)", logs)
            self.previous.update({key: row["state"] for key, row in changes.items()})
        if new:
            self.cursor = new[-1]["sequence"]

    def load(self):
        with self.connect() as db:
            self.prune(db, time.time())
            records = []
            for raw, in db.execute("SELECT summary FROM tasks ORDER BY stamp, rowid"):
                task = json.loads(raw)
                if task["state"] in ACTIVE:
                    task.update(state="interrupted", error="后台连接中断，请核对输出及上传结果。")
                records.append(task)
            return records

    def logs(self, task):
        with self.connect() as db:
            return [row[0] for row in db.execute(
                "SELECT message FROM logs WHERE task=? AND stamp>? ORDER BY rowid DESC LIMIT 2000",
                (task, time.time() - 7 * DAY))][::-1]

    def clear(self, current):
        with self.connect() as db:
            db.execute("CREATE TEMP TABLE keep(id TEXT PRIMARY KEY)")
            db.executemany("INSERT INTO keep VALUES(?)", ((key,) for key in current))
            db.execute("DELETE FROM tasks WHERE id NOT IN (SELECT id FROM keep)")
            db.execute("DELETE FROM logs WHERE task NOT IN (SELECT id FROM keep)")
            db.commit()
            db.execute("VACUUM")
