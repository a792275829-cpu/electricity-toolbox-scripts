# 工程分层、公共模块与验证工具链

## Python 业务服务层与统一账号（`电力工具箱/`）

- **职责与流转**：`toolbox/catalog.py` 维护 16 工具分组与 `tool_id`；`service_catalog.py` 与 `page_contracts.py` 定义桌面表单字段、默认值、动作白名单与口径提示；`service.py`（`ToolboxService`）经 `commands.py`/`adapters/` 在 `tasks/` 独立进程中执行后台任务（切换页面不中断，关闭/重启仅在有运行任务时提示）。日期经 `toolbox_shared.dates` 统一为 `YYYY-MM-DD`。
- **统一账号与后台验证**：保存于 `.toolbox/qingneng/config.json`（仅本机、Git 忽略、权限 `0600`），供 10 个需清能账号的工具共用，各工具仍独占自己的 `auth_state.json`、锁与 `.browser-profile/`（修改账号不删除登录态）。输入完整停顿 1 秒自动保存，未填完整不覆盖为空；变化后 500ms 单线程联网验证（启动仅检查一次，不做轮询；单次请求 ≤5s、每轮 ≤20s、手动重试间隔 ≥10s；错误/断网/需人工验证即停止，红/橙/绿/灰四态提示；编辑、关闭或更新会作废旧结果）。命令行无统一账号时兼容各工具本地配置或 `上网电量抓取/config.json`。
- **新增工具清单**：① 建独立工具目录、`README.md`（遵循三段骨架）与 `config.example.json`；② 在 `catalog.py`、`service_catalog.py`、`page_contracts.py` 注册；③ 接入 `commands.py`/`adapters/` 与必要的 `desktop/gpui-pilot/src/` 控件；④ 补测试并在 `tooling/run_tests.py` 的 `SUITES` 登记；⑤ 更新根 [README.md](../README.md) 索引表。

## 跨工具公共模块（`toolbox_shared/`）

公共逻辑放 `toolbox_shared/`，工作区根用 `toolbox_shared.storage.WORKSPACE_ROOT`。

| 领域 | 核心模块 | 职责 |
| --- | --- | --- |
| 存储与任务基础 | `storage.py`、`atomic_output.py`、`dates.py`、`china_calendar.py`、`log_console.py`、`redaction.py`、`task_cancellation.py`、`task_progress.py` | 托管/开发路径映射、macOS `renamex_np(RENAME_EXCL)` 排他发布、日期解析、2024–2027 官方节假日历、脱敏日志、协作取消与进度 |
| 账号、登录与并发 | `credentials.py`、`account_verifier.py`、`auth_loader.py`、`auth_lock.py`、`auth_requests.py`、`browser_runtime.py`、`cli_login.py`、`qingneng_login.py` | 统一账号读写、后台校验、按工具隔离的登录态与文件锁、共享请求重试、浏览器运行时解析 |
| Excel 与原生适配 | `excel_read.py`、`excel_template.py`、`native_compute.py`、`native_excel.py`、`native_write.py`、`workbook_commit.py`、`workbook_inspection.py` | 与 `toolbox-price-xlsx` 通信、流式工作簿检查、写后回读与安全提交/回滚 |
| 市场、清分与日报 | `clearing_files.py`、`clearing_layout.py`、`market_contracts.py`、`morning_prices.py`、`morning_weather.py`、`node_prices.py`、`province_excel.py`、`trade_batch.py`、`trade_report.py` | 清分日期匹配与表头定位、市场表契约（快照 `tooling/fixtures/market_contract.json`）、早报抓取、省内表与交易分析 |
| 500kV 断面与拓扑 | `section_schema.py`、`section_topology.py`、`section_basemap.py`、`section_annotation_geometry.py`、`section_prelabel.py`、`section_vision_review.py`、`section_maintenance.py`、`topology_web.py` | 拓扑契约、节点库与底图标注、预标注/视觉校对、检修采集（独占 `local_data/检修登录/`）与本地编辑服务 |
| WPS / 金山文档 | `wps_browser.py`、`wps_config.py`、`wps_paths.py`、`wps_service.py`、`wps_urls.py`、`wps_values.py` | 专用 Chrome/CDP 生命周期、配置读写、区域数值映射、在线写入与回读校验 |

