from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch


WORKSPACE = Path(__file__).resolve().parents[2]
MODULE_ROOT = WORKSPACE / "tools/analysis/section_500kv"


def load_runner():
    spec = importlib.util.spec_from_file_location(
        "toolbox_section_analysis_runner",
        MODULE_ROOT / "run_500kv_analysis.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class SectionAnalysisModuleTests(unittest.TestCase):
    def test_module_assets_and_catalog_registration_exist(self) -> None:
        from toolbox.catalog import default_catalog
        from toolbox.runtime import ToolPaths

        paths = ToolPaths(WORKSPACE)
        self.assertTrue(paths.section_analysis_runner.is_file())
        self.assertTrue(paths.section_analysis_topology.is_file())
        self.assertTrue((paths.section_analysis_dir / "data" / "500kv_node_positions.json").is_file())
        descriptor = next(item for item in default_catalog() if item.tool_id == "section-analysis")
        self.assertEqual(descriptor.name, "500kV断面分析")
        self.assertEqual(descriptor.category, "分析与报告")

    def test_desktop_uses_online_maintenance_without_snapshot_field(self) -> None:
        from toolbox.page_contracts import PAGE_BINDINGS, requires_qingneng
        from toolbox.runtime import ToolPaths
        from toolbox.service_catalog import desktop_catalog
        from toolbox.workflows import validate, plan

        paths = ToolPaths(WORKSPACE)
        tool = next(item for item in desktop_catalog(paths) if item['id'] == 'section-analysis')
        self.assertNotIn('fetch_maintenance', [field['key'] for field in tool['fields']])
        self.assertNotIn('fetch_maintenance', PAGE_BINDINGS['section-analysis'].fields)
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'prices.xlsx'
            source.touch()
            values = dict(files=[str(source)], topology_path=str(paths.section_analysis_topology),
                          output_root=str(Path(tmp) / 'output'))
            online = validate(paths, 'section-analysis', 'run', values)
            self.assertTrue(requires_qingneng('section-analysis', 'run', online))
            self.assertIn('--fetch-maintenance', plan(paths, 'section-analysis', 'run', online)[0][0])
            self.assertNotIn('maintenance_json', [field['key'] for field in tool['fields']])
            self.assertNotIn('maintenance_json', PAGE_BINDINGS['section-analysis'].fields)
            self.assertTrue(requires_qingneng('section-analysis', 'login'))

    def test_runner_uses_source_based_html_names(self) -> None:
        runner = load_runner()
        self.assertEqual(
            runner.result_html_name(Path("日前节点电价查询(2026-07-20).xlsx")),
            "日前节点电价查询(2026-07-20)_500kV分析.html",
        )

    def test_runner_writes_html_directly_to_output_root(self) -> None:
        runner = load_runner()
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "日前节点电价查询.xlsx"
            topology = tmp_path / "topology.md"
            output_root = tmp_path / "downloads"
            source.touch()
            topology.touch()
            expected_html = output_root / "日前节点电价查询_500kV分析.html"
            runner.generate_blockage_map = Mock(
                return_value=SimpleNamespace(
                    html_path=expected_html,
                    kept_rows=118,
                    removed_rows=2724,
                    flagged_edges=10,
                    flagged_intervals=85,
                )
            )

            result = runner.run_many(
                [source],
                output_root,
                topology_path=topology,
            )

            self.assertEqual(result, [expected_html])
            self.assertEqual(
                runner.generate_blockage_map.call_args.kwargs["output_dir"],
                output_root.resolve(),
            )
            self.assertEqual(
                runner.generate_blockage_map.call_args.kwargs["html_name"],
                "日前节点电价查询_500kV分析.html",
            )




if __name__ == "__main__":
    unittest.main()
