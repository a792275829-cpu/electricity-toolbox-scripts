---
name: browser-auth-ops
description: 清能/WPS 浏览器自动化、登录态与文件锁隔离（auth_state.json / .browser-profile）、跨工具回归与脱敏排障规范。修改抓取、登录、上传或浏览器相关逻辑时加载。
---

# 浏览器、登录态与并发隔离规范

## 隔离硬底线

- `上网电量抓取`、`市场表更新`、`集团每日上传`、`500kV断面分析`（检修采集）及 WPS 写入工具各自独占自己的 `auth_state.json`、锁文件和 `.browser-profile/`（或专用 Chrome profile），严禁共享。
- 统一账号（`.toolbox/qingneng/config.json`，权限 `0600`）仅共用凭据读取，修改账号不得删除各工具已有登录态。
- 生成物、登录态、浏览器 profile、真实配置与 Cookie 严禁入 Git；日志和回复不得泄露凭据、Cookie 或敏感业务数据。

## 回归与排障

- 修改 `toolbox_shared/` 中的登录、锁、profile 或浏览器运行时逻辑后，须跨受影响工具做回归验证，并确认进程退出后无遗留 `.lock` 文件。
- 网页自动化或抓取故障排查时，保留首条有效异常、退出码和复现命令，便于快速定位。
- 公共账号与锁模块索引见 [docs/engineering.md](../../../docs/engineering.md)。
