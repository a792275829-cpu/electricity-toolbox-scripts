"""Test local history independently of real account and workbook data."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "电力工具箱")]
from toolbox.desktop_history import DesktopHistory, DAY


class DesktopHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.history = DesktopHistory(folder.name)
        self.task = dict(id="x", name="测试", tool_id="market-table", state="running")
        self.log = dict(task_id="x", kind="log", message="password=private-value", sequence=1)

    def test_crash_is_never_replayed(self):
        self.history.save([self.task], [self.log])
        row, = self.history.load()
        self.assertEqual(row["state"], "interrupted")
        self.assertTrue(row["archived"])
        self.task.update(state="failed", error="cookie: private-value", values=dict(password="private-value"))
        self.history.save([self.task], [self.log])
        row, = self.history.load()
        self.assertEqual(row["state"], "failed")
        self.assertNotIn("private-value", str(row))
        self.assertNotIn("values", row)
        self.assertEqual(len(self.history.logs("x")), 1)
        self.assertNotIn("private-value", str(self.history.logs("x")))

    def test_independent_expiry(self):
        self.history.save([self.task], [self.log])
        with self.history.connect() as db:
            self.history.prune(db, time.time() + 8 * DAY)
        self.assertFalse(self.history.logs("x"))
        self.assertEqual(len(self.history.load()), 1)
        with self.history.connect() as db:
            self.history.prune(db, time.time() + 31 * DAY)
        self.assertFalse(self.history.load())

    def test_cleanup_keeps_current_and_files(self):
        output = self.history.path.parent / "output.xlsx"
        output.touch()
        self.task.update(state="succeeded", result=dict(outputs=[str(output)]))
        self.history.save([self.task, dict(self.task, id="keep")], [self.log])
        self.history.clear(["keep"])
        self.assertEqual([t["id"] for t in self.history.load()], ["keep"])
        self.assertFalse(self.history.logs("x"))
        self.assertTrue(output.exists())
