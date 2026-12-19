use super::*;
use crate::view::{Palette, button, column, line, overlay};
use gpui_kit::component::input::Input;
use std::{fs, path::Path, time::Duration};

pub struct SystemPanel {
    username: Entity<InputState>,
    password: Entity<InputState>,
    loaded: bool,
    saving: bool,
    credentials: Value,
    diagnostics: Value,
    release: Value,
    version_status: String,
    pub installing: bool,
    job: String,
}

impl SystemPanel {
    pub fn new(window: &mut Window, cx: &mut Context<Pilot>) -> Self {
        Self {
            username: cx.new(|cx| InputState::new(window, cx).placeholder("账号")),
            password: cx.new(|cx| InputState::new(window, cx).placeholder("密码").masked(true)),
            loaded: false,
            saving: false,
            credentials: Value::Null,
            diagnostics: Value::Null,
            release: Value::Null,
            version_status: String::new(),
            installing: false,
            job: String::new(),
        }
    }
}

impl Pilot {
    pub fn open_system(&mut self, window: &Window, cx: &mut Context<Self>) {
        self.status = true;
        cx.notify();
        if self.offline || self.system.loaded || self.system.saving {
            return;
        }
        self.system.saving = true;
        self.call(
            "ui.credentials.load",
            json!({}),
            window,
            cx,
            |view, result, window, cx| {
                view.system.saving = false;
                match result {
                    Ok(saved) => {
                        view.system.loaded = true;
                        view.system.username.update(cx, |input, cx| {
                            input.set_value(text(&saved["username"]), window, cx)
                        });
                        view.system.password.update(cx, |input, cx| {
                            input.set_value(text(&saved["password"]), window, cx)
                        });
                        view.check_account("ui.credentials.status", window, cx);
                    }
                    Err(error) => view.error = error,
                }
            },
        );
    }

    fn save_account(&mut self, window: &Window, cx: &mut Context<Self>) {
        let username = self.system.username.read(cx).value();
        let password = self.system.password.read(cx).value();
        if username.trim().is_empty() || password.is_empty() {
            self.system.credentials = json!({"text":"请填写账号和密码。"});
            cx.notify();
            return;
        }
        self.system.saving = true;
        self.call(
            "ui.credentials.save",
            json!({"username":username.as_ref(),"password":password.as_ref()}),
            window,
            cx,
            |view, result, window, cx| {
                view.system.saving = false;
                match result {
                    Ok(status) => {
                        view.system.credentials = status;
                        view.check_account("ui.credentials.verify", window, cx);
                    }
                    Err(error) => view.system.credentials = json!({"text":error}),
                }
            },
        );
    }

    fn check_account(&self, method: &'static str, window: &Window, cx: &Context<Self>) {
        self.call(method, json!({}), window, cx, |view, result, window, cx| {
            view.system.credentials = result.unwrap_or_else(|error| json!({"text": error}));
            if view.system.credentials["running"] == true {
                cx.spawn_in(window, async move |view, cx| {
                    cx.background_executor().timer(Duration::from_secs(1)).await;
                    let _ = view.update_in(cx, |view, window, cx| {
                        view.check_account("ui.credentials.status", window, cx)
                    });
                })
                .detach();
            }
        });
    }

