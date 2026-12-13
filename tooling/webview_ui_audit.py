"""Read and operate only the isolated React sample via native macOS AX."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'logs/ui-replica'
BINARY = ROOT / '.toolbox/accessibility/macos_ax_probe'


def has_tool_heading(snapshot, tool):
    return any(node['identifier'] == f'tool-heading-{tool}' and node['role'] == 'AXHeading'
               for node in snapshot['nodes'])


def audit(pid):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    BINARY.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['swiftc',str(ROOT/'tooling/macos_ax_probe.swift'),'-o',str(BINARY)],check=True)
    def capture(*operation):
        result = subprocess.run([str(BINARY),'--pid',str(pid),*operation],capture_output=True,text=True,timeout=15)
        if result.returncode: raise RuntimeError(result.stdout or result.stderr)
        return json.loads(result.stdout)
    def text(s): return '\n'.join(str(n.get('value','')) for n in s['nodes'])
    def wait(predicate):
        deadline=time.monotonic()+12
        while True:
            value=capture()
            if predicate(value): return value
            if time.monotonic()>deadline:
                (OUTPUT/'timed-out.json').write_text(json.dumps(value,ensure_ascii=False,indent=2))
                raise RuntimeError('AX state timed out; saved timed-out.json')
            time.sleep(.15)
    initial=wait(lambda s:len(s['nodes'])>50)
    if '离线样例' not in text(initial): raise RuntimeError('Only the isolated offline sample can be audited.')
    sample_root = Path.home() / 'Library/Application Support/com.electricity.toolbox/development/data/webview-ui-sample/data'
    workbook_root = sample_root / '上网电量抓取/输出'
    existing = set(workbook_root.rglob('*.xlsx'))
    nav=[n for n in initial['nodes'] if n['identifier'].startswith('nav-')]
    if len(nav) != 16: raise RuntimeError(f'Expected 16 tool entries, got {len(nav)}')
    pages=[]
    for n in nav:
        tool=n['identifier'].removeprefix('nav-')
        capture('--press-id', n['identifier'])
        # WebKit can acknowledge an AXPress before it dispatches the click.
        # Navigation is reversible, so retry once if the page did not change.
        time.sleep(.3)
        s=capture()
        if not has_tool_heading(s, tool):
            capture('--press-id', n['identifier'])
        s=wait(lambda s: has_tool_heading(s, tool))
        time.sleep(.25)
        s=capture()
        (OUTPUT/f'{tool}.json').write_text(json.dumps(s,ensure_ascii=False,indent=2))
        fields=[x for x in s['nodes'] if x['role'] in {'AXTextField','AXCheckBox','AXRadioButton','AXTable','AXList'}]
        buttons=[x['title'] for x in s['nodes'] if x['role']=='AXButton' and x['title'] and not x['identifier'].startswith('nav-')]
        pages.append(dict(tool=tool,title=n['title'],nodes=len(s['nodes']),fields=len(fields),buttons=buttons))
    capture('--press-id', 'nav-wps-writer')
    wps_path = sample_root / 'wps自动/wps_excel_to_kdocs_config.json'
    config_name = f'AX 离线样例 {uuid4().hex[:8]}'
    capture('--press-id', 'wps-add-config')
    wait(lambda s: any(n['title'] == '添加区域' for n in s['nodes']))
    capture('--press', '添加区域')
    fields = {
        'source_sheet': '样例来源', 'source_start': 'a1', 'source_end': 'a2',
        'target_sheet': '样例目标', 'target_start': 'b1', 'target_end': 'b2',
    }
    wait(lambda s: any(n['identifier'] == 'wps-region-0-source_start' for n in s['nodes']))
    for identifier, value in {
        'field-name': config_name, 'field-local_file': str(workbook_root / 'AX样例.xlsx'),
        'field-kdocs_url': 'https://www.kdocs.cn/l/ax-offline-sample',
        **{f'wps-region-0-{key}': value for key, value in fields.items()},
    }.items():
        result = capture('--set-id', identifier, value)
        if result.get('valueAfter') != value:
            raise RuntimeError(f'WPS field readback failed: {identifier}')
    capture('--press', '保存配置')
    wps_state = wait(lambda s: '配置已保存' in text(s))
    saved = next(row for row in json.loads(wps_path.read_text())['configs'] if row['name'] == config_name)
    expected = {key: value if key.endswith('sheet') else value.upper() for key, value in fields.items()}
    if saved['regions'] != [expected]:
        raise RuntimeError('WPS persisted region readback failed')
    config_id = next(n['identifier'] for n in wps_state['nodes']
                     if n['description'] == config_name and n['identifier'].startswith('wps-config-'))
    capture('--press-id', 'nav-online-energy')
    wait(lambda s: has_tool_heading(s, 'online-energy'))
    capture('--press-id', 'nav-wps-writer')
    wait(lambda s: any(n['identifier'] == config_id for n in s['nodes']))
    capture('--press-id', config_id)
    wait(lambda s: any(n['identifier'] == 'wps-region-0-target_end' and n['value'] == 'B2' for n in s['nodes']))
    # Delete only the uniquely named audit configuration from the isolated sample.
    capture('--press', f'删除 {config_name}')
    wait(lambda s: any(n['role'] == 'AXButton' and n['title'] == '确认删除配置' for n in s['nodes']))
    capture('--press', '确认删除配置')
    wait(lambda s: all(n['description'] != config_name for n in s['nodes']))
    if any(row['name'] == config_name for row in json.loads(wps_path.read_text())['configs']):
        raise RuntimeError('WPS sample configuration was not removed')
    capture('--press-id','nav-online-energy')
    capture('--set-id','online-energy-start','2026-11-10')
    capture('--set-id','online-energy-end','2026-11-11')
    capture('--press-id','online-energy-start')
    capture('--press-id','online-energy-calendar-0-2026-11-10')
    capture('--press-id','online-energy-calendar-0-2026-11-11')
    # Native AX writes can bypass React's input event. The submit path reads the
    # actual controls, including after task polling re-renders the page.
    time.sleep(.5)
    capture('--press','开始导出')
    wait(lambda s:any(n['title']=='取消任务' and n['enabled']=='1' for n in s['nodes']))
    capture('--press','取消任务')
    wait(lambda s:'已取消' in text(s))
    capture('--press','开始导出')
    final=wait(lambda s:'已生成 2 个样例工作簿，回读验证通过。' in text(s))
    (OUTPUT/'completed.json').write_text(json.dumps(final,ensure_ascii=False,indent=2))
    import openpyxl
    paths=sorted(set(workbook_root.rglob('*.xlsx'))-existing)
    readbacks=[]
    for path in paths:
        book=openpyxl.load_workbook(path)
        try: readbacks.append(dict(file=path.name,value=book['汇总']['A3'].value,format=book['汇总']['A3'].number_format))
        finally: book.close()
    if [row['value'] for row in readbacks] != [12.5,13.5] or any(row['format']!='General' for row in readbacks): raise RuntimeError('XLSX readback failed')
    capture('--press-id', 'toolbox-status-trigger')
    wait(lambda s: any(n['title'] == '清能账号' for n in s['nodes']))
    capture('--press-id', 'toolbox-status-trigger')
    summary=dict(pid=pid,pages=pages,checks=dict(all_pages=len(pages)==16,native_dates_and_export=True,cancellation=True,status_popover=True,wps_region_native_edit=True,calendar_selection=True),workbooks=readbacks,scope='isolated sample; no login, upload or production workbook writes')
    (OUTPUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--pid',type=int,required=True)
    audit(parser.parse_args().pid)
