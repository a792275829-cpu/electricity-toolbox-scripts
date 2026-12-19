mod market;
mod view;

use gpui_kit::{
    component::{
        calendar::{CalendarEvent, CalendarState},
        input::{InputEvent, InputState},
    },
    prelude::*,
    *,
};
use market::MarketEditor;
use serde_json::{Value, json};
use std::{collections::HashMap, path::PathBuf, process::Command, sync::Arc};
use toolbox_desktop_rpc::{
    Backend, DISCONNECTED_MESSAGE, Notice, offline_command, write_ready_receipt,
};

const ONLINE: &str = "online-energy";
const REPORT: &str = "market-report";
const SOURCES: [(&str, &str, i64); 3] = [
    ("day_report", "D 日收益表", 0),
    ("previous_report", "D-1 日收益表", -1),
    ("d2_report", "D-2 日收益表", -2),
];

fn text(value: &Value) -> &str {
    value.as_str().unwrap_or_default()
}

fn rows(value: &Value) -> &[Value] {
    value.as_array().map(Vec::as_slice).unwrap_or_default()
}

fn supported(tool: &str) -> bool {
    matches!(tool, ONLINE | REPORT)
}

fn active(task: &Value) -> bool {
    matches!(text(&task["state"]), "queued" | "running" | "cancelling")
}

struct Pilot {
    backend: Arc<Backend>,
    boot: Value,
    tasks: Value,
    dates: [Entity<InputState>; 2],
    search: Entity<InputState>,
    calendar: Entity<CalendarState>,
    calendar_date: Option<usize>,
    _subscriptions: Vec<Subscription>,
    report: Value,
    current: String,
    logs: HashMap<String, Vec<String>>,
    cursor: u64,
    refreshing: bool,
    refresh_again: bool,
    ready: bool,
    error: String,
    report_date: String,
    manual: Value,
    editor: Option<MarketEditor>,
    commands: bool,
    notes: bool,
    status: bool,
    logs_open: bool,
    log_search: Entity<InputState>,
    log_scroll: ScrollHandle,
    submitting: bool,
    closing: bool,
}

