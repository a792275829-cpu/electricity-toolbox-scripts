use super::*;
use crate::view::{Palette, button, column, line};
use gpui_kit::component::input;
use std::{fs, io::Write, os::unix::fs::OpenOptionsExt};

actions!(
    toolbox,
    [
        Settings,
        CloseMain,
        QuitApp,
        HideApp,
        Minimize,
        ShowTools,
        ShowTasks,
        ShowHelp,
        ToggleSidebar
    ]
);

pub fn menus(cx: &mut App, main: AnyWindowHandle, pilot: WeakEntity<Pilot>) {
    cx.bind_keys([
        KeyBinding::new("cmd-,", Settings, None),
        KeyBinding::new("cmd-w", CloseMain, None),
        KeyBinding::new("cmd-q", QuitApp, None),
        KeyBinding::new("cmd-h", HideApp, None),
        KeyBinding::new("cmd-m", Minimize, None),
        KeyBinding::new("cmd-k", ShowTools, None),
        KeyBinding::new("cmd-.", ShowTasks, None),
        KeyBinding::new("cmd-b", ToggleSidebar, None),
    ]);
    cx.set_menus([
        Menu::new("电力工具箱").items([
            MenuItem::action("设置…", Settings),
            MenuItem::separator(),
            MenuItem::action("隐藏电力工具箱", HideApp),
            MenuItem::action("退出电力工具箱", QuitApp),
        ]),
        Menu::new("文件").items([MenuItem::action("关闭窗口", CloseMain)]),
        Menu::new("编辑").items([
            MenuItem::os_action("撤销", input::Undo, OsAction::Undo),
            MenuItem::os_action("重做", input::Redo, OsAction::Redo),
            MenuItem::separator(),
            MenuItem::os_action("剪切", input::Cut, OsAction::Cut),
            MenuItem::os_action("复制", input::Copy, OsAction::Copy),
            MenuItem::os_action("粘贴", input::Paste, OsAction::Paste),
            MenuItem::os_action("全选", input::SelectAll, OsAction::SelectAll),
        ]),
        Menu::new("显示").items([
            MenuItem::action("显示或隐藏侧栏", ToggleSidebar),
            MenuItem::action("搜索工具", ShowTools),
            MenuItem::action("任务与诊断", ShowTasks),
        ]),
        Menu::new("窗口").items([MenuItem::action("最小化", Minimize)]),
        Menu::new("帮助").items([MenuItem::action("当前工具说明", ShowHelp)]),
    ]);
    cx.on_action(|_: &HideApp, cx| cx.hide());
    cx.on_action(|_: &Minimize, cx| {
        if let Some(w) = cx.active_window() {
            cx.defer(move |cx| {
                let _ = w.update(cx, |_, w, _| w.minimize_window());
            });
        }
    });
    macro_rules! route {
        ($action:ty,$handler:expr) => {{
            let pilot = pilot.clone();
            cx.on_action(move |_: &$action, cx| {
                let pilot = pilot.clone();
                cx.defer(move |cx| {
                    let _ = main.update(cx, |_, window, cx| {
                        let _ = pilot.update(cx, |v, cx| {
                            let handler: fn(&mut Pilot, &mut Window, &mut Context<Pilot>) =
                                $handler;
                            handler(v, window, cx);
                        });
                    });
                });
            });
        }};
    }
    route!(QuitApp, |v, w, c| {
        w.activate_window();
        v.close(w, c)
    });
    route!(Settings, |v, w, c| v.settings(w, c));
    route!(CloseMain, |v, w, c| {
        if let Some(other) = c.active_window().filter(|h| *h != w.window_handle()) {
            let _ = other.update(c, |_, w, _| w.remove_window());
        } else {
            v.close_window(w, c)
        }
    });
    route!(ShowTools, |v, w, c| {
        w.activate_window();
        if v.ready {
            v.open_commands(w, c);
        }
    });
    route!(ShowTasks, |v, w, c| {
        w.activate_window();
        if v.ready {
            v.open_system(w, c);
        }
    });
    route!(ShowHelp, |v, w, c| {
        w.activate_window();
        v.notes = true;
        c.notify();
    });
    route!(ToggleSidebar, |v, _, c| {
        v.collapsed = !v.collapsed;
        c.notify();
    });
}

