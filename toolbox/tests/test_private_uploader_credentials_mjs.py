from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = next(p for p in Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())


def _node_executable() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
        path = Path(candidate)
        if path.is_file():
            return candidate
    return None


class PrivateUploaderCredentialsMjsTests(unittest.TestCase):
    def test_node_credentials_contract_script(self):
        node = _node_executable()
        if node is None:
            self.skipTest("未找到 Node 运行时，跳过 .mjs 契约测试")
        script = ROOT / "toolbox/tests/test_private_uploader_credentials.mjs"
        result = subprocess.run(
            [node, str(script)], cwd=str(ROOT),
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")
        self.assertIn("OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
