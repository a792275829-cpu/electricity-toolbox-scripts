---
name: desktop-gpui-dev
description: GPUI 桌面端源码调试、启动冲突恢复、运行目录隔离，以及 GPUI / 500kV 拓扑 / 图表改动的视觉截图自检流程。涉及桌面端 UI、布局或可视化产物时加载。
---

# GPUI 桌面端开发与视觉验收

## 调试边界与故障恢复

- 仅修改仓库源码，禁止向正式版用户目录 `app/` 或已安装 `.app` 复制调试代码；开发数据统一由 `TOOLBOX_DATA_ROOT` 隔离。
- 常用启动入口：
  - 正式启动：`./scripts/start_toolbox.command`
  - 源码调试：`./scripts/source_debug.command`
  - 离线样例原型：`./scripts/gpui_offline_preview.command`
  - 启动冒烟：`TOOLBOX_SMOKE=1 ./scripts/start_toolbox.command`
- 遇到桌面端启动异常、运行目录异常或源码冲突时，先读 [docs/desktop.md](../../../docs/desktop.md)；不得伪造安装清单、关闭冲突保护或清空用户数据。
- 修改现有工具功能前，同步核查 `toolbox/` 契约与 `desktop/gpui-pilot/src/` 桌面入口，避免漏改界面或启动路径。

## 视觉验收闭环（UI / 拓扑 / 图表）

- 改动 GPUI 桌面端布局/样式、`tools/analysis/section_500kv/` 拓扑底图与 Web 界面，或 `tools/collection/wind_forecast/` / 汇报图表时，除单测外必须执行视觉自检：
  1. **GPUI 桌面端**：运行 `.venv/bin/python tooling/capture_gpui_preview.py`，拉起离线原型并抓取窗口 PNG 到 `/tmp/`（编译日志默认落盘 `/tmp/`，失败才吐尾行）。
  2. **拓扑 / 图表产物**：将渲染后的 PNG 或页面截图输出到 `/tmp/`。
  3. **看图自检**：使用读图工具打开生成的 PNG，逐项检查文字裁切、标签异常换行、元素错位与留白遮挡，确认无误后再汇报完成。
- 纯后端逻辑、无界面 CLI 或数据处理脚本无需执行截图环节。
