<div align="center">
  <img src="desktop/assets/app-icon-256.png" width="96" height="96" alt="电力工作工具箱应用图标">
  <h1>电力工作工具箱</h1>
  <p>面向电力业务同事的 macOS 桌面自动化工作台——上网电量导出、市场表更新、电价预测、日报生成与批量上传一站完成。</p>
  <p>
    <a href="https://github.com/a792275829-cpu/electricity-toolbox-scripts/releases/latest"><img src="https://img.shields.io/github/v/release/a792275829-cpu/electricity-toolbox-scripts?style=flat-square&amp;label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&amp;color=2563eb" alt="最新版本"></a>
    <a href="https://github.com/a792275829-cpu/electricity-toolbox-scripts/actions/workflows/desktop-ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/a792275829-cpu/electricity-toolbox-scripts/desktop-ci.yml?branch=main&amp;style=flat-square&amp;label=Desktop%20CI" alt="Desktop CI"></a>
    <img src="https://img.shields.io/badge/macOS-14%2B%20Apple%20Silicon-111827?style=flat-square&amp;logo=apple&amp;logoColor=white" alt="macOS 14+ Apple Silicon">
    <img src="https://img.shields.io/badge/Stack-GPUI%20%C2%B7%20Python%20%C2%B7%20Rust-0f766e?style=flat-square" alt="技术栈">
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-64748b?style=flat-square" alt="MIT License"></a>
  </p>
  <p><strong><a href="https://github.com/a792275829-cpu/electricity-toolbox-scripts/releases/latest">下载 Mac 正式版（Apple Silicon DMG）</a></strong></p>
  <p><a href="#安装与启动">安装指引</a> · <a href="#工具一览">全部 17 个工具</a> · <a href="#系统架构">系统架构</a> · <a href="CHANGELOG.md">更新日志</a> · <a href="CONTRIBUTING.md">贡献指南</a> · <a href="https://github.com/a792275829-cpu/electricity-toolbox-scripts/issues">问题反馈</a></p>
</div>

## 核心特性

- **开箱即用**：正式 DMG 内置 Python、Node 与 Chromium 运行时，双击安装器即可部署到 `~/Applications/电力工具箱.app`。
- **16 工具一站集成**：覆盖数据采集、电价与断面分析、日报生成、集团上传与 WPS 写入，侧栏按业务场景分类。
- **并发与数据安全**：统一管理清能账号，各工具独立维护登录态、锁文件与浏览器目录，支持并行运行与原子文件发布。
- **应用内增量更新**：支持在应用内自动检测、校验并增量更新，完整保留配置、登录态与业务数据。

## 日常工作怎么用

工具箱集成 **17 个工具**。打开应用后，从左侧选择任务所需的工具。

| 要做的事 | 从这里开始 |
| --- | --- |
| 取数和更新 Excel | [导出上网电量](tools/collection/online_energy/README.md) · [市场表更新](tools/collection/market_table/README.md) · [现货价格分析表更新](tools/collection/spot_price/README.md) |
| 看电价和断面 | [广东电价预测](tools/analysis/guangdong_price/README.md) · [500kV断面分析](tools/analysis/section_500kv/README.md) · [出力受限分析](tools/analysis/trade_analysis/README.md) |
| 做日报和填报 | [早报生成](tools/reporting/morning_report/README.md) · [南方分公司电力市场日报](tools/reporting/market_report/README.md) · [上传集团每日数据](tools/publishing/group_upload/README.md) · [WPS写入工具](tools/publishing/wps_writer/README.md) |

