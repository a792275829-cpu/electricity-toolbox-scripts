"""Packaging must keep runtime data while removing rebuild-only files."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packaging/macos"))
from prune_runtime import prune
from toolbox_shared.browser_runtime import chromium_launch_options


class RuntimePruningTests(unittest.TestCase):
    def test_only_allowlisted_resources_removed_and_repeat_is_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            site = "python/lib/python3.11/site-packages"
            keep = ["python/bin/python3.11", "python/bin/python3",
                    f"{site}/pandas/data/example.csv",
                    f"{site}/numpy/testing/helper.py", f"{site}/numpy/_core/tests/_natype.py",
                    f"{site}/scipy/special/_ufuncs.so", f"{site}/pandas-1.dist-info/LICENSE",
                    f"{site}/playwright/driver/node",
                    "python/share/licenses/tcl-tk/tcl.txt",
                    "ms-playwright/chromium-1187/browser",
                    "ms-playwright/chromium_headless_shell-1187/browser"]
            remove = ["python/include/Python.h", "python/lib/tcl8.6/init.tcl",
                      "python/lib/libtcl8.6.dylib", "python/lib/libtk8.6.dylib",
                      "python/lib/python3.11/lib-dynload/_tkinter.cpython-311-darwin.so",
                      "node/LICENSE", "node/bin/node", "node/include/node.h",
                      "python/lib/pkgconfig/python.pc", f"{site}/pandas/tests/test_frame.py",
                      f"{site}/scipy/special/tests/test_basic.py",
                      f"{site}/pip/_internal/__init__.py", f"{site}/setuptools/_core.py",
                      "python/lib/python3.11/ensurepip/__init__.py",
                      "python/lib/tcl9.0/init.tcl", "python/lib/libtcl9.0.dylib"]
            for name in keep + remove:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture")
            registry = root / site / "playwright/driver/package/browsers.json"
            registry.parent.mkdir(parents=True)
            registry.write_text(json.dumps({"browsers": [{"name": "chromium", "revision": "1187"},
                {"name": "chromium-headless-shell", "revision": "1187"}]}))
            report = prune(root)
            self.assertEqual(report["removed_bytes"], len("fixture") * len(remove))
            self.assertEqual(report["deduped_bytes"], len("fixture"))
            self.assertTrue(os.path.samefile(root / "python/bin/python3",
                                             root / "python/bin/python3.11"))
            for name in keep:
                self.assertTrue((root / name).is_file(), name)
            for name in remove:
                self.assertFalse((root / name).exists(), name)
            self.assertFalse((root / "node").exists())
            self.assertEqual(prune(root)["removed_bytes"], 0)
            (root / "ms-playwright/chromium-1187/browser").unlink()
            (root / "ms-playwright/chromium-1187").rmdir()
            with self.assertRaisesRegex(ValueError, "Chromium"):
                prune(root)
            (root / "ms-playwright/chromium-1187").mkdir()
            (root / "ms-playwright/chromium_headless_shell-1187/browser").unlink()
            (root / "ms-playwright/chromium_headless_shell-1187").rmdir()
            with self.assertRaisesRegex(ValueError, "headless shell"):
                prune(root)
            (root / site / "playwright/driver/node").unlink()
            with self.assertRaisesRegex(ValueError, "Node"):
                prune(root)

    def test_subset_preserves_wind_screenshot_pixels(self):
        import shutil
        from datetime import date, timedelta
        from PIL import Image, ImageChops, ImageFont
        from subset_font import shrink
        from toolbox.runtime import load_module

        try:
            import fontTools  # noqa: F401
        except ImportError:
            self.skipTest("fontTools is an optional local build dependency")

        source = ROOT / "tools/collection/wind_forecast/wind_forecast_screenshot.py"
        baseline = source.parent / "fonts/NotoSerifSC.ttf"
        renderer = load_module("subset_wind_renderer", source)
        rows = []
        for day in range(7):
            hours = tuple(day + hour / 2 for hour in range(24))
            forecast_date = (date(2027, 1, 1) + timedelta(days=day)).isoformat()
            rows.append(renderer.ForecastRow(forecast_date, sum(hours), sum(hours) / 24, hours))

        def render(font_path, output_path):
            def load_font(size, *, bold=False):
                font = ImageFont.truetype(str(font_path), size=size)
                font.set_variation_by_axes([700 if bold else 400])
                return font

            with patch.object(renderer, "_font", load_font):
                renderer.render_table_png(rows, output_path)

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            optimized = folder / "subset.ttf"
            shutil.copy2(baseline, optimized)
            sizes = shrink(optimized, [source])
            self.assertLess(sizes["after_bytes"], sizes["before_bytes"])
            render(baseline, folder / "before.png")
            render(optimized, folder / "after.png")
            with Image.open(folder / "before.png") as before, Image.open(folder / "after.png") as after:
                self.assertEqual(before.size, after.size)
                self.assertIsNone(ImageChops.difference(before, after).getbbox())

    def test_portable_launch_and_fallback_retain_browser_defaults(self):
        with patch.dict(os.environ, {"TOOLBOX_PORTABLE": "1"}):
            self.assertEqual(chromium_launch_options(), {})
            self.assertEqual(chromium_launch_options(prefer_system=True), {})
        with patch.dict(os.environ, {"TOOLBOX_PORTABLE": "0"}):
            self.assertEqual(chromium_launch_options(), {})
            self.assertEqual(chromium_launch_options(prefer_system=True), {"channel": "chrome"})

    def test_all_python_consumers_preserve_default_channel_on_fallback(self):
        from unittest.mock import Mock, patch
        from toolbox.runtime import load_module
        from playwright.sync_api import Error
        from toolbox_shared import wps_browser
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TOOLBOX_PORTABLE": "1"}):
            for name, source in (("prune_online", "tools/collection/online_energy/export_online_energy.py"),
                                 ("prune_group", "tools/publishing/group_upload/upload_daily_report.py")):
                module = load_module(name, ROOT / source)
                sdk = Mock()
                context = Mock()
                sdk.chromium.launch_persistent_context.side_effect = [Error("first launch failed"), context]
                with patch.object(module, "PROFILE_DIR", Path(directory) / name), \
                     patch.object(module, "prepare_browser_session", return_value=True):
                    self.assertIs(module.launch_context(sdk, headless=True)._context, context)
                self.assertEqual(len(sdk.chromium.launch_persistent_context.call_args_list), 2)
                for call in sdk.chromium.launch_persistent_context.call_args_list:
                    self.assertNotIn("channel", call.kwargs)
            # WPS 写入只保留专用浏览器与已打开浏览器两种连接方式，
            # 已移除的“临时浏览器”必须明确报错，不能悄悄回落到持久上下文。
            with self.assertRaisesRegex(ValueError, "无法识别的浏览器连接方式"):
                wps_browser.open_browser_context(Mock(), "temporary", "", lambda _: None)

    def test_reuse_accepts_a_pruned_runtime_without_a_standalone_node(self):
        import prepare_payload
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            driver = Path("python/lib/python3.11/site-packages/playwright/driver/node")
            (source / driver).parent.mkdir(parents=True)
            (source / driver).touch()
            (source / "ms-playwright").mkdir()
            destination = root / "destination"
            prepare_payload.copy_reusable_runtime(source, destination)
            self.assertTrue((destination / driver).is_file())
            self.assertFalse((destination / "node").exists())

    def test_reused_b_runtime_restores_missing_headless_shell(self):
        import prepare_payload
        from prune_runtime import missing_browsers
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = root / 'python/lib/python3.11/site-packages/playwright/driver/package/browsers.json'
            registry.parent.mkdir(parents=True)
            registry.write_text(json.dumps({'browsers': [
                {'name':'chromium','revision':'1187'},
                {'name':'chromium-headless-shell','revision':'1187'}]}))
            (root / 'ms-playwright/chromium-1187').mkdir(parents=True)
            shell = root / 'ms-playwright/chromium_headless_shell-1187'
            with patch.object(prepare_payload, 'run', side_effect=lambda *a, **kw: shell.mkdir()) as run:
                prepare_payload.ensure_browser_runtime(root, native=True)
                self.assertEqual(run.call_args.args[0][-2:], ['install', 'chromium'])
                self.assertEqual(missing_browsers(root), [])
                prepare_payload.ensure_browser_runtime(root, native=True)
                run.assert_called_once()
            shell.rmdir()
            with patch.object(prepare_payload, 'run') as run:
                with self.assertRaisesRegex(ValueError, '跨平台'):
                    prepare_payload.ensure_browser_runtime(root, native=False)
                run.assert_not_called()
                with self.assertRaisesRegex(RuntimeError, '仍缺少'):
                    prepare_payload.ensure_browser_runtime(root, native=True)

    def test_reuse_preinstalled_browsers_copies_only_matching_revisions(self):
        import prepare_payload
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / 'runtime'
            registry = runtime / 'python/lib/python3.11/site-packages/playwright/driver/package/browsers.json'
            registry.parent.mkdir(parents=True)
            registry.write_text(json.dumps({'browsers': [
                {'name': 'chromium', 'revision': '1187'},
                {'name': 'chromium-headless-shell', 'revision': '1187'},
                {'name': 'ffmpeg', 'revision': '1011'},
            ]}))
            cache = root / 'cache'
            for name in ('chromium-1187', 'chromium_headless_shell-1187', 'ffmpeg-1011', 'chromium-9999'):
                (cache / name).mkdir(parents=True)
                (cache / name / 'marker').write_text(name)
            with patch.dict(os.environ, {'PLAYWRIGHT_BROWSERS_PATH': str(cache)}):
                self.assertTrue(prepare_payload.reuse_preinstalled_browsers(runtime))
            self.assertTrue((runtime / 'ms-playwright/chromium-1187/marker').is_file())
            self.assertTrue((runtime / 'ms-playwright/chromium_headless_shell-1187/marker').is_file())
            self.assertTrue((runtime / 'ms-playwright/ffmpeg-1011/marker').is_file())
            self.assertFalse((runtime / 'ms-playwright/chromium-9999').exists())
