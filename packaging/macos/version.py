"""Manage the macOS app version, release tag and changelog."""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
APP_CONFIG = Path("packaging/macos/app.json")

# GitHub Release 只呈现要点，避免把逐条开发记录整段贴上去。
MIN_HIGHLIGHTS = 3
MAX_HIGHLIGHTS = 6
MAX_HIGHLIGHT_CHARS = 120
MAX_NOTE_CHARS = 200
VERSION_PATTERN = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"
# CHANGELOG 仅保留最近 3 个正式版本，避免长期迭代导致单文件膨胀；更早版本以 GitHub Releases 与 Git 历史为准。
MAX_CHANGELOG_RELEASES = 3


def version_number(value):
    if not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError("版本号须为无前导零的 X.Y.Z")
    return tuple(map(int, value.split(".")))


def validate_items(items, label, maximum, minimum=1, limit=None):
    if len(items) < minimum or (limit is not None and len(items) > limit):
        quantity = f"{minimum}–{limit} 条" if limit is not None else f"至少 {minimum} 条"
        raise ValueError(f"{label}须包含{quantity}")
    if any(not item or len(item) > maximum or "\r" in item or "\n" in item for item in items):
        raise ValueError(f"{label}须各占一行，每条 1–{maximum} 字")
    if len(items) != len(set(items)):
        raise ValueError(f"{label}包含重复记录")


def release_changes(version):
    path = ROOT / "CHANGELOG.md"
    content = path.read_text(encoding="utf-8") if path.exists() else ""
    sections = list(re.finditer(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})$", content, re.M))
    matches = [match for match in sections if match[1] == version]
    if len(matches) != 1:
        raise ValueError(f"CHANGELOG.md 必须包含唯一的 {version} 版本记录")
    match = matches[0]
    datetime.date.fromisoformat(match[2])
    following = re.search(r"^## ", content[match.end():], re.M)
    end = match.end() + following.start() if following else len(content)
    body = content[match.end():end].strip()
    if not re.search(r"^- \S.*", body, re.M):
        raise ValueError(f"CHANGELOG.md 中 {version} 缺少具体更新内容")
    return content[match.start():end].strip()


def _unreleased_block(content):
    """返回 '未发布' 段范围与条目；该段在发布时并入新版本，避免留下重复记录。"""
    heading = re.search(r"^## 未发布(?: - \d{4}-\d{2}-\d{2})?\s*$", content, re.M)
    if heading is None:
        return None
    following = re.search(r"^## ", content[heading.end():], re.M)
    end = heading.end() + following.start() if following else len(content)
    body = content[heading.end():end]
    bullets = [line[2:].strip() for line in body.splitlines() if line.startswith("- ")]
    return heading.start(), end, bullets


def release_entries(version):
    section = release_changes(version)
    blocks = section.split("\n", 1)[1].strip().split("\n\n")
    if len(blocks) < 3 or blocks[0] != "### 发布要点":
        raise ValueError("CHANGELOG.md 缺少发布要点或逐条变更")

    def bullets(lines):
        if any(not line.startswith("- ") for line in lines):
            raise ValueError("CHANGELOG.md 的发布要点和逐条变更须逐行使用列表")
        return [line[2:].strip() for line in lines]

    highlights = bullets(blocks[1].splitlines())
    notes = bullets([line for block in blocks[2:] for line in block.splitlines() if line.strip()])
    validate_items(highlights, "发布要点", MAX_HIGHLIGHT_CHARS, MIN_HIGHLIGHTS, MAX_HIGHLIGHTS)
    validate_items(notes, "逐条变更", MAX_NOTE_CHARS)
    if set(highlights) & set(notes):
        raise ValueError("发布要点与逐条变更包含相同记录")
    return highlights


def release_highlights(version):
    return release_entries(version)


def release_notes(version):
    """发布要点与通用安装说明。"""
    body = "## 更新要点\n\n" + "\n".join(f"- {item}" for item in release_highlights(version))
    install = (ROOT / "packaging/macos/release_notes.md").read_text(encoding="utf-8").strip()
    return body + "\n\n" + install + "\n"


