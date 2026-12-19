use serde_json::{json, Value};
use std::{
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::Duration,
};
use tauri::{
    menu::{Menu, MenuItem, Submenu},
    tray::TrayIconBuilder,
    Emitter, Manager,
};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;
use toolbox_desktop_rpc::{python_command, Backend, Notice, DISCONNECTED_MESSAGE};

fn webview_pilot() -> bool {
    cfg!(debug_assertions) && std::env::var("TOOLBOX_WEBVIEW_PILOT").as_deref() == Ok("1")
}

fn comparison_mode() -> bool {
    cfg!(feature = "gpui-comparison")
        && std::env::var("TOOLBOX_DESKTOP_COMPARISON").as_deref() == Ok("1")
}

fn webview_sample() -> bool {
    comparison_mode()
        || cfg!(debug_assertions)
            && std::env::var("TOOLBOX_WEBVIEW_UI_SAMPLE").as_deref() == Ok("1")
}

fn webview_fixture() -> bool {
    webview_pilot() || webview_sample()
}

fn launch_backend(app: &tauri::AppHandle) -> Result<Arc<Backend>, String> {
    if comparison_mode() {
        let root = std::env::var_os("TOOLBOX_WORKSPACE").ok_or("缺少样例源码目录")?;
        let data = std::env::var_os("TOOLBOX_DATA_ROOT").ok_or("缺少隔离样例数据目录")?;
        let command = toolbox_desktop_rpc::offline_command(Path::new(&root), Path::new(&data))?;
        return spawn_backend(app, command);
    }
    let resources = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("payload");
    let override_root = std::env::var_os("TOOLBOX_WORKSPACE").map(PathBuf::from);
    let use_data_home = override_root.is_none();
    let managed = !cfg!(debug_assertions) && use_data_home;
    let default_home = app.path().app_data_dir().map_err(|e| e.to_string())?;
    let app_home = std::env::var_os("TOOLBOX_APP_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            if cfg!(debug_assertions) {
                default_home.join("development")
            } else {
                default_home
            }
        });
    let root = if let Some(path) = override_root {
        path
    } else if cfg!(debug_assertions) {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .to_path_buf()
    } else {
        app_home.join("app")
    };
    let runtime = resources.join("runtime");
    let bundled = runtime.join("python/bin/python3");
    let python = if cfg!(debug_assertions) {
        let venv = root.join(".venv/bin/python");
        if venv.is_file() {
            venv
        } else if bundled.is_file() {
            bundled
        } else {
            venv
        }
    } else if bundled.is_file() {
        bundled
    } else {
        return Err("内置 Python 不完整，请重新安装完整发行版。".into());
    };
    if !python.is_file() {
        return Err("Python 环境未初始化，请先运行 setup_macos.command。".into());
    }
    if managed {
        let mut setup = Command::new(&python);
        setup
            .args(["-I", "-B"])
            .arg(resources.join("bootstrap/prepare_workspace.py"))
            .arg(&resources)
            .arg(&app_home)
            .arg("--managed");
        let output = setup.output().map_err(|e| e.to_string())?;
        if !output.status.success() {
            return Err(String::from_utf8_lossy(&output.stderr).to_string());
        }
    } else if use_data_home {
        let mut setup = Command::new(&python);
        setup
            .args(["-B"])
            .arg(root.join("packaging/tauri/workspace_layout.py"))
            .arg(&app_home);
        let output = setup.output().map_err(|e| e.to_string())?;
        if !output.status.success() {
            return Err(String::from_utf8_lossy(&output.stderr).to_string());
        }
    }
    let entry = if webview_fixture() {
        root.join("desktop/tests/python/webview_pilot_entry.py")
    } else {
        root.join("desktop/python/service_bridge.py")
    };
    let mut command = python_command(
        &python,
        &root,
        &entry,
        &app.package_info().version.to_string(),
    );
    if webview_fixture() {
        // Offline sample / pilot never touches live sites.
        command.env("TOOLBOX_WEBVIEW_PILOT_FIXTURE", "1");
    }
    if let Ok(executable) = std::env::current_exe() {
        if let Some(bundle) = executable
            .ancestors()
            .find(|p| p.extension().is_some_and(|x| x == "app"))
        {
            command.env("TOOLBOX_APP_BUNDLE", bundle);
        }
    }
    if use_data_home {
        command.env("TOOLBOX_DATA_ROOT", app_home.join("data"));
    }
    if runtime.is_dir() {
        command
            .env("TOOLBOX_PORTABLE", "1")
            .env("PLAYWRIGHT_BROWSERS_PATH", runtime.join("ms-playwright"));
        let node = runtime.join("node/bin/node");
        if node.is_file() {
            command.env("TOOLBOX_NODE", node);
        }
    }
    spawn_backend(app, command)
}

