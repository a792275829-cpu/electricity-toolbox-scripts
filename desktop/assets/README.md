# 共用应用图标

`app-icon-original.png` 保留用户提供的原图。`app-icon.png` 是正式图标，外围为透明留白，主体约占画布的 80%，使 Dock 中的视觉大小与其他 macOS 应用接近。更换图案时保留这层透明留白，不要将主体放大到铺满画布。

`app-icon-256.png` 用于根 README 展示与 256 像素预览；`app-icon.icns` 用于 GPUI 应用包与 macOS Dock。这两个文件从正式图标生成，保留透明通道。

当前正式图标采用用户确认的白色版本：屏幕、背景和椅子改为白色，保留人物、中文文字和彩色图表；`app-icon-original.png` 继续保留最初的深蓝底参考图。

更换正式图标后，运行 `.venv/bin/python packaging/macos/build_icons.py`。脚本使用 macOS `sips` 按完整画布缩放生成 PNG，并用 `iconutil` 从标准 `.iconset` 生成 ICNS；不裁剪透明留白。256 像素预览同步到 `app-icon-256.png`。重启开发应用加载新图标；此步骤只生成 macOS 图标，不制作安装包。

`social-preview.png` 为 `1280×640` 的 GitHub 仓库社交分享封面图（macOS 浅色极简风，基于正式图标 `app-icon.png` 渲染），用于在 GitHub 仓库 `Settings → General → Social preview` 上传展示。
