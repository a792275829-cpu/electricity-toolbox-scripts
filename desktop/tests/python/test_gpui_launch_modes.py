"""Verify both source launchers and the existing data directory fallback."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class GPUILaunchTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.development = self.home / 'Library/Application Support/com.electricity.toolbox/development/data'

    def smoke(self, entry):
        env = {**os.environ, 'HOME': str(self.home), 'TOOLBOX_SMOKE': '1',
               'TOOLBOX_APP_HOME': '/old/home', 'TOOLBOX_DATA_ROOT': '/old/data'}
        result = subprocess.run([str(ROOT / 'scripts' / entry)], env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split('=', 1) for line in result.stdout.splitlines())

    def test_source_launchers_use_gpui(self):
        for entry in ('start_toolbox.command', 'source_debug.command'):
            with self.subTest(entry=entry):
                values = self.smoke(entry)
                self.assertEqual(Path(values['GPUI_PROJECT']), ROOT / 'desktop/gpui-pilot/Cargo.toml')
                self.assertEqual(Path(values['GPUI_WORKSPACE']), ROOT)
                self.assertEqual(Path(values['GPUI_DATA_ROOT']), self.development / 'gpui/data')
                self.assertEqual(Path(values['PYTHON_SERVICE']), ROOT / 'desktop/python/service_bridge.py')

    def test_existing_development_data_is_reused_until_a_gpui_directory_exists(self):
        previous = self.development / 'webview-ui/data'
        previous.mkdir(parents=True)
        self.assertEqual(Path(self.smoke('source_debug.command')['GPUI_DATA_ROOT']), previous)
        current = self.development / 'gpui/data'
        current.mkdir(parents=True)
        self.assertEqual(Path(self.smoke('source_debug.command')['GPUI_DATA_ROOT']), current)
