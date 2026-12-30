"""Every live catalog operation reaches the existing validated worker contract.

The ProcessRunner boundary records requests rather than contacting websites or
uploading. Existing business tests and live verification cover the implementations.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import time
import unittest
from unittest.mock import patch
from datetime import datetime

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / '电力工具箱')]
from toolbox.service import ToolboxService, RESULT_PREFIX
from toolbox.runtime import ToolPaths
from toolbox.service_catalog import desktop_catalog
from toolbox.workflows import execute, validate, plan

CATALOG = desktop_catalog(ToolPaths(ROOT))

class BusinessRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.environment = patch.dict(os.environ, TOOLBOX_DATA_ROOT=str(self.root/'data'), TOOLBOX_CODE_ROOT=str(ROOT))
        self.environment.start()
        self.service = ToolboxService(ROOT)
        import openpyxl
        self.workbook = self.root/'出清情况（分公司2026.11.15）.xlsx'
        book=openpyxl.Workbook();book.active.title='新快报';book.active['A6']=datetime(2026,11,15);book.save(self.workbook);book.close()
        self.pdf=self.root/'运行日报.pdf';self.pdf.touch()
        self.topology=self.root/'拓扑.md';self.topology.write_text('# 验证')
    def tearDown(self):
        self.service.call('shutdown',{'cancel':True})
        self.environment.stop();self.temp.cleanup()
    def values(self, tool):
        p={field['key']:field['default'] for field in tool['fields']}
        for field in tool['fields']:
            key=field['key']
            if field['kind']=='files':p[key]=[str(self.workbook)]
            if field['kind']=='file':p[key]=str(self.workbook)
            if field['kind']=='directory':p[key]=str(self.root)
        for key in ('guihu','tuolian','haifeng'):
            if key+'_selected' in p:
                p[key+'_selected']=key=='guihu'
                file=self.root/f'功率收益-{dict(guihu="归湖",tuolian="鮀莲",haifeng="海风")[key]}.xlsx'
                if key+'_workbook' in p:
                    file.touch();p[key+'_workbook']=str(file)
        if tool['id']=='daily-pdf-parser':p.update(pdf_path=str(self.pdf),output_path=str(self.root/'解析.xlsx'))
        if tool['id']=='report':p['template_report']=''
        if tool['id']=='section-analysis':p['topology_path']=str(self.topology)
        if tool['id']=='wps-writer':
            p['config']=json.dumps({'configs':[dict(name='样例配置', local_file=str(self.workbook),
                kdocs_url='https://example.invalid/doc', regions=[dict(source_sheet='新快报',
                source_start='A6', source_end='A6', target_sheet='样例目标', target_start='B2', target_end='B2')])]})
            p['operation']='{}'
        return p
    def verify_route(self, tool, action):
        p=self.values(tool)
        with patch('toolbox.workflows.node_executable',return_value='node'),patch('toolbox.runtime.node_executable',return_value='node'):
            prepared=self.service.call('prepare_task',dict(tool_id=tool['id'],action=action,values=p))
            if tool['id']=='wps-writer' and action=='run':
                self.assertIn('example.invalid', prepared['confirmation'])
                self.assertIn('样例目标!B2:B2', prepared['confirmation'])
            for command,cwd in plan(self.service.paths,tool['id'],action,dict(prepared['values'])):
                self.assertTrue(Path(cwd).is_dir(),cwd)
                for argument in command:
                    if str(argument).endswith(('.py','.mjs')):
                        self.assertTrue(Path(argument).is_file(),argument)
            requests=[];request_paths=[]
            class RecordingRunner:
                def run(_self, command, **kwargs):
                    path=Path(command[command.index('--request')+1]);request_paths.append(path)
                    request=json.loads(path.read_text());requests.append(request)
                    kwargs['on_output'](RESULT_PREFIX+json.dumps({'message':'routing verified','outputs':[]}))
            with patch('toolbox.service.ProcessRunner',RecordingRunner):
                task_id=self.service.call('start',dict(tool_id=tool['id'],action=action,values=prepared['values'],request_id='matrix',confirmed=True))
                deadline=time.monotonic()+5
                while self.service.registry.has_running_tasks() and time.monotonic()<deadline:time.sleep(.01)
                snapshot=self.service.registry.snapshot(task_id)
                self.assertEqual(snapshot.state.value,'succeeded',snapshot.error)
            self.assertEqual(len(requests),1)
            self.assertEqual(set(prepared['values']),{field['key'] for field in tool['fields']})
            expected=validate(self.service.paths,tool['id'],action,prepared['values'])
            self.assertEqual(requests[0],dict(tool_id=tool['id'],action=action,values=expected))
            self.assertFalse(request_paths[0].exists())
    def test_power_adjust_prepared_fetch_preserves_only_missing_days(self):
        tool = next(tool for tool in CATALOG if tool["id"] == "power-adjust")
        values = self.values(tool)
        values.update(start_date="2026-12-20", end_date="2026-12-25",
                      fetch_dates=["2026-12-25", "2026-12-21", "2026-12-25"])
        prepared = self.service.call("prepare_task", dict(tool_id=tool["id"], action="fetch", values=values))
        expected = ["2026-12-21", "2026-12-25"]
        self.assertEqual(prepared["values"]["fetch_dates"], expected)
        self.assertEqual(validate(self.service.paths, tool["id"], "fetch", prepared["values"])["fetch_dates"], expected)

    def test_login_does_not_check_or_report_business_outputs(self):
        for tool in CATALOG:
            if not any(action['id']=='login' for action in tool['actions']) or tool['id']=='wps-writer':continue
            with self.subTest(tool=tool['id']),patch('toolbox.workflows.subprocess.run'):
                result=execute(self.service.paths,tool['id'],'login',self.values(tool))
                self.assertEqual(result['outputs'],[])
                self.assertIn('登录流程',result['message'])
    def test_workbook_results_are_returned_for_price_and_benefit_updates(self):
        for tool in CATALOG:
            if tool['id'] not in {'spot-price','power-benefit'}:continue
            with self.subTest(tool=tool['id']),patch('toolbox.workflows.subprocess.run'):
                p=validate(self.service.paths,tool['id'],'run',self.values(tool))
                result=execute(self.service.paths,tool['id'],'run',p)
                self.assertEqual(result['outputs'],[p['guihu_workbook']])
    def test_prediction_resolves_default_output_before_launching(self):
        tool=next(tool for tool in CATALOG if tool['id']=='guangdong-price')
        p=self.values(tool);p['prediction_output_dir']=''
        with patch('toolbox.workflows.subprocess.run'):
            p=validate(self.service.paths,tool['id'],'predict',p)
            self.assertEqual(Path(p['prediction_output_dir']),self.service.paths.guangdong_prediction_output_dir)
            self.assertIn(p['prediction_output_dir'],execute(self.service.paths,tool['id'],'predict',p)['outputs'])
    def test_uploads_keep_confirmation_before_starting_a_worker(self):
        for tool in CATALOG:
            if tool['id'] not in {'group-upload','private-batch-upload','summary-upload'}:continue
            with self.subTest(tool=tool['id']),patch('toolbox.service.ProcessRunner') as runner,patch('toolbox.workflows.node_executable',return_value='node'):
                with self.assertRaisesRegex(ValueError,'确认'):
                    self.service.call('start',dict(tool_id=tool['id'],action='run',values=self.values(tool),request_id='unconfirmed'))
                runner.assert_not_called()

    def test_uploader_preview_starts_without_optional_config_but_rejects_bad_custom_paths(self):
        from toolbox.runtime import node_executable
        empty=self.root/'empty-review';empty.mkdir()
        command=[node_executable(),str(ROOT/'电力工具脚本/private-data-uploader-tool/scripts/upload-private-data.mjs'),'--plan','--source',str(empty)]
        result=subprocess.run(command,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('当前为预览模式',result.stdout)
        self.assertFalse((self.root/'data/电力工具脚本/private-data-uploader-tool/upload.config.json').exists())
        result=subprocess.run([*command,'--config',str(self.root/'missing.json')],capture_output=True,text=True,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('ENOENT',result.stderr)
        broken=self.root/'broken.json';broken.write_text('{')
        result=subprocess.run([*command,'--config',str(broken)],capture_output=True,text=True,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('SyntaxError',result.stderr)

    def test_summary_preview_returns_the_real_uploader_plan(self):
        source = self.root / "复盘"
        station = source / "海风"
        station.mkdir(parents=True)
        candidate = station / "日报.xlsx"
        candidate.write_bytes(b"preview only scans file names")
        result = execute(self.service.paths, "summary-upload", "preview",
                         {"input_dir": str(source), "mode": "upload"})
        groups = result["upload_preview"]["groups"]
        self.assertEqual(result["upload_preview"]["source"], str(source))
        self.assertEqual([(group["unit"], group["files"]) for group in groups],
                         [("海风", [str(candidate)])])
        self.assertEqual(candidate.read_bytes(), b"preview only scans file names")

    def test_output_stream_preserves_exact_export_paths_and_wind_preview(self):
        from base64 import b64decode
        from io import BytesIO
        from PIL import Image
        from toolbox.workflows import script_outputs, wind_result
        screenshot = self.root / "风力预测.png"
        Image.new("RGB", (1120, 720), "white").save(screenshot)
        book = self.root / "上网电量汇总_2026-11-15_120000.xlsx"
        script = self.root / "reported_artifacts.py"
        script.write_text(
            "from toolbox_shared.cli_login import emit_artifacts\n"
            f"emit_artifacts([{str(screenshot)!r}, {str(book)!r}])\n", encoding="utf-8",
        )
        self.assertEqual(script_outputs([sys.executable, str(script)], self.root), [screenshot, book])
        result = wind_result([screenshot])
        self.assertEqual(result["outputs"], [str(screenshot)])
        encoded = result["thumbnail"].removeprefix("data:image/jpeg;base64,")
        with Image.open(BytesIO(b64decode(encoded))) as thumbnail:
            self.assertEqual(thumbnail.size, (560, 360))
        self.assertEqual(wind_result([])["outputs"], [])

    def test_report_match_preserves_the_dates_of_unmatched_existing_paths(self):
        from toolbox.desktop_ui import DesktopUI
        existing = str(self.root / "出清情况2026-10-22.xlsx")
        ui = DesktopUI(self.service)
        with patch("toolbox.file_rules.find_workbook_for_day", return_value=None):
            result = ui.call("ui.report.match", {
                "report_date": "2026-11-5",
                "paths": {"online_workbook": existing},
            })
        self.assertEqual(result, dict(
            day="2026-11-05", matched={},
            existing={"online_workbook": {"path": existing, "date": "2026-10-22"}},
        ))

    def test_pdf_date_inspection_uses_the_parser_report_date(self):
        from toolbox.desktop_ui import DesktopUI
        sample = self.root / "广东电力现货市场运行日报2026（11.15）.pdf"
        sample.touch()
        ui = DesktopUI(self.service)
        self.assertEqual(ui.call("ui.daily.date", {"path": str(sample)}), "2026-11-15")
        self.assertEqual(ui.call("ui.daily.date", {"path": str(self.pdf)}), "")

def route_test(tool, action):
    def test(self):self.verify_route(tool,action)
    return test
for tool in CATALOG:
    for action in tool['actions']:
        setattr(BusinessRoutesTests,'test_route_'+tool['id'].replace('-','_')+'_'+action['id'],route_test(tool,action['id']))

if __name__=='__main__':unittest.main()
