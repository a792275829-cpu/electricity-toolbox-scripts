"""Build a self-contained resource payload on the native release runner."""

from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "desktop_build_support", Path(__file__).with_name("build_support.py")
)
build_support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_support)


def run(args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


from toolbox_shared.tool_layout import TOOL_SOURCE_DIRS

MODULE_DIRECTORIES = {"toolbox_shared", "toolbox", "tools"}
SOURCE_DIR_TO_TOOL_ID = {v: k for k, v in TOOL_SOURCE_DIRS.items()}

# Fixed runtime inputs, including templates used indirectly by renderers.
REQUIRED_RUNTIME_ASSETS = tuple(map(Path, (
    "tools/analysis/section_500kv/topology_500kv.md",
    "toolbox_shared/data/china_holidays.json",
    "tools/analysis/section_500kv/src/region_curves.js",
    "tools/analysis/section_500kv/src/region_curves.css",
    'tools/analysis/section_500kv/src/maintenance_view.js',
    'tools/analysis/section_500kv/src/maintenance_view.css',
    "tools/analysis/section_500kv/data/500kv_node_positions.json",
    "tools/analysis/section_500kv/data/500kv_node_position_candidates.json",
    "tools/analysis/section_500kv/wiring_diagram.png",
    "tools/analysis/section_500kv/tools/anchor_calibrator/index.html",
    "tools/analysis/section_500kv/tools/anchor_calibrator/app.js",
    "tools/analysis/section_500kv/tools/anchor_calibrator/styles.css",
    "tools/collection/wind_forecast/fonts/NotoSerifSC.ttf",
    "tools/reporting/morning_report/templates/每日生产经营情况汇报（自动）.docx",
    "tools/reporting/morning_report/scripts/load_compare_subject_map.json",
    "tools/publishing/wps_writer/wps_excel_to_kdocs_config.defaults.json",
    "tools/publishing/group_upload/templates/省内数据模板.xlsx",
    "tools/collection/daily_pdf_parser/gd_pdf_tool/recognize_image_labels.js",
    "tools/reporting/market_report/gd_power_report/templates/legacy_print_report.css",
    "tools/reporting/market_report/gd_power_report/templates/legacy_concise_report.css",
    "tools/reporting/market_report/gd_power_report/templates/legacy_print_report.html.j2",
    "tools/reporting/market_report/gd_power_report/templates/legacy_concise_report.html.j2",
    "tools/reporting/market_report/gd_power_report/templates/report_logo.html.j2",
    "tools/reporting/market_report/gd_power_report/templates/metric_card_layout.js.j2",
    "desktop/assets/app-icon-256.png",
    "tools/analysis/power_adjust/fetch_power_adjust.py",
    "tools/analysis/power_adjust/export_templates.py",
)))
FORECAST_SEED = Path("guangdong-price/outputs/广东电价数据总表.xlsx")


def validate_runtime_assets(source: Path) -> None:
    for relative in REQUIRED_RUNTIME_ASSETS:
        path = source / relative
        if not path.is_file() or not path.stat().st_size or (
            path.suffix == ".md" and not path.read_text(encoding="utf-8").strip()
        ):
            raise FileNotFoundError(f"打包缺少必需功能资源或文件为空：{relative}")


def prepare_forecast_seed(defaults: Path, workbook: Path | None = None) -> Path | None:
    """Ship a byte-preserving initial workbook when one is available.

    The seed is optional: without it the app builds the master workbook from the
    grid API on first run (``update_gdfire_data.update_master_workbook``).
    Explicitly requested workbooks must exist and stay valid.
    """
    from migrate_forecast_data import resolve_paths
    from openpyxl import load_workbook

    explicit = workbook is not None
    if workbook is None:
        configured = os.environ.get("FORECAST_MASTER_WORKBOOK")
        url = os.environ.get("FORECAST_MASTER_URL")
        if configured:
            workbook = Path(configured).expanduser()
            explicit = True
        elif url:
            expected = os.environ.get("FORECAST_MASTER_SHA256", "")
            if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
                raise ValueError("下载预测总表必须设置有效的 FORECAST_MASTER_SHA256")
            workbook = build_support.download(
                url, ROOT / "dist/macos-build/forecast" / expected / "master.xlsx", expected,
            )
            explicit = True
        else:
            try:
                workbook = resolve_paths()["masterWorkbook"]
            except Exception:
                workbook = None
    if workbook is None or not Path(workbook).is_file():
        if explicit:
            raise FileNotFoundError(
                f"指定的预测总数据表不存在：{workbook}；"
                "或去掉 --forecast-workbook 让首次运行自动生成"
            )
        return None
    workbook = Path(workbook)
    book = load_workbook(workbook, read_only=True, data_only=True)
    try:
        sheet = book["整合数据"] if "整合数据" in book.sheetnames else book.worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        headers = next(rows, ())
        if not {"日期", "时刻", "全省日前平均电价"}.issubset(headers) or next(rows, None) is None:
            raise ValueError("预测总表缺少必要字段或数据行")
    finally:
        book.close()
    target = defaults / FORECAST_SEED
    from forecast_seed import build as build_seed
    stats = build_seed(workbook, target)
    print(
        f"预测种子表：近 {stats['months']} 个月 {stats['rows']} 行 × {stats['columns']} 列"
        f"（{stats['first_date']} → {stats['last_date']}），"
        f"{stats['source_bytes'] / 1048576:.1f} → {stats['target_bytes'] / 1048576:.1f} MiB",
        flush=True,
    )
    return target


def runtime_source(relative: Path) -> bool:
    if not build_support.exportable(relative):
        return False
    if relative.as_posix() in {"desktop/python/auto_install.py", "desktop/python/service_bridge.py", "desktop/python/task_worker.py", "desktop/python/github_update.py", "desktop/python/delta_update.py", "desktop/python/installer_image.py", "desktop/assets/app-icon-256.png"}:
        return True
    if len(relative.parts) == 1:
        return relative.name.startswith("toolbox_") and relative.suffix == ".py"
    return (relative.parts[0] in MODULE_DIRECTORIES
            and not {"tests", "docs", "scripts-dev"}.intersection(relative.parts)
            and not relative.name.startswith("test_")
            and relative.suffix.lower() != ".command")


def prepare_defaults(source: Path, defaults: Path) -> None:
    """Build first-install settings separately from mutable user configuration."""
    shutil.rmtree(defaults, ignore_errors=True)
    defaults.mkdir(parents=True)
    source_root = source.resolve()
    for example in sorted(source.rglob("config.example.json")):
        raw = json.loads(example.read_text(encoding="utf-8"))
        for key in ("username", "password"):
            if key in raw:
                raw[key] = ""
        example.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        parent_rel = example.relative_to(source_root).parent.as_posix()
        candidates = [
            (len(sdir), tid) for tid, sdir in SOURCE_DIR_TO_TOOL_ID.items()
            if parent_rel == sdir or parent_rel.startswith(sdir + "/")
        ]
        if not candidates:
            raise ValueError(f"config.example.json 不在已知工具目录内：{parent_rel}")
        tool_id = max(candidates)[1]
        path = defaults / tool_id / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    wps_source = source / "tools/publishing/wps_writer/wps_excel_to_kdocs_config.defaults.json"
    wps_target = defaults / "wps-writer/wps_excel_to_kdocs_config.json"
    wps_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(wps_source, wps_target)
    config = defaults / "private-batch-upload/upload.config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        json.dumps(
            {"baseUrl": "https://xhxt.chng.com.cn", "sourceDir": ".", "headless": True}
        ),
        encoding="utf-8",
    )