pub fn appearance(prefs: &Value, cx: &App) {
    cx.set_window_appearance(match text(&prefs["theme"]) {
        "浅色" => Some(WindowAppearance::Light),
        "深色" => Some(WindowAppearance::Dark),
        _ => None,
    });
}

pub fn read(path: &PathBuf) -> Value {
    fs::read(path)
        .ok()
        .and_then(|s| serde_json::from_slice::<Value>(&s).ok())
        .filter(Value::is_object)
        .unwrap_or_else(|| json!({}))
}

pub fn write(path: &PathBuf, data: &Value) -> std::io::Result<()> {
    fs::create_dir_all(path.parent().unwrap())?;
    let temp = path.with_extension(uuid::Uuid::new_v4().to_string());
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&temp)?;
    file.write_all(data.to_string().as_bytes())?;
    fs::rename(temp, path)
}

struct Preferences {
    main: AnyWindowHandle,
    pilot: WeakEntity<Pilot>,
    prefs: Value,
    file: PathBuf,
    message: String,
}
impl Preferences {
    fn confirm_cleanup(&self, window: &mut Window, cx: &mut Context<Self>) {
        let prompt = window.prompt(
            PromptLevel::Warning,
            "清理往期任务记录及日志？",
            Some("保留本次运行记录和所有业务输出文件。"),
            &["取消", "清理"],
            cx,
        );
        let main = self.main;
        let pilot = self.pilot.clone();
        cx.spawn_in(window, async move |settings, cx| {
            if prompt.await != Ok(1) {
                return;
            }
            let _ = main.update(cx, |_, win, c| {
                let _ = pilot.update(c, |pilot, c| {
                    pilot.call(
                        "history.clear",
                        json!({}),
                        win,
                        c,
                        move |view, result, _, cx| {
                            if result.is_ok() {
                                view.history = json!([]);
                                view.logs.retain(|key, _| {
                                    rows(&view.tasks).iter().any(|t| t["id"] == *key)
                                });
                            }
                            let _ = settings.update(cx, |v, c| {
                                v.message = if result.is_ok() {
                                    "已清理往期记录".into()
                                } else {
                                    "清理失败，请检查后台状态".into()
                                };
                                c.notify();
                            });
                        },
                    );
                });
            });
        })
        .detach();
    }

