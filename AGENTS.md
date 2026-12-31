# electricity-toolbox(mac) 工作约定

仅维护 macOS Apple 芯片版（GPUI 桌面端 + 独立 Python/Node 业务工具；已移除 Tk 界面与 Windows 适配，不再恢复）。

## 硬底线与工作流

- **直接实施**：修改、安装、配置、修复类请求默认直接实施；仅在业务口径、覆盖范围或破坏性操作有实质歧义时询问。
- **精确契约**：用户给出的中文字段名、日期口径、工作表名、单元格范围、文件路径和输出文件名不得擅自改写。
- **架构与环境**：核心服务包在 `toolbox/`（直接作为顶层包 import），17 个业务工具按域收在 `tools/{collection,analysis,reporting,publishing}/<snake_case>/`（唯一目录映射表在 `toolbox_shared/tool_layout.py`），公共逻辑只放 `toolbox_shared/`，根目录不放实现模块。源码目录与运行数据按 `tool_id` 解耦：配置、`auth_state.json`、`.browser-profile/`、输出统一放 `tool_data_dir(tool_id)`（即 `TOOLBOX_DATA_ROOT` 或仓库根 `data/<tool_id>/`，不入 Git），禁止再往源码目录写配置或登录态；所有目录与脚本路径用英文（业务模板文件名与程序生成的输出文件名保留中文契约），路径推算用 `tool_source_dir`/`tool_data_dir` 或 `toolbox_shared` 标记向上定位，禁止依赖易错的 `parents[N]` 层数。Python 环境以 `.venv` 为准；启动器统一在 `scripts/`（根目录保留 `setup_macos.command`/`package_macos.command`）。
- **Git 与清理**：修改前先跑 `git status --short` 保留用户已有改动；凭据、登录态、profile、生成物与缓存不得入 Git；源码更新并验证通过后默认提交并同步 `origin/main` 并回读远端确认一致。工作区清理统一走 `tooling/clean_workspace.py`，不手工删改 `.worktrees/`、`.archive/`、`.toolbox/`；大体积临时构建与 `.app` 副本放 `/tmp`，不放 `logs/`。
- **代码检索**：存在 `.codegraph/` 时先用 `codegraph explore "<问题或符号>"`，更新索引用 `codegraph sync .`。
- **长任务交接**：跨阶段或需切新会话时，将简短交接文件写入 `.state/handoff/<topic>.md`（仅记目标、已确认决策、精确文件路径与未决项），不放 `logs/`（避免触发 168 小时审查报告清理守卫）。

## 核心命令与验证

- 完整验证（与 CI 一致）：先 `.venv/bin/python native/price-xlsx/build.py`，再 `.venv/bin/python tooling/run_tests.py --native --report logs/tests.json`。
- 针对性单测：在仓库根目录跑 `PYTHONPATH=. .venv/bin/python -m unittest discover -s toolbox/tests -p 'test_xxx.py'`（各工具测试在对应工具目录的 `tests` 子目录），或用 `tooling/run_tests.py --suite <套件> --pattern 'test_*.py'`。
- 启动冒烟：`TOOLBOX_SMOKE=1 ./scripts/start_toolbox.command`；初始化环境：`./setup_macos.command`。
- 环境/权限/外部服务阻塞测试时如实报告未验证项及原因；汇报结论与验证数字在前，不粘贴完整日志。

## 按需领域 Skill（执行对应任务前先读）

| 任务场景 | Skill 入口 |
| --- | --- |
| Excel 映射、日期口径、写后回读、Rust Excel 后端 | [excel-workbook-ops](.agents/skills/excel-workbook-ops/SKILL.md) |
| GPUI 桌面端调试、启动冲突、UI/拓扑/图表视觉验收 | [desktop-gpui-dev](.agents/skills/desktop-gpui-dev/SKILL.md) |
| 浏览器自动化、登录态/锁/profile 隔离、脱敏排障 | [browser-auth-ops](.agents/skills/browser-auth-ops/SKILL.md) |
| macOS 打包、体积裁剪、版本同步、补丁与发布 | [macos-release](.agents/skills/macos-release/SKILL.md) |

## 文档

工程分层见 [docs/engineering.md](docs/engineering.md)，全量手册入口与文档校验规范见 [docs/README.md](docs/README.md)（由 `tooling/tests/test_maintenance_next.py` 校验；只写现行指南，不建计划或日期快照）。
