#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit
from urllib.request import getproxies

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


SCRIPT_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = SCRIPT_DIR.parent
if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))
from toolbox_shared.task_cancellation import cancellation_checkpoint
from toolbox_shared.auth_lock import AuthFileLock
from toolbox_shared.credentials import mark_browser_session, prepare_browser_session, read_login_config, write_private_json
from toolbox_shared import qingneng_login
from toolbox_shared.browser_runtime import chromium_launch_options
from toolbox_shared.auth_loader import wait_for_login
from toolbox_shared.dates import normalize_date_input
import upload_files as _upload_files
from upload_files import (UPLOAD_TYPES, UploadFile, classify_file, daily_report_name,
                          extract_date_from_name, probe_standard_province_templates,
                          validate_date)
from toolbox_shared.province_excel import (
    number_or_none,
    format_formula_number,
    replace_capacity_in_formula,
    evaluate_simple_excel_formula,
    write_formula_result_as_value,
    write_province_workbook,
)

LOGIN_SOURCE_DIR = WORKSPACE_DIR / "上网电量抓取"

from page_navigation import (
    BASE_URL,
    DAY_REPORT_TENANT_NAMES,
    DAY_REPORT_URL,
    DEFAULT_DAILY_REPORT_TEMPLATE,
    DEFAULT_DAILY_REPORT_TEMPLATE_ID,
    HUANENG_GROUP_URL,
    REPORT_API_TIMEOUT_MS,
    REPORT_URL,
    USERCENTER_URL,
    body_text,
    click_button_by_text,
    create_daily_report,
    current_date_inputs,
    daily_report_exists,
    dump_page_diagnostics,
    enter_huaneng_marketing_platform,
    find_daily_report_template_id,
    find_report_page,
    json_or_text,
    load_day_report_application_tenants,
    open_day_report_page,
    open_report_page,
    page_needs_manual_navigation,
    parse_json_response,
    select_day_report_tenant,
    select_form_option_by_label,
    set_form_input_by_label,
    set_report_date,
    switch_to_day_report_tenant,
)
import page_navigation
import page_navigation as _pages
import upload_flow
import upload_flow as _flow
from upload_flow import (
    dump_upload_diagnostics,
    fetch_capacity_average,
    fetch_startup_max,
    file_payload,
    get_daily_status,
    import_daily_file,
    mark_upload_target,
    parse_api_payload,
    province_output_path,
    update_province_excel_for_upload,
    upload_one_file,
)

LOGIN_URL = f"{BASE_URL}/usercenter/#/login"
DEFAULT_PROVINCE_ID = "44"
DEFAULT_PROVINCE_NAME = "广东省"
DEFAULT_PUBLIC_PROVINCE_AREA_ID = "044"

from toolbox_shared.storage import data_path

PROFILE_DIR = data_path(SCRIPT_DIR / ".browser-profile")
AUTH_STATE_PATH = data_path(SCRIPT_DIR / "auth_state.json")
AUTH_LOCK_PATH = Path(str(AUTH_STATE_PATH) + ".lock")
CONFIG_PATH = data_path(SCRIPT_DIR / "config.json")
FALLBACK_CONFIG_PATH = data_path(LOGIN_SOURCE_DIR / "config.json")
BUILTIN_PROVINCE_TEMPLATE = SCRIPT_DIR / "templates" / "省内数据模板.xlsx"

@dataclass
class Config:
    username: str = ""
    password: str = ""
    headless: bool = False


LOG_SINK: Callable[[str], None] | None = None


def log(message: str) -> None:
    if LOG_SINK is not None:
        LOG_SINK(message)
    else:
        print(message, flush=True)


def short_error(exc: BaseException) -> str:
    return str(exc).split("Call log:")[0].strip()


def current_log_sink():
    return LOG_SINK


def set_log_sink(sink) -> None:
    global LOG_SINK
    LOG_SINK = sink


# Trampolines keep the entry's globals (LOG_SINK, test patches) authoritative.
_pages.log = lambda message: log(message)
_pages.short_error = lambda exc: short_error(exc)
_pages.DIAGNOSTICS_DIR = data_path(SCRIPT_DIR)
_flow.log = lambda message: log(message)
_flow.BUILTIN_PROVINCE_TEMPLATE = BUILTIN_PROVINCE_TEMPLATE
_flow.DIAGNOSTICS_DIR = data_path(SCRIPT_DIR)