impl Pilot {
    fn new(
        backend: Arc<Backend>,
        notices: async_channel::Receiver<Notice>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Self {
        let dates = std::array::from_fn(|_| {
            cx.new(|cx| InputState::new(window, cx).placeholder("YYYY-MM-DD"))
        });
        let search = cx.new(|cx| InputState::new(window, cx).placeholder("查找工具或操作…"));
        let log_search = cx.new(|cx| InputState::new(window, cx).placeholder("查找日志…"));
        let calendar = cx.new(|cx| CalendarState::new(window, cx));
        let mut subscriptions = vec![cx.subscribe(&search, |_, _, event: &InputEvent, cx| {
            if matches!(event, InputEvent::Change) {
                cx.notify();
            }
        })];
        subscriptions.push(cx.subscribe(&log_search, |_, _, event: &InputEvent, cx| {
            if matches!(event, InputEvent::Change) {
                cx.notify();
            }
        }));
        subscriptions.push(cx.subscribe_in(
            &calendar,
            window,
            |view, _, event: &CalendarEvent, window, cx| {
                let CalendarEvent::Selected(date) = event;
                if let (Some(index), Some(date)) = (view.calendar_date.take(), date.start()) {
                    view.dates[index].update(cx, |input, cx| {
                        input.set_value(date.to_string(), window, cx)
                    });
                    cx.notify();
                }
            },
        ));
        let entity = cx.weak_entity();
        window.on_window_should_close(cx, move |window, cx| {
            let _ = entity.update(cx, |view, cx| view.close(window, cx));
            false
        });
        let entity = cx.weak_entity();
        subscriptions.push(cx.intercept_keystrokes(move |event, window, app| {
            let handled = entity
                .update(app, |view, cx| view.key(event, window, cx))
                .unwrap_or(false);
            if handled {
                app.stop_propagation();
            }
        }));
        let service = backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            let initialized = cx
                .background_spawn(async move {
                    let boot = service.request("ui.bootstrap", json!({}))?;
                    let tasks = service.request("tasks", json!({}))?;
                    service.request("wps.get", json!({}))?;
                    let events = service.request("events", json!({"after": 0}))?;
                    Ok::<_, String>((boot, tasks, events))
                })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                match initialized {
                    Ok((boot, tasks, events)) => {
                        if let Some(tool) = rows(&boot["catalog"])
                            .iter()
                            .find(|tool| tool["id"] == ONLINE)
                        {
                            for (input, key) in view.dates.iter().zip(["start_date", "end_date"]) {
                                if let Some(field) = rows(&tool["fields"])
                                    .iter()
                                    .find(|field| field["key"] == key)
                                {
                                    input.update(cx, |input, cx| {
                                        input.set_value(text(&field["default"]), window, cx)
                                    });
                                }
                            }
                        }
                        view.report = boot["initial"][REPORT].clone();
                        view.boot = boot;
                        view.apply_events(tasks, events);
                        view.ready = true;
                        if let Some(path) = view.report["day_report"]
                            .as_str()
                            .filter(|path| !path.is_empty())
                        {
                            view.detect_date(path.to_owned(), window, cx);
                        }
                        window.on_next_frame(|window, _| {
                            window.on_next_frame(|_, _| {
                                if let Err(error) = write_ready_receipt() {
                                    eprintln!("{error}");
                                }
                            });
                        });
                    }
                    Err(error) => view.error = error,
                }
                cx.notify();
            });
            while let Ok(notice) = notices.recv().await {
                let _ = view.update_in(cx, |view, window, cx| match notice {
                    Notice::Event(event)
                        if matches!(text(&event["kind"]), "tasks-changed" | "task-finished") =>
                    {
                        view.refresh(window, cx)
                    }
                    Notice::Disconnected if !view.closing => {
                        view.error = DISCONNECTED_MESSAGE.into();
                        cx.notify();
                    }
                    _ => {}
                });
            }
        })
        .detach();
        Self {
            backend,
            boot: Value::Null,
            tasks: Value::Null,
            dates,
            search,
            calendar,
            calendar_date: None,
            _subscriptions: subscriptions,
            report: json!({}),
            current: ONLINE.into(),
            logs: HashMap::new(),
            cursor: 0,
            refreshing: false,
            refresh_again: false,
            ready: false,
            error: String::new(),
            report_date: String::new(),
            manual: Value::Null,
            editor: None,
            commands: false,
            notes: false,
            status: false,
            logs_open: false,
            log_search,
            log_scroll: ScrollHandle::default(),
            submitting: false,
            closing: false,
        }
    }

    fn call(
        &self,
        method: &'static str,
        params: Value,
        window: &Window,
        cx: &Context<Self>,
        done: impl FnOnce(&mut Self, Result<Value, String>, &mut Window, &mut Context<Self>) + 'static,
    ) {
        let backend = self.backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            let result = cx
                .background_spawn(async move { backend.request(method, params) })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                done(view, result, window, cx);
                cx.notify();
            });
        })
        .detach();
    }

    fn apply_events(&mut self, tasks: Value, events: Value) {
        self.tasks = tasks;
        self.cursor = events["cursor"].as_u64().unwrap_or(self.cursor);
        for event in rows(&events["events"]) {
            if event["kind"] == "log" {
                self.logs
                    .entry(text(&event["task_id"]).into())
                    .or_default()
                    .push(text(&event["message"]).into());
            }
        }
    }

    fn refresh(&mut self, window: &Window, cx: &Context<Self>) {
        if self.refreshing {
            self.refresh_again = true;
            return;
        }
        self.refreshing = true;
        let after = self.cursor;
        let backend = self.backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            let updated = cx
                .background_spawn(async move {
                    let tasks = backend.request("tasks", json!({}))?;
                    let events = backend.request("events", json!({"after": after}))?;
                    Ok::<_, String>((tasks, events))
                })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                view.refreshing = false;
                match updated {
                    Ok((tasks, events)) => view.apply_events(tasks, events),
                    Err(error) if !view.closing => view.error = error,
                    _ => {}
                }
                if std::mem::take(&mut view.refresh_again) {
                    view.refresh(window, cx);
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn navigate(&mut self, tool: &str, cx: &mut Context<Self>) {
        if supported(tool) {
            self.current = tool.into();
            self.error.clear();
            self.logs_open = false;
            self.commands = false;
            cx.notify();
        }
    }

    fn recent(&self) -> Option<&Value> {
        rows(&self.tasks)
            .iter()
            .rev()
            .find(|task| task["tool_id"] == self.current)
    }

    fn busy(&self) -> bool {
        self.submitting || self.recent().is_some_and(active)
    }

    fn submit(&mut self, window: &Window, cx: &mut Context<Self>) {
        if !self.ready || self.busy() || self.backend.is_disconnected() {
            return;
        }
        self.error.clear();
        let values = if self.current == ONLINE {
            json!({"start_date": self.dates[0].read(cx).value().as_ref(),
                   "end_date": self.dates[1].read(cx).value().as_ref()})
        } else {
            let mut values = self.report.clone();
            if !self.manual.is_null() {
                values["manual_market"] = json!(self.manual.to_string());
            }
            values
        };
        self.submitting = true;
        self.call("start", json!({"tool_id": self.current, "action": "run", "values": values, "request_id": uuid::Uuid::new_v4().to_string()}),
            window, cx, |view, result, window, cx| {
                view.submitting = false;
                match result {
                    Ok(_) => view.refresh(window, cx),
                    Err(error) => view.error = error,
                }
            });
        cx.notify();
    }

    fn detect_date(&self, path: String, window: &Window, cx: &mut Context<Self>) {
        self.call(
            "ui.market.report_date",
            json!({"path": path}),
            window,
            cx,
            move |view, result, _, _| {
                if view.report["day_report"] != path {
                    return;
                }
                match result {
                    Ok(date) => {
                        let date = text(&date);
                        if !view.manual.is_null() && view.manual["report_date"] != date {
                            view.manual = Value::Null;
                        }
                        view.report_date = date.into();
                    }
                    Err(error) => view.error = error,
                }
            },
        );
    }

    fn set_file(
        &mut self,
        key: &'static str,
        path: Option<PathBuf>,
        window: &Window,
        cx: &mut Context<Self>,
    ) {
        if self.busy() {
            return;
        }
        if path.as_ref().is_some_and(|path| {
            !path
                .extension()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("xlsx"))
        }) {
            self.error = "请选择 .xlsx 收益表。".into();
            cx.notify();
            return;
        }
        let value = path
            .map(|path| path.to_string_lossy().into_owned())
            .unwrap_or_default();
        self.report[key] = json!(value);
        self.error.clear();
        self.call(
            "ui.dialog.remember",
            json!({"key": format!("{REPORT}.{key}"), "path": value}),
            window,
            cx,
            |view, result, _, _| {
                if let Err(error) = result {
                    view.error = error;
                }
            },
        );
        if key == "day_report" {
            self.report_date.clear();
            if !value.is_empty() {
                self.detect_date(value, window, cx);
            }
        }
        cx.notify();
    }

    fn select_file(&self, key: &'static str, window: &Window, cx: &mut Context<Self>) {
        let paths = cx.prompt_for_paths(PathPromptOptions {
            files: true,
            directories: false,
            multiple: false,
            prompt: Some("选择收益表".into()),
        });
        cx.spawn_in(window, async move |view, cx| {
            if let Ok(Ok(Some(mut paths))) = paths.await {
                let _ = view.update_in(cx, |view, window, cx| {
                    view.set_file(key, paths.pop(), window, cx)
                });
            }
        })
        .detach();
    }

    fn open_path(&mut self, path: &str) {
        if let Err(error) = Command::new("/usr/bin/open").arg(path).spawn() {
            self.error = error.to_string();
        }
    }

    fn output_dir(&self, window: &Window, cx: &Context<Self>) {
        self.call(
            "ui.output.directory",
            json!({"tool_id": self.current, "values": {}}),
            window,
            cx,
            |view, result, _, _| match result {
                Ok(path) => view.open_path(text(&path)),
                Err(error) => view.error = error,
            },
        );
    }

    fn shutdown(&mut self, window: &Window, cx: &mut Context<Self>) {
        if self.closing {
            return;
        }
        self.closing = true;
        let service = self.backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            cx.background_spawn(async move {
                while !service.is_disconnected() {
                    if service.request("shutdown", json!({"cancel": true})).is_ok() {
                        break;
                    }
                    std::thread::sleep(std::time::Duration::from_millis(250));
                }
                let _ = service.wait();
            })
            .await;
            let _ = view.update_in(cx, |_, window, cx| {
                window.remove_window();
                cx.quit();
            });
        })
        .detach();
    }

    fn close(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.editor.is_some() {
            self.close_editor(window, cx);
            return;
        }
        if !rows(&self.tasks).iter().any(active) && !self.submitting {
            self.shutdown(window, cx);
            return;
        }
        let confirm = window.prompt(
            PromptLevel::Warning,
            "任务仍在运行",
            Some("取消任务后退出？"),
            &["继续运行", "退出"],
            cx,
        );
        cx.spawn_in(window, async move |view, cx| {
            if confirm.await == Ok(1) {
                let _ = view.update_in(cx, |view, window, cx| view.shutdown(window, cx));
            }
        })
        .detach();
    }

    fn key(&mut self, event: &KeystrokeEvent, window: &mut Window, cx: &mut Context<Self>) -> bool {
        let key = &event.keystroke;
        if key.modifiers.platform && key.key == "q" {
            self.close(window, cx);
            return true;
        }
        if self.editor.is_some() {
            return self.market_key(event, window, cx);
        }
        if key.modifiers.platform && key.key == "enter" && self.ready {
            self.submit(window, cx);
            return true;
        }
        if key.modifiers.platform && key.key == "k" && self.ready {
            self.open_commands(window, cx);
            return true;
        }
        if key.key == "escape" && self.calendar_date.take().is_some() {
            cx.notify();
            return true;
        }
        if key.key == "escape" && (self.commands || self.notes || self.status) {
            self.commands = false;
            self.notes = false;
            self.status = false;
            cx.notify();
            return true;
        }
        false
    }
}

