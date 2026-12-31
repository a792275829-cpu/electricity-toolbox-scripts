from __future__ import annotations

import sys
import shutil
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REPORT_ROOT = ROOT / "tools/reporting/market_report"


class MarketReportIntegrationTests(unittest.TestCase):
    def test_report_uses_toolbox_login_code_with_separate_state(self) -> None:
        sys.path.insert(0, str(REPORT_ROOT))
        try:
            from gd_power_report.collector.auth import load_toolbox_auth_module

            with tempfile.TemporaryDirectory() as directory:
                workspace = Path(directory).resolve()
                login_dir = workspace / "tools/collection/online_energy"
                login_dir.mkdir(parents=True, exist_ok=True)
                (workspace / "toolbox_shared").symlink_to(ROOT / "toolbox_shared", target_is_directory=True)
                shutil.copy2(ROOT / "tools/collection/online_energy" / "export_online_energy.py", login_dir)
                from toolbox_shared.storage import tool_data_dir
                seed_state = tool_data_dir("online-energy", "auth_state.json", workspace=workspace)
                seed_state.parent.mkdir(parents=True, exist_ok=True)
                seed_state.write_text('{"cookies": []}', encoding="utf-8")
                state_dir = workspace / "tools/reporting/market_report" / ".state"
                login = load_toolbox_auth_module(workspace, state_dir)
                self.assertEqual(login.PROFILE_DIR, state_dir / ".browser-profile")
                self.assertEqual(login.AUTH_STATE_PATH, state_dir / "auth_state.json")
                self.assertEqual(login.AUTH_LOCK_PATH, state_dir / "auth_state.json.lock")
                self.assertEqual(login.CONFIG_PATH, (state_dir / "config.json").resolve())
                self.assertNotEqual(login.PROFILE_DIR, login_dir / ".browser-profile")
                self.assertEqual(login.AUTH_STATE_PATH.read_text(encoding="utf-8"), '{"cookies": []}')
                self.assertFalse(login.AUTH_LOCK_PATH.exists())
        finally:
            sys.path.remove(str(REPORT_ROOT))


if __name__ == "__main__":
    unittest.main()
