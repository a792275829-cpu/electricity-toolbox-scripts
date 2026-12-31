# 风力预测截图

工具箱“数据采集 → 风力预测截图”。按基准运行日（默认明天）抓取连续 7 个预测日风力数据，渲染日期横向、00:00—23:00 纵向表格截图。

## 业务与数据契约

- 从所选运行日起抓取连续 7 个预测日；无完整预测数据时中止并提示原因。
- 输出 `<outputDir>/风力预测_<起始日>_至_<结束日>.png`（日期格式 `YYYYMMDD`）。随附兜底中文字体来源与 OFL 1.1 许可证见 [fonts/README.md](fonts/README.md)。

## 配置与登录态

`tools/collection/wind_forecast/config.json`（从 `config.example.json` 复制）：

| 字段 | 作用 |
| --- | --- |
| `headless` | 是否隐藏浏览器 |
| `outputDir` | 输出目录，留空默认 `~/Downloads/tools/collection/wind_forecast/`（相对路径以本模块目录为准） |
| `orgId`、`unitId` | 目标公司、机组 ID（默认对应广澳海风场） |
| `orgName`、`unitName` | 目标公司、机组名称，用于日志与文件名（换机组须与 ID 一并修改） |

复用清能统一账号；本模块独立维护 `auth_state.json`、锁与 `.browser-profile/`。

## 命令行与测试

```bash
.venv/bin/python tools/collection/wind_forecast/wind_forecast_screenshot.py 2026-11-04
.venv/bin/python tools/collection/wind_forecast/wind_forecast_screenshot.py --login
```

测试随 `tooling/run_tests.py --suite wind` 运行。
