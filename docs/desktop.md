# 桌面端、目录布局与故障恢复

仅维护 macOS 14+ Apple 芯片版。构建、裁剪、补丁与正式发布见 [release.md](release.md)，Python 服务层与统一账号机制见 [engineering.md](engineering.md)。

## 两层架构与通信隔离

```text
GPUI 主界面（desktop/gpui-pilot/）
        ↕ JSON-lines（stdin / stdout，共享 Rust 传输层 toolbox_shared/desktop-rpc/）
Python 业务服务（desktop/python/service_bridge.py、toolbox/service.py）
        ↕ 任务引擎（toolbox/tasks/）、按需工作进程（desktop/python/task_worker.py）
各业务工具脚本 / toolbox_shared/ / 按需调用的 Node 上传脚本与独立浏览器
```

- **协议与任务隔离**：服务端仅接受白名单 `tool_id`、动作与字段；`start` 请求按唯一标识防重放，失败不自动重试并保留首条有效错误、退出码与脱敏 traceback；只读检查在后台线程池派发，不阻塞状态查询与取消响应；采集/分析支持进程组取消，写入/上传走协作取消。
- **窗口与退出**：默认有任务时点红色关闭按钮或按 `⌘W` 隐藏应用，任务结束后仍驻留，点 Dock 图标恢复。空闲时关闭主窗口或按 `⌘Q` 走退出检查，有任务时确认取消后等待收尾。窄窗可点“工具”切换，宽窗可按 `⌘B` 折叠侧栏。
- **设置与恢复**：`⌘,` 打开设置，可调整外观、后台通知、窗口记忆和表单恢复。窗口、表单及未保存的市场补录和 WPS 草稿每 4 秒检查一次，有变动时写入数据目录的 `.toolbox/desktop/`。跨日启动使用各工具默认日期。草稿恢复需确认，账号仍由独立机制管理。
- **任务历史**：任务中心可查看 30 天内的本地任务摘要和 7 天内的脱敏日志。设置中清理往期记录会保留本次运行任务与业务文件。历史记录不提供整批重放。
- **后台异常**：连续断连最多自动尝试 3 次，稳定运行 60 秒后重新计数。失败后可点“重启后台”。中断的任务不会自动执行，请先核对文件与上传结果。
- **核心交互**：侧栏直达 17 个业务工具，支持文件选择、拖放、日期键盘输入、系统深色模式、任务取消、日志筛选和导出。按 `⌘K` 搜索工具，按 `⌘Enter` 执行，按 `⌘.` 打开任务、清能账号、诊断和更新面板。上传、文件归类及 WPS 覆盖由共享业务服务先生成确认内容。
- **WPS**：可编辑来源、金山文档链接和区域，导入/导出模板，预览后写入并回读。中断后按目标核对上次结果并续写，已完成的目标由后台阻止重复写入。

## 源码调试与验证

首次开发需 Rust stable 与 Xcode Command Line Tools。修改 Rust 价格后端后先跑 `.venv/bin/python native/price-xlsx/build.py`。

```bash
./scripts/source_debug.command
./scripts/source_debug.command --build-only
./scripts/gpui_offline_preview.command
```

源码调试版通过 `电力工具箱.command` 从当前源码构建并启动 GPUI。新开发环境使用 `~/Library/Application Support/com.electricity.toolbox/development/data/gpui/data`。若 `gpui/` 尚未建立且存在旧开发数据，启动器会继续使用原目录。离线样例使用独立数据。

```bash
.venv/bin/python tooling/run_tests.py --suite desktop
RUSTC_WRAPPER="$PWD/desktop/gpui-pilot/rustc-gpui.sh" MACOSX_DEPLOYMENT_TARGET=14.0 \
  cargo test --release --manifest-path desktop/gpui-pilot/Cargo.toml --locked --target-dir logs/gpui-comparison/gpui-target
TOOLBOX_SMOKE=1 ./scripts/start_toolbox.command
```