fn spawn_backend(app: &tauri::AppHandle, command: Command) -> Result<Arc<Backend>, String> {
    let handle = app.clone();
    Backend::spawn(command, move |notice| match notice {
        Notice::Event(event) if event["kind"] == "task-finished" => {
            if let (Some(name), Some(state)) = (event["name"].as_str(), event["state"].as_str()) {
                let name = name.to_owned();
                let state = state.to_owned();
                let app = handle.clone();
                let _ = handle.run_on_main_thread(move || notify_task(&app, &name, &state));
            }
        }
        Notice::Event(event) => {
            let _ = handle.emit("backend-event", event);
        }
        Notice::InvalidLine => {}
        Notice::Disconnected => {
            if !handle
                .try_state::<State>()
                .is_some_and(|s| s.closed.load(Ordering::Acquire))
            {
                let _ = handle.emit("backend-error", DISCONNECTED_MESSAGE);
                show_main_window(&handle);
            }
        }
    })
}

struct State {
    backend: Result<Arc<Backend>, String>,
    closed: AtomicBool,
}

fn confirm_update_start(app: &tauri::AppHandle) {
    let Some(path) = std::env::var_os("TOOLBOX_UPDATE_HEALTH_FILE").map(PathBuf::from) else {
        return;
    };
    let state = app.state::<State>();
    let backend = match &state.backend {
        Ok(backend) => Arc::clone(backend),
        Err(error) => {
            eprintln!("更新启动失败：{error}");
            return;
        }
    };
    let version = app.package_info().version.to_string();
    std::thread::spawn(move || {
        let result = (|| -> Result<(), String> {
            let reply = backend.request("health.startup", json!({}))?;
            if reply["version"].as_str() != Some(version.as_str()) || backend.is_disconnected() {
                return Err("Python 服务未确认当前版本".into());
            }
            let report = json!({ "version": version, "pid": std::process::id() });
            let temporary = path.with_extension("tmp");
            std::fs::write(&temporary, report.to_string()).map_err(|error| error.to_string())?;
            std::fs::rename(temporary, path).map_err(|error| error.to_string())
        })();
        if let Err(error) = result {
            eprintln!("更新启动确认失败：{error}");
        }
    });
}

fn show_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn shutdown_and_exit(app: &tauri::AppHandle) {
    let Some(state) = app.try_state::<State>() else {
        app.exit(0);
        return;
    };
    if state.closed.swap(true, Ordering::AcqRel) {
        return;
    }
    let backend = state.backend.clone();
    let handle = app.clone();
    std::thread::spawn(move || {
        if let Ok(backend) = backend {
            // A closing window must not interrupt a business write. The service
            // refuses shutdown until non-interruptible tasks have completed.
            loop {
                if backend.request("shutdown", json!({"cancel": true})).is_ok() {
                    break;
                }
                if backend.is_disconnected() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(250));
            }
        }
        handle.exit(0);
    });
}

