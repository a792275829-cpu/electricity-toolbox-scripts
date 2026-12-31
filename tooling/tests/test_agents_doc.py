"""AGENTS.md 与 .agents/skills/*/SKILL.md 里引用的仓库路径必须真实存在。

规则文档最容易过期的地方不是措辞，而是路径：目录改名、脚本搬走后，
文档仍指向旧位置，读文档的人（包括 agent）会照着不存在的路径行事。
这里校验反引号内和 Markdown 链接中的仓库相对路径。
"""
import re
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "AGENTS.md"
SKILLS_DIR = ROOT / ".agents/skills"

# 含这些字符的 span 是命令、占位符或平台调用，不是仓库路径。
NOT_A_PATH = ("$", "*", "=", "<", ">", "|", "~", "(", ")")

# 这些目录只在本机工作区存在，新克隆的仓库里没有，不能算缺失。
LOCAL_ONLY = {"logs", "dist", "data", ".archive", ".toolbox", ".worktrees", ".state"}

# Git 远端引用形如 `origin/main`，不是文件系统路径。
GIT_REFS = ("origin/",)


def _normalize_path(raw: str, base: Path) -> str | None:
    value = raw.strip().split("#", 1)[0]
    if not value or any(ch.isspace() for ch in value):
        return None
    if value.startswith(("/", "~", "http://", "https://") + GIT_REFS) or any(
        mark in value for mark in NOT_A_PATH
    ):
        return None
    if value.startswith("../"):
        resolved = (base / value).resolve()
        try:
            value = resolved.relative_to(ROOT).as_posix()
        except ValueError:
            return None
    else:
        value = value[2:] if value.startswith("./") else value
    value = value.rstrip("/")
    if "/" not in value:
        return None
    return value


def repo_paths(text: str, base: Path = ROOT):
    """产出形如 `a/b.py` 或 `[label](a/b.md)` 的仓库相对路径。"""
    candidates = re.findall(r"`([^`]+)`", text) + re.findall(r"\[[^\]]+\]\(([^)]+)\)", text)
    for span in candidates:
        normalized = _normalize_path(span, base)
        if normalized:
            yield normalized


class AgentsDocPathTests(unittest.TestCase):
    def test_every_referenced_repo_path_exists(self):
        docs = [DOC, *sorted(SKILLS_DIR.glob("*/SKILL.md"))]
        paths = sorted({
            path
            for doc in docs
            for path in repo_paths(doc.read_text(encoding="utf-8"), base=doc.parent)
        })
        # 少于这个数量说明正则或文档结构变了，先让守卫自身失败。
        self.assertGreaterEqual(len(paths), 8, f"解析到的路径过少：{paths}")
        missing = [
            path for path in paths
            if path.split("/")[0] not in LOCAL_ONLY and not (ROOT / path).exists()
        ]
        self.assertEqual(missing, [], f"AGENTS.md 或 Skill 引用了不存在的路径：{missing}")

    def test_local_only_entries_stay_untracked(self):
        """豁免名单里只能是未纳入版本控制的本地目录，否则路径检查会被悄悄架空。"""
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(tracked.returncode, 0, tracked.stderr)
        heads = {line.split("/")[0] for line in tracked.stdout.splitlines() if line}
        self.assertEqual(LOCAL_ONLY & heads, set(), "这些目录已被 Git 跟踪，不应再豁免")


if __name__ == "__main__":
    unittest.main()
