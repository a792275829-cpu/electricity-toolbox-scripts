## 变更摘要

<!-- 简述本次改动的背景、目的与核心变化 -->

## 涉及范围

- [ ] GPUI 桌面端 / 安装与更新（`desktop/`、`packaging/`）
- [ ] Python 业务服务层 / 公共模块（`电力工具箱/`、`toolbox_shared/`）
- [ ] 业务工具模块（请在上方注明具体工具名）
- [ ] Rust 原生加速后端（`native/price-xlsx/`）
- [ ] 文档、脚本或 GitHub 配置（`docs/`、`tooling/`、`.github/`）

## 业务与数据核对（涉及 Excel / 抓取 / 写入时勾选）

- [ ] 已确认并保留来源日期口径、目标工作表、日期匹配方式、目标列范围与覆盖规则
- [ ] Excel 写入改动已重新打开工作簿回读关键单元格的值、顺序与显示格式
- [ ] 未改变各工具独立的 `auth_state.json`、锁文件与 `.browser-profile/` 隔离边界
- [ ] 已确认提交内容不包含真实配置、账号凭据、Cookie 或业务敏感数据

## 本地验证

<!-- 列出已运行的验证命令与结果（如测试总数、通过情况） -->

- [ ] 针对性单测：`PYTHONPATH=.. .venv/bin/python -m unittest ...`
- [ ] 文档与工程守卫：`PYTHONPATH=. .venv/bin/python -m unittest tooling.tests.test_maintenance_next`
- [ ] 完整测试套（如适用）：`.venv/bin/python tooling/run_tests.py --native --report logs/tests.json`
- [ ] 启动自检（如适用）：`TOOLBOX_SMOKE=1 ./scripts/start_toolbox.command`
