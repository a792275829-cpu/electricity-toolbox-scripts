# 桌面构建与发布

桌面端架构、日常调试与运行目录见 [desktop.md](desktop.md)；本文件是本地构建、GitHub 发布、增量补丁与安装包体积控制的唯一细则文档。

## 本地构建与发布步骤

Apple 芯片原生构建机（需 `uv`、Node/npm、Rust 与根 `.venv`）执行：

```sh
.venv/bin/python packaging/macos/prepare_payload.py --target aarch64-apple-darwin
.venv/bin/python packaging/macos/build_gpui_app.py
.venv/bin/python packaging/macos/build_dmg.py desktop/gpui-pilot/target/release/bundle/macos/电力工具箱.app --output dist
```

## GitHub 正式发布

构建使用 `macos-15` arm64，最低部署 macOS 14。GitHub 仓库全名必须与更新器的 `REPOSITORY` 完全一致，旧版客户端使用 `a792275829-cpu/electricity-toolbox-scripts`。`main` 允许日常直推，禁止强推和删除。正式 `v*` 标签禁止移动或删除，使用附注标签。临时分支使用 `codex/*`。保持 Immutable Releases 启用，新正式发布的标签和附件由 GitHub 锁定。

| 版本 | 适用变更 | 更新方式 |
| --- | --- | --- |
| 修订版 `0.1.40 → 0.1.41` | 缺陷修复、性能或兼容性改进 | `delta` 生成直达补丁并始终发布完整 DMG。必要时可用 `full` 重设基线 |
| 次版本 `0.1.40 → 0.2.0` | 关键功能、较大界面或工作流调整 | `full`，修订号归零 |
| 主版本 `0.x.x → 1.0.0` | 重大架构、数据契约或不兼容变更 | `full`，次版本号和修订号归零 |

1. 日常把具体变更记入 `CHANGELOG.md` 的 `未发布`。定版时执行 `version.py set X.Y.Z --notes "变更内容" --highlight "要点一" --highlight "要点二" --highlight "要点三"`。使用 `.venv/bin/python packaging/macos/version.py` 调用脚本，每条变更 ≤ 200 字，发布要点 3–6 条、每条 ≤ 120 字，记录不得重复。日志保留最近三个正式版本。
2. 执行 `version.py check --tag vX.Y.Z --require-notes`，提交并推送到 `main`。等待这次提交的 Desktop checks 通过。运行器分配失败时重跑原 SHA 的检查。
3. 仓库所有者在 Actions 的 **Desktop release**（`desktop-publish.yml`）选择 `main`，输入正式标签、40 位提交 SHA 和更新方式。工作流按仓库串行，核对实际仓库、操作者、`main`、对应 CI、版本递增与标签指向。版本使用无前导零的 `X.Y.Z`，并高于已公开的最高正式版本。
4. 只有发布任务具有写权限，由它创建附注标签和草稿。只读构建任务确认草稿后运行完整测试、构建 DMG，并从最多三个近期同系列历史 DMG 生成直达补丁，逐个实测还原和验签。构建失败可使用原 SHA 和原更新方式重试，源码有变化则使用更高版本号。
5. 发布任务核对草稿附件、校验文件及补丁索引后才设为 Latest。发布后回读公开 Latest、附件锁定状态、校验文件、索引和客户端更新检测。测试或附件校验失败时草稿保留，正式版保持原状。公开回读失败需检查发布状态并按下节处置。

## 回滚与紧急修复

