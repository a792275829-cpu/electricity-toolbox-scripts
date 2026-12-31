"""The desktop service and real write workflow, with no browser or private workbooks."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from toolbox.service import ToolboxService
from toolbox.workflows import execute_wps
from toolbox_shared import wps_service as wps


class WpsRecoveryTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name)
        self.service = ToolboxService(self.workspace)
        self.config = {"configs": [
            dict(name=letter, kdocs_url=f"https://example.invalid/{letter}?secret=redacted",
                 local_file=f"{letter}.xlsx", regions=[dict(source_sheet="来源", source_start="A1",
                 source_end="A1", target_sheet="汇总", target_start="B2", target_end="B2")])
            for letter in "ABC"]}
        self.calls = []
        self.fail_on_b = True
        self.enterContext(patch.object(wps, "prepare_mappings", self.prepare))
        self.enterContext(patch.object(wps, "write_to_wps", self.write))

    def prepare(self, mappings, **kwargs):
        return [wps.PreparedMapping(index=i, kdocs_url=m.kdocs_url, workbook_path=m.local_file,
            source_sheet="来源", source_range="A1", target_sheet="汇总", target_start="B2",
            target_range="B2", rows=1, cols=1, values=[[500]]) for i, m in enumerate(mappings, 1)]

    def write(self, url, group, log, **kwargs):
        self.calls.append(group[0].workbook_path[0])
        if self.fail_on_b and self.calls[-1] == "B":
            raise RuntimeError("连接已中断")
        return dict(saved=True, results=[dict(index=item.index, value=500) for item in group])

    def apply(self, selection="1,2,3", action="run", **operation):
        values = dict(selected_indexes=selection, config=json.dumps(self.config), operation=json.dumps(operation))
        return execute_wps(self.service.paths, action, values, lambda _: None)

    def recovery(self):
        return self.service.call("wps.recovery", dict(config=self.config))

    def test_partial_failure_survives_restart_reorder_and_retries_one_target(self):
        with self.assertRaisesRegex(RuntimeError, "连接已中断"):
            self.apply()
        self.service = ToolboxService(self.workspace)
        self.config["configs"].reverse()
        status = self.recovery()
        self.assertEqual([item["state"] for item in status["targets"]], ["verified", "unknown", "pending"])
        self.assertEqual([item["indexes"] for item in status["targets"]], [[2], [1], [0]])
        self.assertNotIn("redacted", json.dumps(status))
        revision = status["revision"]
        with self.assertRaisesRegex(ValueError, "尚未核对"):
            self.apply()
        with self.assertRaisesRegex(ValueError, "已完成"):
            self.apply("3", revision=revision, reviewed=True)
        with self.assertRaisesRegex(ValueError, "人工核对"):
            self.apply("2", revision=revision)
        self.assertEqual(self.calls, ["A", "B"])
        self.apply("1", revision=revision)
        self.fail_on_b = False
        with self.assertRaisesRegex(ValueError, "尚未核对"):
            self.apply("2", revision=revision, reviewed=True)
        revision = self.recovery()["revision"]
        self.apply("2", revision=revision, reviewed=True)
        self.assertEqual(self.calls, ["A", "B", "C", "B"])
        self.assertIsNone(self.recovery())
        with self.assertRaisesRegex(ValueError, "不能重复提交"):
            self.apply("2", revision=revision, reviewed=True)

    def test_changed_mapping_blocks_replay_and_finish_requires_current_review(self):
        with self.assertRaises(RuntimeError):
            self.apply()
        self.config["configs"][1]["regions"][0]["target_start"] = "C2"
        status = self.recovery()
        self.assertEqual(status["targets"][1]["indexes"], [])
        with self.assertRaisesRegex(ValueError, "配置已变化"):
            self.apply("2", revision=status["revision"], reviewed=True)
        with self.assertRaises(ValueError):
            self.service.call("wps.review", dict(revision=status["revision"]))
        with self.assertRaises(ValueError):
            self.service.call("wps.review", dict(revision="stale", reviewed=True))
        self.service.call("wps.review", dict(revision=status["revision"], reviewed=True))
        self.assertIsNone(self.recovery())
        self.assertEqual(self.calls, ["A", "B"])

    def test_preview_and_confirmation_disambiguate_identical_ranges(self):
        preview = self.apply(action="preview")
        confirmation = self.service.confirmation("wps-writer", "run", dict(
            config=json.dumps(self.config), selected_indexes="1,2,3"))
        self.assertEqual(len({r["target"] for r in preview["regions"]}), 3)
        for region in preview["regions"]:
            self.assertIn(region["target"], confirmation)
        self.assertNotIn("redacted", confirmation)
        self.assertNotIn("invalid/A", confirmation)
        self.assertIn("汇总!B2:B2", confirmation)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.recovery())

    def test_preview_identifies_selected_configs_without_exposing_links(self):
        a, b, c = self.config["configs"]
        a["name"] = "早班"
        b["name"] = "晚班"
        c["kdocs_url"] = a["kdocs_url"]
        c["name"] = "汇总表"
        self.config["document_titles"] = {
            a["kdocs_url"]: "日报",
            b["kdocs_url"]: b["kdocs_url"],
        }
        preview = self.apply("2,1,3", action="preview")
        second, first, third = [r["target"] for r in preview["regions"]]
        self.assertEqual(first, third)
        self.assertIn("日报", first)
        self.assertIn("早班、汇总表", first)
        self.assertIn("晚班", second)
        self.assertNotIn("日报", second)
        self.assertNotIn("redacted", json.dumps(preview))
        b["name"] = b["kdocs_url"]
        confirmation = self.service.confirmation("wps-writer", "run", dict(
            config=json.dumps(self.config), selected_indexes="2"))
        fallback = self.apply("2", action="preview")["regions"][0]["target"]
        self.assertIn("配置 2", fallback)
        self.assertIn(fallback, confirmation)
        self.assertNotIn("redacted", confirmation)
        self.assertNotIn("invalid/B", confirmation)
        self.assertEqual(self.calls, [])

    def test_history_never_replays_legacy_wps_batch(self):
        self.service._task_inputs["old"] = dict(tool_id="wps-writer", action="run", values={})
        with self.assertRaisesRegex(ValueError, "不能整批重试"):
            self.service.call("task.retry", dict(task_id="old"))

    def test_killed_worker_leaves_uncertain_target(self):
        with patch.object(wps, "write_to_wps", side_effect=SystemExit(1)), self.assertRaises(SystemExit):
            self.apply()
        self.assertEqual(self.recovery()["targets"][0]["state"], "unknown")

    def test_wrong_readback_keeps_recovery_record(self):
        for expected, actual in ((True, 1), ("9007199254740993", 9007199254740992), ("null", "")):
            with self.subTest(expected=expected, actual=actual), (
                patch.object(wps, "write_to_wps", return_value=dict(
                    saved=True, results=[dict(index=1, expectedValues=[[expected]], value=actual)]))
            ):
                with self.assertRaisesRegex(RuntimeError, "回读不一致"):
                    self.apply("1")
                recovery = self.recovery()
                self.assertEqual(recovery["targets"][0]["state"], "unknown")
                self.service.call("wps.review", dict(revision=recovery["revision"], reviewed=True))
        self.assertEqual(wps.compare_matrix([[0]], "0", 1, 1), [])