    pub fn system_panel(&self, p: Palette, cx: &Context<Self>) -> impl IntoElement {
        let installed = std::env::current_exe().ok().is_some_and(|path| {
            path.ancestors()
                .any(|parent| parent.extension().is_some_and(|ext| ext == "app"))
        });
        let blocked = !self.system.loaded || self.system.saving || self.system.installing;
        let mut content = column().gap_3();
        if !self.offline {
            content =
                content
                    .child("清能网站账号")
                    .child(
                        Input::new(&self.system.username)
                            .disabled(blocked)
                            .aria_label("清能账号"),
                    )
                    .child(
                        Input::new(&self.system.password)
                            .disabled(blocked)
                            .aria_label("清能密码"),
                    )
                    .child(
                        line()
                            .gap_2()
                            .child(
                                button("save-account", "保存并验证", p, true, blocked).on_click(
                                    cx.listener(move |view, _, window, cx| {
                                        if !blocked {
                                            view.save_account(window, cx);
                                        }
                                    }),
                                ),
                            )
                            .child(
                                button(
                                    "check-account",
                                    "重新验证",
                                    p,
                                    false,
                                    blocked || self.system.credentials["running"] == true,
                                )
                                .on_click(cx.listener(
                                    move |view, _, window, cx| {
                                        if !blocked && view.system.credentials["running"] != true {
                                            view.check_account("ui.credentials.verify", window, cx);
                                        }
                                    },
                                )),
                            )
                            .when(self.system.credentials["running"] == true, |bar| {
                                bar.child(
                                    button("cancel-account", "停止验证", p, false, false).on_click(
                                        cx.listener(|view, _, window, cx| {
                                            view.check_account("ui.credentials.cancel", window, cx);
                                        }),
                                    ),
                                )
                            }),
                    )
                    .child(text(&self.system.credentials["text"]).to_owned())
                    .child(
                        line()
                            .gap_2()
                            .child(button("diagnostics", "运行诊断", p, false, false).on_click(
                                cx.listener(|view, _, window, cx| {
                                    view.call(
                                        "ui.diagnostics",
                                        json!({}),
                                        window,
                                        cx,
                                        |view, result, _, _| {
                                            view.system.diagnostics = result
                                                .unwrap_or_else(|error| json!({"summary":error}));
                                        },
                                    );
                                }),
                            ))
                            .when(installed, |bar| {
                                bar.child(
                                    button(
                                        "updates-check",
                                        "检查更新",
                                        p,
                                        false,
                                        self.system.installing,
                                    )
                                    .on_click(cx.listener(
                                        |view, _, window, cx| {
                                            if !view.system.installing {
                                                view.check_updates(window, cx);
                                            }
                                        },
                                    )),
                                )
                            })
                            .when(
                                !self.system.release.is_null() && !self.system.installing,
                                |bar| {
                                    bar.child(
                                        button("updates-install", "开始更新", p, true, false)
                                            .on_click(cx.listener(|view, _, window, cx| {
                                                view.confirm_install(window, cx);
                                            })),
                                    )
                                },
                            )
                            .when(
                                self.system.installing && !self.system.job.is_empty(),
                                |bar| {
                                    bar.child(
                                        button("updates-cancel", "取消下载", p, false, false)
                                            .on_click(cx.listener(|view, _, window, cx| {
                                                view.call(
                                                    "cancel",
                                                    json!({"task_id":view.system.job}),
                                                    window,
                                                    cx,
                                                    |view, result, _, _| {
                                                        if let Err(error) = result {
                                                            view.system.version_status = error;
                                                        }
                                                    },
                                                );
                                            })),
                                    )
                                },
                            ),
                    )
                    .child(self.system.version_status.clone())
                    .child(text(&self.system.diagnostics["summary"]).to_owned())
                    .children(
                        rows(&self.system.diagnostics["issues"])
                            .iter()
                            .map(|issue| {
                                format!("{} · {}", text(&issue["name"]), text(&issue["detail"]))
                            }),
                    );
        }
        overlay(p).child(
            column()
                .w(px(570.))
                .max_h(px(520.))
                .p_4()
                .gap_3()
                .bg(rgb(p.surface))
                .rounded(px(10.))
                .child(
                    line()
                        .justify_between()
                        .child(if self.offline {
                            "离线样例"
                        } else {
                            "工具箱状态"
                        })
                        .child(button("close-system", "关闭", p, false, false).on_click(
                            cx.listener(|view, _, _, cx| {
                                view.status = false;
                                cx.notify();
                            }),
                        )),
                )
                .child(format!(
                    "v{} · {} 个后台任务",
                    text(&self.boot["version"]),
                    rows(&self.tasks).iter().filter(|task| active(task)).count()
                ))
                .child(
                    column()
                        .id("running-tasks")
                        .max_h(px(155.))
                        .overflow_y_scroll()
                        .gap_1()
                        .children(rows(&self.tasks).iter().rev().map(|task| {
                            let owner = text(&task["tool_id"]).to_owned();
                            let id = text(&task["id"]).to_owned();
                            let mut row = line().gap_2().justify_between().child(format!(
                                "{} · {}",
                                text(&task["name"]),
                                crate::view::task_label(text(&task["state"]))
                            ));
                            if !owner.is_empty() {
                                row = row.child(
                                    button(
                                        SharedString::from(format!("task-{id}")),
                                        "打开工具",
                                        p,
                                        false,
                                        false,
                                    )
                                    .on_click(cx.listener(
                                        move |view, _, window, cx| {
                                            view.navigate(&owner, window, cx)
                                        },
                                    )),
                                );
                            }
                            row
                        })),
                )
                .child(
                    column()
                        .id("system-content")
                        .min_h_0()
                        .overflow_y_scroll()
                        .child(content),
                ),
        )
    }

