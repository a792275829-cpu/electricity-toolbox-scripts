# 市场表更新

工具箱“数据采集 → 市场表更新”。按日前日期范围（每日作基准运行日 `D`，每日工作流单日按 `D` 更新）抓取市场负荷、日前/实时、结算与运行方式，写入指定年度市场 Excel（支持取消，未提交前保持原样，替换中等待收尾）。

## 业务与数据契约

字段顺序、工作表、列范围与日期偏移由 `toolbox_shared/market_contracts.py` 定义并固定于快照 `tooling/fixtures/market_contract.json`（改动前须核对，不得按表名推断）。`{year}` 按每项实际写入行年份解析：年初 `D-1`/`D-2`/`D-6` 仍写上一年工作表；机组运行方式从 `D-1` 年度表复制到 `D` 行，兼容新年表年末承接行。

| 数据 | 来源日期 | 目标工作表与列 |
| --- | --- | --- |
| 市场负荷信息：日前 | `D` | `{year}年市场情况`，`B:U` |
| 日前市场 12 项 | `D-1` | `{year}年市场情况`，`V:AG` |
| 市场负荷信息：实际 | `D-2` | `{year}年市场情况`，`AH:BA` |
| 实时市场 4 项 | `D-2` | `{year}年市场情况`，`BB:BE` |
| 发电侧结算 12 项 | `D-6` | `{year}年市场情况`，`BF:BQ` |
| 用电侧结算 7 项 | `D-6` | `{year}年市场情况`，`BR:BX` |
| 单位变动成本对应电价 | `D` | `{year}年运行方式及成本`，`N:X` |
| 在线机组数、预测检修容量 | `D` | `{year}年运行方式及成本`，`AA`、`AE` |
| 燃煤/燃气开机台数 | `D` | `{year}年运行方式及成本`，`AB:AC` |
| 机组运行方式 | 复制 `D-1` | `{year}年运行方式及成本`，`D` 行 `B:M` |

- **补行与保护**：缺行且区域安全时连续补齐日期行并沿用格式；遇历史缺行、重复日期、表尾汇总、合并冲突或跨月/跨年缺布局时停止。单数据源不可用时跳过该项并记录日志。
- **数组公式保护**：普通公式、数组公式对象及其整个 `ref` 溢出区域（含内部数值与空白）一律跳过，勾选覆盖非空也不改写。
- **提交与回读**：整段日期共用一次登录，临时工作簿写后回读通过再一次性替换原文件（开启备份时批次前备份一次；运行前须关闭 Excel/WPS）。

## 配置与登录态

本模块不读取 `config.json`（浏览器可见性由 `--headed` 或界面选项控制）。复用清能统一账号；独立维护 `auth_state.json`、锁与 `.browser-profile/`。

## 命令行与测试

```bash
.venv/bin/python tools/collection/market_table/update_market_table.py --date 2026-11-02 --workbook "/path/市场.xlsx"
.venv/bin/python tools/collection/market_table/update_market_table.py --start-date 2026-11-02 --end-date 2026-11-04 --workbook "/path/市场.xlsx"
```

`--headed` 显示浏览器，`--login` 仅登录，`--skip-existing` 保留已有非空单元格（命令行默认覆盖），`--no-backup` 关闭时间戳备份（命令行默认备份，界面默认不备份）。测试：`tooling/run_tests.py --suite toolbox --pattern 'test_market_table*.py'`。
