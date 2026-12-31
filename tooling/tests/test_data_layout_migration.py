from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tooling"))

import migrate_local_data as migration
from toolbox_shared import tool_layout as layout


class ToolLayoutMappingTests(unittest.TestCase):
    def test_seventeen_tools_have_unique_english_source_dirs(self):
        self.assertEqual(len(layout.TOOL_SOURCE_DIRS), 17)
        self.assertEqual(len(set(layout.TOOL_SOURCE_DIRS.values())), 17)
        for rel in layout.TOOL_SOURCE_DIRS.values():
            self.assertTrue(rel.startswith("tools/"))
            self.assertTrue(rel.isascii())

    def test_legacy_data_target_special_roots(self):
        cases = {
            "上网电量抓取/config.json": "online-energy/config.json",
            "上网电量抓取/输出/a.xlsx": "online-energy/outputs/a.xlsx",
            "南方分公司电力市场日报/.state/auth_state.json": "market-report/auth_state.json",
            "南方分公司电力市场日报/输出/a.pdf": "market-report/outputs/a.pdf",
            "每日生产经营情况汇报自动生成工具/scripts/config.json": "report/config.json",
            "每日生产经营情况汇报自动生成工具/输出/a.docx": "report/outputs/a.docx",
            "电力工具脚本/private-data-uploader-tool/upload.config.json": "private-batch-upload/upload.config.json",
            "500kV断面分析/local_data/检修登录/.browser-profile/Cookies": "section-analysis/.browser-profile/Cookies",
            "500kV断面分析/local_data/拓扑编辑/catalog.json": "section-analysis/topology/catalog.json",
            "500kV断面分析/local_data/分层拓扑校对/review.json": "section-analysis/layer_review/review.json",
            "电力工具箱/file_dialog_settings.json": "toolbox/file_dialog_settings.json",
            "wps自动/wps_excel_to_kdocs_config.json": "wps-writer/wps_excel_to_kdocs_config.json",
            ".toolbox/qingneng/config.json": ".toolbox/qingneng/config.json",
            "logs/runs/a.log": "logs/runs/a.log",
            "guangdong-price/输出/广东电价数据总表.xlsx": "guangdong-price/outputs/广东电价数据总表.xlsx",
            "guangdong-price/历史分析/a.json": "guangdong-price/history_analysis/a.json",
            "guangdong-price/outputs/广东电价数据总表.xlsx": "guangdong-price/outputs/广东电价数据总表.xlsx",
        }
        for old, expected in cases.items():
            self.assertEqual(layout.legacy_data_target(Path(old)), Path(expected), old)
        self.assertIsNone(layout.legacy_data_target(Path("上网电量抓取/.DS_Store")))

    def test_config_replacements_cover_tool_id_chinese_subdirs(self):
        pairs = layout.config_path_replacements(Path("/old/data"), Path("/new/data"))
        pairs_dict = dict(pairs)
        self.assertEqual(
            pairs_dict["/old/data/guangdong-price/输出"],
            "/new/data/guangdong-price/outputs",
        )
        self.assertEqual(
            pairs_dict["/old/data/guangdong-price/历史分析"],
            "/new/data/guangdong-price/history_analysis",
        )
        rewritten = layout.rewrite_value_paths(
            {"a": "/old/data/guangdong-price/输出/广东电价数据总表.xlsx"},
            pairs,
        )
        self.assertEqual(rewritten["a"], "/new/data/guangdong-price/outputs/广东电价数据总表.xlsx")

    def test_rewrite_legacy_relative_paths(self):
        raw = {
            "masterWorkbook": "输出/广东电价数据总表.xlsx",
            "predictionOutputDir": "输出/D+1预测",
            "initialWorkbook": "输入/广东数据初始总表.xlsx",
            "bare": "输出",
            "hist": "历史分析/a.json",
            "dot": "./输出/b.xlsx",
            "already": "outputs/广东电价数据总表.xlsx",
            "external": "/Users/x/输出/keep.xlsx",
            "home": "~/Downloads/输出",
            "url": "https://example.com/输出/a",
            "filename": "广东-输出汇总.xlsx",
            "输出": "keep-key",
        }
        updated = layout.rewrite_legacy_relative_paths(raw)
        self.assertEqual(updated["masterWorkbook"], "outputs/广东电价数据总表.xlsx")
        self.assertEqual(updated["predictionOutputDir"], "outputs/D+1预测")
        self.assertEqual(updated["initialWorkbook"], "inputs/广东数据初始总表.xlsx")
        self.assertEqual(updated["bare"], "outputs")
        self.assertEqual(updated["hist"], "history_analysis/a.json")
        self.assertEqual(updated["dot"], "./outputs/b.xlsx")
        for key in ("already", "external", "home", "url", "filename", "输出"):
            self.assertEqual(updated[key], raw[key], key)
        self.assertEqual(layout.rewrite_legacy_relative_paths(updated), updated)

    def test_guangdong_price_template_matches_paths_defaults(self):
        example = json.loads(
            (ROOT / "tools/analysis/guangdong_price/config.example.json").read_text(encoding="utf-8")
        )
        self.assertEqual(example["masterWorkbook"], "outputs/广东电价数据总表.xlsx")
        self.assertEqual(example["predictionOutputDir"], "outputs/D+1预测")
        self.assertEqual(example["initialWorkbook"], "inputs/广东数据初始总表.xlsx")


