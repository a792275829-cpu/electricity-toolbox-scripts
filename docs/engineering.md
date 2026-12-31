# 工程分层、公共模块与验证工具链

## Python 业务服务层与统一账号（`toolbox/`）

- **职责与流转**：`toolbox/catalog.py` 维护 17 工具分组与 `tool_id`；`service_catalog.py`、`page_contracts.py` 定义表单契约与动作白名单；`service.py`（`ToolboxService`）经 `commands.py` 在 `tasks/` 独立进程执行后台任务（切换页面不中断，退出仅在有任务时提示）。日期经 `toolbox_shared.dates` 统一为 `YYYY-MM-DD`。
- **统一账号与后台验证**：保存于 `.toolbox/qingneng/config.json`（仅本机、Git 忽略、权限 `0600`），供 10 个需清能账号的工具共用，各工具仍独占自己的 `auth_state.json`、锁与 `.browser-profile/`（修改账号不删除登录态）。完整输入停顿 1 秒自动保存，不完整不覆盖；变化后 500ms 单线程联网验证（启动仅检查一次，不做轮询；单次请求 ≤5s、每轮 ≤20s、手动重试间隔 ≥10s；错误/断网/需人工验证即停止，红/橙/绿/灰四态提示；编辑、关闭或更新会作废旧结果）。本地配置在 `data/<tool_id>/config.json`（`tool_data_dir` 解析）。
- **新增工具清单**：① 在 `tools/<业务域>/<snake_case>/` 建目录、登记 `tool_layout.py` 的 `TOOL_SOURCE_DIRS`、写 `README.md`（三段骨架）与 `config.example.json`；② 在 `catalog.py`、`service_catalog.py`、`page_contracts.py` 注册；③ 接入 `commands.py`/`adapters/` 与必要的 `desktop/gpui-pilot/src/` 控件；④ 补测试并在 `tooling/run_tests.py` 的 `SUITES` 登记；⑤ 更新根 [README.md](../README.md) 索引表。

## 跨工具公共模块（`toolbox_shared/`）

公共逻辑放 `toolbox_shared/`，工作区根用 `toolbox_shared.storage.WORKSPACE_ROOT`。