def process_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def parse_lock_timestamp(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class AuthStateLock(AuthFileLock):
    def __init__(self, timeout_seconds: int = 15 * 60) -> None:
        super().__init__(AUTH_LOCK_PATH, timeout_seconds=timeout_seconds, log=log,
                         script="upload_daily_report")


def load_config() -> Config:
    raw = read_login_config(CONFIG_PATH, FALLBACK_CONFIG_PATH)
    return Config(
        username=str(raw.get("username", "") or ""),
        password=str(raw.get("password", "") or ""),
        headless=False,
    )







def find_province_template(folder: Path, target_date: str) -> UploadFile:
    return _upload_files.find_province_template(
        folder, target_date, template=BUILTIN_PROVINCE_TEMPLATE, log=log)


def prepare_upload_files(paths: list[Path]) -> tuple[str, list[UploadFile]]:
    return _upload_files.prepare_upload_files(
        paths, template=BUILTIN_PROVINCE_TEMPLATE, log=log)






def load_saved_auth_state(context) -> None:
    if not AUTH_STATE_PATH.exists():
        return
    try:
        state = json.loads(AUTH_STATE_PATH.read_text(encoding="utf-8"))
        cookies = state.get("cookies") or []
        if cookies:
            context.add_cookies(cookies)
    except Exception as exc:
        log(f"读取 auth_state.json 失败，将忽略：{exc}")


def save_auth_state(context) -> None:
    write_private_json(AUTH_STATE_PATH, context.storage_state())
    mark_browser_session(context, AUTH_STATE_PATH)


def close_upload_context(context) -> None:
    """Close task pages explicitly and keep slow browser shutdown visible."""
    original_error = sys.exc_info()[1]
    log("正在关闭集团上传浏览器...")
    reminder = threading.Timer(
        15,
        lambda: log("仍在等待集团上传浏览器退出；请勿因等待而重复提交数据。"),
    )
    reminder.daemon = True
    reminder.start()
    try:
        # Stop the report application's background activity before closing the
        # persistent context. Do not run website beforeunload confirmation UI.
        for page in list(context.pages):
            try:
                page.close(run_before_unload=False)
            except PlaywrightError as exc:
                log(f"关闭上传页面失败，继续关闭浏览器：{short_error(exc)}")
        context.close()
    except Exception as exc:
        if original_error is None:
            raise
        log(f"关闭上传浏览器失败，将保留原始错误：{short_error(exc)}")
    else:
        log("集团上传浏览器已关闭。")
    finally:
        reminder.cancel()


def playwright_proxy() -> dict[str, str] | None:
    server = None
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
        server = os.environ.get(name)
        if server:
            break
    if not server:
        # Finder-launched jobs may only have the macOS system proxy.
        proxies = getproxies()
        server = proxies.get("https") or proxies.get("http")
    if not server:
        return None
    # Keep the proxy exception consistent in Chromium and context.request.
    return {"server": server, "bypass": urlsplit(BASE_URL).hostname or ""}


def launch_context(playwright, *, headless: bool):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    launch_options = {
        "headless": headless,
        "accept_downloads": True,
    }
    proxy = playwright_proxy()
    if proxy is not None:
        launch_options["proxy"] = proxy
    try:
        context = playwright.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            **chromium_launch_options(prefer_system=True),
            **launch_options,
        )
    except PlaywrightError:
        context = playwright.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            **chromium_launch_options(),
            **launch_options,
        )
    context._qingneng_headless = headless
    if not prepare_browser_session(context, AUTH_STATE_PATH):
        load_saved_auth_state(context)
    from toolbox_shared.auth_requests import AuthenticatedContext
    return AuthenticatedContext(context, sys.modules[__name__])


def is_logged_in(context) -> bool:
    return qingneng_login.check_session(context.request, base_url=BASE_URL)


def rsa_encrypt_password(public_key_b64: str, password: str) -> str:
    return qingneng_login.rsa_encrypt_password(public_key_b64, password)


def try_api_login(context, username: str, password: str) -> bool:
    return qingneng_login.api_login(sys.modules[__name__], context, username, password, app_url=USERCENTER_URL)


def try_ui_login(context, username: str, password: str) -> bool:
    return qingneng_login.ui_login(sys.modules[__name__], context, username, password)


def try_auto_login(context, username: str, password: str) -> bool:
    return qingneng_login.auto_login(sys.modules[__name__], context, username, password)


def ensure_login(context, config: Config) -> None:
    context._qingneng_credentials = (config.username, config.password)
    if getattr(context, "_qingneng_account_changed", False) is not True and is_logged_in(context):
        return
    if not config.username or not config.password:
        raise RuntimeError("未检测到有效登录态，请在任务中心下方填写清能网站账号密码。")
    log("正在使用已配置的清能网站账号密码自动登录...")
    if not try_auto_login(context, config.username, config.password):
        raise RuntimeError("自动登录失败，请在清能网站账号区检查账号密码后重新运行任务。")
    log("自动登录成功。")