涉及在线取数、上传和写入的工具，按各自说明准备业务账号与访问权限。见[账号与数据](#账号与数据)。

## 安装与启动

### DMG 桌面版

适用于 **macOS 14+、Apple 芯片 Mac**，日常业务通过 DMG 安装桌面版，内置 Python、Node 和 Chromium。

1. 打开[最新发行页](https://github.com/a792275829-cpu/electricity-toolbox-scripts/releases/latest)，在 **Assets** 中下载以 `-apple-silicon.dmg` 结尾的文件。安装前退出正在运行的旧工具箱。
2. 打开 DMG，双击“安装到我的应用程序.command”。
3. 安装器将应用装到 `~/Applications/电力工具箱.app` 并自动打开。

后续在应用内点击“开始更新”，自动下载、校验、安装并重启，保留配置、登录态与业务数据。首次打开被 macOS 拦截、旧版迁移或更新故障，见[桌面端手册](docs/desktop.md#安装与更新行为)和[启动源码冲突恢复](docs/desktop.md#启动源码冲突恢复)。

### 开发者模式

运行源码桌面界面需要 Apple 芯片 Mac、macOS 14+、Python 3.11、Rust/Cargo 和 Xcode Command Line Tools。使用 Node 的子工具和发行运行时构建需要 Node.js/npm。开发界面的数据保存在独立的 development 目录。

```bash
git clone https://github.com/a792275829-cpu/electricity-toolbox-scripts.git
cd electricity-toolbox-scripts
./setup_macos.command
./scripts/start_toolbox.command
```

也可下载 ZIP 解压后，在项目根目录执行最后两条命令。初始化脚本创建 `.venv`、安装依赖和 Chromium；检测到 Rust 时构建共享后端。部分功能需要 Rust 后端，准备方式见[工程与验证手册](docs/engineering.md#维护验证与清理tooling)。

以后在 Finder 双击 `scripts/start_toolbox.command` 即可启动。若下载的源码或 `.command` 被隔离，在项目根目录执行后重新初始化：

```bash
xattr -dr com.apple.quarantine .
chmod +x setup_macos.command "scripts/start_toolbox.command"
```

## 工具一览

名称与侧栏一致。点击工具名查看操作步骤、日期口径、覆盖规则和输出位置；涉及原工作簿写入时，先备份并关闭 Excel/WPS 中打开的文件。

### 数据采集

| 工具与说明 | 用途 |
| --- | --- |
| [导出上网电量](tools/collection/online_energy/README.md) | 按日期范围抓取各公司、各机组上网电量，逐日汇总 Excel |
| [风力预测截图](tools/collection/wind_forecast/README.md) | 抓取连续 7 个预测日的风力数据并生成表格截图 |
| [市场表更新](tools/collection/market_table/README.md) | 按基准日抓取市场数据，写入年度市场 Excel |
| [现货价格分析表更新](tools/collection/spot_price/README.md) | 抓取日前／实时出清电价，写入归湖、鮀莲、海风工作簿 |
| [交易系统信息更新](tools/collection/transaction_info/README.md) | 接续更新市场负荷信息 |
| [功率调整收益统计表更新](tools/collection/power_benefit/README.md) | 按日期更新归湖、鮀莲、海风收益统计表 |
| [广东电价预测](tools/analysis/guangdong_price/README.md) | 补齐现货数据总表并生成 D+1 至 D+15 日前电价预测 |
| [出清结果汇总上传](tools/publishing/energy_summary/README.md) | 归类复盘目录，汇总出清结果并上传 |
| [广东运行日报解析上传](tools/collection/daily_pdf_parser/README.md) | 解析运行日报报价分布图并上传 PDF 与容量 Excel |

### 分析与报告

| 工具与说明 | 用途 |
| --- | --- |
| [功率调整助手](tools/analysis/power_adjust/README.md) | 补抓清能电价、计算 24 小时调整系数并导出申报表 |
| [出力受限分析](tools/analysis/trade_analysis/README.md) | 批量读取“出清情况”Excel 并生成 HTML 报告 |
| [500kV断面分析](tools/analysis/section_500kv/README.md) | 清洗节点电价，识别价格分化断面并生成拓扑网页 |
| [南方分公司电力市场日报](tools/reporting/market_report/README.md) | 生成手机预览版与打印版 PDF |
| [早报生成](tools/reporting/morning_report/README.md) | 抓取网站数据并生成生产经营情况 Word 报告 |

### 上传与写入

| 工具与说明 | 用途 |
| --- | --- |
| [私有数据批量上传](tools/publishing/private_uploader/README.md) | 按单元批量上传私有数据，回读上传状态 |
| [上传集团每日数据](tools/publishing/group_upload/README.md) | 上传能销和省内日报数据并新建集团日报 |
| [WPS写入工具](tools/publishing/wps_writer/README.md) | 把本地或在线表格区域写入 KDocs/WPS |

## 账号与数据

首次使用需在左下角“清能账号”填写账号密码，点击“保存并验证”。各工具共享账号密码，分别维护登录态、锁和浏览器目录，可并行运行；部分功能需要对应业务系统的访问权限。账号状态、人工验证与停止验证见[业务服务层与统一账号](docs/engineering.md#python-业务服务层与统一账号toolbox)。

- **桌面版数据**：保存在 `~/Library/Application Support/com.electricity.toolbox/`；配置、登录态和业务数据位于 `data/`，详见[用户运行目录 v2](docs/desktop.md#用户运行目录-v3)。
- **源码版数据**：统一账号在 `.toolbox/qingneng/config.json`，业务配置与输出位置见各工具文档。
- **WPS/KDocs**：需单独登录专用 Chrome，并在新电脑重新选择本地来源文件，见 [WPS 配置说明](tools/publishing/wps_writer/README.md#配置与登录态)。
- **Git 忽略项**：真实配置、登录态、浏览器 profile、输出、日志和缓存均不纳入版本控制。

迁移到另一台 Mac，推荐重新安装 DMG 或克隆源码并初始化。源码工作区可运行 `./package_macos.command`，在 `dist/` 生成不含真实配置、登录态与缓存的迁移 ZIP；复制整个文件夹时，应在新电脑重建 `.venv`。账号配置可通过安全方式单独迁移，失效的登录态需重新登录。

## 常见问题

| 问题 | 处理方式 |
| --- | --- |
| 源码启动失败或缺少 Python 模块 | 在项目根目录重新运行 `./setup_macos.command`，使用根目录 `.venv`；从终端启动以保留首条错误 |
| Playwright 找不到浏览器 | 运行 `.venv/bin/python -m playwright install chromium` |
| 登录失效或网页超时 | 先用 Chrome 确认网站可访问，检查账号、VPN 和代理，再运行任务；各工具自动刷新自己的登录态 |
| Excel 权限错误或保存失败 | 关闭已打开的工作簿，确认文件及目录可写；具体覆盖与备份规则见对应工具说明 |
| 上传提示找不到 Node.js | 安装 Node.js 18+，在 `tools/publishing/private_uploader/` 运行 `npm install` |
| WPS 无法连接 Chrome | 按 [WPS 配置与登录态](tools/publishing/wps_writer/README.md#配置与登录态) 重新启动专用 Chrome，再刷新登录状态 |

公司网络需要代理时，脚本读取常见代理环境变量；以下端口仅为示例，请按实际修改：

```bash
export HTTPS_PROXY=http://127.0.0.1:7897
export HTTP_PROXY=http://127.0.0.1:7897
```

任务日志和右侧“运行诊断”可用于排障。[提交问题](https://github.com/a792275829-cpu/electricity-toolbox-scripts/issues)时附首条有效错误、退出码与复现步骤，隐去账号、Cookie 和业务敏感数据；安全问题请走[安全政策](SECURITY.md)。

## 系统架构

```mermaid
flowchart LR
    UI["GPUI 桌面端 (desktop/gpui-pilot/)"] -->|本地 RPC| SVC["Python 业务服务层与统一账号 (toolbox/ · toolbox_shared/)"]
    SVC --> TOOLS["17 个独立业务工具 (独占登录态 · 锁 · Profile)"]
    TOOLS --> EXCEL["Rust 原生加速 (native/price-xlsx/)"]
    TOOLS --> WEB["Playwright Chromium · Node (在线取数 · 上传 · WPS)"]
```

## 开发与验证

在仓库根目录执行启动自检：

```bash
TOOLBOX_SMOKE=1 ./scripts/start_toolbox.command
```

完整测试与 CI 使用同一入口，先准备 Rust 后端：

```bash
.venv/bin/python native/price-xlsx/build.py
.venv/bin/python tooling/run_tests.py --native --report logs/tests.json
```

[工程手册索引](docs/README.md) · [桌面端与故障恢复](docs/desktop.md) · [构建与发布](docs/release.md) · [共享库与验证工具链](docs/engineering.md) · [贡献指南](CONTRIBUTING.md) · [安全政策](SECURITY.md)

## 许可证

代码采用 [MIT 许可证](LICENSE)。随附 Noto Serif SC 字体采用 [SIL Open Font License 1.1](tools/collection/wind_forecast/fonts/OFL.txt)，其他第三方依赖及资源遵循各自许可证。
