# 上传集团每日数据

工具箱“上传与写入 → 上传集团每日数据”。上传能销与省内日报数据到集团系统并自动新建集团日报（已提交数据先核对网站状态，未提交文件与未开始日报步骤可跳过；外部写入开始后勿重复启动）。

## 业务与数据契约

- **省内数据内置模板**：界面仅选能销 Excel（默认自动匹配 `tools/publishing/group_upload/` 中 `D-2` 最新能销文件），省内数据固定从内置模板 `templates/省内数据模板.xlsx`（随源码与桌面资源发布，打包前检查存在、不迁入用户数据目录）生成，按能销文件名日期写入“省内数据”工作表 `A2:K2`，输出至能销目录 `广东-省内数据-YYYYMMDD.xlsx`（命令行仍支持传入自定义省内文件）。
- **单元格与回读规则**：模板保留 `A:K` 字段顺序、数字格式与 `D2:K2` 默认内容（含比例字段字符串值与空值），仅清空 `A2`/`B2` 上传前按接口填入；`C2` 为公式时替换容量项并计算为数值，已是数值时保留原值（内置模板 `C2` 为样例数值，不推测重建公式）。`A2` 日期、`B2` 台数、`C2` 数值及数字格式回读一致后才提交。
- **状态核对**：接口与浏览器上传前后均查询日报状态，按日期、广东省 `provinceId=44` 与类型筛选（兼容 `dataItemName`/`groupDataType` 枚举与 `dataType` 中文名）。目标记录缺项、重复、类型冲突、状态无效或查不到时停止，不继续新建日报；空列表表示未上传，提交后必须查到 `dataStatus=1`。正常保持不覆盖已有数据，需覆盖时显式开启。

## 配置与登录态

无独立 `config.json`（接口上传默认无界面，浏览器模式由 `--headless`/`--browser` 控制）。复用清能统一账号（缺省回退 `tools/collection/online_energy/config.json`）；独立维护 `auth_state.json`、锁与 `.browser-profile/`。

## 命令行与测试

```bash
.venv/bin/python tools/publishing/group_upload/upload_daily_report.py "广东-能销数据-20261115.xlsx"
.venv/bin/python tools/publishing/group_upload/upload_daily_report.py --login
```

`--headless`/`--browser` 切换无界面或浏览器上传，`--force` 覆盖当天已上传数据，`--skip-report` 仅上传不建日报，`--smoke-report` 仅验证进入日报管理页。测试：`tooling/run_tests.py --suite group`。
