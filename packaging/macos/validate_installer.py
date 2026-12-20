"""Validate full installer, delta metadata and exact published patch assets."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'desktop/python'))
from github_update import GitHubUpdater, REPOSITORY, trusted_url
from delta_update import INDEX_NAME, select_route


def valid_asset(asset):
    return (isinstance(asset.get('digest'), str)
            and re.fullmatch(r'sha256:[0-9a-fA-F]{64}', asset['digest'])
            and type(asset.get('size')) is int and asset['size'] > 0
            and trusted_url(asset.get('browser_download_url', ''), REPOSITORY))


def verify_bytes(path, asset):
    if Path(path).stat().st_size != asset.get('size'):
        raise ValueError(f'附件大小与 GitHub 不一致：{Path(path).name}')
    raw = Path(path).read_bytes()
    if asset.get('digest') != 'sha256:' + hashlib.sha256(raw).hexdigest():
        raise ValueError(f'附件摘要与 GitHub 不一致：{Path(path).name}')
    return raw


def validate(data, index_path=None, checksum_path=None):
    version = data['tag_name'].removeprefix('v')
    name = f'ElectricityToolbox-{version}-apple-silicon.dmg'
    assets = {a['name']: a for a in data['assets']}
    if len(assets) != len(data['assets']) or not {name, name + '.sha256'} <= assets.keys():
        raise ValueError('缺少唯一的 DMG 及校验文件')
    if not valid_asset(assets[name]):
        raise ValueError('DMG 下载链接、大小或 GitHub SHA-256 摘要无效')
    allowed = {name, name + '.sha256', INDEX_NAME}
    pattern = rf'ElectricityToolbox-[0-9]+\.[0-9]+\.[0-9]+-to-{re.escape(version)}-apple-silicon\.patch\.tar\.xz'
    for filename, asset in assets.items():
        if re.fullmatch(pattern, filename):
            if not valid_asset(asset):
                raise ValueError('补丁附件元数据无效')
        elif filename not in allowed:
            raise ValueError('不允许独立 App、旧更新索引或未知发布附件')
    if INDEX_NAME in assets and not valid_asset(assets[INDEX_NAME]):
        raise ValueError('增量更新索引元数据无效')
    if checksum_path is not None:
        for filename, asset in assets.items():
            canonical = f'https://github.com/{REPOSITORY}/releases/download/{data["tag_name"]}/{filename}'
            url = asset.get('browser_download_url', '')
            temporary = data.get('draft') is True and re.fullmatch(
                rf'https://github.com/{re.escape(REPOSITORY)}/releases/download/'
                rf'untagged-[A-Za-z0-9-]+/{re.escape(filename)}', url)
            if not valid_asset(asset) or (url != canonical and not temporary):
                raise ValueError(f'发布附件地址或摘要无效：{filename}')
        checksum = verify_bytes(checksum_path, assets[name + '.sha256']).decode('ascii')
        match = re.fullmatch(rf'([0-9a-fA-F]{{64}}) [ *]{re.escape(name)}\r?\n?', checksum)
        if not match or 'sha256:' + match[1].lower() != assets[name]['digest'].lower():
            raise ValueError('DMG 校验文件中的文件名或 SHA-256 与 GitHub DMG 不一致')
    if index_path is not None:
        index = json.loads(verify_bytes(index_path, assets.get(INDEX_NAME, {})))
        select_route(index, '0.0.0', version, assets[name]['size'], REPOSITORY)
        listed = set()
        for edge in index['patches']:
            if edge['target'] == version:
                patch = assets.get(edge['name'], {})
                url = patch.get('browser_download_url', '')
                # GitHub drafts expose temporary URLs until publication, even when
                # tag_name is already set. Published releases must match exactly.
                draft_url = (data.get('draft') is True and re.fullmatch(
                    rf'https://github.com/{re.escape(REPOSITORY)}/releases/download/'
                    rf'untagged-[A-Za-z0-9-]+/{re.escape(edge["name"])}', url))
                if (not patch or any(edge[k] != patch.get(k) for k in ('size', 'digest'))
                        or (url != edge['browser_download_url'] and not draft_url)):
                    raise ValueError('增量索引与本版本补丁附件不一致')
                listed.add(edge['name'])
        if {n for n in assets if n.endswith('.patch.tar.xz')} != listed:
            raise ValueError('发布包含索引外的补丁')
    elif any(n.endswith('.patch.tar.xz') for n in assets):
        raise ValueError('发布补丁必须同时校验更新索引')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('release', type=Path)
    parser.add_argument('--index', type=Path, required=True)
    parser.add_argument('--checksum', type=Path, required=True)
    parser.add_argument('--public', action='store_true', help='使用正式客户端的更新检测回读 Latest')
    args = parser.parse_args()
    data = json.loads(args.release.read_text())
    validate(data, args.index, args.checksum)
    if args.public:
        release = GitHubUpdater('0.0.0').check()
        if (release is None or release.version != data['tag_name']
                or release.page != data['html_url'] or not release.asset or not release.update_asset):
            raise ValueError('公开更新检测与已读取的发布附件不一致')
        public_assets = {asset['name']: asset for asset in data['assets']}
        for attachment in (release.asset, release.update_asset):
            expected = public_assets.get(attachment['name'], {})
            if any(attachment.get(field) != expected.get(field)
                   for field in ('digest', 'size', 'browser_download_url')):
                raise ValueError('公开更新检测返回的附件与发布摘要不一致')
    print('DMG and incremental update assets validated')