- **边界约束**：`runtime.load_module` 仅作旧独立脚本适配，严禁将 `.venv` 的 NumPy/pandas 等当工具本地模块清理；任务失败必须附带结构化 `error_detail`（错误码、工具、动作、阶段、异常类型、退出码）；禁打含 Cookie 的原始请求日志。

## 维护、验证与清理（`tooling/`）

- **初始化与依赖**：`./setup_macos.command` 创建根 `.venv`（Python 3.11），依赖锁唯一来源为 `packaging/macos/requirements-macos.lock`。
- **完整验证（与 CI 一致）**：
  ```bash
  .venv/bin/python native/price-xlsx/build.py
  .venv/bin/python tooling/run_tests.py --native --report logs/tests.json
  ```
  针对性验证加 `--suite <套件> --pattern 'test_*.py'`，套件见 `tooling/run_tests.py` 的 `SUITES`。每模块独立进程与临时数据目录（超时 180s，无用例视为失败，JSON 原子写入）。日报 PDF 回读：`TOOLBOX_REPORT_PDF_E2E=1 .venv/bin/python tooling/run_tests.py --native --suite toolbox --pattern test_market_report_manual.py`。
- **工作区清理**：`.venv/bin/python tooling/clean_workspace.py`（默认干跑，确认加 `--apply`）按白名单保留最新 `--keep`（默认 2）份构建与 `dist/` 合法产物，并清 `target`/`payload/`；`--archive-logs` 将一次性报告与旧 `release-v*` 移入 `logs/release-archive/`；`--prune-logs` 按超龄（`--log-days`，默认 14 天）或超大（`--log-max-mb`，默认 100 MiB）清理 `logs/` 及归档子项，保留测试报告与最新 `--keep-release` 个发布目录。
- **审查报告**在根 `logs/` 及其归档子目录按文件名识别，例如 `code-review.md`、`性能检查.md`、`测试验证.md`、`评估报告.md`。保留期从最后修改起算 168 小时。维护测试发现过期报告会失败。单独预览用 `.venv/bin/python tooling/clean_workspace.py --prune-reviews`，加 `--apply` 删除。常规清理也包含过期报告，`--archive-logs` 仅移动文件。发布说明、构建副本及业务数据不参与清理。
- **安装包性能对比**：`tooling/benchmark_installer.py --before <旧.app> --after <新.app> --output <新目录> --repeats 7 --isolate-bytecode-cache`（串行交替 9 类离线场景，记录耗时、RSS 与物理内存峰值，不入发行 payload）。
- **增量更新兼容矩阵**：同主次版本最近 3 版走最小下载量路径（直达或多步）；跨主/次版本、协议未知、本地改动或补丁损坏自动回退完整 DMG；用户取消不回退；安装/启动失败回滚旧版。

## Rust Excel 与计算后端（`native/price-xlsx/`）

发行版自带 `toolbox-price-xlsx`，运行端无需 Rust。构建命令见上文。

