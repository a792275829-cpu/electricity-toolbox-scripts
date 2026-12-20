# 桌面端、目录布局与故障恢复

仅维护 macOS 14+ Apple 芯片版。构建、裁剪、补丁与正式发布见 [release.md](release.md)，Python 服务层与统一账号机制见 [engineering.md](engineering.md)。

## 两层架构与通信隔离

```text
GPUI 主界面（desktop/gpui-pilot/）
        ↕ JSON-lines（stdin / stdout，共享 Rust 传输层 toolbox_shared/desktop-rpc/）
Python 业务服务（desktop/python/service_bridge.py、电力工具箱/toolbox/service.py）
        ↕ 任务引擎（toolbox/tasks/）、按需工作进程（desktop/python/task_worker.py）
各业务工具脚本 / toolbox_shared/ / 按需调用的 Node 上传脚本与独立浏览器
```

- **协议与任务隔离**：服务端仅接受白名单 `tool_id`、动作与字段；`start` 请求按唯一标识防重放，失败不自动重试并保留首条有效错误、退出码与脱敏 traceback；只读检查在后台线程池派发，不阻塞状态查询与取消响应；采集/分析支持进程组取消，写入/上传走协作取消。
- **退出保护**：退出前检查正在运行的任务，用户确认后请求取消，等待后台安全收尾。Python 后台断连时可以关闭窗口或按 `⌘Q`。
- **核心交互**：侧栏直达 16 个业务工具，支持文件选择、拖放、日期键盘输入、系统深色模式、任务取消、日志筛选和导出。按 `⌘K` 搜索工具，按 `⌘Enter` 执行，按 `⌘.` 打开任务、清能账号、诊断和更新面板。上传、文件归类及 WPS 覆盖由共享业务服务先生成确认内容。
- **WPS**：可编辑来源、金山文档链接和区域，导入/导出模板，预览后写入并回读。中断后按目标核对上次结果并续写，已完成的目标由后台阻止重复写入。

## 源码调试与验证

首次开发需 Rust stable 与 Xcode Command Line Tools。修改 Rust 价格后端后先跑 `.venv/bin/python native/price-xlsx/build.py`。

```bash
./00_启动/源码调试版.command
./00_启动/源码调试版.command --build-only
./00_启动/GPUI离线原型.command
```

源码调试版通过 `电力工具箱.command` 从当前源码构建并启动 GPUI，复用实时调试的数据目录 `~/Library/Application Support/com.electricity.toolbox/development/data/webview-ui/data`。Tauri 对照界面使用 `./00_启动/Tauri开发版.command --webview-ui`，离线对照使用同一 Tauri 入口的 `--webview-ui-sample`。测试模式使用隔离数据。

```bash
.venv/bin/python tooling/run_tests.py --suite desktop
RUSTC_WRAPPER="$PWD/desktop/gpui-pilot/rustc-gpui.sh" MACOSX_DEPLOYMENT_TARGET=14.0 \
  cargo test --release --manifest-path desktop/gpui-pilot/Cargo.toml --locked --target-dir logs/gpui-comparison/gpui-target
TOOLBOX_SMOKE=1 ./00_启动/电力工具箱.command
```

## GPUI 本机离线原型

Apple 芯片 macOS 14 或以上可运行 `./00_启动/GPUI离线原型.command`。原型使用根目录的 `.venv`、GPUI Kit 和独立的 Python JSON-lines 进程。入口准备 D、D-1、D-2 日合成工作簿并在首次运行时填入日报的文件槽。生成文件位于 `logs/gpui-comparison/gpui-data/`。市场取数和上网电量使用离线样例，Excel 与 PDF 由现有业务代码生成。

`.venv/bin/python tooling/benchmark_gpui.py --repeats 7` 构建两版 Release 并交替运行。需要允许控制端使用 macOS 辅助功能和屏幕录制。测试期间操作样例窗口，输出到 `logs/gpui-comparison/`。已有对应 Release 可加 `--skip-build`。使用 `--startup-only` 只复测启动和空闲 RSS，或用 `--visuals` 截取四个尺寸的浅色、深色对照图。

