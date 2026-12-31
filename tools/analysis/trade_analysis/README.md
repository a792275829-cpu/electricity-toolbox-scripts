# 出力受限分析

工具箱“分析与报告 → 出力受限分析”。批量读取“出清情况”Excel（每日工作流自动纳入 `D` 与 `D-2`，支持按当前报告完成后取消），为每个输入生成 `<原文件名>_分析报告.html`（默认输出至 `~/Downloads`）。

## 业务与数据契约

- **四机/六机兼容**：配套“快报”按厂名与机组标签关联容量与负荷率（海门新增 #5、#6 后东莞仍取自身合计行）；“新”汇总页与电厂小时页按实际机组标签纳入 #5、#6（仅汇总行时展示已有汇总字段，有独立 24 小时块再参与小时分析，缺失容量/负荷率留空，不为调试占位补造交易数据）。
- **报告与打印**：HTML 顶部展示运行日期、比较口径与四项总览指标（展开「方法说明」看计算口径），窄窗自动换行并支持横向滚动/键盘浏览，浏览器打印自动切换 A4 横向、隐藏目录并重复跨页表头。
- **偏差日期排名**：配套脚本 `find_output_range_deviation_days.py` 默认 `--haimen-units 4`（可显式传 `--haimen-units 6`），`--unit` 可重复指定优先于该范围；输出“说明”记录选择范围、实际有效机组与实际 Top 天数，无有效记录机组不伪报。网站接口机组 ID 契约保持原口径。

## 配置与登录态

纯本地离线分析工具，无独立 `config.json` 与网页登录态。批量调度与会话复用在 `toolbox_shared/trade_batch.py`，计算与 HTML 生成在 `toolbox_shared/trade_report.py`（遇错停止）。

## 命令行与测试

```bash
.venv/bin/python tools/analysis/trade_analysis/generate_electricity_report.py --output-dir ~/Downloads a.xlsx b.xlsx
.venv/bin/python tools/analysis/trade_analysis/find_output_range_deviation_days.py --help
```

`--output` 指定单个 HTML 路径。测试：`tooling/run_tests.py --suite trade`（改 HTML 展示时用固定日前/实时摘要核对输出一致）。