fn dispatch_action(app: &tauri::AppHandle, action: &'static str) {
    match action {
        "activate" => show_main_window(app),
        "check_updates" => {
            show_main_window(app);
            let _ = app.emit("toolbox-check-updates", ());
        }
        "request_close" | "installer_close" => {
            if webview_pilot() {
                shutdown_and_exit(app);
            } else {
                let _ = app.emit("toolbox-close-requested", ());
            }
        }
        _ => {}
    }
}

fn notify_task(app: &tauri::AppHandle, name: &str, state: &str) {
    if webview_fixture()
        || app
            .get_webview_window("main")
            .is_some_and(|window| window.is_focused().unwrap_or(true))
    {
        return;
    }
    let status = match state {
        "succeeded" => "已完成",
        "failed" => "执行失败",
        "cancelled" => "已取消",
        _ => return,
    };
    let _ = app
        .notification()
        .builder()
        .title("电力工具箱")
        .body(format!("{name} · {status}"))
        .show();
}

#[tauri::command]
fn webview_pilot_config() -> Value {
    json!({
        "fixture": webview_fixture(),
        "comparison": comparison_mode(),
        "replica": !webview_pilot(),
        "dev": cfg!(debug_assertions),
    })
}

#[tauri::command]
fn comparison_ready() -> Result<(), String> {
    if comparison_mode() {
        toolbox_desktop_rpc::write_ready_receipt()?;
    }
    Ok(())
}

#[tauri::command]
fn comparison_interaction(action: String, milliseconds: f64) -> Result<(), String> {
    if comparison_mode() {
        toolbox_desktop_rpc::record_interaction(&action, milliseconds)?;
    }
    Ok(())
}

#[tauri::command]
fn backend_connected(state: tauri::State<'_, State>) -> bool {
    state
        .backend
        .as_ref()
        .is_ok_and(|backend| !backend.is_disconnected())
}

#[tauri::command]
async fn webview_close(
    app: tauri::AppHandle,
    cancel: bool,
    restart: Option<bool>,
) -> Result<(), String> {
    if let Ok(backend) = app.state::<State>().backend.clone() {
        tauri::async_runtime::spawn_blocking(move || {
            if backend.is_disconnected() {
                return Ok(());
            }
            match backend.request("shutdown", json!({"cancel": cancel})) {
                Err(error) if !backend.is_disconnected() => Err(error),
                _ => Ok(()),
            }
        })
        .await
        .map_err(|error| error.to_string())??;
    }
    app.state::<State>().closed.store(true, Ordering::Release);
    if restart.unwrap_or(false) && cfg!(debug_assertions) {
        // Restart the development launcher as well: Tauri CLI tears down Vite
        // when its child exits, so app.restart() would reopen a blank WebView.
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap();
        std::fs::create_dir_all(root.join("logs")).map_err(|e| e.to_string())?;
        let log = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(root.join("logs/webview-restart.log"))
            .map_err(|e| e.to_string())?;
        let mut launcher = Command::new("/bin/zsh");
        launcher
            .arg("-c")
            .arg(
                "while kill -0 \"$1\" 2>/dev/null; do sleep 0.2; done; sleep 1; shift; exec \"$@\"",
            )
            .arg("toolbox-restart")
            .arg(std::process::id().to_string())
            .arg(root.join("00_启动/源码调试版.command"));
        if webview_fixture() {
            launcher.arg("--webview-ui-sample");
        }
        launcher
            .stdin(Stdio::null())
            .stdout(log.try_clone().map_err(|e| e.to_string())?)
            .stderr(log)
            .spawn()
            .map_err(|e| e.to_string())?;
    }
    app.exit(0);
    Ok(())
}