| 操作 | 消费者与要点 |
| --- | --- |
| `read` / `write` / `read_topology` | 500kV 清洗与拓扑编辑；保留起始行偏移，节点索引“精确优先、最长名优先” |
| `section_gaps` | 500kV 断面按相邻时点反向变动、严格超阈值和累计时段数筛选，输出明细、连续窗口、方向及片区汇总 |
| `node_prices` | 电量汇总。按 96 个时刻标签排序，仅传输海风、升压站和独立全省行。日期、重复来源、异常值检查及精确求和由 Python 统一执行 |
| `forecast_increment` / `forecast_days` / `forecast_calendar` | 负荷按版本选取，电价取末条有效曲线。查漏要求 96 个标准时刻且数值有限，训练按目标非空拆分。节假日与补班沿用共享日历 |
| `forecast_history` | 广东电价预测。按自然日期与时刻匹配 1、2、3、7、14 日滞后行，同一时刻按先前 3、7、14 条记录计算均值、中位数和样本标准差。缺日不前移，当前价格不参与滚动统计 |
| `chart_scan` / `chart_bars` / `unmix` | 广东运行日报 PDF 识别颜色、网格和轴标签，测柱体色彩覆盖，滤噪并补偿短网格遮挡。Python 拟合坐标、校准容量 |
| `read_template` | 交易历史分组检查取 Sheet1 的 C:O，现货更新一次读取日前价格、实时价格两表。保留公式与空白样式，openpyxl 独立回读 |
| `read_columns` | 选列保留行号。交易表尾取 Sheet1 的 C/D/J/K 核对 D / D-3 及字段顺序。每日汇报取基础信息 A2、快报及上网电量。检修取表名及 A1:H30 电价表头前日期 |
| `read_cells` / `read_cells_many` | 电量汇总、市场日报复盘；批量只读值与数字格式（保留 1900/1904 日期、公式缓存、大整数文本） |
| `read_frame` / `read_frame_binary` / `write_frame` / `write_frame_numeric` | 广东预测总表；单遍二进制列式读取（`.f64` 数值/日期列 + 字典编码文本列）与流式 ZIP 写入，保留 16 位有效数字与 XML 字节一致 |
| `write_report` | 交易出力偏差、500kV 断面报表流式写入并压缩，回读后原子替换。自动模式下少于 2048 格用 Python |
| `snapshot_rows` | 预测、交易、现货、市场表与功率收益表写后按行筛选 XML，保留共享公式主行，由 openpyxl 独立回读值、格式与样式 |
| `inspect_benefit` / `patch_benefit` | 功率调整收益统计表按月份流式检查目标列与合并边界，稀疏补丁写回并原样拷贝未改部件（共享公式主格回退 Python 翻译），配合 `snapshot_rows` 独立回读 |
| `read_styled` | 南方分公司电力市场日报定向解析所需工作表的值、合并区间、行列尺寸与样式索引，复用 openpyxl 样式表/主题色并支持按需懒加载其他工作表 |
| `wps_url_choices` / `wps_formula_caches` | WPS 写入工具；不截断含括号标题，流式检查选区缺失公式缓存 |
| `market_manual` | 南方日报 36 格补录 |

- `TOOLBOX_XLSX_BACKEND` 控制 Excel 读写，`TOOLBOX_500KV_BACKEND` 控制断面和检修，`TOOLBOX_COMPUTE_BACKEND` 控制 PDF 图表，`TOOLBOX_FEATURE_BACKEND` 控制预测。默认 `auto` 在预测小批次、模板或回读 XML 小于 96 KiB、模板超过 32 MiB、后端不可用时用 Python。`python` 用于对照，`rust` 严格报错。`--native` 开启四项严格模式。
- `TOOLBOX_BENEFIT_INSPECT_BACKEND` / `TOOLBOX_BENEFIT_VERIFY_BACKEND`（auto/full/stream）、`TOOLBOX_FRAME_TRANSPORT`（file/pipe）、`TOOLBOX_FORECAST_MERGE`（incremental/full）、`TOOLBOX_EXCEL_SESSION`（auto/oneshot/session，4 项 / 16 MiB）均默认首项。
- `cargo test --manifest-path native/price-xlsx/Cargo.toml --locked` 和 `TOOLBOX_XLSX_BACKEND=rust` 下的 `电力工具箱/tests/test_native_excel.py` 验证后端。
- `.venv/bin/python native/price-xlsx/benchmark_kernels.py --repeats 5` 交替核对合成数据。每日汇报测三表取数，检修测运行日，断面不含导出，图表从 RGB 起算。
- `benchmark_publication.py --baseline-dir <已构建的旧版源码目录>` 对比四项保存耗时与 XML。加 `--reports-only` 仅测偏差报表导出和断面分析（含导出）。
- `benchmark_hotspots_round2.py --baseline-dir <已构建的旧版源码目录>`（加 `--real` 使用本机真实样本）对比总表二进制读写、功率收益更新和市场日报定向带样式读取。
