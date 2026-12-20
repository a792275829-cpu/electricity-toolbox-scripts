"""Version changes must carry release notes and retain previous history."""
import importlib.util
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "release_version", Path(__file__).resolve().parents[3] / "packaging/macos/version.py"
)
version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(version)
sys.path.insert(0, str(Path(spec.origin).parent))
from release_gate import authorize, release_mode


HIGHLIGHTS = ("发布要点一。", "发布要点二。", "发布要点三。")


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.override = patch.object(version, "ROOT", self.root)
        self.override.start()
        self.addCleanup(self.override.stop)
        config = self.root / version.APP_CONFIG
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"version": "0.1.3", "identifier": "com.electricity.toolbox"}))
        self.history = "# 更新日志\n\n## [0.1.3] - 2026-10-13\n\n- 保留原版本说明。\n"
        (self.root / "CHANGELOG.md").write_text(self.history)

    def test_set_updates_app_version_and_preserves_history(self):
        version.set_version("0.1.4", ["修复 Mac 安装与更新。", "验证安装包摘要。"], "2026-10-19", HIGHLIGHTS)
        self.assertEqual(version.check("v0.1.4"), "v0.1.4")
        text = (self.root / "CHANGELOG.md").read_text()
        self.assertIn(self.history.split("\n\n", 1)[1], text)
        notes = version.release_changes("0.1.4")
        self.assertIn("2026-10-19", notes)
        self.assertIn("验证安装包摘要", notes)
        self.assertNotIn("保留原版本说明", notes)
        config = json.loads((self.root / version.APP_CONFIG).read_text())
        self.assertEqual(config, {"version": "0.1.4", "identifier": "com.electricity.toolbox"})

    def test_missing_notes_or_invalid_date_do_not_change_versions(self):
        for notes, date in [([], None), ([" "], None), (["变更\n## 注入标题"], None), (["具体变更"], "2026-02-30")]:
            with self.subTest(notes=notes, date=date), self.assertRaises(ValueError):
                version.set_version("0.1.4", notes, date, HIGHLIGHTS)
            self.assertEqual(version.check(), "v0.1.3")
            self.assertEqual((self.root / "CHANGELOG.md").read_text(), self.history)

    def test_absent_empty_and_duplicate_entries_block_release(self):
        for content in [self.history, "# 更新日志\n\n## [0.1.4] - 2026-10-19\n", "## [0.1.4] - 2026-10-19\n\n- 内容一\n\n## [0.1.4] - 2026-10-19\n\n- 内容二\n"]:
            (self.root / "CHANGELOG.md").write_text(content)
            with self.assertRaises(ValueError):
                version.release_changes("0.1.4")

    def test_existing_version_is_not_overwritten(self):
        with self.assertRaises(ValueError):
            version.set_version("0.1.3", ["不应覆盖"], "2026-10-19", HIGHLIGHTS)
        self.assertEqual((self.root / "CHANGELOG.md").read_text(), self.history)

    def test_release_consumes_unreleased_section(self):
        (self.root / "CHANGELOG.md").write_text(
            "# 更新日志\n\n## 未发布 - 2026-10-18\n\n- 待发布改动。\n\n"
            + self.history.split("\n\n", 1)[1]
        )
        version.set_version("0.1.4", ["正式发布内容。"], "2026-10-19", HIGHLIGHTS)
        text = (self.root / "CHANGELOG.md").read_text()
        self.assertNotIn("## 未发布", text)
        self.assertLess(text.index("## [0.1.4]"), text.index("## [0.1.3]"))
        notes = version.release_changes("0.1.4")
        self.assertIn("正式发布内容", notes)
        self.assertIn("待发布改动", notes)
        self.assertNotIn("保留原版本说明", notes)

    def test_released_notes_are_not_duplicated_by_unreleased_copy(self):
        (self.root / "CHANGELOG.md").write_text(
            "# 更新日志\n\n## 未发布\n\n- 同一项改动。\n\n" + self.history.split("\n\n", 1)[1]
        )
        version.set_version("0.1.4", ["同一项改动。"], "2026-10-19", HIGHLIGHTS)
        notes = version.release_changes("0.1.4")
        self.assertEqual(notes.count("同一项改动"), 1)

    def test_unreleased_record_below_a_release_is_consumed(self):
        (self.root / "CHANGELOG.md").write_text(
            "# 更新日志\n\n## [0.1.3] - 2026-10-13\n\n- 保留原版本说明。\n\n"
            "## 未发布\n\n- 下一版改动。\n"
        )
        version.set_version("0.1.4", ["正式发布内容。"], "2026-10-19", HIGHLIGHTS)
        text = (self.root / "CHANGELOG.md").read_text()
        self.assertNotIn("## 未发布", text)
        self.assertLess(text.index("## [0.1.4]"), text.index("## [0.1.3]"))
        notes = version.release_changes("0.1.4")
        self.assertIn("下一版改动", notes)
        self.assertIn("正式发布内容", notes)

    def test_release_does_not_include_unreleased_history(self):
        (self.root / "CHANGELOG.md").write_text(
            "# 更新日志\n\n## [0.1.4] - 2026-10-19\n\n- 正式发布内容。\n\n"
            "## 未发布\n\n- 尚未发布的验证记录。\n\n" + self.history.split("\n\n", 1)[1]
        )
        notes = version.release_changes("0.1.4")
        self.assertIn("正式发布内容", notes)
        self.assertNotIn("尚未发布", notes)
        self.assertNotIn("未发布", notes)
        self.assertNotIn("保留原版本", notes)


    def test_highlights_are_written_and_used_for_release_notes(self):
        version.set_version(
            "0.1.4", ["完整记录一。", "完整记录二。"], "2026-10-19",
            ["安装包小 205 MiB", "账号自动保存", "上线前回读"],
        )
        self.assertIn("### 发布要点", (self.root / "CHANGELOG.md").read_text())
        self.assertEqual(
            version.release_highlights("0.1.4"), ["安装包小 205 MiB", "账号自动保存", "上线前回读"])
        install = self.root / "packaging/macos/release_notes.md"
        install.parent.mkdir(parents=True, exist_ok=True)
        install.write_text("安装说明。\n")
        notes = version.release_notes("0.1.4")
        self.assertTrue(notes.startswith("## 更新要点"))
        self.assertIn("- 安装包小 205 MiB", notes)
        self.assertNotIn("完整记录一", notes)
        self.assertIn("安装说明。", notes)

    def test_formal_check_rejects_missing_long_and_duplicate_entries(self):
        base = "## [0.1.4] - 2026-10-19\n\n"
        headings = "### 发布要点\n\n"
        valid_items = "".join(f"- {item}\n" for item in HIGHLIGHTS)
        for body in (
            "- 完整记录。\n",
            headings + valid_items + "\n- " + "字" * 201,
            headings + valid_items + "\n- 重复项\n- 重复项",
            headings + valid_items + "\n- 发布要点一。",
            headings + "- 要点一\n- 要点二\n\n- 变更。",
        ):
            with self.subTest(body=body):
                (self.root / "CHANGELOG.md").write_text(base + body)
                with self.assertRaises(ValueError):
                    version.release_highlights("0.1.4")

    def test_set_rejects_noncanonical_and_older_versions(self):
        for value in ("00.1.4", "0.01.4", "0.1.01", "0.1.2", "0.1.3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                version.set_version(value, ["变更。"], highlights=HIGHLIGHTS)
        self.assertEqual(version.check(), "v0.1.3")

    def test_highlights_are_capped_to_keep_the_release_short(self):
        for highlights in ([], ["要点"] * (version.MAX_HIGHLIGHTS + 1),
                           [*HIGHLIGHTS, "要" * (version.MAX_HIGHLIGHT_CHARS + 1)],
                           [*HIGHLIGHTS, HIGHLIGHTS[0]]):
            with self.subTest(highlights=len(highlights)), self.assertRaises(ValueError):
                version.set_version("0.1.4", ["变更。"], "2026-10-19", highlights)
            self.assertEqual(version.check(), "v0.1.3")
            self.assertEqual((self.root / "CHANGELOG.md").read_text(), self.history)

    def test_update_changelog_trims_to_recent_three_releases(self):
        version.set_version("0.1.4", ["版本 0.1.4 变更。"], "2026-10-19", HIGHLIGHTS)
        version.set_version("0.1.5", ["版本 0.1.5 变更。"], "2026-10-20", HIGHLIGHTS)
        version.set_version("0.1.6", ["版本 0.1.6 变更。"], "2026-10-21", HIGHLIGHTS)
        text = (self.root / "CHANGELOG.md").read_text()
        self.assertIn("## [0.1.6]", text)
        self.assertIn("## [0.1.5]", text)
        self.assertIn("## [0.1.4]", text)
        self.assertNotIn("## [0.1.3]", text)


class ReleaseGateTests(unittest.TestCase):
    sha = "a" * 40
    previous_sha = "b" * 40
    repository = "a792275829-cpu/electricity-toolbox-scripts"
    tag = "v0.2.0"

    def setUp(self):
        owner = self.repository.split("/")[0]
        self.env = {
            "GITHUB_REPOSITORY": self.repository, "GITHUB_ACTOR": owner,
            "GITHUB_TRIGGERING_ACTOR": owner, "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": self.sha,
        }
        self.assets = [
            dict(tag_name="v0.1.40", draft=False, prerelease=False),
            dict(tag_name="v0.1.35", draft=False, prerelease=False),
            dict(tag_name="v9.0.0", draft=True, prerelease=False),
        ]
        self.api = {
            "": dict(full_name=self.repository),
            "/releases?per_page=100": self.assets,
            f"/git/matching-refs/tags/{self.tag}": [],
            "/git/ref/heads/main": dict(object=dict(sha=self.sha)),
            f"/actions/workflows/desktop-ci.yml/runs?branch=main&head_sha={self.sha}":
                dict(workflow_runs=[dict(event="push", head_sha=self.sha, conclusion="success")]),
        }

    def gate(self, mode="full", require_tag=False):
        api = lambda path, **kwargs: self.api[path.removeprefix(f"repos/{self.repository}")]
        with patch.dict(os.environ, self.env), patch("release_gate.api", side_effect=api):
            return authorize(self.tag, self.sha, mode, require_tag=require_tag)

    def test_rejects_wrong_actor_event_branch_or_repository(self):
        for key, value in (
            ("GITHUB_ACTOR", "outside-user"), ("GITHUB_TRIGGERING_ACTOR", "outside-user"),
            ("GITHUB_EVENT_NAME", "push"), ("GITHUB_REF", "refs/tags/v0.2.0"),
            ("GITHUB_REPOSITORY", "a792275829-cpu/electricity_toolbox-mac"),
        ):
            with self.subTest(key=key), patch.dict(self.env, {key: value}), self.assertRaises(ValueError):
                self.gate()

    def test_requires_main_head_and_current_ci_success(self):
        self.assertFalse(self.gate())
        checks = self.api[f"/actions/workflows/desktop-ci.yml/runs?branch=main&head_sha={self.sha}"]
        checks["workflow_runs"][0]["conclusion"] = "failure"
        with self.assertRaisesRegex(ValueError, "Desktop checks"):
            self.gate()
        checks["workflow_runs"][0]["conclusion"] = "success"
        with self.assertRaises(ValueError):
            self.gate(require_tag=True)
        self.api["/git/ref/heads/main"]["object"]["sha"] = self.previous_sha
        with self.assertRaisesRegex(ValueError, "main 最新提交"):
            self.gate()

    def test_retry_reuses_the_annotated_tag_commit_and_mode(self):
        annotated_sha = "c" * 40
        tag_ref = dict(ref=f"refs/tags/{self.tag}", object=dict(type="tag", sha=annotated_sha))
        self.api[f"/git/matching-refs/tags/{self.tag}"] = [tag_ref]
        tag = dict(tag=self.tag, object=dict(type="commit", sha=self.sha),
                   message=f"Release {self.tag} (full)\n")
        self.api[f"/git/tags/{annotated_sha}"] = tag
        self.api["/git/ref/heads/main"]["object"]["sha"] = self.previous_sha
        self.api[f"/compare/{self.sha}...{self.previous_sha}"] = dict(status="ahead")
        self.assertTrue(self.gate(require_tag=True))
        tag["object"]["sha"] = self.previous_sha
        with self.assertRaisesRegex(ValueError, "标签已绑定其他提交"):
            self.gate()
        tag["object"]["sha"] = self.sha
        tag["message"] = f"Release {self.tag} (delta)\n"
        with self.assertRaisesRegex(ValueError, "首次确认时"):
            self.gate()
        tag_ref["object"]["type"] = "commit"
        with self.assertRaisesRegex(ValueError, "附注标签"):
            self.gate()

    def test_applies_version_and_update_mode_against_highest_release(self):
        for candidate, mode in [("v0.1.40", "full"), ("v0.1.39", "delta"),
                                ("v0.2.0", "delta"), ("v0.2.1", "full"),
                                ("v1.2.0", "full"), ("v01.0.0", "full")]:
            with self.subTest(candidate=candidate, mode=mode), self.assertRaises(ValueError):
                release_mode(candidate, self.assets, mode)
        for candidate, mode in [("v0.1.41", "delta"), ("v0.2.0", "full"), ("v1.0.0", "full")]:
            release_mode(candidate, self.assets, mode)


if __name__ == "__main__":
    unittest.main()
