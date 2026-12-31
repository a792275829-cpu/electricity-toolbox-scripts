---
name: excel-workbook-ops
description: Excel 映射修改、工作簿写入回读、日期口径校验与 Rust Excel 后端（toolbox-price-xlsx）操作规范。在修改 Excel 解析/写入逻辑或做真实写入验证时加载。
---

# Excel 工作簿与数据任务规范

## 契约与定位

- 用户给出的中文字段名、日期口径（`D`、`D-1`、`D-2` 等）、工作表名、单元格范围、文件路径和输出文件名视为精确契约，不得擅自改写。
- 修改映射前须确认并保留：来源日期口径、目标工作表、日期匹配方式、目标列范围、字段顺序与覆盖规则；不靠报表名称猜测字段。
- 优先按标签、日期或表头定位，避免新增脆弱固定行号。
- 优先复用 `toolbox_shared/` 中的既有解析、写入与安全提交模块（详见 [docs/engineering.md](../../../docs/engineering.md)）。

## 写入与回读验证

- 默认不覆盖原始工作簿；需走原子发布或临时副本提交。
- Excel 写入后必须重新打开回读关键单元格的值、字段顺序、空值/覆盖行为及显示格式（百分比、日期时间）。
- 要求“真实写入”时，必须在针对性单测通过后完成真实写入与回读，并在汇报中给出关键回读值。

## Rust Excel 后端

- 修改 `native/price-xlsx/` 或验证原生后端前先执行：`.venv/bin/python native/price-xlsx/build.py`（日志默认写入 `/tmp`，失败自动打印尾行）。
- 专项验证：`cargo test --manifest-path native/price-xlsx/Cargo.toml --locked`，以及 `TOOLBOX_XLSX_BACKEND=rust PYTHONPATH=. .venv/bin/python -m unittest discover -s toolbox/tests -p 'test_native_excel.py'`（在仓库根目录执行）。
