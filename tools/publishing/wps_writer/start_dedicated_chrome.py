"""Developer CLI for the dedicated WPS Chrome session."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / "toolbox_shared/storage.py").is_file())))
from toolbox_shared.wps_browser import ensure_wps_dedicated_chrome


def main() -> None:
    parser = argparse.ArgumentParser(description="启动或连接 WPS 专用 Chrome")
    parser.add_argument("--cdp-url", default="http://127.0.0.1:9222", help="专用 Chrome 的本地 CDP 地址")
    args = parser.parse_args()
    result = ensure_wps_dedicated_chrome(args.cdp_url, print)
    status = "已启动" if result.get("started") else "已连接"
    print(f"WPS 专用浏览器已就绪（{status}）。")


if __name__ == "__main__":
    main()
