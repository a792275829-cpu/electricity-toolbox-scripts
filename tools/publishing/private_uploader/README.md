# 私有数据批量上传

工具箱“上传与写入 → 私有数据批量上传”（同时支撑“出清结果汇总上传”的目录模式上传）。基于 Node（`scripts/upload-private-data.mjs` + `scripts/batch-plan.mjs`）直连清能批量导入接口（单元模式按批次可取消，目录模式按文件可取消；重传前须核对日志与网站状态）。

## 业务与数据契约

### 批量上传接口与分批规则
- **单元与分批**：`--unit` 支持海风、鮀莲、归湖、东莞、汕头、海门（含金平/潮州/潮安/谢岗等别名）；`--file` 可重复传单文件（支持含逗号文件名），按网站限制拆批（每批 ≤12 文件、≤10 MB）。
- **直传协议**：`POST /gdfire/api/data/personal/import`（multipart，重复 `files` 字段 + `personalDataTypeSourceMap`）。新能源单元固定带 `DECLARE_POWER_PREDICT: DISPATCH_OPS_PLATFORM`，原始功率预测按 `--power-source` 填 `RAW_POWER_PREDICT`（北京东润环能 `BEIJING_DR_HN`、国能日新 `GUO_HN_RI_XIN`、南瑞 `NAN_RUI`、北京华软恒信 `BEIJING_HR_HX`、其他 `OTHER`）；月度结算单用 `--summary-type formal|temporary`。
- **响应与失败策略**：响应须为结果数组或带 `T200` 及结果数组的对象；明细须含日期与数据类型，`detail` 非空视为失败；空数组或明细不足仅记“提交成功、结果未确认”不计全部成功。任一批次失败即停止后续批次并报告已完成批次与当前批次是否可能已提交。目录模式排除文件名含“节点电价”的 Excel。
- **状态查询（只读）**：`GET /gdfire/api/data/personal?startTime=&endTime=&currentTime=&dataTypes=TRADE&dataTypes=POWER_GENERATE&dataTypes=MONTH`（三个 `dataTypes` 须重复传，不可逗号拼接），默认北京时间当天；上传后回读总数仅供参考，不单独证明逐文件成功。

## 配置与登录态

默认不要求创建 `upload.config.json`（需覆盖 `baseUrl`/无头模式/`chromeExecutablePath` 时复制 `upload.config.example.json`；显式 `--config` 缺失或损坏即报错）。Node 依赖仅作用于本目录（由 `./setup_macos.command` 或本目录 `npm install` 安装；`--plan` 预览不依赖 Playwright）。

复用清能统一账号；两条上传路径各自隔离登录态与浏览器目录，可并行运行：
- 目录模式：`auth_state.json`、`auth_state.json.lock`、`.browser-profile-uploader/`
- 批量模式：`.batch-upload/auth_state.json`、`.batch-upload/.browser-profile/`

## 命令行与测试

```sh
node tools/publishing/private_uploader/scripts/upload-private-data.mjs --plan --source "$HOME/Desktop/复盘/5-12"
node tools/publishing/private_uploader/scripts/upload-private-data.mjs --batch --unit 汕头 --file "/path/日前,修订.xlsx" --file "/path/实时.xlsx"
node tools/publishing/private_uploader/scripts/upload-private-data.mjs --status --unit 汕头 --date 2026-11-05
```

`--execute` 执行目录模式真实上传，`--login`（加 `--batch` 登录批量模式）单独登录，`--no-verify` 跳过回读，`--date YYYY-MM-DD` 指定回读日期。测试：本目录 `npm test`，集成契约随 `tooling/run_tests.py --suite toolbox` 运行。
