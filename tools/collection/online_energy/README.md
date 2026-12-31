# 导出上网电量

工具箱“数据采集 → 导出上网电量”。按日期范围抓取各公司、各机组上网电量，逐日生成 Excel 汇总表（每日工作流以 `D-1` 为导出日）。

## 业务与数据契约

- **单位与换算**：海门、汕头、东莞（谢岗电厂）使用接口原值；其余电厂乘以 10 导出为万千瓦时，含清远 `D+2` 计划电量（按当天日期推算，位于清远区域右侧）。命令行与桌面端共用同一导出与换算逻辑（离线样例用模拟数据走同一换算与写入）。
- **逐日校验与空值**：日期范围内仅登录一次、逐日抓取，写文件前校验响应日期、机组身份、重复记录及计划机组/日期；任一异常停止并保留已完成日期文件。机组列表存在但接口未返回记录时保留机组顺序与空白列（日志提示 24 个缺失时段）；未填报时段及整条空数组导出为空白（不按 0 计算），非空但不足 24 点停止导出。
- **输出**：默认 `~/Downloads/上网电量/上网电量汇总_YYYY-MM-DD.xlsx`（工作表“汇总”，`config.json` 的 `outputDir` 可改）；同名文件被占用时另存带时间戳文件名，不覆盖已打开文件。

## 配置与登录态

`tools/collection/online_energy/config.json`（从 `config.example.json` 复制，不含账号）：

| 字段 | 作用 |
| --- | --- |
| `headless` | 命令行是否隐藏浏览器 |
| `requestDelaySeconds` | 接口请求间隔（秒） |
| `outputDir` | 输出目录，默认 `~/Downloads/上网电量/` |

复用清能统一账号（`.toolbox/qingneng/config.json`，仅命令行调试时在本文件补 `username`/`password`）；本模块独立维护 `auth_state.json`、`auth_state.json.lock`、`.browser-profile/` 与 `.qingneng-session/`，可并行运行。

## 命令行与测试

```bash
.venv/bin/python tools/collection/online_energy/export_online_energy.py 2026-11-02
.venv/bin/python tools/collection/online_energy/export_online_energy.py --start-date 2026-11-01 --end-date 2026-11-03
.venv/bin/python tools/collection/online_energy/export_online_energy.py --login
```

`--start-date` 与 `--end-date` 须成对传入且不与位置日期混用；`--login` 仅登录保存会话。测试随 `tooling/run_tests.py --suite toolbox` 运行。
