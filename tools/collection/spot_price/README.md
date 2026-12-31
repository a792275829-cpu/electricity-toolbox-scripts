# 现货价格分析表更新

工具箱“数据采集 → 现货价格分析表更新”。按日期区间（默认与每日工作流均为 `D-1` 至 `D`）抓取华能广东现货“新能源现货交易结果”24 点日前/实时出清电价，写入归湖、鮀莲、海风工作簿（支持分段取消，已开始提交会完成回读或回滚）。

## 业务与数据契约

| 来源 | 目标 |
| --- | --- |
| 华能（潮州潮安）新能源有限责任公司 | 归湖工作簿（默认 `现货价格分析-归湖.xlsx`） |
| 华能（汕头金平）新能源有限责任公司 | 鮀莲工作簿（默认 `现货价格分析-鮀莲.xlsx`） |
| 华能广东汕头海上风电有限责任公司 / 广澳海风场 | 海风工作簿（默认 `现货价格分析-海风.xlsx`） |
| `dataType=1` 日前出清电价 | `日前价格` 工作表 `B:Y`（0—23 时） |
| `dataType=2` 实时出清电价 | `实时价格` 工作表 `B:Y`（0—23 时） |

- **匹配与校验**：按同日日期匹配 A 列（所选场站不可指向同一工作簿）；日前与实时独立更新，仅完整 24 点写入，缺失或无效值跳过并保留原格。同一场站同日出现两条完整 24 点记录时立即停止（即使数值完全一致，跳过不完整选项也不放宽此校验）。
- **接续与覆盖**：默认覆盖已有价格（`--skip-existing` 跳过非空）。超末日时各场站/各表独立从末日次日连续补齐 A 列日期与原样式再写 `B:Y`（中间缺数新增日期留空不填 0）；历史缺行、重复日期、表尾杂项或合并冲突时停止。
- **提交与回读**：同目录临时文件原子替换，保存后重新打开回读 24 点值与数字格式。

## 配置与登录态

`tools/collection/spot_price/config.json` 仅支持 `headless`（命令行是否隐藏浏览器）。复用清能统一账号；独立维护 `auth_state.json`、锁与 `.browser-profile/`。

## 命令行与测试

```bash
.venv/bin/python tools/collection/spot_price/update_spot_prices.py --start-date 2026-11-01 --end-date 2026-11-02
.venv/bin/python tools/collection/spot_price/update_spot_prices.py --start-date 2026-11-02 --stations 海风
.venv/bin/python tools/collection/spot_price/update_spot_prices.py --login
```

`--stations` 可选 `归湖`/`鮀莲`/`海风`（默认全选）；`--guihu-workbook`/`--tuolian-workbook`/`--haifeng-workbook` 覆盖路径；`--dry-run` 仅抓取校验，`--skip-existing` 跳过已有，`--no-backup` 关备份（命令行默认备份，界面默认不备份）。测试：`tooling/run_tests.py --suite spot`。
