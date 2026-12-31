from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from toolbox_shared.log_console import _LogBuffer, explain_error, redact


class DiagnosisTests(unittest.TestCase):
    def test_group_upload_uses_one_output_channel_and_preserves_repeated_messages(self):
        import contextlib
        import io
        from toolbox.runtime import load_module

        module = load_module("group_upload_log_test", Path(__file__).resolve().parents[2] / "tools/publishing/group_upload/upload_daily_report.py")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            module.log("cli-message")
            with patch.object(module, "LOG_SINK", lambda message: print(message, flush=True)):
                module.log("callback-message")
                module.log("callback-message")
        self.assertEqual(["cli-message", "callback-message", "callback-message"], output.getvalue().splitlines())

    def test_remote_error_only_omits_traceback_that_was_delivered(self):
        from toolbox.tasks.errors import RemoteTaskError, classify_error

        trace = "Traceback (most recent call last):\n  original frame\nRuntimeError: business-failure\n"
        message = "命令退出码 1\n" + trace
        error = RemoteTaskError(message, trace)
        self.assertEqual("命令退出码 1", error.log_details)
        self.assertEqual(message, str(error))
        self.assertEqual("RuntimeError: business-failure", classify_error(error).summary)
        for delivered in ("", trace[:30], "another traceback"):
            self.assertEqual(message, RemoteTaskError(message, delivered).log_details)

    def test_expired_login_explicitly_requires_login(self):
        from toolbox.tasks.errors import classify_error, ErrorCategory

        result = classify_error(RuntimeError("登录状态已过期"))
        self.assertEqual(result.summary, "需要重新登录")
        self.assertEqual(result.category, ErrorCategory.AUTHENTICATION)
        self.assertIn("在本模块重新登录", result.advice)

    def test_reported_proxy_failure_is_not_classified_as_expired_login(self):
        from toolbox.tasks.errors import classify_error, ErrorCategory
        from toolbox.tasks.process import ProcessExecutionError

        output = (
            "正在使用已配置的清能网站账号密码自动登录...\n"
            "接口登录失败：APIRequestContext.get: connect ECONNREFUSED 127.0.0.1:7897\n"
            "改用页面登录...\n"
            "失败：Page.goto: net::ERR_PROXY_CONNECTION_FAILED at https://example.test/#/login\n"
            "subprocess.CalledProcessError: Command returned non-zero exit status 1.\n"
        )
        for error in (ProcessExecutionError(1), RuntimeError("命令退出码 1"), RuntimeError(output)):
            with self.subTest(error=type(error).__name__):
                result = classify_error(error, output)
                self.assertEqual(result.category, ErrorCategory.NETWORK)
                self.assertEqual(result.summary, "代理或网络连接失败")
                self.assertIn("代理软件是否运行", result.advice)
        self.assertEqual(explain_error(output)[0], "代理或网络连接失败")

    def test_recovered_proxy_failure_does_not_hide_final_authentication_failure(self):
        from toolbox.tasks.errors import classify_error, ErrorCategory

        error = RuntimeError("首次请求：ECONNREFUSED 127.0.0.1:7897\n重试后：HTTP status 401 Unauthorized")
        result = classify_error(error)
        self.assertEqual(result.summary, "需要重新登录")
        self.assertEqual(result.category, ErrorCategory.AUTHENTICATION)

    def test_log_buffer_pages_and_search_cross_chunk_boundaries(self):
        buffer = _LogBuffer()
        chunks = ["甲🙂AB", "cd", "EF尾", "第二段"]
        for chunk in chunks:
            buffer.append(chunk)
        complete = "".join(chunks)
        for start in range(len(complete) + 1):
            for end in range(start, len(complete) + 1):
                self.assertEqual(complete[start:end], buffer.slice(start, end))
            for query in ("ABcdEF", "🙂AB", "第二", "不存在"):
                self.assertEqual(complete.find(query, start), buffer.find(query, start))
        self.assertEqual(2, buffer.find("abcdef", ignore_case=True))

    def test_subprocess_reason_comes_from_original_output(self):
        from toolbox.tasks import ProcessExecutionError, classify_error
        for detail, expected in (("TimeoutError: timeout 1000ms exceeded", "超时"),
                                 ("ModuleNotFoundError: No module named 'example'", "依赖"),
                                 ("PermissionError: denied", "权限"),
                                 ("登录状态已过期", "登录")):
            with self.subTest(detail=detail):
                error = classify_error(ProcessExecutionError(1), "登录状态验证通过\n" + detail)
                self.assertIn(expected, error.summary)
                self.assertTrue(error.advice)
        error = classify_error(ProcessExecutionError(2), "登录成功\n读取文件完成")
        self.assertIn("暂未识别", error.summary)
        self.assertEqual("命令退出码 2", str(error.cause))
        self.assertIsNone(explain_error("登录成功，网络连接正常"))

    def test_redaction_handles_headers_json_cli_and_url(self):
        raw = '\n'.join(('Authorization: Bearer topsecret', 'Cookie: sid=abcdef',
                         '{"password": "hello world", "token": "secret-token"}',
                         '--username someone --password verysecret',
                         'https://alice:passcode@example.com/path?token=querysecret'))
        result = redact(raw)
        for secret in ('topsecret', 'abcdef', 'hello world', 'secret-token', 'someone', 'verysecret', 'alice', 'passcode', 'querysecret'):
            self.assertNotIn(secret, result)


