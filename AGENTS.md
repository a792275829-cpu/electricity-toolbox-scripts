# electricity-toolbox(mac) 工作约定

## 默认执行方式

- 仅维护 macOS Apple 芯片版（已移除 Tk 界面与 Windows 适配，不再恢复）。
- 修改、安装、配置、修复类请求默认直接实施，不先输出方案文档；仅在业务口径、覆盖范围或破坏性操作有实质歧义时询问。
- 优先复用已有解析、计算、登录、写入与桌面适配逻辑，不建重复旁路。
- 用户给出的中文字段名、日期口径、工作表名、单元格范围、文件路径和输出文件名视为精确契约，不得擅自改写。
- 汇报结论和验证数字在前（测试计数、体积、回读值），改动文件与未决项压成短表/短列表，不粘贴完整日志。

## 仓库与改动边界

- 架构为 Tauri WebView/React 桌面端 + 独立 Python/Node 业务工具。公共逻辑只放 `toolbox_shared/`（`from toolbox_shared.<模块> import ...`，工作区根用 `toolbox_shared.storage.WORKSPACE_ROOT`），根目录不放实现模块；模块索引与工程边界见 `docs/engineering.md`。
- 修改前先跑 `git status --short`，保留用户已有改动；只改当前任务所需文件，不顺带格式化无关代码。
- 生成物、登录态、浏览器 profile、真实配置和缓存不得入 Git。
- 存在 `.codegraph/` 时，定位代码先用 `codegraph explore "<问题或符号>"`，更新索引用 `codegraph sync .`。
- 修改现有功能前查调用方、测试和桌面入口，避免漏改界面或启动路径。
- 完成源码更新及验证后，默认提交并同步 `origin/main`，回读远端确认一致；失败须说明原因。
- 只维护最新 `main` 工作副本，工作区清理统一走 `tooling/clean_workspace.py`，不手工删改 `.worktrees/`、`.archive/`、`.toolbox/`。`dist/` 仅按白名单保留未发布本地构建，已发布安装包以 GitHub Releases 为权威副本。

## 启动与依赖

- Python 环境以根目录 `.venv` 为准，代码中不写个人绝对解释器路径。
- 初始化：`./setup_macos.command`；启动：`./00_启动/电力工具箱.command`；源码界面调试：`00_启动/源码调试版.command`；Tauri 生命周期调试：`00_启动/Tauri开发版.command`。保持跨 Mac 可移植，路径用 `pathlib.Path` 相对定位，Node 仅作用于需要的子工具。
- 仅修改仓库源码，禁止向正式版用户目录 `app/` 或已安装 `.app` 复制调试代码；开发数据由 `TOOLBOX_DATA_ROOT` 隔离在 `~/Library/Application Support/com.electricity.toolbox/development/data`。
- 正式版源码冲突无法启动时，按 `docs/desktop.md` 启动源码冲突恢复流程备份、校验、恢复并重启验证；不得伪造安装清单、关闭冲突保护或清空用户数据。

## Excel 与数据任务

- 修改映射前须确认并保留：来源日期口径（`D`、`D-1`、`D-2` 等）、目标工作表、日期匹配方式、目标列范围、字段顺序与覆盖规则；不靠报表名称猜测字段。
- 优先按标签、日期或表头定位，避免新增脆弱固定行号。
- 默认不覆盖原始工作簿；Excel 写入后必须重新打开回读关键单元格的值、字段顺序、空值/覆盖行为及显示格式（百分比、日期时间）。要求“真实写入”时必须在针对性测试后完成真实写入与回读。

## 浏览器、登录态与并发

- `上网电量抓取`、`市场表更新`、`集团每日上传` 等工具各自独占 `auth_state.json`、锁文件和 `.browser-profile/`，不得共享。
- 修改登录/锁/profile 逻辑须跨工具回归并确认退出无遗留锁文件；日志和回复不得泄露凭据、Cookie 或敏感业务数据。
- 网页自动化故障保留首条有效异常、退出码和复现命令。

