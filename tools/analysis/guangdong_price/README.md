# 广东电价预测

工具箱“数据采集 → 广东电价预测”。补齐广东现货近一年数据总表，并滚动训练生成 `D+1` 至 `D+15` 日前电价预测（抓取可按日期区间取消，临时文件回读通过才替换总表）。

## 业务与数据契约

### 总表滚动维护
- **滚动窗口**：固定保留截至运行日 `D` 的近一个自然年（起日为 `D` 往前一年次日，末日为 `D`，两端均含，闰年 366 天；不使用本地 `initialDate`）。早于起日或晚于 `D` 的记录截断（无缺口也保存截断结果）。
- **补抓与保存**：仅在窗口内检查 96 时点、日前电价与已发布供需字段并补缺，按 `refreshDays` 回看近期修订（每批 ≤31 天，共用一次登录）。增量空值不覆盖已有有效值，保留字段顺序与数字格式。写临时文件回读表头与首末行值/数字格式（默认格式空格按 `General` 校验）通过后替换唯一总表 `广东电价数据总表.xlsx`。
- **首发种子**：安装包首次安装写入近 12 个月、13 列（`日期`、`时刻`、目标价 + 10 个 `日前*` 出力列）裁剪总表，不动仓库原始初始表。

### 预测模型与输出
- **窗口与集成**：`--training-months` 默认 `0` 自动选择（`D+1` 供需快照通过发布时间校验用 12 个月，回退用 6 个月），手工范围 `1`～`24`（受总表实际历史限制）。当日供需方案按 **75% 模型 + 25% 前一日同刻电价** 集成；历史供需回退按 **50% 模型 + 50% 前一日同刻电价** 集成。自动排除实际/实时等未来泄漏字段；使用共享 2024–2027 年官方节假日历。
- **多日递推**：`--forecast-days` 取 `1`～`15`（每天 96 点）。`D+2` 起先按模型与前日同刻集成，再与起报前近 7 天同星期同时点已知日前电价按 **12.5%** 权重集成（缺失沿用第一步）；供需快照仅核验 `D+1`，缺失供需特征按训练期填补。补齐后仍缺完整 `D` 日电价时拒绝用旧日替代。
- **输出产物**：`tools/analysis/guangdong_price/输出/广东电价数据总表.xlsx`、`D+1预测/D+1日前电价.xlsx`、`D+1至D+15日前电价.xlsx`（每日一表 96 行）及 `MAE.json`（含回测范围、策略、`forecast_days`、`target_dates`、`recursive_weekly_reference_weight`；当日供需 MAE 为条件回测值）。接口协议见 [gdfire_api.md](gdfire_api.md)。

## 配置与登录态

`tools/analysis/guangdong_price/config.json`（从 `config.example.json` 复制，相对路径以 `tools/analysis/guangdong_price/` 为基准，支持 `~`）：

| 字段 | 作用 |
| --- | --- |
| `masterWorkbook` | 长期维护的唯一数据总表，同时作默认建模输入 |
| `predictionOutputDir` | `D+1` 预测输出目录 |
| `initialWorkbook` | 首次创建总表时导入的历史表（已有总表时不用，默认 `输入/广东数据初始总表.xlsx`） |
| `refreshDays` | 已有总表默认回看最近 N 天补入修订数据；`0` 关闭回看（仍补历史缺口） |

复用清能统一账号；本模块独立维护 `auth_state.json`、锁与 `.browser-profile/`。

## 命令行与测试

```bash
.venv/bin/python tools/analysis/guangdong_price/update_gdfire_data.py --date 2026-11-02
.venv/bin/python tools/analysis/guangdong_price/train_d1_forecast.py --update-master --training-months 0 --as-of 2026-11-02
.venv/bin/python tools/analysis/guangdong_price/train_d1_forecast.py --training-months 1 --forecast-days 15 --as-of 2026-11-02
```

界面预测自动带 `--update-master`（与 `--compare-algorithms` 互斥）；独立运行不带该参数时直接读已有输入。`--compare-algorithms`/`--historical-only`/`--fetch-future-inputs` 为开发实验开关。测试：`tooling/run_tests.py --suite forecast`。