- 增量处理失败时客户端回退完整 DMG。替换应用后，新进程须在 120 秒内完成桌面初始化，并通过 Python 服务回传相同版本。进程提前退出、结果无效或超时时恢复上一版，自动更新辅助进程重新打开旧应用。安装失败日志位于 `~/Applications/.toolbox-update/startup-*.log` 或自动更新结果记录给出的路径。
- 更新成功后，上一版保留在 `~/Applications/.toolbox-update/previous.app`。若确认启动后出现崩溃，退出工具箱，将当前应用移到单独位置，再用保留的应用恢复原安装路径。业务数据按 [桌面端恢复说明](desktop.md#用户运行目录-v3) 处理。若涉及数据迁移，先单独备份现有业务数据，再用对应迁移前备份恢复。
- 已公开版本存在重大缺陷时，在 GitHub Releases 将上一稳定版设为 Latest，并确认公开 `releases/latest` 和应用内更新检查均返回稳定版。客户端只接受更高版本，已升级用户通过本地备份恢复，或安装更高版本的紧急修复。紧急修复可选择 `full` 跳过问题版本的补丁历史；保留原正式标签和附件用于追溯。
- 当前应用采用临时签名验证应用完整性，正式来源由仓库、附件摘要和不可变发布约束。接入 Apple Developer ID 和公证时，先配置签名证书及公证凭据，再对签名后的应用生成补丁和 DMG，并在干净 Mac 上验证 Gatekeeper。

## 脚本与资源职责（`packaging/macos/`）

| 文件 | 职责 |
| --- | --- |
| `build_support.py` / `prepare_payload.py` | 干净导出源码、隐私排除、锁定依赖构建运行环境与浏览器；`REQUIRED_RUNTIME_ASSETS` 校验必备模板、字体、日历与 [共用应用图标](../desktop/assets/README.md) |
| `prepare_workspace.py` / `workspace_layout.py` | 托管 `app/` 安装升级与本地修改冲突保护；旧混合目录与旧中文数据键迁移至 v3（按 `tool_id` 组织）（见 [desktop.md](desktop.md#用户运行目录-v3)） |
| `migrate_forecast_data.py` / `migrate_samples.py` | 迁入预测数据总表或独立测试样例（校验哈希、保留已有改动，不入源码发行包） |
| `version.py` | 统一版本与 `CHANGELOG.md`；`check --release-notes` 仅导要点并拼接 `packaging/macos/release_notes.md` |
| `build_gpui_app.py` | 使用锁定的 Rust 依赖构建原生界面，装配并验签 macOS 应用包 |
| `build_dmg.py` / `install_user_app.py` | 生成用户安装 DMG，验签并等待桌面和 Python 服务就绪，失败回滚，成功保留上一版 |
| `build_updates.py` / `desktop/python/delta_update.py` | 为最近三版生成增量补丁，并继承仍可用的公开历史附件；客户端选总下载量最小路径，失败回退完整 DMG；跨主/次版本或 `--full-only` 重设基线 |
| `validate_installer.py` / `transfer_asset.py` | 发布前核对 DMG/补丁/索引与 GitHub SHA-256；大包直传中断时用 `transfer_asset.py` 分片补传至 `logs/release-<tag>/transfer/` |
| `requirements-macos.lock` / `requirements-build-macos.lock` | 锁定发行 Python 依赖哈希与构建机字体子集化 wheel |

- **预测总表可选种子**：构建机存在总表（或经 `--forecast-workbook` / `FORECAST_MASTER_WORKBOOK` / `FORECAST_MASTER_URL`+`SHA256` 显式指定）时写入 `payload/defaults/`；未内置时首次运行预测按 `initialDate` 从接口补齐。
- **`dist/` 白名单**：仅放 `ElectricityToolbox-<版本>-apple-silicon.dmg` 及 `.sha256`、`updates/`、`macos-build/`、迁移 `*.zip`；发布日志与分片放 `logs/release-<tag>/`。
- **补丁本地验证**：构建当前 DMG 后执行 `build_updates.py <当前.app> --base-app <只读旧版.app> --no-fetch-history --output dist`；旧包一律从 GitHub Releases 下载。

应用名、标识、版本、最低部署版本和签名设置位于 `packaging/macos/app.json`。源码版和离线样例读取这里的版本，发行版将同一版本写入应用包与运行时清单。

## 安装包体积控制

用 `du -sk <应用路径.app>` 比较应用体积。DMG 分块压缩会引入波动。耗时和内存对比见[安装包性能对比](engineering.md#维护验证与清理tooling)。

- **`prune_runtime.py`**：签名前移除独立 `runtime/node`（JS 复用 Playwright 轮子自带 `driver/node`）、`pip`/`setuptools`/`_distutils_hack`/`ensurepip`、Tcl/Tk、Python 头文件与明确列出的测试目录（保留 NumPy 测试树、许可证与元数据），硬链接 `python3`/`python` 到 `python3.11`，产出 `payload/runtime-pruning.json` 并由 `validate_runtime.py` 离线验签。
- **运行依赖**同时保留 Chromium 和 `chromium_headless_shell`，避免无头任务改用完整浏览器后增加并发内存开销。保留 sklearn、scipy 和无损的 `tools/analysis/section_500kv/wiring_diagram.png`。
- **`subset_font.py`** 按 GB2312、模块源码非 ASCII 字符、ASCII 和 FreeType 参考字形裁剪兜底中文字体，保留可变字重轴。缺少 `fontTools` 或业务截图字形不一致时使用完整字体。
- **`forecast_seed.py`** 仅在打包阶段将首次安装总表裁为近 12 个月、模型读取的 13 列并回读校验，保留仓库原表。
- **镜像压缩**使用 `desktop/python/installer_image.py` 中的格式常量。发布 DMG 使用 `RELEASE_FORMAT`（LZMA，`ULMO`），应用内增量更新本地重建使用 `LOCAL_FORMAT`（`ULFO`）。