#[tauri::command]
async fn backend_call(
    method: String,
    params: Value,
    state: tauri::State<'_, State>,
) -> Result<Value, String> {
    let backend = state.backend.clone()?;
    tauri::async_runtime::spawn_blocking(move || backend.request(&method, params))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn open_path(path: String, app: tauri::AppHandle) -> Result<(), String> {
    let path = PathBuf::from(path);
    if !path.exists() {
        return Err("文件或目录不存在".into());
    }
    if !path.is_dir()
        && ![
            "xlsx", "pdf", "png", "docx", "html", "txt", "md", "json", "dmg",
        ]
        .contains(
            &path
                .extension()
                .and_then(|x| x.to_str())
                .unwrap_or("")
                .to_lowercase()
                .as_str(),
        )
    {
        return Err("不支持直接打开此类文件".into());
    }
    app.opener()
        .open_path(path.to_string_lossy(), None::<&str>)
        .map_err(|e| e.to_string())
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, args, _| {
            if args.iter().any(|arg| arg == "--show-updater") {
                dispatch_action(app, "check_updates");
            } else if args.iter().any(|arg| arg == "--quit") {
                dispatch_action(app, "installer_close");
            } else {
                dispatch_action(app, "activate");
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_notification::init())
        .setup(|app| {
            let backend = launch_backend(app.handle());
            app.manage(State {
                backend,
                closed: AtomicBool::new(false),
            });
            if let Some(window) = app.get_webview_window("main") {
                let title = if webview_sample() {
                    "电力工具箱 · WebView 离线样例"
                } else if cfg!(debug_assertions) && !webview_pilot() {
                    "电力工具箱 · 源码调试版"
                } else {
                    "电力工具箱"
                };
                let _ = window.set_title(title);
                if comparison_mode() {
                    let theme = match std::env::var("TOOLBOX_COMPARISON_THEME").as_deref() {
                        Ok("dark") => Some(tauri::Theme::Dark),
                        Ok("light") => Some(tauri::Theme::Light),
                        _ => None,
                    };
                    let _ = window.set_theme(theme);
                }
            }
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Regular);
            let commands =
                MenuItem::with_id(app, "commands", "查找工具或操作…", true, Some("Cmd+K"))?;
            let tools = Submenu::with_items(app, "工具", true, &[&commands])?;
            let main_menu = Menu::default(app.handle())?;
            main_menu.append(&tools)?;
            app.set_menu(main_menu)?;
            let open = MenuItem::with_id(app, "open", "打开工具箱", true, None::<&str>)?;
            let update = MenuItem::with_id(app, "update", "检查更新", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出工具箱", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &update, &quit])?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("电力工具箱")
                .menu(&menu)
                .show_menu_on_left_click(true)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => dispatch_action(app, "activate"),
                    "update" => dispatch_action(app, "check_updates"),
                    "quit" => dispatch_action(app, "request_close"),
                    _ => {}
                })
                .build(app)?;
            show_main_window(app.handle());
            Ok(())
        })
        .on_menu_event(|app, event| {
            if event.id.as_ref() == "commands" {
                let _ = app.emit("toolbox-commands", ());
            }
        })
        .invoke_handler(tauri::generate_handler![
            backend_call,
            comparison_ready,
            comparison_interaction,
            backend_connected,
            open_path,
            webview_pilot_config,
            webview_close
        ])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                dispatch_action(window.app_handle(), "request_close");
            }
        })
        .build(tauri::generate_context!())
        .expect("无法启动电力工具箱")
        .run(|app, event| {
            if matches!(&event, tauri::RunEvent::Ready) {
                #[cfg(target_os = "macos")]
                let _ = app.set_activation_policy(tauri::ActivationPolicy::Regular);
                confirm_update_start(app);
            }
            if let Some(state) = app.try_state::<State>() {
                match event {
                    #[cfg(target_os = "macos")]
                    tauri::RunEvent::Reopen { .. } => dispatch_action(app, "activate"),
                    tauri::RunEvent::ExitRequested { api, .. } => {
                        if !state.closed.load(Ordering::Acquire) {
                            api.prevent_exit();
                            dispatch_action(app, "request_close");
                        }
                    }
                    tauri::RunEvent::Exit => {
                        if let Ok(backend) = &state.backend {
                            let _ = backend.try_wait();
                        }
                    }
                    _ => {}
                }
            }
        });
}

#[cfg(test)]
mod service_tests;
