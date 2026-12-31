from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())
FILE = ROOT / "tools/publishing/group_upload/upload_daily_report.py"
TOOL_DIR = FILE.parent
for entry in (str(ROOT), str(TOOL_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from toolbox.runtime import load_module


class UploadLogSinkTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module("group_upload_window_smoke", FILE)

    def test_log_sink_can_be_swapped_and_restored(self):
        seen: list[str] = []
        previous = self.module.current_log_sink()
        self.module.set_log_sink(seen.append)
        try:
            self.module.log("写入日志")
        finally:
            self.module.set_log_sink(previous)
        self.assertEqual(seen, ["写入日志"])
        self.assertIs(self.module.current_log_sink(), previous)


if __name__ == "__main__":
    unittest.main()
