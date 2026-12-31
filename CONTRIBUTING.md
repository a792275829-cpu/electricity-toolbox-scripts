# 贡献指南

欢迎参与 **电力工作工具箱** 的维护与改进。本项目仅面向 **macOS 14+（Apple 芯片）** 桌面环境，采用 **GPUI 桌面壳** 与 **独立 Python / Node / Rust 业务模块** 的分层架构。

## 开发环境准备

在项目根目录执行初始化脚本，自动创建 `.venv`、安装 Python 依赖与 Playwright Chromium：

```bash
./setup_macos.command
```

常用启动与调试入口：

- 正常启动源码版：`./scripts/start_toolbox.command`
- GPUI 源码调试：`./scripts/source_debug.command`
- GPUI 离线样例：`./scripts/gpui_offline_preview.command`

开发期数据通过 `TOOLBOX_DATA_ROOT` 自动隔离在 `~/Library/Application Support/com.electricity.toolbox/development/data`，与正式安装版互不干扰。切勿将调试代码复制到已安装的 `~/Applications/电力工具箱.app`。

## 代码与文档边界

- **公共模块**：跨工具复用的解析、登录、存储与原子输出逻辑统一放在 `toolbox_shared/`，根目录不新增散落实现文件。模块索引见 [工程与验证手册](docs/engineering.md)。
- **账号与登录隔离**：各在线抓取/上传工具各自维护独立的 `auth_state.json`、锁文件与 `.browser-profile/`，不得混用或共享。
- **Excel 与数据契约**：修改报表映射或写入逻辑前，须核对目标工具 `README.md` 中的来源日期口径、工作表名、列范围与覆盖规则，写入后须重新打开工作簿回读校验。
- **严禁提交敏感数据**：真实配置文件、账号密码、Cookie、登录态、浏览器 profile、日志与本地输出均不得纳入 Git。
- **文档规范**：根 [README.md](README.md) 仅维护全局入口与 16 工具索引；跨模块工程文档统一放在 [docs/](docs/README.md)；只记录现行操作，优先更新已有章节。新增指南须在工程索引中直接链接。计划与历史快照不入库，详见[文档限制](AGENTS.md#文档)。

## 本地验证

提交前请按改动范围运行对应验证：

```bash
# 文档、配置与工程守卫单测
PYTHONPATH=. .venv/bin/python -m unittest tooling.tests.test_maintenance_next

# 完整测试（与 CI 一致，先构建 Rust 后端）
.venv/bin/python native/price-xlsx/build.py
.venv/bin/python tooling/run_tests.py --native --report logs/tests.json

# 版本与更新日志校验
.venv/bin/python packaging/macos/version.py check --require-notes

# 启动冒烟检查
TOOLBOX_SMOKE=1 ./scripts/start_toolbox.command
```

## 提交 Pull Request

1. 从最新 `main` 拉取分支，只包含当前任务相关的最小改动，避免夹带无关格式化。
2. 发起 PR 时请按 [Pull Request 模板](.github/PULL_REQUEST_TEMPLATE.md) 如实填写变更摘要、数据核对项与本地验证结果。
3. 涉及版本发布、增量补丁与安装包构建的流程，请遵循 [构建与发布手册](docs/release.md)。
