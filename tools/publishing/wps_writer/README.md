# WPS 写入工具

工具箱“上传与写入 → WPS写入工具”。将本地 Excel 或在线 KDocs 来源区域写入一个或多个目标 KDocs/WPS 表格区域（预览、登录检查、工作表读取与写入可取消；写入中先保存并回读当前目标文档再跳过后续文档）。核心模块位于 `tools/publishing/wps_writer/config_model.py` 与 `toolbox_shared/wps_*.py`。

## 业务与数据契约

- **区域校验与覆盖**：每个区域要求来源与目标行列数一致（支持 A1 与 `$` 绝对引用）。写入前一次性定位校验全部目标工作表与区域，任一失败即中止且不写入任何单元格（报错标明区域序号与目标位置）。默认按整区域覆盖（含已有数据与公式）；只补空白模式按单格赋值，保留已有公式与格式，回读按“补入值 + 原有保留值”核对（公式核对公式本身）。赋值后保存一次并逐区域回读核对。不要多窗口同写同一目标区域。
- **链接与导入导出**：来源/目标链接以“链接（表格名称）”展示，保存/读取仅用原始链接；切换来源链接清空旧表候选，过期读取不覆盖当前选择。Import/Export 仅导出写入区域与运行选项，省略链接/路径/历史；导入只在确认后追加模板，不替换现有配置与连接设置；重新指定模板的来源路径和目标链接。
- **来源公式缓存与流式检查**：本地来源区域含公式时须有计算缓存（0 与显式空串有效，共享/数组公式相交区域同步检查起点缓存），缺缓存即中止写入。被选表 XML 解压 ≥8 MiB 默认走 Rust 流式检查（`TOOLBOX_WPS_FORMULA_BACKEND=python|rust` 可强制切换）。
- **阶段超时**：在线读取、目标读取、写入、保存、回读各 120s 超时；赋值前失败提示未写入，赋值后失败/超时/断连提示可能部分写入。桌面端按目标记录已回读、未开始和待核对状态；重开后从 WPS 工具核对并续写未完成目标，不从任务中心重跑整批。

## 配置与登录态

| 文件 | 说明 |
| --- | --- |
| `tools/publishing/wps_writer/wps_excel_to_kdocs_config.json` | 本机配置（桌面版位于用户目录 `data/tools/publishing/wps_writer/`）；损坏时保留原文件并显示空列表 |
| `tools/publishing/wps_writer/wps_excel_to_kdocs_config.defaults.json` | 随包默认配置（3 项写入配置、39 个区域）；首次无本机配置时加载，更新不覆盖已有本机配置 |

- **连接方式**（仅保留两种取值，异常值回退默认）：① **WPS 专用浏览器（推荐）**：本机 `127.0.0.1:9222` 独立 Chrome 会话与独立 profile（可手动运行 `tools/publishing/wps_writer/启动WPS专用Chrome.command`），首次扫码登录长期有效，返回工具箱自动重检（绿=已登录、橙=未登录/失效、灰=未检查），无法连接时关闭占用 `9222` 的旧专用窗口后重启；② **连接已打开的浏览器**：连自定义 `--remote-debugging-port` Chrome。
- 日志位于 `tools/publishing/wps_writer/logs/`；登录态、锁与浏览器 profile 按工具隔离，不入 Git。

## 命令行与测试

本工具主要通过桌面工具箱执行，手动启动专用浏览器可运行 `tools/publishing/wps_writer/启动WPS专用Chrome.command`。测试随 `tooling/run_tests.py --suite toolbox --pattern 'test_wps*'` 运行。
