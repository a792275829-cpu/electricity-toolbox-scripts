---
name: macos-release
description: macOS 安装包打包、体积裁剪与性能对比、版本同步（packaging/macos/version.py）、增量补丁验证、更新日志与发布回滚流程。执行打包或发布前加载。
---

# macOS 构建与发布指引

- 执行打包、安装包体积裁剪与测量、版本同步（`packaging/macos/version.py`）、更新日志维护、增量补丁验证或发布回滚前，必须先完整阅读 [docs/release.md](../../../docs/release.md)。
- 临时构建副本、对比用 `.app` 与大体积中间产物放 `/tmp`，不得放进 `logs/`。
- 安装包性能对比使用 `tooling/benchmark_installer.py`；工作区构建产物清理统一走 `.venv/bin/python tooling/clean_workspace.py`（默认干跑，确认加 `--apply`）。
- 仓库 `CHANGELOG.md` 仅保留最新 3 个正式版本（由 `tooling/tests/test_maintenance_next.py` 校验）。
