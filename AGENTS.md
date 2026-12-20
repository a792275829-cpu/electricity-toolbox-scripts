# electricity-toolbox(mac) 工作约定

## 默认执行方式

- 仅维护 macOS Apple 芯片版（已移除 Tk 界面与 Windows 适配，不再恢复）。
- 修改、安装、配置、修复类请求默认直接实施，不先输出方案文档；仅在业务口径、覆盖范围或破坏性操作有实质歧义时询问。
- 优先复用已有解析、计算、登录、写入与桌面适配逻辑，不建重复旁路。
- 用户给出的中文字段名、日期口径、工作表名、单元格范围、文件路径和输出文件名视为精确契约，不得擅自改写。
- 汇报结论和验证数字在前（测试计数、体积、回读值），改动文件与未决项压成短表/短列表，不粘贴完整日志。

## 仓库与改动边界

- 架构为 GPUI 桌面端 + 独立 Python/Node 业务工具。公共逻辑只放 `toolbox_shared/`（工作区根用 `toolbox_shared.storage.WORKSPACE_ROOT`），根目录不放实现模块；模块索引与工程边界见 `docs/engineering.md`。
- 修改前先跑 `git status --short`，保留用户已有改动；只改当前任务所需文件，不顺带格式化无关代码。
- 生成物、登录态、浏览器 profile、真实配置和缓存不得入 Git。
- 存在 `.codegraph/` 时，定位代码先用 `codegraph explore "<问题或符号>"`，更新索引用 `codegraph sync .`。
- 修改现有功能前查调用方、测试和桌面入口，避免漏改界面或启动路径。
- 完成源码更新及验证后，默认提交并同步 `origin/main`，回读远端确认一致；失败须说明原因。
- 只维护最新 `main` 工作副本，工作区清理统一走 `tooling/clean_workspace.py`，不手工删改 `.worktrees/`、`.archive/`、`.toolbox/`。大体积临时构建、`.app` 副本与对比产物放 `/tmp`，不放进 `logs/`。

## 启动与依赖

- Python 环境以根目录 `.venv` 为准，代码中不写个人绝对解释器路径；路径用 `pathlib.Path` 相对定位，保持跨 Mac 可移植。
- 常用入口：`./setup_macos.command`（初始化）、`./00_启动/电力工具箱.command`（启动）、`00_启动/源码调试版.command`（GPUI 源码调试）、`00_启动/Tauri开发版.command`（Tauri 对照调试）。
- 仅修改仓库源码，禁止向正式版用户目录 `app/` 或已安装 `.app` 复制调试代码；开发数据由 `TOOLBOX_DATA_ROOT` 隔离。
- 桌面端启动异常或源码冲突恢复前先读 `docs/desktop.md`，不得伪造安装清单、关闭冲突保护或清空用户数据。

## Excel 与数据任务

- 修改映射前须确认并保留：来源日期口径（`D`、`D-1`、`D-2` 等）、目标工作表、日期匹配方式、目标列范围、字段顺序与覆盖规则；不靠报表名称猜测字段。
- 优先按标签、日期或表头定位，避免新增脆弱固定行号。
- 默认不覆盖原始工作簿；Excel 写入后必须重新打开回读关键单元格的值、字段顺序、空值/覆盖行为及显示格式（百分比、日期时间）。要求“真实写入”时必须在针对性测试后完成真实写入与回读。

## 浏览器、登录态与并发

- `上网电量抓取`、`市场表更新`、`集团每日上传` 等工具各自独占 `auth_state.json`、锁文件和 `.browser-profile/`，不得共享。
- 修改登录/锁/profile 逻辑须跨工具回归并确认退出无遗留锁文件；日志和回复不得泄露凭据、Cookie 或敏感业务数据。
- 网页自动化故障保留首条有效异常、退出码和复现命令。

## 验证策略

- 采用最小充分验证：先跑最相关单测，再按风险扩大。完整验证：先 `.venv/bin/python native/price-xlsx/build.py`，再 `.venv/bin/python tooling/run_tests.py --native --report logs/tests.json`；针对性单测在 `电力工具箱/` 下跑 `PYTHONPATH=.. .venv/bin/python -m unittest tests.test_xxx`；启动冒烟用 `TOOLBOX_SMOKE=1 ./00_启动/电力工具箱.command`。
- 测试被环境/权限/外部服务阻塞时如实报告未验证部分及原因，不把部分成功表述为全部完成。

## 文档

- 文档索引、单篇规范与三段骨架见 `docs/README.md`（由 `tooling/tests/test_maintenance_next.py` 校验）。只写当前行为与操作方法，不建计划或日期快照；临时审查/验证报告放 `logs/`，到期用 `tooling/clean_workspace.py` 清理。

## 发布

- 打包、安装包体积裁剪与测量、版本同步（`packaging/tauri/version.py`）、更新日志与发布流程，操作前先读 `docs/release.md`。
