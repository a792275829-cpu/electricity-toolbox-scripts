# 功率调整收益统计表更新

工具箱“数据采集 → 功率调整收益统计表更新”。按运行日 `D` 更新归湖、鮀莲功率预测调整收益统计表（默认覆盖已有数值、保留公式，可改只补空白）或按日期范围覆盖海风收益表（支持分段取消）。默认路径位于 `~/Desktop/日常工作/`（`功率预测调整收益统计-归湖.xlsx`、`功率预测调整收益统计-鮀莲(2)(2).xlsx`、`海风博弈收益统计-新.xlsx`）。

## 业务与数据契约

文件名必须包含且仅包含 `归湖`、`鮀莲`、`海风` 之一。所有列均按请求运行日写回同日（无 `D-1`/`D-2` 偏移），按 A 列日期与 B 列 0—23 时匹配月份工作表（支持 `10月份`/`10月`，解析无缓存的 `=A上一日期行+1` 公式，跳过跨月占位块）。

### 归湖 / 鮀莲（潮州潮安华归·归湖 / 汕头金平鮀莲）

| 目标列 | 来源 | 单位处理 |
| --- | --- | --- |
| `C` 原始功率 | 生产运行信息 `forecastPower24` | 24 点 MW 直写 |
| `J` 申报功率 | `stPredictPowerList24`（未保存时读 `rawShortTermPower24`） | 24 点 MW 直写 |
| `K` 日前电量 | 出清结果 `dataType=1` `electricity` | 万 kWh × 10 → MWh |
| `L` 日前电价 | `dataType=1` `acPrice` | 直写 |
| `M` 上网电量 | 上网电量新能源接口 `onlineEle` | 直写 |
| `N` 实时电价 | 出清结果 `dataType=2` `acPrice` | 直写 |

### 海风（汕头海风 / 广澳海风场，须显式指定开始日期）

按日期覆盖 6 列（其余列与日期保持原样）：`C` 原始功率（`forecastPower24`）、`R` 申报功率（`stPredictPowerList24`）、`L` 日前电量（`dataType=1` `electricity` × 10 → MWh）、`N` 上网电量（海风 `onlineEle` 不缩放）、`M` 日前电价（`dataType=1` `acPrice`）、`O` 实时电价（`dataType=2` `acPrice`）。缺失字段保留原值（含公式）；覆盖共享公式主单元格前先展开同组引用。

### 校验与提交

- 抓取前检查起止范围内每日 0—23 点块完整（只校验含目标日期的月份页，空白预留页不阻断且不作默认起日），缺日/缺表即停止，不推断缺失日期块或收益公式。
- 长度非 24、日期/场站重复或数值非法即停止；补空模式逐格跳过非空（含 0 与公式），保留公式/格式/图表并设下次打开重算。
- 运行时解除用户只读权限与 Finder 锁定；默认备份、同目录临时提交后逐格回读值与格式，异常回滚，抓取期间原文件变动则停止提交。

## 配置与登录态

无独立 `config.json`。复用清能统一账号；独立维护 `auth_state.json`、锁与 `.browser-profile/`。

## 命令行与测试

```bash
.venv/bin/python tools/collection/power_benefit/update_power_benefit.py --end-date 2026-11-02
.venv/bin/python tools/collection/power_benefit/update_power_benefit.py --workbook "$HOME/Desktop/日常工作/海风博弈收益统计-新.xlsx" --start-date 2026-10-16 --end-date 2026-10-21
```

`--workbook` 可重复传入（不传走归湖/鮀莲默认路径）；`--no-backup` 关备份，`--headed` 显示浏览器，`--login` 单独登录。测试：`tooling/run_tests.py --suite toolbox --pattern 'test_power_benefit*.py'`。