def update_changelog(version, notes, date=None, highlights=()):
    notes = [note.strip(" \t") for note in notes]
    highlights = [item.strip(" \t") for item in highlights]
    validate_items(notes, "逐条变更", MAX_NOTE_CHARS)
    validate_items(highlights, "发布要点", MAX_HIGHLIGHT_CHARS, MIN_HIGHLIGHTS, MAX_HIGHLIGHTS)
    date = date or datetime.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    datetime.date.fromisoformat(date)
    path = ROOT / "CHANGELOG.md"
    content = path.read_text(encoding="utf-8") if path.exists() else "# 更新日志\n\n"
    if re.search(rf"^## \[{re.escape(version)}\]", content, re.M):
        raise ValueError(f"{version} 已有更新日志，请编辑已有记录或递增版本")
    recorded = re.findall(r"^## \[([0-9.]+)\]", content, re.M)
    if any(version_number(version) <= version_number(other) for other in recorded):
        raise ValueError("新版本须高于 CHANGELOG.md 中的版本")
    pending = _unreleased_block(content)
    if pending is not None:
        start, end, bullets = pending
        if bullets:
            validate_items(bullets, "未发布变更", MAX_NOTE_CHARS)
        notes.extend(item for item in bullets if item not in notes)
        content = content[:start] + content[end:].lstrip("\n")
    section = f"## [{version}] - {date}\n\n"
    if set(highlights) & set(notes):
        raise ValueError("发布要点与逐条变更包含相同记录")
    section += "### 发布要点\n\n" + "\n".join(f"- {item}" for item in highlights) + "\n\n"
    section += "\n".join(f"- {note}" for note in notes) + "\n\n"
    first = re.search(r"^## ", content, re.M)
    position = first.start() if first else len(content.rstrip()) + 2
    content = content[:position].rstrip() + "\n\n" + section + content[position:]
    content = _trim_release_history(content, MAX_CHANGELOG_RELEASES)
    return path, content.rstrip() + "\n"


def _trim_release_history(content, keep=MAX_CHANGELOG_RELEASES):
    """仅保留最新 keep 个正式版本段，移除更早版本记录。"""
    releases = list(re.finditer(r"^## \[\d+\.\d+\.\d+\] - \d{4}-\d{2}-\d{2}$", content, re.M))
    if len(releases) <= keep:
        return content
    return content[:releases[keep].start()].rstrip() + "\n"


def check_repository(repository):
    sys.path.insert(0, str(ROOT / "desktop/python"))
    from github_update import REPOSITORY
    if repository != REPOSITORY:
        raise ValueError(f"GitHub 仓库 {repository} 与客户端更新源 {REPOSITORY} 不一致")


def check(tag=None):
    version = json.loads((ROOT / APP_CONFIG).read_text(encoding="utf-8"))["version"]
    version_number(version)
    if tag and tag != "v" + version:
        raise ValueError(f"标签必须为 v{version}")
    return "v" + version


def set_version(version, notes=(), date=None, highlights=()):
    if version_number(version) <= version_number(check().removeprefix("v")):
        raise ValueError("新版本须高于当前源码版本")
    changelog_path, changelog_content = update_changelog(version, notes, date, highlights)
    path = ROOT / APP_CONFIG
    config = json.loads(path.read_text(encoding="utf-8"))
    config["version"] = version
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    changelog_path.write_text(changelog_content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "set"])
    parser.add_argument("version", nargs="?")
    parser.add_argument("--tag")
    parser.add_argument("--repository")
    parser.add_argument("--notes", action="append", default=[])
    parser.add_argument(
        "--highlight", action="append", default=[],
        help="GitHub Release 展示的要点，3–6 条、每条 120 字内")
    parser.add_argument("--date", help="更新日志日期 YYYY-MM-DD，默认上海日期")
    parser.add_argument("--require-notes", action="store_true")
    parser.add_argument("--release-notes", type=Path, help="导出当前版本更新内容及安装说明")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    if args.repository is not None:
        check_repository(args.repository)
    if args.action == "set":
        set_version(args.version or "", args.notes, args.date, args.highlight)
    tag = check(args.tag)
    version = tag.removeprefix("v")
    if args.release_notes:
        args.release_notes.write_text(release_notes(version), encoding="utf-8")
    else:
        release_entries(version)
    if args.github_output:
        with args.github_output.open("a") as stream:
            stream.write(f"tag={tag}\n")
    print(tag)
