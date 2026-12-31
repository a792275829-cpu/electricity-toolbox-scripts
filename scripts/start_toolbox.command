#!/bin/zsh
set -euo pipefail
root_dir=${0:A:h:h}
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=14.0
unset TOOLBOX_APP_BUNDLE TOOLBOX_UPDATE_HEALTH_FILE
development="$HOME/Library/Application Support/com.electricity.toolbox/development/data"
app_home="$development/gpui"
# Keep using the source data created before the directory name changed.
if [[ ! -e "$app_home" && -d "$development/webview-ui/data" ]]; then
  app_home="$development/webview-ui"
fi
manifest="$root_dir/desktop/gpui-pilot/Cargo.toml"
target="$root_dir/logs/gpui-comparison/gpui-target"
case "${1:-}" in
  "") ;;
  --build-only) ;;
  *)
    print -u2 -r -- '用法：scripts/start_toolbox.command [--build-only]'
    exit 2
    ;;
esac
if [[ "${TOOLBOX_SMOKE:-}" == 1 ]]; then
  print -r -- "GPUI_PROJECT=$manifest"
  print -r -- "GPUI_WORKSPACE=$root_dir"
  print -r -- "GPUI_DATA_ROOT=$app_home/data"
  print -r -- "PYTHON_SERVICE=$root_dir/desktop/python/service_bridge.py"
  exit 0
fi
if [[ "$(uname -m)" != arm64 || "${$(sw_vers -productVersion)%%.*}" -lt 14 ]]; then
  print -u2 -r -- '电力工具箱要求 macOS 14 或以上的 Apple 芯片 Mac。'
  exit 1
fi
if ! command -v cargo >/dev/null; then
  print -u2 -r -- '缺少 Rust/Cargo。请先安装 Rust 工具链。'
  exit 1
fi
if [[ ! -x "$root_dir/.venv/bin/python" ]]; then
  "$root_dir/setup_macos.command"
fi
export RUSTC_WRAPPER="$root_dir/desktop/gpui-pilot/rustc-gpui.sh"
cargo build --release --locked --manifest-path "$manifest" --target-dir "$target"
if [[ "${1:-}" == --build-only ]]; then
  exit 0
fi
exec "$target/release/toolbox-gpui-pilot" --workspace "$root_dir" "$app_home"
