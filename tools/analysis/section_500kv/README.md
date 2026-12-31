# 500kV断面分析

工具箱“分析与报告 → 500kV断面分析”。广东 500kV 节点电价清洗、断面识别、线路检修叠加与交互式离线拓扑网页生成（输出 `<原文件名>_500kV分析.html`，默认 `~/Downloads`，不覆盖原工作簿）。拓扑编辑与 500/220kV 节点校对见 [拓扑编辑与校对指南](topology_editor_guide.md)，机读拓扑白名单见 [拓扑数据 topology_500kv.md](topology_500kv.md)。

## 业务与数据契约

### 断面判定与节点清洗
- **断面三条件**（同时满足）：① 相邻节点价格一涨一跌；② 两端价差严格大于阈值（默认 `80` 元/MWh，≥0，网页内可实时重算）；③ 全天累计至少 4 个时点。批量运行前检查输入/输出文件名冲突（含大小写与 Unicode 规范化），冲突时整批停止。
- **电压与别名清洗**：从已确认拓扑连线生成 500kV 白名单；排除明确非 500kV 母线（多电压按最后一处母线电压判定，如“500kV东莞变220kV”属 220kV）。同节点有明确 500kV 记录时仅对其逐时平均、不混入无电压别名；无 500kV 记录时沿用既有无电压别名（需人工核验）；不以低压/无电压填补 500kV 曲线空值。清洗与断面明细仅写临时目录并自动清理。
- **交互网页要点**：内嵌数据离线可用，支持「潮流分析」与「区域电价分析」（大区→市→节点三级勾选、共用色标热力图、CSV 导出、日均价前/倒数 10 排名及有效点覆盖度）；底部 96 格时间轴按触发线路数着色并支持高峰跳转与“上一段/下一段”；分析模式支持多选叠加电价曲线（缺失留断点）与 A4 横向打印；系统“减少动态效果”关闭过渡动画。
- **区域节点分类**：行政归属存 `src/node_city_catalog.py`（含已确认：徐闻开关站→湛江、玄陆升压站→汕尾、铜鼓电厂→江门、阳西 A 厂→阳江）；冲突或待核验单列，不从邻接推断。

### 线路检修叠加
- **日期与接口**：运行日 `D` 取工作表标题或表头前标题格唯一日期（不从文件名推断），对比日 `D-1`；日期缺失/多日冲突/快照不一致即停止。在线调用 `GET /gdfire/api/data/net/ptt/queryCompareInfo`（`runDate=D`、`compareDate=D-1`、`runType=1`、`compareType=1`），失败即报错，不伪装“无检修”。
- **筛选与映射**：电压 `500`/`500.0` 及对应字符串按 500kV 处理；仅标黑 `D` 日仍在检修的“相同”与“新增”线路/带线名开关（未知对比状态停止；主变/母线/串开关单列）。已核实简称：蓄荔→广蓄A/B厂—荔西站、蓄能AB联线→广蓄A—广蓄B、海胪→海门电厂—胪岗站、胪盘→胪岗站—盘龙站、陆吉→陆丰站—吉康站、盘吉→盘龙站—吉康站（未匹配记录单列，不自动关联邻边）。逻辑位于 `toolbox_shared/section_maintenance.py` 与 `src/maintenance_view.js/css`。

### Rust Excel 加速与锚点校准
- 节点电价清洗、拓扑导入、JSON 拓扑分析、断面价差筛选及汇总默认优先 Rust 后端（`TOOLBOX_500KV_BACKEND=auto|python|rust`），节点匹配、跨表去重与 Decimal 均值由 Python 执行；超大数据可显式选 `python`。
- 节点位置校准：仓库根目录 `scripts/calibrate_500kv_positions.command` 读 `wiring_diagram.png` 与 `data/500kv_node_position*.json`（日常分析无需校准；OCR 候选可用 `SPOTMAP_OCR_DATA` + `opencv-python` 重建）。

## 配置与登录态

无独立 `config.json`。在线线路检修复用清能统一账号，独立维护登录态、锁与浏览器 profile 于 `tools/analysis/section_500kv/local_data/检修登录/`（经统一数据目录映射，不与其他工具共享）。

## 命令行与测试

```bash
.venv/bin/python "tools/analysis/section_500kv/run_500kv_analysis.py" --output-root ~/Downloads --threshold 80 /path/to/日前节点电价查询.xlsx
.venv/bin/python "tools/analysis/section_500kv/src/classify_500kv_nodes.py" /path/to/广东500kV节点按市分类.xlsx
.venv/bin/python native/price-xlsx/benchmark.py /path/to/节点电价.xlsx --repeats 3
```

在线检修加 `--fetch-maintenance`，离线核对加 `--maintenance-json <响应.json>`（互斥）；JSON 拓扑支持 `--topology`。测试：`tooling/run_tests.py --suite section`（集成测试在 `toolbox/tests/test_section_analysis.py`；修改网页展示须重审 `tests/map_render_contract.json`）。
