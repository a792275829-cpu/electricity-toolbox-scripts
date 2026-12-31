from __future__ import annotations

import gc
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from toolbox_shared import credentials as accounts
from toolbox.runtime import load_module


class CredentialStoreTests(unittest.TestCase):
    def test_empty_desktop_data_root_has_independent_working_locks(self):
        from toolbox_shared.auth_loader import load_login_module

        tools = ("市场表更新", "现货价格更新", "交易系统信息更新", "功率调整收益统计表更新",
                 "风力预测截图", "广东运行日报PDF解析", "tools/reporting/morning_report/scripts")
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, {
            "TOOLBOX_CODE_ROOT": str(ROOT), "TOOLBOX_DATA_ROOT": directory,
        }):
            modules = [load_login_module(ROOT, module_name=f"fresh_desktop_auth_{index}",
                state_dir=ROOT / tool) for index, tool in enumerate(tools)]
            # Direct users of the two lock implementations must also work on a new Mac.
            modules.extend(load_module(f"fresh_direct_auth_{index}", ROOT / script) for index, script in enumerate((
                "tools/collection/online_energy/export_online_energy.py", "tools/publishing/group_upload/upload_daily_report.py")))
            paths = [(m.AUTH_STATE_PATH, m.AUTH_LOCK_PATH, m.PROFILE_DIR) for m in modules]
            self.assertEqual(len(set(paths)), len(modules))
            with ExitStack() as locks:
                for module in modules:
                    locks.enter_context(module.AuthStateLock(timeout_seconds=0))
                    self.assertTrue(module.AUTH_LOCK_PATH.is_file())
                    self.assertTrue(module.AUTH_LOCK_PATH.resolve().is_relative_to(Path(directory).resolve()))
            for module in modules:
                self.assertFalse(module.AUTH_LOCK_PATH.exists())
                with module.AuthStateLock(timeout_seconds=0):
                    self.assertTrue(module.AUTH_LOCK_PATH.exists())
                self.assertFalse(module.AUTH_LOCK_PATH.exists())

    def test_migrate_defaults_and_save_without_changing_legacy_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "data/online-energy/config.json"
            legacy.parent.mkdir(parents=True)
            raw = {"username": "original", "password": " original secret ", "outputDir": "输出", "headless": False}
            legacy.write_text(json.dumps(raw), encoding="utf-8")
            store = accounts.CredentialStore(root)
            initial = store.load()
            self.assertEqual(initial["password"], raw["password"])
            self.assertEqual(accounts.read_json(legacy), raw)
            saved = store.save(" new-account ", " new secret ")
            self.assertEqual(accounts.CredentialStore(root).load(), saved)
            self.assertEqual(saved["username"], "new-account")
            self.assertEqual(saved["password"], " new secret ")
            self.assertNotEqual(initial["revision"], saved["revision"])
            self.assertEqual(store.save("new-account", " new secret ")["revision"], saved["revision"])
            result = accounts.read_login_config(legacy, workspace=root)
            self.assertEqual(result["username"], "new-account")
            self.assertEqual(result["outputDir"], "输出")
            self.assertFalse(result["headless"])
            self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(store.path.parent.glob("*.tmp")), [])

    def test_local_options_do_not_cancel_shared_login_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fallback = root / "data/online-energy/config.json"
            fallback.parent.mkdir(parents=True)
            fallback.write_text(json.dumps(
                {"username": "shared", "password": "shared-secret", "headless": True}), encoding="utf-8")
            local = root / "data/spot-price/config.json"
            local.parent.mkdir(parents=True)
            local.write_text(json.dumps({"headless": False}), encoding="utf-8")

            merged = accounts.read_login_config(local, fallback, workspace=root)
            self.assertEqual(merged["username"], "shared")
            self.assertEqual(merged["password"], "shared-secret")
            self.assertFalse(merged["headless"])

            local.write_text(json.dumps(
                {"username": "local", "password": "local-secret"}), encoding="utf-8")
            override = accounts.read_login_config(local, fallback, workspace=root)
            self.assertEqual(override["username"], "local")
            self.assertEqual(override["password"], "local-secret")
            self.assertNotIn("headless", override)

    def test_incomplete_edits_and_failed_replace_preserve_saved_account(self):
        with tempfile.TemporaryDirectory() as directory:
            store = accounts.CredentialStore(Path(directory))
            before = store.save("original", "secret")
            with self.assertRaises(ValueError):
                store.save("new", "")
            with mock.patch.object(Path, "replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    store.save("new", "new secret")
            self.assertEqual(store.load(), before)
            self.assertEqual(list(store.path.parent.glob("*.tmp")), [])

    def test_invalid_json_error_does_not_echo_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"password":"sensitive-value"', encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                accounts.read_json(path)
            self.assertNotIn("sensitive-value", str(caught.exception))


class ConsumerTests(unittest.TestCase):
    def test_python_consumers_reload_account_and_preserve_separate_state(self):
        scripts = (
            "tools/collection/online_energy/export_online_energy.py",
            "tools/reporting/morning_report/scripts/export_online_energy.py",
            "tools/publishing/group_upload/upload_daily_report.py",
            "tools/collection/market_table/update_market_table.py",
            "tools/collection/spot_price/update_spot_prices.py",
            "tools/collection/transaction_info/update_transaction_info.py",
            "tools/collection/wind_forecast/wind_forecast_screenshot.py",
            "tools/analysis/guangdong_price/update_gdfire_data.py",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = accounts.CredentialStore(root)
            store.save("first-account", "first-secret")
            with mock.patch.object(accounts, "credentials_path", return_value=store.path):
                modules = [load_module(f"credentials_consumer_{index}", ROOT / script) for index, script in enumerate(scripts)]
                snapshots = []
                for module in modules:
                    auth = getattr(module, "online_export_module", getattr(module, "_export", module))
                    snapshots.append(tuple(getattr(auth, name, None) for name in ("AUTH_STATE_PATH", "AUTH_LOCK_PATH", "PROFILE_DIR")))
                for username, password in (("first-account", "first-secret"), ("second-account", "second-secret")):
                    store.save(username, password)
                    for index, module in enumerate(modules):
                        with self.subTest(script=scripts[index], account=username):
                            config = module.load_config()
                            actual = config if isinstance(config, dict) else asdict(config)
                            self.assertEqual((actual["username"], actual["password"]), (username, password))
                            auth = getattr(module, "online_export_module", getattr(module, "_export", module))
                            self.assertEqual(snapshots[index], tuple(getattr(auth, name, None) for name in ("AUTH_STATE_PATH", "AUTH_LOCK_PATH", "PROFILE_DIR")))

    def test_browser_session_revision_and_lock_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = accounts.CredentialStore(root)
            store.save("account", "secret")
            auth = load_module("credentials_browser_auth", ROOT / "tools/collection/online_energy/export_online_energy.py")
            state = root / "tool/auth_state.json"
            state.parent.mkdir()
            auth.AUTH_STATE_PATH = state
            auth.AUTH_LOCK_PATH = Path(str(state) + ".lock")
            context = SimpleNamespace(clear_cookies=mock.Mock(), storage_state=lambda: {"cookies": []})
            with mock.patch.object(accounts, "credentials_path", return_value=store.path):
                with auth.AuthStateLock():
                    self.assertTrue(accounts.prepare_browser_session(context, state))
                    context.clear_cookies.assert_called_once()
                    # Even a stale session reported as valid must log in again.
                    with mock.patch.object(auth, "is_logged_in", return_value=True) as check, mock.patch.object(auth, "try_auto_login", return_value=True) as login:
                        auth.ensure_login(context, auth.Config(username="account", password="secret"))
                        check.assert_not_called()
                        login.assert_called_once_with(context, "account", "secret")
                    context._qingneng_login_credentials = ("account", "secret")
                    auth.save_auth_state(context)
                    self.assertFalse(accounts.prepare_browser_session(context, state))
                    accounts.session_marker_path(state).write_text("broken metadata", encoding="utf-8")
                    self.assertTrue(accounts.prepare_browser_session(context, state))
                    store.save("new-account", "new-secret")
                    self.assertTrue(accounts.prepare_browser_session(context, state))
                    # A task holding old credentials must not mark the new account as logged in.
                    context._qingneng_login_credentials = ("account", "secret")
                    auth.save_auth_state(context)
                    self.assertTrue(accounts.prepare_browser_session(context, state))
                    context._qingneng_login_credentials = ("new-account", "new-secret")
                    auth.save_auth_state(context)
                    self.assertFalse(accounts.prepare_browser_session(context, state))
                self.assertFalse(auth.AUTH_LOCK_PATH.exists())




if __name__ == "__main__":
    unittest.main()
