from __future__ import annotations

import json
import tempfile
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from playwright.sync_api import Error as PlaywrightError
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from toolbox_shared import qingneng_login as login
from toolbox_shared.credentials import CredentialStore
from toolbox.runtime import load_module


def response(payload, status=200):
    return SimpleNamespace(status=status, json=lambda: payload)


class LoginPolicyTests(unittest.TestCase):
    def test_managed_manual_login_and_pdf_upload_use_isolated_configs(self):
        from toolbox_shared.login_tools import login_tool
        from toolbox_shared.credentials import write_private_json
        import os

        workspace = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            for tool, name in (("market-table", "market-fixture"), ("daily-pdf-parser", "pdf-fixture")):
                write_private_json(data / tool / "config.json", {"username": name, "password": "sample"})
            with mock.patch.dict(os.environ, TOOLBOX_CODE_ROOT=str(workspace), TOOLBOX_DATA_ROOT=str(data)):
                with mock.patch("toolbox_shared.auth_loader.load_login_module") as auth, \
                     mock.patch("toolbox_shared.auth_loader.standalone_login") as login:
                    login_tool(workspace, "market-table")
                    self.assertEqual(login.call_args.args[1].username, "market-fixture")
                    self.assertEqual(auth.call_args.kwargs["state_dir"], data.resolve() / "market-table")
                with mock.patch.object(sys, "path", [str(workspace / "tools/collection/daily_pdf_parser"), *sys.path]):
                    from gd_pdf_tool import uploader
                self.assertEqual(uploader.load_upload_config().username, "pdf-fixture")

    def test_api_success_skips_page_navigation_in_both_consumers(self):
        root = Path(__file__).resolve().parents[2]
        for index, script in enumerate(("tools/collection/online_energy/export_online_energy.py", "tools/publishing/group_upload/upload_daily_report.py")):
            auth = load_module(f"fast_login_{index}", root / script)
            context = mock.Mock()
            context.request.get.return_value = response({"retCode": "T200", "data": "key"})
            context.request.post.return_value = response({"retCode": "T200"})
            with mock.patch.object(auth, "rsa_encrypt_password", return_value="encrypted"), \
                    mock.patch.object(auth, "is_logged_in", return_value=True), \
                    mock.patch.object(auth, "save_auth_state") as save:
                self.assertTrue(auth.try_api_login(context, "account", "secret"))
                save.assert_called_once_with(context)
            context.new_page.assert_not_called()
            context.request.post.assert_called_once()

    def test_missing_application_session_navigates_once_without_networkidle(self):
        auth = SimpleNamespace(BASE_URL="https://example.test", rsa_encrypt_password=mock.Mock(),
                               is_logged_in=mock.Mock(side_effect=(False, True)), save_auth_state=mock.Mock())
        context = mock.Mock()
        with mock.patch.object(login, "submit_api_login"):
            self.assertTrue(login.api_login(auth, context, "account", "secret", app_url="https://example.test/app"))
        page = context.new_page.return_value
        page.goto.assert_called_once_with("https://example.test/app", wait_until="domcontentloaded", timeout=20000)
        page.wait_for_load_state.assert_not_called()
        page.close.assert_called_once()

    def test_navigation_failure_closes_page(self):
        context = mock.Mock()
        context.new_page.return_value.goto.side_effect = PlaywrightError("offline")
        auth = SimpleNamespace(BASE_URL="https://example.test", rsa_encrypt_password=mock.Mock(),
                               is_logged_in=mock.Mock(return_value=False))
        with mock.patch.object(login, "submit_api_login"), self.assertRaises(PlaywrightError):
            login.api_login(auth, context, "account", "secret", app_url="https://example.test/app")
        context.new_page.return_value.close.assert_called_once()

    def test_cleanup_failure_keeps_first_navigation_error(self):
        context = mock.Mock()
        context.new_page.return_value.goto.side_effect = PlaywrightError("first navigation error")
        context.new_page.return_value.close.side_effect = PlaywrightError("cleanup error")
        auth = SimpleNamespace(BASE_URL="https://example.test", rsa_encrypt_password=mock.Mock(),
                               is_logged_in=mock.Mock(return_value=False))
        with mock.patch.object(login, "submit_api_login"), self.assertRaisesRegex(PlaywrightError, "first navigation"):
            login.api_login(auth, context, "account", "secret", app_url="https://example.test/app")

    def test_rejected_password_is_not_retried_or_echoed(self):
        request = mock.Mock()
        request.get.return_value = response({"retCode": "T200", "data": "key"})
        request.post.return_value = response({"retCode": "F401", "retMsg": "密码错误 secret"})
        with self.assertRaises(login.LoginError) as caught:
            login.submit_api_login(request, "account", "secret", encrypt=lambda *_: "cipher")
        self.assertEqual(caught.exception.kind, "credentials")
        self.assertNotIn("secret", str(caught.exception))
        request.post.assert_called_once()

    def test_network_errors_are_redacted_and_only_key_get_is_retried(self):
        request = mock.Mock()
        request.get.side_effect = [PlaywrightError("secret call log"), response({"retCode": "T200", "data": "key"})]
        request.post.side_effect = PlaywrightError("secret query")
        with mock.patch.object(login.time, "sleep"), self.assertRaises(login.LoginError) as caught:
            login.submit_api_login(request, "account", "secret", encrypt=lambda *_: "cipher")
        self.assertEqual(caught.exception.kind, "network")
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(request.get.call_count, 2)
        request.post.assert_called_once()

    def test_only_explicit_verification_uses_ui_and_keeps_first_error(self):
        for kind in ("credentials", "network", "server", "verification"):
            auth = SimpleNamespace(log=mock.Mock(), try_api_login=mock.Mock(side_effect=login.LoginError(kind, kind)),
                                   try_ui_login=mock.Mock(return_value=False))
            with self.assertRaisesRegex(login.LoginError, kind):
                login.auto_login(auth, SimpleNamespace(_qingneng_headless=False), "account", "secret")
            self.assertEqual(auth.try_ui_login.call_count, int(kind == "verification"))

    def test_probe_uses_lightweight_endpoint_and_distinguishes_offline(self):
        request = mock.Mock()
        request.get.return_value = response({"retCode": "T200", "data": {"tenantId": "unit"}})
        self.assertTrue(login.check_session(request))
        self.assertEqual(request.get.call_count, 1)
        self.assertIn("/usercenter/", request.get.call_args.args[0])
        request.get.side_effect = PlaywrightError("offline")
        with self.assertRaises(login.LoginError) as caught:
            login.check_session(request)
        self.assertEqual(caught.exception.kind, "network")

    def test_probe_retries_one_read_after_both_endpoints_fail(self):
        request = mock.Mock()
        request.get.side_effect = [PlaywrightError("Timeout 8000ms exceeded"),
                                   response({}, status=503),
                                   response({"retCode": "T200", "data": {"tenantId": "unit"}})]
        with mock.patch.object(login.time, "sleep") as sleep:
            self.assertTrue(login.check_session(request))
        sleep.assert_called_once_with(0.5)
        self.assertEqual(request.get.call_count, 3)
        self.assertEqual(request.get.call_args_list[0], request.get.call_args_list[2])
        request.post.assert_not_called()

    def test_probe_persistent_failure_reports_categories_without_sensitive_log(self):
        request = mock.Mock()
        request.get.side_effect = [PlaywrightError("Timeout secret-cookie"),
                                   PlaywrightError("ERR_PROXY_CONNECTION_FAILED secret-cookie"),
                                   response({}, status=502)]
        with mock.patch.object(login.time, "sleep"), mock.patch("builtins.print") as output:
            with self.assertRaises(login.LoginError) as caught:
                login.check_session(request)
        message = str(caught.exception)
        for label in ("请求超时", "代理连接失败", "HTTP 502", "已重试一次"):
            self.assertIn(label, message)
        self.assertNotIn("secret-cookie", message + str(output.call_args_list))
        self.assertEqual(request.get.call_count, 3)
        self.assertIsNone(caught.exception.__context__)

    def test_probe_does_not_retry_known_expired_session(self):
        for replies in ((response({}, status=401), response({}, status=401)),
                        (PlaywrightError("offline"), response({}, status=401)),
                        (response({}, status=401), PlaywrightError("offline"))):
            request = mock.Mock()
            request.get.side_effect = replies
            with mock.patch.object(login.time, "sleep") as sleep:
                self.assertFalse(login.check_session(request))
            sleep.assert_not_called()
            self.assertEqual(request.get.call_count, 2)

    def test_probe_retry_can_confirm_expired_session(self):
        request = mock.Mock()
        request.get.side_effect = [response({}, status=503), response({}, status=503),
                                   response({}, status=401)]
        with mock.patch.object(login.time, "sleep"):
            self.assertFalse(login.check_session(request))
        self.assertEqual(request.get.call_count, 3)

    def test_atomic_cookie_save_preserves_last_session_on_replace_failure(self):
        root = Path(__file__).resolve().parents[2]
        for index, script in enumerate(("tools/collection/online_energy/export_online_energy.py", "tools/publishing/group_upload/upload_daily_report.py")):
            auth = load_module(f"atomic_login_{index}", root / script)
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "auth_state.json"
                target.write_text('{"cookies":[]}')
                with mock.patch.object(auth, "AUTH_STATE_PATH", target), mock.patch.object(auth, "mark_browser_session") as mark:
                    context = SimpleNamespace(storage_state=lambda: {"cookies": [{"name": "sample"}]})
                    with mock.patch.object(Path, "replace", side_effect=OSError("disk")), self.assertRaises(OSError):
                        auth.save_auth_state(context)
                    self.assertEqual(json.loads(target.read_text()), {"cookies": []})
                    mark.assert_not_called()
                    auth.save_auth_state(context)
                    self.assertEqual(json.loads(target.read_text())["cookies"][0]["name"], "sample")
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(list(Path(folder).glob("*.tmp")), [])

    def test_verification_does_not_mark_another_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            store = CredentialStore(Path(folder))
            first = store.save("account", "secret")
            self.assertTrue(store.mark_verified(first["revision"]))
            self.assertIn("verified_at", store.load())
            second = store.save("new", "new secret")
            self.assertFalse(store.mark_verified(first["revision"]))
            self.assertEqual(store.load(), second)

    def test_network_login_error_keeps_category_across_worker_transport(self):
        from toolbox.tasks.errors import ErrorCategory, RemoteTaskError, classify_error, error_detail
        exc = login.LoginError("network", "登录服务暂不可达")
        detail = error_detail(exc, tool_id="market-table", action="run")
        self.assertEqual(detail["stage"], "login")
        self.assertEqual(detail["tool_id"], "market-table")
        remote = RemoteTaskError(str(exc), details=detail)
        self.assertEqual(classify_error(remote).category, ErrorCategory.NETWORK)


if __name__ == "__main__":
    unittest.main()
