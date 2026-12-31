# 500kV 拓扑编辑与节点校对指南

日常 500kV 断面分析操作与判定规则见 [README.md](README.md)。本文汇总 500／220kV 节点人工校对与浏览器拓扑编辑的操作、数据路径与校验约束。

## 500／220kV 节点人工校对

### 独立离线 HTML 与本机服务

```bash
# 生成独立离线 HTML（不覆盖已有文件）
.venv/bin/python "tools/analysis/section_500kv/tools/build_layer_review_html.py" --output ~/Downloads/500和220kV节点校对平台.html
# 首次在其他工作区从来源工作包导入 mapping2.json（不覆盖已有校对）
.venv/bin/python "tools/analysis/section_500kv/tools/layer_review_server.py" --import-source "/path/to/mapping2.json"
```

- 双击 `校对500和220kV节点.command` 启动本机校对页，数据保存在 `local_data/分层拓扑校对/review.json`（桌面开发遵循 `TOOLBOX_DATA_ROOT`）。
- 独立 HTML 的“保存本项”仅存于当前浏览器，请定期“导出结果”备份 JSON，换机可通过“导入结果”恢复；HTML 修改不自动写回 `review.json`。
- 左侧搜索原图名/电价候选/分片，右侧编辑规范名、电压、原始电价名与映射状态，在底图点击选坐标后点“保存本项”。橙圈/OCR 框仅为线索，禁止直接当节点坐标；校对数据目前不参与现有 500kV 分析。

### 重建位置候选（需 Xcode Command Line Tools）

```bash
.venv/bin/python "tools/analysis/section_500kv/tools/run_layer_review_ocr.py" /path/to/work/tiles --output /path/to/vision_ocr.json
.venv/bin/python "tools/analysis/section_500kv/tools/prepare_layer_candidates.py" --pins /path/to/work/platform_items.json --vision /path/to/vision_ocr.json --output /path/to/candidates.json
.venv/bin/python "tools/analysis/section_500kv/tools/build_layer_review_html.py" --data /path/to/candidates.json --output ~/Downloads/节点校对_新.html
```

## 浏览器拓扑编辑

入口：工具箱“500kV断面分析 → 浏览器编辑”（仅绑定 `127.0.0.1`，保持工具箱运行，勿直接双击 `index.html`）。草稿存 `local_data/拓扑编辑/catalog.json`，已应用快照为 `applied.json`，底图在 `basemaps/`（遵循 `TOOLBOX_DATA_ROOT`）。

### ① 标注站点

- 支持单页整图未旋转的 PDF（直接提取原 JPEG/PNG，不重压缩）及 PNG/JPG/WebP 图片；底图仅存本机数据目录，不入发行源码。
- 左侧按 500kV/220kV 分组显示未标注站点，单击底图完成标点（默认“连续标注”），支持拖动平移、双指/捏合缩放与撤销；同站同电压多价格节点共用一个底图标点但保留独立曲线与连接，不同电压分别标点。

### 自动初标与 30 站小样

- 支持本机 Vision（基线）与可选 `PP-OCRv6_medium`（1500×1500 分块、300px 重叠、低置信与粘连字彩色/灰度双复读、边缘补裁、圆心梯度拟合），并可选视觉模型复核（仅从已有圆点候选编号中选择，不编造坐标）。
- 所有初标均标记为“待核对初标”，须逐站接受/拖动/拒绝后才计入已标注；接受站点不自动确认线路。
- 可选依赖与环境变量：
  - `opencv-python-headless` 安装于 `.venv`；`PP-OCRv6` 安装在独立环境（默认探测 `tools/analysis/section_500kv/local_data/模型环境/ppocr/bin/python`，可用 `TOPOLOGY_OCR_PYTHON` 显式指定）。
  - 视觉复核通过 `TOPOLOGY_VISION_MODEL`、`TOPOLOGY_VISION_BASE_URL`（HTTPS 或 `127.0.0.1` 回环 HTTP，不走系统代理）、`TOPOLOGY_VISION_API_KEY` 配置；凭据不写入草稿或报告。
- 独立小样命令行（输出目录须不存在，不触碰现有草稿）：

```sh
TOOLBOX_DATA_ROOT="$PWD/logs/topology-prelabel-trial-data" \
  .venv/bin/python tools/analysis/section_500kv/tools/run_topology_prelabel.py \
  --prices '/绝对路径/节点电价表.xlsx' --image tools/analysis/section_500kv/wiring_diagram.png \
  --output-dir '/绝对路径/新的小样目录' --ocr-engine ppocrv6 \
  --sample-file '/绝对路径/固定30站.json'
```

- 支持 `--baseline`、`--ocr-cache`（复用或升级旧缓存）、`--vision qwen|gemini` 或离线 `--review-decisions '/绝对路径/视觉复核选择.json'`（二者互斥，校验底图摘要与 `circle_signature`）。

### ② 核对连接与 ③ 生成简图

- 已有线路默认待核对（虚线），须核对两端与连接类型并二次确认后生效；跨电压连接须选“站内变压器”。
- 至少确认一条两端已标注的线路后点击“生成简图”，仅输出已标注且已确认的关系；简图坐标与底图标点独立，重新生成保留手动微调，“按底图重新排版”须确认且可撤销。
- “保存草稿”保存全部阶段，“应用到分析”写出独立快照 `applied.json` 并切换模块拓扑路径；分析仅使用已确认的 500kV 站间线路（JSON 拓扑同样支持批处理 `--topology`）。

### 电价同步、多页并发与备份

- 跨工作表读取“节点名称”与分时表头，按站名、电压、完整曲线去重；日期沿用文件业务日期，不改原工作簿。
- 多价格节点按身份摘要与完整曲线匹配，无法唯一对应时标记待对应，由人工“对比同站价格”选择对应旧节点或确认为新节点，不按价格接近度猜测；显示名不作为同步键，分析名禁含 `- , 、 :` 与换行。
- “导出备份”打包底图（`base_map_image`）、标点、简图布局、核对状态与曲线供跨 Mac 导入（校验摘要与尺寸，图片单独落盘，不自动覆盖草稿）；多窗口保存采用版本检查防覆盖。

### 实现与测试

- `tools/topology_editor/`（`index.html`、`style.css`、`app.js`）由 `toolbox_shared/topology_web.py` 提供本机 HTTP 服务（需会话令牌读取底图，不引入 Node 或外部 CDN）；节点库、同步、校验与简图复用 `toolbox_shared/section_topology.py`，底图与带图备份由 `toolbox_shared/section_basemap.py` 管理。
- 坐标字段区分 `map_anchor`（底图像素坐标）、`anchor`（分析图坐标）与 `diagram_manual`（保护简图手动布局）；默认样式为基础字号 17px、简图圆点直径 16px、站名字号 18px、线宽 2px，随缩放联动。
- `test_topology_web.py` 覆盖旧简图及触摸板事件，`test_topology_annotation.py` 覆盖标点、核对、独立布局、带图备份、每日同步与应用回读（独立无界面浏览器）。