def interactive_login(context, config: Config) -> None:
    if getattr(context, "_qingneng_account_changed", False) is True or not is_logged_in(context):
        if config.username and config.password and try_auto_login(context, config.username, config.password):
            log("自动登录成功。")
        else:
            page = context.new_page()
            page.goto(LOGIN_URL, wait_until="domcontentloaded")
            log("请在打开的浏览器里完成登录；工具会自动检测并保存登录态（最长等待5分钟）。")
            try:
                wait_for_login(lambda: is_logged_in(context))
            finally:
                page.close()

    save_auth_state(context)
    log("日报系统登录态已保存。")


































def smoke_daily_report_page(*, headless: bool = True) -> None:
    config = load_config()
    config.headless = headless
    with AuthStateLock():
        with sync_playwright() as playwright:
            context = launch_context(playwright, headless=config.headless)
            try:
                ensure_login(context, config)
                page = open_day_report_page(context, allow_manual=not headless)
                try:
                    count = page.get_by_text("新建报表", exact=True).count()
                except PlaywrightError:
                    count = 0
                if count <= 0:
                    diagnostics = dump_page_diagnostics(page, "daily_report_smoke_failed")
                    raise RuntimeError(f"已打开页面但没有找到“新建报表”入口。诊断已保存：{diagnostics}")
                save_auth_state(context)
                log("日报管理页面自检通过：已找到“新建报表”。")
            finally:
                context.close()




























def should_import(name: str, status: dict | None, *, force: bool = False) -> bool:
    uploaded = bool(status and status.get("dataStatus") == 1)
    if uploaded and not force:
        update_time = status.get("updateTime") or "未知时间"
        log(f"{name} 已上传，跳过。更新时间：{update_time}")
        return False
    if uploaded:
        if not status.get("updateTime"):
            raise RuntimeError(f"{name} 已上传，但网站未返回原更新时间，无法核对重传结果。")
        log(f"{name} 已上传，按 --force 要求重新导入。")
    else:
        log(f"{name} 未上传，开始导入。")
    return True


def verify_import_receipt(name: str, payload: dict) -> None:
    errors = payload.get("data") or []
    if errors:
        raise RuntimeError(f"{name} 导入返回校验信息：{json.dumps(errors, ensure_ascii=False)[:1000]}")


def verify_import_status(name: str, before: dict | None, after: dict | None) -> None:
    if after is None or after.get("dataStatus") != 1:
        raise RuntimeError(f"{name} 已提交，但未确认上传状态；请先核对网站，勿直接重传。")
    if before and before.get("dataStatus") == 1:
        previous = before.get("updateTime")
        current = after.get("updateTime")
        if not previous or not current or str(current) <= str(previous):
            raise RuntimeError(f"{name} 已提交，但回读未确认本次重传的更新时间；请先核对网站。")
    log(f"{name} 导入成功，日期、类型、省份和上传状态已核对。")


def run_api_upload(
    paths: list[Path],
    *,
    force: bool = False,
    province_id: str = DEFAULT_PROVINCE_ID,
    create_report: bool = True,
) -> None:
    cancellation_checkpoint()
    target_date, uploads = prepare_upload_files(paths)
    log(f"本次上传日期：{target_date}")
    log(f"目标省份：{DEFAULT_PROVINCE_NAME}（provinceId={province_id}）")

    config = load_config()
    config.headless = True

    with AuthStateLock():
        with sync_playwright() as playwright:
            context = launch_context(playwright, headless=config.headless)
            try:
                login_refreshed = False

                def read_with_login_retry(read, label):
                    nonlocal login_refreshed
                    try:
                        try:
                            return read()
                        except qingneng_login.LoginError as exc:
                            if login_refreshed or exc.kind not in {"credentials", "session"}:
                                raise
                            log(f"{label}需要登录，正在刷新登录态后重试...")
                            ensure_login(context, config)
                            login_refreshed = True
                            return read()
                    except PlaywrightError as exc:
                        # Playwright's request call log can include session headers.
                        detail = str(exc).partition("\n")[0]
                        raise ConnectionError(f"{label}网络连接失败：{detail}") from None

                try:
                    uploads = read_with_login_retry(
                        lambda: update_province_excel_for_upload(context, target_date, uploads),
                        "读取省内数据",
                    )
                except PermissionError as exc:
                    raise PermissionError(
                        "macOS 拒绝访问所选 Excel。请在工具箱中重新选择该文件；"
                        "如仍失败，请在“系统设置 > 隐私与安全性 > 文件和文件夹”中"
                        "允许电力工具箱访问桌面。"
                    ) from exc
                for item in uploads:
                    log(f"- {UPLOAD_TYPES[item.kind]['name']}：{item.path}")

                for upload in uploads:
                    cancellation_checkpoint()
                    spec = UPLOAD_TYPES[upload.kind]
                    data_type = str(spec["data_type"])
                    status = read_with_login_retry(
                        lambda: get_daily_status(context, target_date, data_type, province_id),
                        "查询日报状态",
                    )
                    if not should_import(spec["name"], status, force=force):
                        continue

                    cancellation_checkpoint()
                    payload = import_daily_file(context, upload, target_date, province_id)
                    verify_import_receipt(spec["name"], payload)
                    updated = get_daily_status(context, target_date, data_type, province_id)
                    verify_import_status(spec["name"], status, updated)
                if create_report:
                    cancellation_checkpoint()
                    create_daily_report(context, target_date, headless=config.headless)
                log("数据上传和日报步骤已完成，正在收尾...")
                save_auth_state(context)
            finally:
                close_upload_context(context)
        log("集团上传浏览器驱动已退出。")

    log("集团上传登录态锁已释放。")
    log("\n处理完成。")


