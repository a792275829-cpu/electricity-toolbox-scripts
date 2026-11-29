# 私有数据上传工具

工具箱可取消上传。单元模式按批次停止，目录模式按文件停止，刚提交的文件或批次会先处理返回结果。重传前请核对运行日志和网站状态。

从 macOS 工具箱的“出清结果汇总上传”页面选择复盘目录，预览后执行上传；或从“私有数据批量上传”页面按单元直连网站批量上传接口。

实际上传逻辑为 `scripts/upload-private-data.mjs`，纯逻辑（单元清单、分片、multipart 组装、响应归纳）在 `scripts/batch-plan.mjs`。Node 依赖仅作用于本子工具。首次依赖安装由根目录 `setup_macos.command` 完成；也可以在本目录运行 `npm install`。

需要命令行预览时，在本目录执行：

```sh
node scripts/upload-private-data.mjs --plan --source "$HOME/Desktop/复盘/5-12"
```

确认预览后可使用 `--execute` 执行真实上传；`--login` 用于重新登录。预览只做文件扫描与批次计算，不需要安装 playwright；只有登录和真实上传才会加载浏览器依赖。

## 首次配置与登录

默认使用清能网站地址和各上传模式的独立数据目录，不要求预先创建 `upload.config.json`；目录预览仅扫描文件，不启动浏览器或上传。需要覆盖默认地址、无头模式或浏览器路径时，再复制 `upload.config.example.json` 为 `upload.config.json`。显式传入 `--config` 的自定义文件不存在或内容损坏时会报错，不会静默忽略。

如需指定 macOS Chrome，可在配置中设置 `chromeExecutablePath` 为 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`。

账号由工具箱右侧“清能网站账号”统一配置，上传工具只共享账号密码。首次执行“登录”或“开始上传”时自动建立自己的登录态；两种上传模式的独立目录见下文。网络不可达时检查内网、VPN、代理和 `baseUrl`。

## 批量上传模式

工具箱把上传单元、账单类型、回读选项和待上传文件放在同一区域，供执行前核对。

```sh
node scripts/upload-private-data.mjs --batch --unit 汕头 \
  --file "/path/日前,修订.xlsx" --file "/path/实时.xlsx"
```

- `--unit`：海风、鮀莲、归湖、东莞、汕头、海门（也接受 金平、潮州、潮安、谢岗 等别名）。
- `--file`：每个文件单独传参，可重复，文件名可含逗号；GUI 使用此格式。旧 `--files` 仍按逗号分隔。脚本按网站限制拆批（最多 12 个文件、合计 10MB）。
- `--summary-type formal|temporary`：上传月度结算单时使用，对应网站的“正式账单／临时账单”。
- `--power-source 北京东润环能|国能日新|南瑞|北京华软恒信|其他`：新能源单元上传原始功率预测数据时的“数据来源”。不传则只固定申报功率预测数据为“调度OPS平台”。
- `--no-verify`：跳过上传后的数据状态回读。
- `--date YYYY-MM-DD`：接口没回逐文件明细时，用它或文件名里的 `YYYYMMDD` 决定回读日期。
- `--login --batch`：只登录并保存批量上传自己的登录态。

上传直接 `POST /gdfire/api/data/personal/import`（multipart，`files` 字段重复出现，另带 `personalDataTypeSourceMap`），不经过“点按钮选文件”的界面操作；日志会打印实际调用的接口、HTTP 状态和本批文件数。响应须为结果数组，或带 `T200` 成功码及结果数组的对象；明细须含日期和数据类型，`detail` 非空表示导入失败。空数组或明细不足只表示“提交成功、结果未确认”，不计为全部文件成功。失败即停止后续批次，报告已完成批次及文件名，并标明当前批次是否可能已提交；核对后只选择未完成文件重传。上传后的回读只输出一行已上传条数汇总，不逐条列出当日其它未上传的数据项。

`personalDataTypeSourceMap` 是“数据类型 → 来源编码”的 JSON：新能源单元固定带 `DECLARE_POWER_PREDICT: DISPATCH_OPS_PLATFORM`，原始功率预测数据按 `--power-source` 填 `RAW_POWER_PREDICT`（东润 `BEIJING_DR_HN`、国能日新 `GUO_HN_RI_XIN`、南瑞 `NAN_RUI`、华软 `BEIJING_HR_HX`、其他 `OTHER`）。

## 查询数据状态

```sh
node scripts/upload-private-data.mjs --status --unit 汕头 --date 2026-11-05
```

只读，不写入。走页面同款 `GET /gdfire/api/data/personal?startTime=&endTime=&currentTime=&dataTypes=TRADE&dataTypes=POWER_GENERATE&dataTypes=MONTH`（三类要重复传，用逗号串会被接口拒绝），逐条打印数据项、包含机组、数据来源、`已上传／未上传` 与更新时间；日期默认取北京时间当天。

账号由工具箱统一配置。两条上传路径各自保留独立的 `auth_state.json`、锁文件和浏览器目录，可以并行运行：

```text
auth_state.json / auth_state.json.lock / .browser-profile-uploader/   # 目录模式
.batch-upload/auth_state.json / .batch-upload/.browser-profile/                     # 批量上传
```

真实配置及登录态保存在本地忽略目录，不进入版本控制。

目录预览和上传明确排除名称含“节点电价”的 Excel，避免将断面分析的节点价格文件作为私有数据上传。手工批量选择仍按用户明确选择的文件提交。状态回读的已上传总数仅供参考，不能据此证明本次每个文件导入成功。