fn run() -> Result<(), String> {
    let mut args = std::env::args_os().skip(1).map(PathBuf::from);
    let root = args.next().ok_or("缺少源码目录")?;
    let data = args.next().ok_or("缺少离线样例数据目录")?;
    let (tx, rx) = async_channel::unbounded();
    let backend = offline_command(&root, &data).and_then(|command| {
        Backend::spawn(command, move |notice| {
            let _ = tx.try_send(notice);
        })
    })?;
    gpui_kit::application()
        .with_assets(gpui_kit::assets::Assets)
        .run(move |cx| {
            gpui_kit::init(cx);
            if let Some(dark) = view::theme_override() {
                use gpui_kit::component::{Theme, ThemeMode};
                Theme::change(
                    if dark {
                        ThemeMode::Dark
                    } else {
                        ThemeMode::Light
                    },
                    None,
                    cx,
                );
            }
            let options = WindowOptions {
                window_bounds: Some(WindowBounds::Windowed(Bounds::centered(
                    None,
                    size(px(1440.), px(820.)),
                    cx,
                ))),
                window_min_size: Some(size(px(900.), px(600.))),
                titlebar: Some(TitlebarOptions {
                    title: Some("电力工具箱 · GPUI 离线原型".into()),
                    appears_transparent: true,
                    traffic_light_position: Some(point(px(13.), px(14.))),
                }),
                ..Default::default()
            };
            let service = backend.clone();
            let result = gpui_kit::open_window(options, cx, move |window, cx| {
                cx.new(|cx| Pilot::new(service, rx, window, cx))
            });
            cx.spawn(async move |cx| {
                if let Err(error) = result.await {
                    eprintln!("无法打开 GPUI 窗口：{error}");
                    let _ = backend.request("shutdown", json!({"cancel": true}));
                    let _ = backend.wait();
                    cx.update(|cx| cx.quit());
                } else {
                    cx.update(|cx| cx.activate(true));
                }
            })
            .detach();
        });
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
