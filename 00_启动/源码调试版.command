#!/bin/zsh
set -euo pipefail
launcher_dir=${0:A:h}
exec "$launcher_dir/电力工具箱.command" "$@"