| 领域 | 核心模块 | 职责 |
| --- | --- | --- |
| 存储与任务基础 | `storage.py`（`tool_source_dir`/`tool_data_dir`/`tool_data_root`）、`tool_layout.py`（目录映射表）、`atomic_output.py`、`dates.py`、`china_calendar.py`、`log_console.py`、`redaction.py`、`task_cancellation.py`、`task_progress.py` | 托管/开发路径映射、macOS `renamex_np(RENAME_EXCL)` 排他发布、日期解析、2024–2027 官方节假日历、脱敏日志、协作取消与进度 |
| 账号、登录与并发 | `credentials.py`、`account_verifier.py`、`auth_loader.py`、`auth_lock.py`、`auth_requests.py`、`browser_runtime.py`、`cli_login.py`、`qingneng_login.py` | 统一账号读写、后台校验、按工具隔离的登录态与文件锁、共享请求重试、浏览器运行时解析 |
| Excel 与原生适配 | `excel_read.py`、`excel_template.py`、`market_excel.py`、`native_compute.py`、`native_excel.py`、`native_write.py`、`styled_excel.py`、`workbook_commit.py`、`workbook_inspection.py` | 与 `toolbox-price-xlsx` 通信、流式检查、带样式读、稀疏补丁、写后回读与安全提交/回滚 |
| 市场、清分与日报 | `clearing_files.py`、`clearing_layout.py`、`market_contracts.py`、`morning_prices.py`、`morning_weather.py`、`node_prices.py`、`province_excel.py`、`trade_batch.py`、`trade_report.py` | 清分日期匹配与表头定位、市场表契约（快照 `tooling/fixtures/market_contract.json`）、早报抓取、省内表与交易分析 |
| 500kV 断面与拓扑 | `section_schema.py`、`section_topology.py`、`section_basemap.py`、`section_annotation_geometry.py`、`section_prelabel.py`、`section_vision_review.py`、`section_maintenance.py`、`topology_web.py` | 拓扑契约、节点库与底图标注、预标注/视觉校对、检修采集（登录态独占 `data/section-analysis/` 根目录）与本地编辑服务 |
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
| `read` / `write` / `read_topology` / `workbook_stats` / `filter_500kv` | 500kV 清洗、流式过滤、拓扑编辑与行数统计；保行偏移与最长名优先 |
| `section_gaps` | 500kV 断面按反向变动、超阈值和累计时段筛选，输出明细、窗口、方向及片区汇总 |
| `node_prices` | 电量汇总。按 96 时刻排序，仅传海风、升压站和全省行；校验与精确求和由 Python 执行 |
| `forecast_increment` / `forecast_days` / `forecast_calendar` | 负荷按版本、电价取末条；96 时刻查漏与训练拆分；节假日沿用共享日历 |
| `forecast_history` | 广东电价预测。1/2/3/7/14 日滞后与 3/7/14 滚动均值/中位数/标准差（大表走二进制文件传输） |
| `chart_scan` / `chart_bars` / `chart_score` / `unmix` | 运行日报 PDF 候选图评分、颜色/网格识别与柱高测量（大图走原始 RGB 文件传输）；Python 拟合校准 |
| `read_template` | 交易历史 Sheet1 C:O、现货日前/实时双表；保公式与空白样式，openpyxl 回读 |
| `read_columns` | 选列保行号：交易表尾 C/D/J/K、每日汇报基础信息/快报/上网电量、检修 A1:H30 |
| `read_cells` / `read_cells_many` | 电量汇总、市场日报、每日汇报单遍流式读表与多文件并行读（紧凑样式网格，保日期/缓存/大整数） |
| `read_frame` / `read_frame_binary` / `write_frame` / `write_frame_numeric` | 预测总表；单遍零分配二进制读与批量行缓冲快速流式 ZIP 写，保 16 位有效数字 |
| `write_report` | 偏差与 500kV 报表流式写入压缩，回读后原子替换（自动 `<2048` 格用 Python） |
| `snapshot_rows` | 预测/交易/现货/市场/收益表单遍字节扫描切片 XML，保共享公式主行，openpyxl 回读 |
| `inspect_benefit` / `patch_benefit` | 功率收益表按月检查目标列与合并边界，稀疏补丁原样拷未改部件（共享主格回退 Python） |
| `inspect_market` / `patch_market` | 市场表懒加载检查、日期续行与稀疏 XML 补丁，原样拷未改部件并回读 |
| `patch_spot` / `patch_transaction` | 现货价格与交易系统信息稀疏 XML 补丁：日期续行、公式平移、合并格校验与未改部件原样拷贝 |
| `read_styled` | 南方日报定向读所需表值、合并格、行列尺寸与样式索引，复用 openpyxl 样式并懒加载余表 |
| `wps_url_choices` / `wps_formula_caches` / `workbook_sheets` / `wps_read_ranges` | WPS 与选表：含括号标题、零解压表名列表与单遍流式选区读（含公式缓存校验） |
| `market_manual` | 南方日报 36 格补录 |

- `TOOLBOX_XLSX_BACKEND`（Excel）、`TOOLBOX_500KV_BACKEND`（断面/检修）、`TOOLBOX_COMPUTE_BACKEND`（图表）、`TOOLBOX_FEATURE_BACKEND`（预测）默认 `auto`（小批次、`<96 KiB`、`>32 MiB` 模板或后端缺失用 Python）；`python` 对照，`rust` 报错，`--native` 全开严格模式。
- `TOOLBOX_BENEFIT_INSPECT_BACKEND` / `TOOLBOX_BENEFIT_VERIFY_BACKEND`（auto/full/stream）、`TOOLBOX_FRAME_TRANSPORT`（file/pipe）、`TOOLBOX_FORECAST_MERGE`（incremental/full）、`TOOLBOX_EXCEL_SESSION`（auto/oneshot/session，4 项 / 16 MiB）均默认首项。
- 验证：`cargo test --manifest-path native/price-xlsx/Cargo.toml --locked` 与 `TOOLBOX_XLSX_BACKEND=rust` 下 `test_native_excel.py`。
- 基准：`benchmark_kernels.py --repeats 5`、`benchmark_publication.py`、`benchmark_hotspots_round2..5.py`（加 `--baseline-dir <旧源码>`、`--real` 测本机样本）。