## 用户运行目录 v2

正式版与开发版共用 v2 目录结构，根目录位于 `~/Library/Application Support/com.electricity.toolbox/`：

| 子目录 | 职责 |
| --- | --- |
| `app/` | 受发行清单管理的托管业务源码（更新可替换；不含测试、CI、前端工程源码） |
| `data/` | 用户拥有的运行数据（更新保留）：`.toolbox/qingneng/` 统一账号、`电力工具箱/` 文件记忆、各业务模块独立配置/登录态/profile/总表/输出 |
| `samples/` | 各模块独立测试样例与说明 |
| `state/` / `backups/` / `logs/` / `cache/` | 目录版本与安装清单、迁移/源码备份、桌面诊断日志、可重建缓存 |
| `development/` | 源码开发版独立使用的同构 v2 目录 |

- **路径解析**：静态源码/模板读自 `app/`；内部写入路径统一走 `toolbox_shared.storage.data_path()`（Node 端走 `storage-paths.mjs`），仅在设置 `TOOLBOX_CODE_ROOT`/`TOOLBOX_DATA_ROOT` 时生效，外部工作簿路径保持原值。WPS 默认 3 项配置/39 区域来自 `wps自动/wps_excel_to_kdocs_config.defaults.json`，升级保留本机配置。
- **迁移与导入**：新版首次启动自动将旧 `workspace/` 按原安装清单拆分为 `app/` 与 `data/`（失败回滚，缺清单停止）。手动迁移：`python packaging/tauri/workspace_layout.py <用户目录>`；导入开发数据：`python packaging/tauri/workspace_layout.py <开发用户目录> --import-from <旧版workspace>`（已有数据时拒绝覆盖）；迁移样例：`migrate_samples.py --source <源码目录> --destination <用户目录> --app-home`。

## 安装与更新行为

- **首次安装与旧版迁移**：退出旧工具箱，打开 DMG 双击“安装到我的应用程序.command”（或拖入 `~/Applications`），安装到 `~/Applications/电力工具箱.app`、验签并自动打开，无需管理员权限，失败自动回滚。旧 PKG 版迁移一次即保留数据，确认正常后可删除 `/Applications` 旧副本。ad-hoc 签名首次打开可能需在系统“隐私与安全性”允许。
- **应用内更新**：请求 GitHub `/releases/latest`（403/429 自动回退正式版页面，无需令牌），自动选总下载量最小的升级路径；补丁不适用、旧应用被改或校验失败自动回退完整 DMG（取消不回退）。点击“开始更新”阻止新任务，校验大小、SHA-256、镜像、标识、版本与签名后由独立安装进程替换并重启，保留全部数据与登录态。

## 启动源码冲突恢复

正式版启动由 `prepare_workspace.py` 比对 `app/`、上次安装清单与当前发行清单；文件与两者均不符时停止覆盖并在启动输出显示冲突路径。**严禁修改 `state/installed.json` 绕过保护，严禁删除整个 `app/` 或清空 `data/`/`samples/`/独立 profile。**

### 人工恢复 SOP

1. 记录首条有效异常、退出码、复现命令、版本、build、冲突相对路径与原安装清单（本机保存，脱敏）。
2. 确认无运行中业务任务后退出故障实例（不强杀写入/上传进程）。
3. 将冲突文件按原相对路径备份到 `backups/startup-repair-<时间戳>/` 并保存原安装清单，逐文件核对摘要；备份失败立即停止。
4. 仅移走已校验备份的冲突文件，用已安装 `.app` 内置 Python 与 `payload/bootstrap/prepare_workspace.py --managed` 初始化同一用户目录（不改动已签名 `.app`）。
5. 若初始化失败保留异常并还原移走的文件；成功后按发行 `manifest.json` 全量回读校验托管源码摘要。
6. 重启应用确认后台、原生界面与主窗口正常，记录备份位置、校验数量与未验证业务项。