## 验证策略

- 采用最小充分验证：先跑最相关单测，再按风险扩大。完整验证（与 CI 同一入口）：先 `.venv/bin/python native/price-xlsx/build.py`，再 `.venv/bin/python tooling/run_tests.py --native --report logs/tests.json`；针对性单测在 `电力工具箱/` 下跑 `PYTHONPATH=.. .venv/bin/python -m unittest tests.test_xxx`；启动冒烟用 `TOOLBOX_SMOKE=1 ./00_启动/电力工具箱.command`。
- 测试被环境/权限/外部服务阻塞时如实报告未验证部分及原因，不把部分成功表述为全部完成。

## 文档

- 单一事实源：根 `README.md` 只放全局入口与 16 工具索引；跨模块工程手册集中于 `docs/`（总索引 `docs/README.md`、桌面端与恢复 `docs/desktop.md`、构建发布与体积 `docs/release.md`、公共库/服务层/工具链 `docs/engineering.md`）；各业务工具契约就近放各自 `README.md` 并统一采用三段骨架（`## 业务与数据契约`、`## 配置与登录态`、`## 命令行与测试`），不写易漂移目录树。
- 只写当前行为与操作方法。计划、路线图、实验快照和验收记录只留在 Git 历史，禁止日期快照及计划、归档目录。新增工程指南须从对应 `docs/README.md` 直接链接。
- 文档限制覆盖已跟踪、未跟踪和被忽略的项目 Markdown。临时审查、检查、测试验证和评估报告放根 `logs/`，文件名含 `review`、`audit`、审查、检查、验证或评估报告等标识，可带日期、免入口索引，禁止入 Git。最后修改满 7 天用 `tooling/clean_workspace.py --prune-reviews --apply` 清理，保留发布说明、构建副本和业务数据。
- `tooling/tests/test_maintenance_next.py` 检查配置字段、链接与锚点、废弃引用、索引可达性、16 工具目录与三段骨架。单篇上限按 KiB 计，工程索引 2、其他工程手册和 `AGENTS.md` 10、其余 README 16、其他文档 12。机读拓扑数据豁免，`CHANGELOG.md` 按最近 3 个已发布版本控制。

## 安装包体积与压缩

- 体积比较一律以 `.app` 的 `du -sk` 为准（DMG 分块压缩波动大）。发布 DMG 固定用 LZMA（`desktop/python/installer_image.py` 的 `RELEASE_FORMAT` / `ULMO`）；本地增量重建镜像用 `LOCAL_FORMAT`（`ULFO`）。
- 减包只在打包阶段执行（`prune_runtime.py`、`subset_font.py`、`forecast_seed.py`），不动仓库源文件，缺依赖时回退完整资源。禁止删 `chromium_headless_shell`、对 `500kV断面分析/接线图.png` 有损量化或删 sklearn/scipy。裁剪与测量方法见 `docs/release.md`。

## 版本与更新日志

- 用 `.venv/bin/python packaging/tauri/version.py set X.Y.Z --notes "变更" --highlight "要点一" --highlight "要点二" --highlight "要点三"` 同步版本与 `CHANGELOG.md`（每条 ≤ 200 字，要点 3–6 条、每条 ≤ 120 字）；`version.py set` 自动并入顶部 `## 未发布` 并将 `CHANGELOG.md` 裁剪为最新 3 个正式版本（更早历史以 GitHub Releases 与 Git 为准）。
- 发布前须通过 `version.py check --tag vX.Y.Z --require-notes` 与 `validate_installer.py`；仅发布 Apple 芯片完整 DMG、`.dmg.sha256`、`update-manifest.json` 及 `.patch.tar.xz`（最近 3 版直达补丁，发布前须用未改动旧版实测还原验签），不发布独立 `.app`/`.sig`/`latest.json`/PKG。操作细则见 `docs/release.md`。