    fn check_updates(&mut self, window: &Window, cx: &Context<Self>) {
        self.system.version_status = "正在检查更新…".into();
        self.call(
            "updates.check",
            json!({}),
            window,
            cx,
            |view, result, window, cx| match result {
                Ok(_) => view.poll_updates(window, cx),
                Err(error) => view.system.version_status = error,
            },
        );
    }

    fn poll_updates(&self, window: &Window, cx: &Context<Self>) {
        self.call(
            "updates.status",
            json!({}),
            window,
            cx,
            |view, result, window, cx| match result {
                Ok(state) if state["checking"] == true => {
                    cx.spawn_in(window, async move |view, cx| {
                        cx.background_executor()
                            .timer(Duration::from_millis(350))
                            .await;
                        let _ =
                            view.update_in(cx, |view, window, cx| view.poll_updates(window, cx));
                    })
                    .detach();
                }
                Ok(state) => {
                    view.system.release = state["release"].clone();
                    view.system.version_status = if let Some(error) = state["error"].as_str() {
                        error.into()
                    } else if state["release"].is_null() {
                        "当前已是最新版本".into()
                    } else {
                        format!("发现新版本 v{}", text(&state["release"]["version"]))
                    };
                }
                Err(error) => view.system.version_status = error,
            },
        );
    }

    fn confirm_install(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.system.installing
            || self.submitting
            || rows(&self.tasks).iter().any(active)
            || self.wps.draft.is_some()
            || self.editor.is_some()
            || self.topology_open
        {
            self.system.version_status = "请先结束当前任务或关闭编辑器。".into();
            cx.notify();
            return;
        }
        let version = text(&self.system.release["version"]).to_owned();
        let ask = window.prompt(
            PromptLevel::Warning,
            "开始更新",
            Some("将下载、校验并安装更新。安装时工具箱会自动退出并重启。"),
            &["开始更新", "取消"],
            cx,
        );
        cx.spawn_in(window, async move |view, cx| {
            if ask.await != Ok(0) { return; }
            let Some(backend) = view.update_in(cx, |view, _, cx| {
                if view.system.installing || view.submitting || rows(&view.tasks).iter().any(active) { return None; }
                view.system.installing = true;
                view.system.version_status = "正在准备下载…".into();
                cx.notify();
                Some(view.backend.clone())
            }).ok().flatten() else { return; };
            let outcome = async {
                let service = backend.clone();
                let job = cx.background_spawn(async move {
                    service.request("ui.credentials.cancel", json!({}))?;
                    service.request("updates.reserve", json!({}))?;
                    service.request("updates.download", json!({"version":version}))
                }).await?;
                let _ = view.update_in(cx, |view, _, cx| {
                    view.system.job = text(&job).into();
                    view.system.version_status = "正在下载并校验更新…".into();
                    cx.notify();
                });
                let output = wait_job(&backend, &job, cx).await?;
                let _ = view.update_in(cx, |view, _, cx| {
                    view.system.job.clear();
                    view.system.version_status = "正在准备自动安装…".into();
                    cx.notify();
                });
                let service = backend.clone();
                let install = cx.background_spawn(async move {
                    let status = service.request("updates.status", json!({}))?;
                    service.request("updates.prepare_install", json!({"version":status["release"]["version"], "path":output["outputs"][0]}))
                }).await?;
                wait_job(&backend, &install, cx).await?;
                let service = backend.clone();
                cx.background_spawn(async move { service.request("updates.commit_install", json!({})) }).await
            }.await;
            if let Err(error) = outcome {
                cx.background_spawn(async move { let _ = backend.request("updates.abort", json!({})); }).await;
                let _ = view.update_in(cx, |view, _, cx| {
                    view.system.installing = false;
                    view.system.job.clear();
                    view.system.version_status = error;
                    cx.notify();
                });
            } else {
                let _ = view.update_in(cx, |view, window, cx| view.shutdown(window, cx));
            }
        }).detach();
    }
}