def prepare_price_xlsx(source: Path, target: str) -> Path:
    """Always build the helper from this checkout, never ship a stale binary."""
    binary = source / "tools/analysis/section_500kv/bin/toolbox-price-xlsx"
    run([sys.executable, ROOT / "native/price-xlsx/build.py", "--target", target,
         "--output", binary])
    if not binary.is_file() or not binary.stat().st_size:
        raise FileNotFoundError("500kV Rust Excel 后端构建未生成可执行文件")
    return binary


def ensure_browser_runtime(runtime: Path, *, native: bool) -> None:
    """Repair cached staging runtimes previously trimmed by the abandoned B policy."""
    from prune_runtime import missing_browsers
    if not missing_browsers(runtime):
        return
    if not native:
        raise ValueError("跨平台运行环境缺少 Chromium / headless shell，请提供完整的 --runtime-from")
    run([runtime / "python/bin/python3", "-m", "playwright", "install", "chromium"],
        env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(runtime / "ms-playwright")})
    if missing_browsers(runtime):
        raise RuntimeError("Playwright 安装后仍缺少 Chromium / headless shell")


def shrink_fallback_font(source: Path) -> None:
    """Subset the bundled CJK fallback font; keep it whole without fontTools."""
    from subset_font import shrink
    font = source / "tools/collection/wind_forecast/fonts/NotoSerifSC.ttf"
    try:
        stats = shrink(font, sorted((source / "tools/collection/wind_forecast").rglob("*.py")))
    except ImportError:
        print(
            "警告：未安装 fontTools，保留完整兜底字体，安装包多约 18 MiB；"
            "需要瘦身请执行 .venv/bin/pip install fonttools",
            flush=True,
        )
        return
    print(
        f"兜底字体子集化：{stats['characters']} 字，"
        f"{stats['before_bytes'] / 1048576:.1f} → {stats['after_bytes'] / 1048576:.1f} MiB",
        flush=True,
    )


