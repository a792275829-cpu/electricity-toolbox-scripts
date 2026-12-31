import ast
import ctypes
import errno
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT)]


from tooling import clean_workspace  # noqa: E402


class MaintenanceNextTests(unittest.TestCase):
    def test_tracked_python_does_not_import_tkinter(self):
        names = subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT,
        ).decode().split("\0")
        violations = []
        for name in names:
            path = ROOT / name
            if path.suffix not in {".py", ".pyw"} or not path.is_file():
                continue
            for node in ast.walk(ast.parse(path.read_bytes(), filename=name)):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [node.module or ""]
                else:
                    continue
                if any(module.split(".")[0] in {"tkinter", "_tkinter"} for module in modules):
                    violations.append(f"{name}:{node.lineno}")
        self.assertEqual(violations, [])

    def test_all_page_ids_and_bound_fields_match_service_contract(self):
        from toolbox.catalog import default_catalog
        from toolbox.page_contracts import PAGE_BINDINGS
        from toolbox.runtime import ToolPaths
        from toolbox.service_catalog import desktop_catalog
        forms = {item['id']: item for item in desktop_catalog(ToolPaths(ROOT))}
        for item in default_catalog():
            self.assertIn(item.tool_id, forms)
            if item.tool_id in PAGE_BINDINGS:
                fields = {f['key'] for f in forms[item.tool_id]['fields']}
                self.assertLessEqual(set(PAGE_BINDINGS[item.tool_id].fields), fields)

    def test_runtime_retains_shared_wps_service_class_and_lock_identity(self):
        service = importlib.import_module('toolbox_shared.wps_service')
        browser = importlib.import_module('toolbox_shared.wps_browser')
        self.assertTrue(hasattr(service, 'MappingRow'))
        self.assertTrue(hasattr(browser, 'WPS_CHROME_START_LOCK'))

    def test_library_modules_do_not_patch_sys_path(self):
        """Only entry points and the module loader may adjust sys.path."""
        import re
        package = ROOT / "toolbox"
        allowed = {"toolbox/runtime.py"}
        offenders = []
        for path in sorted(package.rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            if relative in allowed or "tests" in path.relative_to(package).parts:
                continue
            if re.search(r"sys\.path\.(insert|append)", path.read_text(encoding="utf-8")):
                offenders.append(relative)
        self.assertEqual(offenders, [], "库模块不应自行修改 sys.path，改由入口脚本负责")

    def test_no_module_injects_the_same_path_twice(self):
        import re
        pattern = re.compile(r"sys\.path\.(?:insert|append)\([^)]*\)")
        duplicates = []
        # 本机下载的 PPOCR / 第三方 site-packages 不是本仓库源码，
        # 其内部的 sys.path 调用不应算作本项目的重复注入。
        skip_roots = {"dist", ".toolbox", "data", "logs", ".venv", ".git", "node_modules",
                      "target", "__pycache__", "site-packages"}
        for path in sorted(ROOT.rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            if skip_roots & set(Path(relative).parts):
                continue
            if relative.startswith("desktop/gpui-pilot/payload/"):
                continue
            if "/tests/" in relative or relative.startswith("tooling/tests"):
                continue
            body = path.read_text(encoding="utf-8", errors="ignore")
            calls = pattern.findall(body)
            repeated = {call for call in calls if calls.count(call) > 1}
            if repeated:
                duplicates.append((relative, sorted(repeated)))
        self.assertEqual(duplicates, [], "同一文件重复注入同一路径")

    def test_native_exclusive_publish_and_unsupported_rename_fallback(self):
        from toolbox_shared import atomic_output as atomic
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, target = root/'source', root/'target'
            source.write_bytes(b'prepared')
            atomic.publish_new_file(source, target)
            self.assertEqual(target.read_bytes(), b'prepared')
            source.write_bytes(b'new')
            with self.assertRaises(FileExistsError):
                atomic.publish_new_file(source, target)
            self.assertEqual(target.read_bytes(), b'prepared')
            target.unlink()

            def unsupported(*args):
                ctypes.set_errno(errno.ENOTSUP)
                return -1

            with patch.object(atomic, '_rename_exclusive', return_value=unsupported):
                atomic.publish_new_file(source, target)
            self.assertEqual(target.read_bytes(), b'new')

    def test_error_metadata_survives_actual_worker_and_service_snapshot(self):
        from toolbox.service import ToolboxService
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)/'invalid.xlsx'
            source.write_text('not a workbook')
            service = ToolboxService(ROOT)
            try:
                task = service.start(dict(request_id='structured-error-fixture', tool_id='trade-analysis', action='run', confirmed=True,
                    values=dict(files=[str(source)], output_dir=str(Path(temp)/'out'))))
                deadline = time.monotonic()+15
                while service.registry.snapshot(task).state.value not in ('failed','succeeded') and time.monotonic()<deadline:
                    time.sleep(.02)
                result = next(s for s in service.snapshots() if s['id']==task)
                self.assertEqual(result['state'], 'failed')
                detail = result['error_detail']
                self.assertEqual((detail['tool_id'],detail['action'],detail['stage']), ('trade-analysis','run','execute'))
                self.assertEqual(detail['exit_code'], 1)
                self.assertIn('Traceback', result['error'])
            finally:
                service.registry.shutdown(timeout=5)

    def test_wps_service_has_no_tk_and_profile_paths_stay_isolated(self):
        code = '''
import sys, importlib.abc
class NoTk(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == 'tkinter' or name.startswith('tkinter.'):
            raise AssertionError(name)
sys.meta_path.insert(0, NoTk())
from toolbox_shared import wps_service as service, wps_browser as browser
assert service.PROFILE_DIR == browser.PROFILE_DIR
assert service.PROFILE_DIR.name == 'wps-browser-profile'
from toolbox import workflows
try:
    workflows.execute_wps(None,'inspect',{'operation':'{"method":"invalid"}'},print)
except ValueError:
    pass
else:
    raise AssertionError('validation was bypassed')
'''
        result = subprocess.run([sys.executable,'-c',code], env=dict(os.environ,
            PYTHONPATH=os.pathsep.join([str(ROOT),str(ROOT)])), capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_report_is_valid_and_keeps_completed_modules_on_interrupt(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder/'test_a.py').write_text('import unittest, os\nfrom pathlib import Path\nclass T(unittest.TestCase):\n def test_ok(self): self.assertTrue(Path(os.environ["TOOLBOX_DATA_ROOT"]).is_dir())\n')
            started = folder/'started'
            (folder/'test_b.py').write_text(f'import time\nfrom pathlib import Path\nPath({str(started)!r}).touch()\ntime.sleep(60)\n')
            report = folder/'report.json'
            code = f'''import importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('runner',{str(ROOT/'tooling/run_tests.py')!r})
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
r.SUITES['fixture']={str(folder)!r}
r.run(['fixture'],report=Path({str(report)!r}))
'''
            process = subprocess.Popen([sys.executable,'-c',code], stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                deadline = time.monotonic()+10
                while not started.exists() and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertTrue(started.exists())
                self.assertEqual(json.loads(report.read_text())[0]['module'],'test_a.py')
                process.send_signal(signal.SIGINT)
                process.communicate(timeout=5)
                self.assertEqual(len(json.loads(report.read_text())),1)
                self.assertFalse(list(folder.glob('.report.json-*')))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()


    def test_example_config_keys_are_read_by_tool_code(self):
        """config.example.json 只允许列出真正被代码读取的字段，避免文档承诺无效开关。"""
        examples = sorted(p for p in (ROOT / 'tools').rglob('config.example.json')
                          if not {'data', '输出'} & set(p.parts))
        self.assertTrue(examples)
        shared = '\n'.join(
            path.read_text(encoding='utf-8')
            for path in (ROOT / 'toolbox_shared').glob('*.py')
        )
        for example in examples:
            keys = json.loads(example.read_text(encoding='utf-8'))
            self.assertTrue(keys, example)
            source = '\n'.join(
                path.read_text(encoding='utf-8', errors='ignore')
                for path in example.parent.rglob('*.py')
                if '__pycache__' not in path.parts
                and 'tests' not in path.parts
                and '输出' not in path.parts
            )
            for key in keys:
                with self.subTest(example=str(example.relative_to(ROOT)), key=key):
                    quoted = (f'"{key}"', f"'{key}'")
                    self.assertTrue(
                        any(token in source for token in quoted)
                        or any(token in shared for token in quoted),
                        f'{key} 未被任何代码读取',
                    )

    @staticmethod
    def _tracked_markdown_files():
        raw = subprocess.check_output(
            ['git', '-c', 'core.quotepath=false', 'ls-files', '-z', ':(icase)*.md'],
            cwd=ROOT,
            text=True,
        )
        return [line for line in raw.split('\0') if line and (ROOT / line).is_file()]

    @staticmethod
    def _local_markdown_files(root):
        # Skip dependency trees, generated application copies and business data only.
        skip = {'.git', '.codegraph', '.venv', 'node_modules', 'site-packages', '__pycache__',
                '.browser-profile', '.browser-profile-uploader', 'wps-browser-profile'}
        generated = {'.worktrees', '.toolbox', 'dist', 'desktop/gpui-pilot/target',
                     'desktop/gpui-pilot/payload', 'native/price-xlsx/target',
                     'tools/analysis/section_500kv/local_data', 'data', '.state'}
        for folder, dirs, names in os.walk(root):
            relative = Path(folder).relative_to(root)
            dirs[:] = [d for d in dirs if d not in skip and (relative / d).as_posix() not in generated
                       and not (len(relative.parts) == 1 and d == '输出' and relative.name != 'logs')]
            for name in names:
                path = relative / name
                if not re.search(r'\.md(?:-\d+)?$', name, re.I) or (root / path).is_symlink():
                    continue
                if path.parts[0] == 'logs' and clean_workspace.log_document_kind(path.relative_to('logs')) == 'artifact':
                    continue
                yield path.as_posix()

    @classmethod
    def setUpClass(cls):
        cls.tracked = set(cls._tracked_markdown_files())
        cls.documents = sorted(cls.tracked | set(cls._local_markdown_files(ROOT)))
        cls.reports = {rel for rel in cls.documents if rel.startswith('logs/') and
                       clean_workspace.log_document_kind(Path(rel).relative_to('logs')) == 'review'}

    def test_local_document_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            included = ['logs/notes.md', 'draft.md', 'docs/new.MD', 'logs/notes/draft.md', 'logs/release-archive/audit.md-1',
                        '.superpowers/plans/plan.md', 'tool/logs/guide.md']
            excluded = ['.venv/library.md', 'logs/staged/README.md', 'logs/release-v1.2.3/notes.md',
                        'tools/analysis/section_500kv/local_data/report.md', 'desktop/gpui-pilot/payload/app/README.md']
            for name in included + excluded:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertEqual(set(self._local_markdown_files(root)), set(included))

    def test_review_reports_are_local_and_recent(self):
        self.assertFalse(self.tracked & self.reports, '审查报告只能临时保存在本地 logs/')
        expired = clean_workspace.expired_reviews()
        self.assertFalse(expired, f'{len(expired)} 份报告已满 7 天，请运行 '
                         '.venv/bin/python tooling/clean_workspace.py --prune-reviews --apply')

    @staticmethod
    def _slugify_heading(text):
        cleaned = re.sub(r'`', '', text.strip().lower())
        return ''.join(
            '-' if ch == ' ' else ch
            for ch in cleaned
            if ch.isalnum() or ch in (' ', '-', '_')
        )

    def test_markdown_internal_links_and_anchors_exist(self):
        """所有项目 Markdown 内部链接与锚点必须有效。"""
        md_files = self.documents
        headings = {}
        for rel in md_files:
            hs = set()
            for line in (ROOT / rel).read_text(encoding='utf-8').splitlines():
                match = re.match(r'^#{1,6}\s+(.*)$', line)
                if match:
                    hs.add(self._slugify_heading(match.group(1)))
            headings[rel] = hs

        link_re = re.compile(r'\[[^\]]*\]\(([^)]+)\)')
        failures = []
        for rel in md_files:
            path = ROOT / rel
            for idx, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                for match in link_re.finditer(line):
                    target = match.group(1).strip()
                    if target.startswith(('http://', 'https://', 'mailto:')):
                        continue
                    path_part, _, anchor = target.partition('#')
                    if not path_part:
                        target_rel = rel
                    else:
                        resolved = (path.parent / path_part).resolve()
                        if not resolved.exists():
                            failures.append(f'{rel}:{idx} 断链 -> {target}')
                            continue
                        try:
                            target_rel = resolved.relative_to(ROOT.resolve()).as_posix()
                        except ValueError:
                            continue
                    if rel in self.tracked and target_rel in headings and target_rel not in self.tracked:
                        failures.append(f'{rel}:{idx} 引用了未纳入 Git 的文档 -> {target}')
                    if anchor and target_rel in headings:
                        if (
                            self._slugify_heading(anchor) not in headings[target_rel]
                            and anchor.lower() not in headings[target_rel]
                        ):
                            failures.append(f'{rel}:{idx} 断锚点 -> {target}')
        self.assertEqual(failures, [], '\n'.join(failures))

    def test_active_docs_do_not_reference_removed_symbols(self):
        """活跃文档不得残留已移除的 Tk/旧模块符号、旧称谓或失效启动参数。"""
        forbidden = (
            'native_bridge.py',
            'ui_tasks.py',
            'remote_updater.py',
            '--accessibility-probe',
            '--ui-reference',
            'toolbox_native_excel.py',
            'toolbox_native_write.py',
            'toolbox_workbook_inspection.py',
            '与 Tcl/Tk',
            'Tk 界面层',
            '原版和',
            '原版与',
            '原版源码',
            '原版目录',
            '各原版模块',
        )
        violations = []
        for rel in self.documents:
            if rel in ('CHANGELOG.md', 'AGENTS.md'):
                continue
            for idx, line in enumerate((ROOT / rel).read_text(encoding='utf-8').splitlines(), 1):
                for token in forbidden:
                    if token in line:
                        violations.append(f'{rel}:{idx} 包含已废弃引用 {token!r}')
        self.assertEqual(violations, [], '\n'.join(violations))

    @staticmethod
    def _markdown_graph(md_files):
        link_re = re.compile(r'\[[^\]]*\]\(([^)]+)\)')
        graph = {rel: set() for rel in md_files}
        for rel in md_files:
            path = ROOT / rel
            text = path.read_text(encoding='utf-8')
            for match in link_re.finditer(text):
                target = match.group(1).strip().split('#', 1)[0]
                if not target or target.startswith(('http://', 'https://', 'mailto:')):
                    continue
                resolved = (path.parent / target).resolve()
                try:
                    target_rel = resolved.relative_to(ROOT.resolve()).as_posix()
                except ValueError:
                    continue
                if target_rel in md_files:
                    graph[rel].add(target_rel)

        return graph

    def test_docs_directories_have_complete_readme_indexes(self):
        """每个 docs/ 目录都必须提供 README.md，并索引该目录下所有项目文档。"""
        docs_groups = {}
        graph = self._markdown_graph(set(self.documents))
        for rel in graph:
            parts = Path(rel).parts
            if 'docs' not in parts:
                continue
            docs_idx = parts.index('docs')
            docs_dir = Path(*parts[: docs_idx + 1]).as_posix()
            docs_groups.setdefault(docs_dir, []).append(rel)

        self.assertTrue(docs_groups)
        missing = []
        for docs_dir, files in sorted(docs_groups.items()):
            index = f'{docs_dir}/README.md'
            if index not in graph:
                missing.append(f'{index} 缺失')
                continue
            for rel in sorted(set(files) - {index} - graph[index]):
                missing.append(f'{index} 未直接链接 {rel}')
        self.assertEqual(missing, [], '\n'.join(missing))

    def test_root_readme_indexes_all_catalog_tools(self):
        """根 README 必须索引 catalog.py 中的全部工具且链接到存在的模块 README。"""
        from toolbox.catalog import default_catalog

        root_readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        missing = []
        for tool in default_catalog():
            match = re.search(rf'\[{re.escape(tool.name)}\]\(([^)]+)\)', root_readme)
            if not match:
                missing.append(f'根 README 未索引工具: {tool.name}')
                continue
            target = ROOT / match.group(1).strip()
            if not target.is_file():
                missing.append(f'根 README 工具链接不存在: {tool.name} -> {match.group(1)}')
        self.assertEqual(missing, [], '\n'.join(missing))

    def test_tool_readmes_follow_standard_skeleton(self):
        """16 个业务工具 README 必须遵循三段统一骨架，且禁止手写易过时的目录树。"""
        from toolbox.catalog import default_catalog

        root_readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        required_headings = (
            '## 业务与数据契约',
            '## 配置与登录态',
            '## 命令行与测试',
        )
        violations = []
        for tool in default_catalog():
            match = re.search(rf'\[{re.escape(tool.name)}\]\(([^)]+)\)', root_readme)
            if not match:
                continue
            rel = match.group(1).strip()
            text = (ROOT / rel).read_text(encoding='utf-8')
            headings = {line.strip() for line in text.splitlines() if line.startswith('## ')}
            for heading in required_headings:
                if heading not in headings:
                    violations.append(f'{rel} 缺少必选章节: {heading}')
            if '├──' in text or '└──' in text:
                violations.append(f'{rel} 包含易过时的手写目录树符号（├──/└──）')
        self.assertEqual(violations, [], '\n'.join(violations))

    def test_no_orphan_project_markdown_docs(self):
        """所有项目 Markdown 文档必须可从顶层入口经文档链接到达，杜绝孤岛文档。"""
        entry_allowlist = {
            'README.md',
            'AGENTS.md',
            'CHANGELOG.md',
            'packaging/macos/release_notes.md',
        }
        md_files = set(self.documents)
        graph = self._markdown_graph(md_files)
        reachable = set(entry_allowlist & md_files)
        queue = list(reachable)
        while queue:
            current = queue.pop()
            for nxt in graph.get(current, ()):
                if nxt not in reachable:
                    reachable.add(nxt)
                    queue.append(nxt)

        orphans = sorted(md_files - reachable - self.reports)
        self.assertEqual(orphans, [], '发现孤儿文档（无法从顶层入口到达）：\n' + '\n'.join(orphans))

    @staticmethod
    def _historical_doc_path(rel):
        path = Path(rel.lower())
        reserved = {
            '.superpowers', '.archive', 'superpowers', 'plan', 'plans', 'roadmap', 'roadmaps', 'archive',
            'archives', 'snapshot', 'snapshots', 'history', '计划', '规划', '路线图', '归档', '历史', '快照',
        }
        if reserved.intersection((*path.parts[:-1], path.stem)):
            return True
        return bool(re.search(r'(?<!\d)20\d{2}[-_.年]?\d{2}[-_.月]?\d{2}(?!\d)', rel))

    def test_document_path_examples(self):
        for rel in ('docs/2026-12-10.md', 'docs/20261210/report.md', 'docs/Plans/task.md',
                    '归档/README.md', 'docs/archive/a.md', 'ROADMAP.md'):
            self.assertTrue(self._historical_doc_path(rel), rel)
        for rel in ('docs/guide.md', 'tools/analysis/section_500kv/README.md', 'docs/2027年数据口径.md'):
            self.assertFalse(self._historical_doc_path(rel), rel)

    def test_active_docs_exclude_plans_and_snapshots(self):
        heading = re.compile(
            r'^ {0,3}#{1,6}\s+(?:计划\s*$|.*(?:路线图|待实施|远期评估|未实现|实施计划|开发计划|'
            r'后续计划|待办事项|验收记录|实验记录|变更历史|\b(?:roadmap|implementation plan|todo)\b))',
            re.I,
        )
        violations = []
        for rel in self.documents:
            # Temporary reports may have a date but cannot create plan/archive trees.
            check_path = str(Path(rel).with_name('report.md')) if rel in self.reports else rel
            if self._historical_doc_path(check_path):
                violations.append(f'{rel} 为计划、归档或日期快照，请只保留现行指南')
            if rel == 'CHANGELOG.md':
                continue
            for idx, line in enumerate((ROOT / rel).read_text(encoding='utf-8').splitlines(), 1):
                if heading.match(line):
                    violations.append(f'{rel}:{idx} 请移除计划或历史记录章节')
        self.assertEqual(violations, [], '\n'.join(violations))

    def test_markdown_size_and_changelog_budgets(self):
        changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        releases = re.findall(r'^## \[\d+\.\d+\.\d+\] - \d{4}-\d{2}-\d{2}$', changelog, re.M)
        self.assertLessEqual(
            len(releases), 3, f'CHANGELOG.md 仅保留最新 3 个正式版本，当前有 {len(releases)} 个'
        )

        violations = []
        for rel in self.documents:
            if rel in {'CHANGELOG.md', 'tools/analysis/section_500kv/topology_500kv.md'}:
                continue
            path = Path(rel)
            if path.parent.name == 'docs' and path.name == 'README.md':
                limit = 2
            elif 'docs' in path.parts or rel == 'AGENTS.md':
                limit = 10
            elif path.name == 'README.md':
                limit = 16
            else:
                limit = 12
            size = (ROOT / rel).stat().st_size
            if size > limit * 1024:
                violations.append(f'{rel} 超出 {limit} KiB 预算（{size} B）')
        self.assertEqual(violations, [], '\n'.join(violations))


if __name__ == '__main__':
    unittest.main()
