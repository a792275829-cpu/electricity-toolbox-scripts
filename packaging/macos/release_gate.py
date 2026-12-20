"""Authorize one manually confirmed GitHub release candidate."""
import argparse
import json
import os
import re
import subprocess

from version import check_repository, version_number


def api(endpoint, *, paginate=False):
    args = ['gh', 'api', endpoint]
    if paginate:
        args.extend(['--paginate', '--slurp'])
    data = json.loads(subprocess.check_output(args))
    return [item for page in data for item in page] if paginate else data


def release_mode(tag, releases, mode):
    candidate = version_number(tag.removeprefix('v'))
    if not tag.startswith('v'):
        raise ValueError('发布标签须为 vX.Y.Z')
    versions = [
        version_number(release['tag_name'].removeprefix('v'))
        for release in releases if not release['draft'] and not release['prerelease']
    ]
    if not versions:
        return
    highest = max(versions)
    if candidate <= highest:
        raise ValueError('候选版本须高于所有已发布正式版本')
    if candidate[:2] != highest[:2] and (candidate[2] != 0 or mode != 'full'):
        raise ValueError('跨主版本或次版本须从修订号 0 开始，并选择完整 DMG')
    if candidate[0] != highest[0] and candidate[1] != 0:
        raise ValueError('新主版本须从次版本号 0 开始')


def authorize(tag, commit, mode, *, require_tag=False):
    repository = os.environ['GITHUB_REPOSITORY']
    check_repository(repository)
    owner = repository.split('/')[0]
    if (os.environ['GITHUB_EVENT_NAME'] != 'workflow_dispatch'
            or os.environ['GITHUB_REF'] != 'refs/heads/main'
            or any(os.environ[key] != owner for key in ('GITHUB_ACTOR', 'GITHUB_TRIGGERING_ACTOR'))):
        raise ValueError('仅仓库所有者可以从 main 手动确认发布')
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('请输入完整的 40 位提交 SHA')
    repo = f'repos/{repository}'
    if api(repo)['full_name'] != repository:
        raise ValueError('GitHub 实际仓库名称与更新源不一致')
    releases = api(f'{repo}/releases?per_page=100', paginate=True)
    release_mode(tag, releases, mode)
    if any(r['tag_name'] == tag and not r['draft'] for r in releases):
        raise ValueError('标签已用于公开发布')
    refs = api(f'{repo}/git/matching-refs/tags/{tag}')
    matches = [ref['object'] for ref in refs if ref['ref'] == f'refs/tags/{tag}']
    main = api(f'{repo}/git/ref/heads/main')['object']['sha']
    if matches:
        obj, = matches
        if obj['type'] != 'tag':
            raise ValueError('正式版本须使用附注标签')
        annotated = api(f'{repo}/git/tags/{obj["sha"]}')
        target = annotated['object']
        if annotated['tag'] != tag or target['type'] != 'commit' or target['sha'] != commit:
            raise ValueError('标签已绑定其他提交')
        subject = annotated['message'].partition('\n')[0]
        if subject != f'Release {tag} ({mode})':
            raise ValueError('重试须使用首次确认时的更新方式')
        status = api(f'{repo}/compare/{commit}...{main}')['status']
        if status not in {'identical', 'ahead'}:
            raise ValueError('重试提交须仍在 main 历史中')
    elif require_tag or main != commit or os.environ['GITHUB_SHA'] != commit:
        raise ValueError('首次发布须确认手动触发时的 main 最新提交')

    checks = api(f'{repo}/actions/workflows/desktop-ci.yml/runs?branch=main&head_sha={commit}')
    runs = [run for run in checks['workflow_runs'] if run['event'] in {'push', 'workflow_dispatch'}]
    if not runs or runs[0]['head_sha'] != commit or runs[0]['conclusion'] != 'success':
        raise ValueError('该提交最近一次 main Desktop checks 尚未通过')
    return bool(matches)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('tag')
    parser.add_argument('commit')
    parser.add_argument('mode', choices=['full', 'delta'])
    parser.add_argument('--require-tag', action='store_true')
    args = parser.parse_args()
    existing = authorize(args.tag, args.commit, args.mode, require_tag=args.require_tag)
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as stream:
        print(f'tag_exists={str(existing).lower()}', file=stream)