async fn wait_job(
    backend: &Arc<Backend>,
    id: &Value,
    cx: &mut AsyncWindowContext,
) -> Result<Value, String> {
    loop {
        let backend = backend.clone();
        let tasks = cx
            .background_spawn(async move { backend.request("tasks", json!({})) })
            .await?;
        let task = rows(&tasks)
            .iter()
            .find(|task| task["id"] == *id)
            .ok_or("未找到更新任务")?;
        if !active(task) {
            return if task["state"] == "succeeded" {
                Ok(task["result"].clone())
            } else {
                Err(task["error"].as_str().unwrap_or("更新已取消").into())
            };
        }
        cx.background_executor()
            .timer(Duration::from_millis(350))
            .await;
    }
}

pub fn source_command(root: &Path, home: &Path) -> Result<Command, String> {
    let python = root.join(".venv/bin/python");
    let data = home.join("data");
    let setup = Command::new(&python)
        .args(["-B"])
        .arg(root.join("packaging/tauri/workspace_layout.py"))
        .arg(home)
        .output()
        .map_err(|error| error.to_string())?;
    if !setup.status.success() {
        return Err(String::from_utf8_lossy(&setup.stderr).into_owned());
    }
    let spec = fs::read(root.join("desktop/src-tauri/tauri.conf.json"))
        .map_err(|error| error.to_string())?;
    let spec: Value = serde_json::from_slice(&spec).map_err(|error| error.to_string())?;
    let mut command = python_command(
        &python,
        root,
        &root.join("desktop/python/service_bridge.py"),
        text(&spec["version"]),
    );
    command
        .env("TOOLBOX_DATA_ROOT", data)
        .env_remove("TOOLBOX_APP_BUNDLE")
        .env_remove("TOOLBOX_PORTABLE")
        .env_remove("TOOLBOX_WEBVIEW_PILOT_FIXTURE");
    Ok(command)
}

pub fn installed_command() -> Result<Command, String> {
    let executable = std::env::current_exe().map_err(|error| error.to_string())?;
    let bundle = executable
        .ancestors()
        .find(|path| path.extension().is_some_and(|ext| ext == "app"))
        .ok_or("请通过应用包或源码启动脚本运行电力工具箱。")?;
    let contents = bundle.join("Contents");
    let resources = contents.join("Resources/payload");
    let runtime = resources.join("runtime");
    let python = runtime.join("python/bin/python3");
    let default_home = PathBuf::from(std::env::var_os("HOME").ok_or("无法定位用户目录")?)
        .join("Library/Application Support/com.electricity.toolbox");
    let home = std::env::var_os("TOOLBOX_APP_HOME")
        .map(PathBuf::from)
        .unwrap_or(default_home);
    let setup = Command::new(&python)
        .args(["-I", "-B"])
        .arg(resources.join("bootstrap/prepare_workspace.py"))
        .arg(&resources)
        .arg(&home)
        .arg("--managed")
        .output()
        .map_err(|error| error.to_string())?;
    if !setup.status.success() {
        return Err(String::from_utf8_lossy(&setup.stderr).into_owned());
    }
    let version = Command::new("/usr/libexec/PlistBuddy")
        .args(["-c", "Print :CFBundleShortVersionString"])
        .arg(contents.join("Info.plist"))
        .output()
        .map_err(|error| error.to_string())?;
    if !version.status.success() {
        return Err("无法读取应用版本".into());
    }
    let root = home.join("app");
    let mut command = python_command(
        &python,
        &root,
        &root.join("desktop/python/service_bridge.py"),
        String::from_utf8_lossy(&version.stdout).trim(),
    );
    let node = runtime.join("node/bin/node");
    if node.is_file() {
        command.env("TOOLBOX_NODE", node);
    } else {
        command.env_remove("TOOLBOX_NODE");
    }
    command
        .env("TOOLBOX_DATA_ROOT", home.join("data"))
        .env("TOOLBOX_APP_BUNDLE", bundle)
        .env("TOOLBOX_PORTABLE", "1")
        .env("PLAYWRIGHT_BROWSERS_PATH", runtime.join("ms-playwright"))
        .env_remove("TOOLBOX_WEBVIEW_PILOT_FIXTURE");
    Ok(command)
}

pub fn health_receipt(version: &str) -> Result<(), String> {
    let Some(path) = std::env::var_os("TOOLBOX_UPDATE_HEALTH_FILE") else {
        return Ok(());
    };
    let path = PathBuf::from(path);
    let temporary = path.with_extension("tmp");
    fs::write(
        &temporary,
        json!({"version":version, "pid":std::process::id()}).to_string(),
    )
    .map_err(|e| e.to_string())?;
    fs::rename(temporary, path).map_err(|e| e.to_string())
}