def copy_reusable_runtime(source: Path, destination: Path) -> None:
    for name in ("python", "ms-playwright"):
        build_support.copy_tree_fast(source / name, destination / name)
    if (source / "node/bin/node").is_file():
        build_support.copy_tree_fast(source / "node", destination / "node")


def reuse_preinstalled_browsers(runtime: Path) -> bool:
    """Clone matching Playwright browser revisions from PLAYWRIGHT_BROWSERS_PATH when available."""
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not configured:
        return False
    source_root = Path(configured).expanduser()
    if not source_root.is_dir():
        return False
    registry = runtime / "python/lib/python3.11/site-packages/playwright/driver/package/browsers.json"
    if not registry.is_file():
        return False
    browsers = {b["name"]: b["revision"] for b in json.loads(registry.read_text())["browsers"]}
    target_root = runtime / "ms-playwright"
    target_root.mkdir(parents=True, exist_ok=True)
    mapping = (
        ("chromium", "chromium"),
        ("chromium-headless-shell", "chromium_headless_shell"),
        ("ffmpeg", "ffmpeg"),
    )
    copied = False
    for name, prefix in mapping:
        revision = browsers.get(name)
        if not revision:
            continue
        folder_name = f"{prefix}-{revision}"
        src = source_root / folder_name
        dst = target_root / folder_name
        if src.is_dir() and not dst.exists():
            build_support.copy_tree_fast(src, dst)
            copied = True
    from prune_runtime import missing_browsers
    return copied and not missing_browsers(runtime)