    fn change(&mut self, key: &str, value: Value, cx: &mut Context<Self>) {
        self.prefs[key] = value;
        self.message = if write(&self.file, &self.prefs).is_ok() {
            String::new()
        } else {
            "无法保存设置，请检查目录权限".into()
        };
        let _ = self.pilot.update(cx, |v, c| {
            v.prefs = self.prefs.clone();
            c.notify();
        });
        if key == "theme" {
            appearance(&self.prefs, cx);
            cx.refresh_windows();
        }
        cx.notify();
    }
}
impl Render for Preferences {
    fn render(&mut self, w: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let p = Palette::new(w);
        let mut page = column()
            .id("settings-page")
            .overflow_y_scroll()
            .size_full()
            .bg(rgb(p.sidebar))
            .text_color(rgb(p.text))
            .text_size(px(13.))
            .p_5()
            .gap_3();
        for (title, items) in [
            (
                "通用",
                vec![
                    ("restore", "启动时恢复表单"),
                    ("bounds", "记住窗口位置和大小"),
                    ("background", "任务运行时关闭窗口转入后台"),
                ],
            ),
            (
                "通知",
                vec![
                    ("success", "后台任务成功"),
                    ("failure", "后台任务失败或取消"),
                ],
            ),
        ] {
            let mut group = column().bg(rgb(p.surface)).rounded(px(10.)).px_3();
            for (key, label) in items {
                let on = self.prefs[key] != false;
                group =
                    group.child(line().h(px(38.)).justify_between().child(label).child(
                        button(key, if on { "开启" } else { "关闭" }, p, on, false).on_click(
                            cx.listener(move |v, _, _, cx| v.change(key, json!(!on), cx)),
                        ),
                    ));
            }
            page = page
                .child(div().font_weight(FontWeight::SEMIBOLD).child(title))
                .child(group);
        }
        let mut theme = line().gap_2().child(div().flex_1().child("外观"));
        for choice in ["跟随系统", "浅色", "深色"] {
            theme = theme.child(
                button(
                    choice,
                    choice,
                    p,
                    self.prefs["theme"].as_str().unwrap_or("跟随系统") == choice,
                    false,
                )
                .on_click(cx.listener(move |v, _, _, cx| v.change("theme", json!(choice), cx))),
            );
        }
        let bytes = self
            .file
            .with_file_name("history.sqlite3")
            .metadata()
            .map(|m| m.len())
            .unwrap_or(0);
        let mut links = line().gap_2();
        for (label, tab) in [
            ("清能账号", system::SystemTab::Account),
            ("更新与诊断", system::SystemTab::Diagnostics),
            ("任务历史", system::SystemTab::Tasks),
        ] {
            links = links.child(button(label, label, p, false, false).on_click(cx.listener(
                move |v, _, w, cx| {
                    let _ = v.main.update(cx, |_, win, c| {
                        win.activate_window();
                        let _ = v.pilot.update(c, |pilot, c| {
                            pilot.system.tab = tab;
                            pilot.open_system(win, c);
                        });
                    });
                    w.remove_window();
                },
            )));
        }
        page.child(theme)
            .child(div().font_weight(FontWeight::SEMIBOLD).child("数据管理"))
            .child(
                line()
                    .justify_between()
                    .child(format!(
                        "任务 30 天 · 日志 7 天 · {:.1} MB",
                        bytes as f64 / 1048576.
                    ))
                    .child(
                        button("clean", "清理历史…", p, false, false)
                            .on_click(cx.listener(|v, _, w, c| v.confirm_cleanup(w, c))),
                    ),
            )
            .child(links)
            .child(div().text_color(rgb(p.muted)).child(self.message.clone()))
    }
}
impl Pilot {
    pub(crate) fn settings(&mut self, window: &Window, cx: &mut Context<Self>) {
        if let Some(w) = self.settings_window
            && w.update(cx, |_, w, _| w.activate_window()).is_ok()
        {
            return;
        }
        let main = window.window_handle();
        let pilot = cx.weak_entity();
        let prefs = self.prefs.clone();
        let file = self.directory.join("preferences.json");
        let options = WindowOptions {
            window_bounds: Some(WindowBounds::Windowed(Bounds::centered(
                None,
                size(px(490.), px(580.)),
                cx,
            ))),
            window_min_size: Some(size(px(450.), px(520.))),
            titlebar: Some(TitlebarOptions {
                title: Some("设置".into()),
                ..Default::default()
            }),
            ..Default::default()
        };
        let result = gpui_kit::open_window(options, cx, move |_, cx| {
            cx.new(|_| Preferences {
                main,
                pilot,
                prefs,
                file,
                message: String::new(),
            })
        });
        cx.spawn(async move |view, cx| {
            let loaded = result.await;
            let _ = view.update(cx, |v, c| {
                match loaded {
                    Ok((w, _)) => v.settings_window = Some(w),
                    Err(e) => v.error = e.to_string(),
                }
                c.notify();
            });
        })
        .detach();
    }
    pub fn close_window(&mut self, w: &mut Window, cx: &mut Context<Self>) {
        if self.prefs["background"] != false
            && !self.system.installing
            && (self.submitting || rows(&self.tasks).iter().any(active))
        {
            cx.hide();
        } else {
            self.close(w, cx);
        }
    }
    pub fn notify_finished(&self, event: &Value, w: &Window, cx: &Context<Self>) {
        let success = event["state"] == "succeeded";
        if w.is_window_active() || self.prefs[if success { "success" } else { "failure" }] == false
        {
            return;
        }
        let message = format!(
            "{} · {}",
            text(&event["name"]),
            view::task_label(text(&event["state"]))
        );
        cx.background_spawn(async move {
            let _ = Command::new("/usr/bin/osascript")
                .args([
                    "-e",
                    "on run argv",
                    "-e",
                    "display notification (item 1 of argv) with title \"电力工具箱\"",
                    "-e",
                    "end run",
                    &message,
                ])
                .status();
        })
        .detach();
    }
}
