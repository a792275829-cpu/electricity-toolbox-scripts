#!/bin/zsh
set -euo pipefail
root_dir=${0:A:h:h}
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=14.0
if [[ "$(uname -m)" != arm64 || "${$(sw_vers -productVersion)%%.*}" -lt 14 ]]; then
  print -u2 -r -- 'GPUI 原型要求 macOS 14 或以上的 Apple 芯片 Mac。'
  exit 1
fi
if [[ ! -x "$root_dir/.venv/bin/python" ]]; then
  print -u2 -r -- '缺少 .venv，请先运行 setup_macos.command。'
  exit 1
fi

run_dir="$root_dir/logs/gpui-comparison"
target="$run_dir/gpui-target"
mkdir -p "$run_dir/gpui-data"
export RUSTC_WRAPPER="$root_dir/desktop/gpui-pilot/rustc-gpui.sh"
cargo build --release --locked --manifest-path "$root_dir/desktop/gpui-pilot/Cargo.toml" --target-dir "$target"
if [[ "${1:-}" == --build-only ]]; then
  exit 0
fi
PYTHONPATH="$root_dir" "$root_dir/.venv/bin/python" -B "$root_dir/desktop/tests/python/market_report_pilot.py" \
  "$run_dir/gpui-data" "$run_dir/gpui-workbooks"
exec "$target/release/toolbox-gpui-pilot" "$root_dir" "$run_dir/gpui-data"