class MigrateLocalDataTests(unittest.TestCase):
    def test_data_root_migration_maps_nested_legacy_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cases = {
                "南方分公司电力市场日报/.state/auth_state.json": "market-report/auth_state.json",
                "500kV断面分析/local_data/拓扑编辑/catalog.json": "section-analysis/topology/catalog.json",
                "每日生产经营情况汇报自动生成工具/scripts/config.json": "report/config.json",
                "上网电量抓取/输出/汇总.xlsx": "online-energy/outputs/汇总.xlsx",
                "guangdong-price/输出/总表.xlsx": "guangdong-price/outputs/总表.xlsx",
            }
            for old in cases:
                path = root / old
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture")

            result = migration.execute_migration(migration._collect_data_root_items(root), root, root)

            self.assertEqual(result["files"], len(cases))
            for old, new in cases.items():
                self.assertFalse((root / old).exists())
                self.assertEqual((root / new).read_text(), "fixture")

    def test_source_workspace_moves_runtime_preserves_source_and_rewrites_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = (Path(tmp) / "repo").resolve()
            online = ws / "上网电量抓取"
            (online / ".browser-profile/Default").mkdir(parents=True)
            (online / ".browser-profile/Default/Cookies").write_text("cookie")
            (online / "export_online_energy.py").write_text("source code")
            (online / "config.json").write_text(json.dumps({
                "outputDir": str(online / "输出"),
                "external": "/external/keep.xlsx",
                "loginPath": str(online / "auth_state.json"),
            }), encoding="utf-8")
            (online / "auth_state.json").write_text("{}")
            (online / "输出").mkdir()
            (online / "输出/上网电量汇总_2026-01-01.xlsx").write_text("xlsx")

            report_scripts = ws / "每日生产经营情况汇报自动生成工具/scripts"
            report_scripts.mkdir(parents=True)
            (report_scripts / "build_report.py").write_text("keep")
            (report_scripts / "auth_state.json").write_text("report-auth")
            (ws / "每日生产经营情况汇报自动生成工具/输出").mkdir()
            (ws / "每日生产经营情况汇报自动生成工具/输出/早报.docx").write_text("doc")

            dry = migration.migrate_source_workspace(ws, dry_run=True)
            self.assertGreater(dry["files"], 0)
            self.assertTrue((online / "auth_state.json").is_file())

            result = migration.migrate_source_workspace(ws, apply=True)
            self.assertFalse(result.get("rewritten") is None)
            self.assertEqual((online / "export_online_energy.py").read_text(), "source code")
            self.assertTrue((report_scripts / "build_report.py").is_file())
            self.assertFalse((online / "auth_state.json").exists())
            data = ws / "data"
            self.assertEqual((data / "online-energy/.browser-profile/Default/Cookies").read_text(), "cookie")
            self.assertEqual((data / "online-energy/outputs/上网电量汇总_2026-01-01.xlsx").read_text(), "xlsx")
            self.assertEqual((data / "report/auth_state.json").read_text(), "report-auth")
            self.assertEqual((data / "report/outputs/早报.docx").read_text(), "doc")
            cfg = json.loads((data / "online-energy/config.json").read_text())
            self.assertEqual(cfg["outputDir"], str(data / "online-energy/outputs"))
            self.assertEqual(cfg["loginPath"], str(data / "online-energy/auth_state.json"))
            self.assertEqual(cfg["external"], "/external/keep.xlsx")
            self.assertFalse((online / "输出").exists())

    def test_collision_aborts_without_moving_anything(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "repo"
            (ws / "上网电量抓取").mkdir(parents=True)
            (ws / "上网电量抓取/auth_state.json").write_text("old")
            (ws / "上网电量抓取/config.json").write_text("{}")
            (ws / "data/online-energy").mkdir(parents=True)
            (ws / "data/online-energy/config.json").write_text("user edit")
            with self.assertRaises(FileExistsError):
                migration.migrate_source_workspace(ws, apply=True)
            self.assertEqual((ws / "上网电量抓取/auth_state.json").read_text(), "old")
            self.assertEqual((ws / "data/online-energy/config.json").read_text(), "user edit")

    def test_failure_midway_rolls_back_all_moved_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "repo"
            for folder in ("上网电量抓取", "市场表更新"):
                (ws / folder).mkdir(parents=True)
                (ws / folder / "auth_state.json").write_text(folder)
            real_rename = Path.rename
            calls = 0

            def flaky(self, target):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated failure")
                return real_rename(self, target)

            with patch.object(Path, "rename", flaky), self.assertRaises(OSError):
                migration.migrate_source_workspace(ws, apply=True)
            for folder in ("上网电量抓取", "市场表更新"):
                self.assertEqual((ws / folder / "auth_state.json").read_text(), folder)


if __name__ == "__main__":
    unittest.main()
