#!/bin/zsh
set -e
SCRIPT_DIR="${0:A:h}"
REPO_ROOT="${SCRIPT_DIR:h}"
MODULE_DIR="$REPO_ROOT/tools/analysis/section_500kv"
PYTHON="$REPO_ROOT/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  echo "未找到 Python 环境，请先运行 setup_macos.command"
  exit 1
fi
cd "$MODULE_DIR"
"$PYTHON" tools/layer_review_server.py