def run_browser_upload(paths: list[Path], *, headless: bool, create_report: bool = True) -> None:
    target_date, uploads = prepare_upload_files(paths)
    log(f"本次上传日期：{target_date}")

    config = load_config()
    config.headless = headless

    with AuthStateLock():
        with sync_playwright() as playwright:
            context = launch_context(playwright, headless=config.headless)
            try:
                ensure_login(context, config)
                uploads = update_province_excel_for_upload(context, target_date, uploads)
                for item in uploads:
                    log(f"- {UPLOAD_TYPES[item.kind]['name']}：{item.path}")
                page = open_report_page(context, allow_manual=not headless)
                set_report_date(page, target_date)
                for upload in uploads:
                    cancellation_checkpoint()
                    spec = UPLOAD_TYPES[upload.kind]
                    data_type = str(spec["data_type"])
                    status = get_daily_status(context, target_date, data_type, DEFAULT_PROVINCE_ID)
                    if not should_import(spec["name"], status):
                        continue
                    verify_import_receipt(spec["name"], upload_one_file(page, upload))
                    updated = get_daily_status(context, target_date, data_type, DEFAULT_PROVINCE_ID)
                    verify_import_status(spec["name"], status, updated)
                if create_report:
                    create_daily_report(context, target_date, headless=headless)
                save_auth_state(context)
                log("\n两个文件上传状态已核对。")
                if not headless:
                    log("浏览器窗口会保持打开；确认无误后可手动关闭。")
                    input("按 Enter 结束脚本...")
            finally:
                context.close()




def main() -> int:
    parser = argparse.ArgumentParser(description="上传集团日报省内数据和能销数据")
    parser.add_argument("files", nargs="*", help="能销 Excel 文件路径（省内数据使用内置模板自动生成）。")
    parser.add_argument("--login", action="store_true", help="登录并保存会话")
    parser.add_argument("--headless", action="store_true", help="无界面运行")
    parser.add_argument("--browser", action="store_true", help="使用浏览器页面上传模式")
    parser.add_argument("--force", action="store_true", help="接口模式下即使当天已上传也重新导入")
    parser.add_argument("--skip-report", action="store_true", help="只上传数据，不自动新建集团日报")
    parser.add_argument("--smoke-report", action="store_true", help="只测试能否进入日报管理页面，不上传也不新建报表")
    parser.add_argument("--cli", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    config = load_config()
    try:
        if args.login:
            with AuthStateLock():
                with sync_playwright() as playwright:
                    context = launch_context(playwright, headless=False)
                    try:
                        interactive_login(context, config)
                    finally:
                        context.close()
            return 0

        if args.smoke_report:
            smoke_daily_report_page(headless=args.headless)
            return 0

        if not args.files:
            parser.error("请提供能销 Excel 文件路径")
        paths = [Path(item) for item in args.files]
        if args.browser:
            run_browser_upload(paths, headless=args.headless, create_report=not args.skip_report)
        else:
            run_api_upload(paths, force=args.force, create_report=not args.skip_report)
        return 0
    except KeyboardInterrupt:
        print("\n已取消。")
        return 130
    except Exception as exc:
        from toolbox_shared.cli_login import emit_login_error
        emit_login_error(exc)
        print(f"\n失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