def prepare(target: str, runtime_from: Path | None = None, forecast_workbook: Path | None = None):
    native = (
        "aarch64-apple-darwin"
        if sys.platform == "darwin" and platform.machine() == "arm64"
        else None
    )
    if target != "aarch64-apple-darwin":
        raise ValueError("仅支持 Apple 芯片 Mac 构建目标")
    if target != native and not runtime_from:
        raise RuntimeError(
            "运行环境必须在对应原生系统上构建，或提供已验证的 --runtime-from"
        )
    payload = ROOT / "desktop/gpui-pilot/payload"
    cache = ROOT / "dist/macos-build"
    cache.mkdir(parents=True, exist_ok=True)
    source = payload / "app"
    if source.exists():
        shutil.rmtree(source)
    source.mkdir(parents=True)
    build_support.export_source(source, predicate=runtime_source)
    prepare_price_xlsx(source, target)
    validate_runtime_assets(source)
    shrink_fallback_font(source)
    defaults = payload / "defaults"
    prepare_defaults(source, defaults)
    if prepare_forecast_seed(defaults, forecast_workbook) is None:
        print(
            "未内置电价预测总表：首次运行时按模块配置的 initialDate 自动生成。",
            flush=True,
        )
    runtime = payload / "runtime"
    marker = runtime / "target.txt"
    if not marker.is_file() or marker.read_text() != target:
        if runtime.exists():
            shutil.rmtree(runtime)
        runtime.mkdir()
        if runtime_from:
            copy_reusable_runtime(runtime_from, runtime)
        else:
            uv = shutil.which("uv")
            if not uv:
                raise RuntimeError("构建机需要 uv")
            identity = "cpython-3.11.15-macos-aarch64-none"
            downloads = cache / "python-download"
            run(
                [
                    uv,
                    "python",
                    "install",
                    identity,
                    "--install-dir",
                    downloads,
                    "--no-bin",
                ]
            )
            build_support.copy_tree_fast(downloads / identity, runtime / "python")
            python = runtime / "python/bin/python3"
            run(
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    python,
                    "--system",
                    "--break-system-packages",
                    "--no-deps",
                    "--require-hashes",
                    "--only-binary",
                    ":all:",
                    "-r",
                    ROOT / "packaging/macos/requirements-macos.lock",
                ]
            )
            # Node is not staged separately: the Playwright wheel ships the
            # interpreter that both the JS tools and its own driver use.
            if not reuse_preinstalled_browsers(runtime):
                env = {
                    **os.environ,
                    "PLAYWRIGHT_BROWSERS_PATH": str(runtime / "ms-playwright"),
                }
                run([python, "-m", "playwright", "install", "chromium"], env=env)
        marker.write_text(target)
    ensure_browser_runtime(runtime, native=target == native)
    uploader = source / "tools/publishing/private_uploader"
    package = json.loads((uploader / "package.json").read_text())
    if package["dependencies"]["playwright"] != build_support.PLAYWRIGHT_VERSION:
        raise ValueError("上传器 package.json 必须锁定与 Python 相同的 Playwright 版本")
    npm = shutil.which("npm")
    run(
        [
            npm,
            "ci",
            "--ignore-scripts",
            "--omit=optional",
            "--no-audit",
            "--no-fund",
        ],
        cwd=uploader,
    )
    python = runtime / "python/bin/python3"
    registry = (
        runtime
        / "python"
        / "lib/python3.11/site-packages"
        / "playwright/driver/package/browsers.json"
    )
    if json.loads(registry.read_text()) != json.loads(
        (uploader / "node_modules/playwright-core/browsers.json").read_text()
    ):
        raise RuntimeError("Python / Node Playwright 浏览器版本不一致")
    bootstrap = payload / "bootstrap"
    shutil.rmtree(bootstrap, ignore_errors=True)
    bootstrap.mkdir(exist_ok=True)
    for name in ("prepare_workspace.py", "workspace_layout.py"):
        shutil.copy2(Path(__file__).with_name(name), bootstrap / name)
    shutil.copy2(ROOT / "toolbox_shared/tool_layout.py", bootstrap / "tool_layout.py")
    # Remove only the former generated layout when reusing a local staging folder.
    shutil.rmtree(payload / "workspace", ignore_errors=True)
    (payload / "prepare_workspace.py").unlink(missing_ok=True)
    for path in list(payload.rglob("__pycache__")):
        shutil.rmtree(path)
    version = json.loads((ROOT / "packaging/macos/app.json").read_text())["version"]
    files = {
        p.relative_to(source).as_posix(): build_support.sha256(p)
        for p in sorted(source.rglob("*"))
        if p.is_file()
    }
    default_hashes = {
        p.relative_to(defaults).as_posix(): build_support.sha256(p)
        for p in sorted(defaults.rglob("*")) if p.is_file()
    }
    build = hashlib.sha256(json.dumps(
        {"files": files, "default_hashes": default_hashes}, sort_keys=True,
    ).encode()).hexdigest()
    manifest = {
        "layout": 3,
        "version": version,
        "target": target,
        "build": build,
        "files": files,
        "defaults": list(default_hashes),
        "default_hashes": default_hashes,
    }
    (payload / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    from prune_runtime import prune
    pruning = prune(runtime)
    (payload / "runtime-pruning.json").write_text(
        json.dumps(pruning, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    build_support.normalize_permissions(payload)
    if target == native:
        run(
            [
                python,
                "-B",
                "-c",
                'import openpyxl,playwright,pandas,sklearn,PIL,pdfplumber,pypdfium2,docx; print("Bundled Python dependencies OK")',
            ]
        )
        run([python, "-I", "-B", Path(__file__).with_name("validate_runtime.py"), payload],
            env={**os.environ, "TOOLBOX_PORTABLE": "1",
                 "PLAYWRIGHT_BROWSERS_PATH": str(runtime / "ms-playwright")})
    print(
        f"Payload ready: {payload} ({len(files)} managed files, {target})", flush=True
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--target",
        required=True,
        choices=["aarch64-apple-darwin"],
    )
    parser.add_argument("--runtime-from", type=Path)
    parser.add_argument("--forecast-workbook", type=Path, help="随包首次安装的预测总表（不写入 Git）")
    args = parser.parse_args()
    prepare(args.target, args.runtime_from, args.forecast_workbook)