`TOOLBOX_SMOKE=1` 只检查路径。真实窗口测试在有桌面会话的 Mac 上运行，使用临时数据目录。它在离线导出过程中隐藏窗口并回读工作簿，在浅色宽窗和深色窄窗下逐页切换，验证设置窗口、后台断连恢复和重新启动后的表单与尺寸。计时从进程启动到首次测试页回调，切换记录两帧耗时。请保持测试窗口可见直到页面遍历结束。

```bash
RUSTC_WRAPPER="$PWD/desktop/gpui-pilot/rustc-gpui.sh" MACOSX_DEPLOYMENT_TARGET=14.0 \
  cargo build --release --locked --features desktop-qa --manifest-path desktop/gpui-pilot/Cargo.toml --target-dir logs/gpui-comparison/gpui-target
.venv/bin/python desktop/tests/python/gpui_window_qa.py
```

加 `--seconds 28800` 运行 8 小时驻留测试。长测在页面遍历后自动隐藏窗口，每分钟记录主进程和直接子进程的 RSS 与 CPU，结束后正常退出。断连和重新启动由短测覆盖。

## GPUI 本机离线原型

Apple 芯片 macOS 14 或以上可运行 `./scripts/gpui_offline_preview.command`。原型使用根目录的 `.venv`、GPUI Kit 和独立的 Python JSON-lines 进程。入口准备 D、D-1、D-2 日合成工作簿并在首次运行时填入日报的文件槽。生成文件位于 `logs/gpui-comparison/gpui-data/`。市场取数和上网电量使用离线样例，Excel 与 PDF 由现有业务代码生成。

## 用户运行目录 v3

正式版与源码 GUI 开发版共用 v3 目录结构（`state/layout.json` 记录 `version: 3`），根目录位于 `~/Library/Application Support/com.electricity.toolbox/`：

| 子目录 | 职责 |
| --- | --- |
| `app/` | 受发行清单管理的托管业务源码（更新可替换；不含测试、CI、GPUI 工程源码） |
| `data/` | 用户拥有的运行数据（更新保留）：`.toolbox/qingneng/` 统一账号、`toolbox/` 界面文件记忆与日志，以及按稳定 `tool_id` 命名的子目录（如 `online-energy/`、`guangdong-price/`），每个 `tool_id` 目录内存放自己的 `config.json`、`auth_state.json`、`.browser-profile/` 和 `outputs/`（配置文件名与输出文件名保留中文） |
| `samples/` | 各模块独立测试样例与说明 |
| `state/` / `backups/` / `logs/` / `cache/` | 目录版本与安装清单、迁移/源码备份、桌面诊断日志、可重建缓存 |
| `development/` | 源码 GUI 启动器独立使用的同构 v3 目录（与正式版隔离，避免浏览器 profile 互抢锁） |

- **路径解析**：静态源码/模板读自 `app/`；源码位置统一走 `toolbox_shared.storage.tool_source_dir(tool_id)`，运行数据位置统一走 `tool_data_dir(tool_id)`（优先使用 Rust 传入的 `TOOLBOX_DATA_ROOT`，源码命令行缺省用仓库根 `data/`；Node 端走 `storage-paths.mjs` 的 `toolDataDir`），外部工作簿与用户选择目录保持原值。WPS 默认 3 项配置/39 区域来自 `tools/publishing/wps_writer/wps_excel_to_kdocs_config.defaults.json`，升级保留本机配置。
- **迁移与导入**：新版每次启动由 `workspace_layout.initialize` 幂等执行（`version: 3` 已是最新则直接返回）：旧 `workspace/` 先按安装清单拆分源码与数据，所有旧中文模块数据目录统一迁移到 `data/<tool_id>/` 并改写配置内指向旧目录的绝对路径（含 journal、失败回滚与配置备份，缺清单停止）。旧 `app/` 中已被发行清单移除的中文源码文件由 `prepare_workspace.py` 备份后自动清理。手动迁移：`python packaging/macos/workspace_layout.py <用户目录>`；导入开发数据：`python packaging/macos/workspace_layout.py <开发用户目录> --import-from <旧版workspace>`（已有数据时拒绝覆盖）；迁移样例：`migrate_samples.py --source <源码目录> --destination <用户目录> --app-home`。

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
