mod dates;
mod forms;
mod market;
mod power_adjust;
mod preferences;
#[cfg(feature = "desktop-qa")]
mod qa;
mod recovery;
mod session;
mod system;
mod view;
mod wps;

use forms::ToolForms;
use gpui_kit::{
    component::input::{InputEvent, InputState},
    prelude::*,
    *,
};
use market::MarketEditor;
use serde_json::{Value, json};
use std::{collections::HashMap, path::PathBuf, process::Command, sync::Arc};
use system::SystemPanel;
use toolbox_desktop_rpc::{Backend, DISCONNECTED_MESSAGE, Notice, python_command};
use wps::Wps;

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

fn active(task: &Value) -> bool {
    matches!(
        text(&task["state"]),
        "created" | "queued" | "running" | "cancelling"
    )
}

struct Pilot {
    session_day: String,
    pending_draft: Option<Value>,
    restore_market: bool,
    prefs: Value,
    directory: PathBuf,
    collapsed: bool,
    settings_window: Option<AnyWindowHandle>,
    service: Arc<recovery::Service>,
    generation: u64,
    attempts: u32,
    recovering: bool,
    connected: std::time::Instant,
    history: Value,
    backend: Arc<Backend>,
    offline: bool,
    forms: ToolForms,
    power_adjust: power_adjust::PowerAdjustState,
    system: SystemPanel,
    wps: Wps,
    request: HashMap<String, (Value, String)>,
    date_picker: Option<dates::DatePicker>,
    date_errors: HashMap<EntityId, String>,
    date_linked: bool,
    forecast_predict: bool,
    tool_settings: bool,
    boot: Value,
    tasks: Value,
    dates: [Entity<InputState>; 2],
    search: Entity<InputState>,
    command_first: FocusHandle,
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
    log_notice: String,
    wind_preview: Option<PathBuf>,
    log_search: Entity<InputState>,
    log_scroll: ScrollHandle,
    submitting: bool,
    closing: bool,
    topology_open: bool,
    close_prompt: bool,
}

impl Pilot {
    fn new(
        backend: Arc<Backend>,
        offline: bool,
        directory: PathBuf,
        prefs: Value,
        service: Arc<recovery::Service>,
        notices: async_channel::Receiver<(u64, Notice)>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Self {
        let dates = std::array::from_fn(|_| {
            cx.new(|cx| InputState::new(window, cx).placeholder("YYYY-MM-DD"))
        });
        let search = cx.new(|cx| InputState::new(window, cx).placeholder("查找工具或操作…"));
        let log_search = cx.new(|cx| InputState::new(window, cx).placeholder("查找日志…"));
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
        subscriptions.extend(dates.iter().map(|input| Self::bind_date(input, window, cx)));
        let entity = cx.weak_entity();
        window.on_window_should_close(cx, move |window, cx| {
            let _ = entity.update(cx, |view, cx| view.close_window(window, cx));
            false
        });
        let entity = cx.weak_entity();
        let main = window.window_handle();
        preferences::menus(cx, main, entity.clone());
        subscriptions.push(cx.intercept_keystrokes(move |event, window, app| {
            if window.window_handle() != main {
                return;
            }
            let handled = entity
                .update(app, |view, cx| view.key(event, window, cx))
                .unwrap_or(false);
            if handled {
                app.stop_propagation();
            }
        }));
        cx.spawn_in(window, async move |view, cx| {
            while let Ok((generation, notice)) = notices.recv().await {
                let _ = view.update_in(cx, |view, window, cx| {
                    if generation != view.generation {
                        return;
                    }
                    match notice {
                        Notice::Event(event)
                            if matches!(
                                text(&event["kind"]),
                                "tasks-changed" | "task-finished"
                            ) =>
                        {
                            if event["kind"] == "task-finished" {
                                view.notify_finished(&event, window, cx);
                            }
                            view.refresh(window, cx)
                        }
                        Notice::Event(event) if event["kind"] == "history-error" => {
                            view.error = "无法保存任务历史，请检查存储空间和数据目录权限。".into();
                            cx.notify();
                        }
                        Notice::Disconnected if !view.closing => {
                            if view.connected.elapsed().as_secs() > 60 {
                                view.attempts = 0;
                            }
                            view.recover(window, cx);
                        }
                        _ => {}
                    }
                });
            }
        })
        .detach();
        let view = Self {
            directory,
            prefs,
            collapsed: false,
            settings_window: None,
            session_day: jiff::ZonedDateTime::now().date().to_string(),
            pending_draft: None,
            restore_market: false,
            service,
            generation: 0,
            recovering: false,
            attempts: 0,
            connected: std::time::Instant::now(),
            history: json!([]),
            backend,
            offline,
            forms: ToolForms::default(),
            power_adjust: power_adjust::PowerAdjustState::new(window, cx),
            system: SystemPanel::new(window, cx),
            wps: Wps::default(),
            request: HashMap::new(),
            date_picker: None,
            date_errors: HashMap::new(),
            date_linked: true,
            forecast_predict: true,
            tool_settings: false,
            boot: Value::Null,
            tasks: Value::Null,
            dates,
            search,
            command_first: cx.focus_handle(),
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
            log_notice: String::new(),
            wind_preview: None,
            log_search,
            log_scroll: ScrollHandle::default(),
            submitting: false,
            closing: false,
            topology_open: false,
            close_prompt: false,
        };
        view.initialize(window, cx);
        view.autosave(window, cx);
        view
    }

    fn initialize(&self, window: &Window, cx: &Context<Self>) {
        let offline = self.offline;
        let service = self.backend.clone();
        let generation = self.generation;
        cx.spawn_in(window, async move |view, cx| {
            let initialized = cx
                .background_spawn(async move {
                    let boot = service.request("ui.bootstrap", json!({}))?;
                    if !offline && std::env::var_os("TOOLBOX_UPDATE_HEALTH_FILE").is_some() {
                        let check = service.request("health.startup", json!({}))?;
                        if check["version"] != boot["version"] {
                            return Err("Python 服务未确认当前版本".into());
                        }
                    }
                    let tasks = service.request("tasks", json!({}))?;
                    let wps = service.request("wps.get", json!({}))?;
                    let events = service.request("events", json!({"after": 0}))?;
                    Ok::<_, String>((boot, tasks, events, wps))
                })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                if generation != view.generation {
                    return;
                }
                match initialized {
                    Ok((boot, tasks, events, wps)) => {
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
                        view.forms = ToolForms::load(&boot, window, cx);
                        view.wps.config = wps;
                        view.boot = boot;
                        view.apply_events(tasks, events);
                        view.observe_power_adjust(window, cx);
                        view.ready = true;
                        view.load_history(window, cx);
                        let session = preferences::read(&view.directory.join("session.json"));
                        view.collapsed = session["collapsed"] == true;
                        let last = if view.prefs["restore"] == false {
                            ONLINE
                        } else {
                            session["tool"]
                                .as_str()
                                .unwrap_or(text(&view.boot["last_tool"]))
                        };
                        if !view.offline
                            && rows(&view.boot["catalog"])
                                .iter()
                                .any(|tool| tool["id"] == last)
                        {
                            let last = last.to_owned();
                            view.navigate(&last, window, cx);
                        }
                        view.restore(&session, window, cx);
                        #[cfg(feature = "desktop-qa")]
                        view.check_window(window, cx);
                        if let Some(path) = view.report["day_report"]
                            .as_str()
                            .filter(|path| !path.is_empty())
                        {
                            view.detect_date(path.to_owned(), window, cx);
                        }
                        if !offline {
                            let version = text(&view.boot["version"]).to_owned();
                            // macOS can suspend frame callbacks for an occluded window.
                            window.defer(cx, move |_, _| {
                                if let Err(error) = system::health_receipt(&version) {
                                    eprintln!("更新启动确认失败：{error}");
                                }
                            });
                        }
                    }
                    Err(error) => {
                        eprintln!("工具箱启动失败：{error}");
                        view.error = error;
                    }
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn call(
        &self,
        method: &'static str,
        params: Value,
        window: &Window,
        cx: &Context<Self>,
        done: impl FnOnce(&mut Self, Result<Value, String>, &mut Window, &mut Context<Self>) + 'static,
    ) {
        let generation = self.generation;
        let backend = self.backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            let result = cx
                .background_spawn(async move { backend.request(method, params) })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                if generation != view.generation
                    && matches!(method, "start" | "tasks" | "task.retry" | "history.list")
                {
                    return;
                }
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
                let lines = self.logs.entry(text(&event["task_id"]).into()).or_default();
                if lines.len() >= 2000 {
                    lines.drain(..200);
                }
                lines.push(text(&event["message"]).into());
            }
        }
    }

    fn refresh(&mut self, window: &Window, cx: &Context<Self>) {
        if self.refreshing {
            self.refresh_again = true;
            return;
        }
        self.refreshing = true;
        let generation = self.generation;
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
                if generation != view.generation {
                    return;
                }
                view.refreshing = false;
                match updated {
                    Ok((tasks, events)) => {
                        view.apply_events(tasks, events);
                        view.observe_power_adjust(window, cx);
                        view.observe_wps(window, cx);
                    }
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

    fn available(&self, tool: &str) -> bool {
        !self.offline || matches!(tool, ONLINE | REPORT)
    }

    fn navigate(&mut self, tool: &str, window: &mut Window, cx: &mut Context<Self>) {
        if self.available(tool) {
            if self.wps_dirty(cx) && tool != self.current {
                self.leave_wps_for(wps::WpsExit::Tool(tool.to_owned()), window, cx);
                return;
            }
            self.current = tool.into();
            self.date_picker = None;
            self.tool_settings = false;
            self.close_wps_panel();
            self.error.clear();
            self.logs_open = false;
            self.log_notice.clear();
            self.log_search
                .update(cx, |input, cx| input.set_value("", window, cx));
            self.commands = false;
            if tool == power_adjust::TOOL {
                self.open_power_adjust(window, cx);
            }
            if tool == "wps-writer" {
                self.open_wps_workspace(window, cx);
                self.load_wps_recovery(window, cx);
            }
            cx.notify();
        }
    }

    fn task_for(&self, tool: &str) -> Option<&Value> {
        let mut tasks = rows(&self.tasks)
            .iter()
            .rev()
            .filter(|task| task["tool_id"] == tool);
        let latest = tasks.next()?;
        if active(latest) {
            Some(latest)
        } else {
            tasks.find(|task| active(task)).or(Some(latest))
        }
    }

    fn recent(&self) -> Option<&Value> {
        self.task_for(&self.current)
    }

    fn busy(&self) -> bool {
        self.submitting || self.system.installing || self.recent().is_some_and(active)
    }

    fn submit(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.current == "wps-writer" {
            self.submit_wps(window, cx);
        } else if self.current == power_adjust::TOOL {
            self.pa_submit_shortcut(window, cx);
        } else {
            let action = self.main_action().to_owned();
            self.start_action(&action, window, cx);
        }
    }

    fn start_action(&mut self, action: &str, window: &mut Window, cx: &mut Context<Self>) {
        if self.current == "wps-writer"
            && matches!(action, "run" | "preview")
            && !self.wps_can_run(action, cx)
        {
            return;
        }
        let values = self.values(cx);
        if self.current == "group-upload"
            && action == "run"
            && text(&self.forms.value("group-upload", "_selection", cx)).is_empty()
        {
            self.error = "请添加可识别的能销文件。".into();
            cx.notify();
            return;
        }
        if self.current == "daily-pdf-parser"
            && values["mode"] == "upload"
            && action == "run"
            && text(&values["output_path"]).is_empty()
        {
            self.error = "请选择已有报价容量 Excel。".into();
            cx.notify();
            return;
        }
        self.prepare_action(
            self.current.clone(),
            action.to_owned(),
            values,
            String::new(),
            window,
            cx,
        );
    }

    fn prepare_action(
        &mut self,
        tool: String,
        action: String,
        values: Value,
        gate: String,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if !self.ready
            || self.busy()
            || self.closing
            || self.backend.is_disconnected()
            || (self.offline && action != "run")
            || self.system.installing
        {
            return;
        }
        let gate = if rows(&self.history)
            .iter()
            .chain(rows(&self.tasks))
            .rev()
            .find(|row| row["tool_id"] == tool && row["action"] == action)
            .is_some_and(|row| row["state"] == "interrupted")
        {
            format!(
                "上次执行时后台连接中断。请先核对已有输出、写入和上传结果，确认不会重复操作后再继续。\n{gate}"
            )
        } else {
            gate
        };
        self.error.clear();
        self.submitting = true;
        let service = self.backend.clone();
        let generation = self.generation;
        let params =
            json!({"tool_id": tool, "action": action, "values": values, "field_feedback": true});
        cx.spawn_in(window, async move |view, cx| {
            let prepared = cx
                .background_spawn(async move {
                    let prepared = service.request("prepare_task", params.clone())?;
                    if let Some(message) = prepared["field_error"]["message"].as_str() {
                        return Err(message.to_owned());
                    }
                    if params["tool_id"] == "wps-writer"
                        && matches!(text(&params["action"]), "run" | "preview")
                    {
                        let status = service.request(
                            "ui.wps.login_status",
                            json!({"config": prepared["values"]["config"]}),
                        )?;
                        if status["state"] != "logged_in" {
                            return Err(status["message"]
                                .as_str()
                                .unwrap_or("请先登录 WPS。")
                                .to_owned());
                        }
                    }
                    let missing = service.request("ui.requires_credentials", params)? == true
                        && service.request("credentials.get", json!({}))?["configured"] != true;
                    Ok::<_, String>((prepared, missing))
                })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                if generation != view.generation {
                    return;
                }
                match prepared {
                    Ok((_, true)) => {
                        view.submitting = false;
                        view.error = "请先填写并保存清能网站账号。".into();
                        view.system.tab = system::SystemTab::Account;
                        view.open_system(window, cx);
                    }
                    Ok((prepared, false)) => {
                        let confirmation = [gate.as_str(), text(&prepared["confirmation"])]
                            .into_iter()
                            .filter(|value| !value.is_empty())
                            .collect::<Vec<_>>()
                            .join("\n\n");
                        if confirmation.is_empty() {
                            view.launch_task(tool, action, prepared["values"].clone(), window, cx);
                        } else {
                            let prompt = window.prompt(
                                PromptLevel::Warning,
                                "确认操作",
                                Some(&confirmation),
                                &["继续", "取消"],
                                cx,
                            );
                            cx.spawn_in(window, async move |view, cx| {
                                let confirmed = prompt.await == Ok(0);
                                let _ = view.update_in(cx, |view, window, cx| {
                                    if generation != view.generation {
                                        return;
                                    }
                                    if confirmed && !view.closing {
                                        view.launch_task(
                                            tool,
                                            action,
                                            prepared["values"].clone(),
                                            window,
                                            cx,
                                        );
                                    } else {
                                        view.submitting = false;
                                        cx.notify();
                                    }
                                });
                            })
                            .detach();
                        }
                    }
                    Err(error) => {
                        view.submitting = false;
                        view.error = error;
                    }
                }
                cx.notify();
            });
        })
        .detach();
        cx.notify();
    }

    fn launch_task(
        &mut self,
        tool: String,
        action: String,
        values: Value,
        window: &Window,
        cx: &Context<Self>,
    ) {
        let signature = json!([action, values]);
        let entry = self
            .request
            .entry(tool.clone())
            .or_insert_with(|| (Value::Null, String::new()));
        if entry.0 != signature {
            *entry = (signature, uuid::Uuid::new_v4().to_string());
        }
        let request_id = entry.1.clone();
        self.call("start", json!({"tool_id": tool, "action": action, "values": values, "request_id": request_id, "confirmed": true}),
            window, cx, move |view, result, window, cx| {
                match result {
                    Ok(id) => {
                        view.request.remove(&tool);
                        view.refresh(window, cx);
                        view.wait_for_started_task(text(&id).to_owned(), window, cx);
                    }
                    Err(error) => {
                        view.submitting = false;
                        view.error = error;
                    }
                }
            });
    }

    fn wait_for_started_task(&self, id: String, window: &Window, cx: &Context<Self>) {
        self.call(
            "tasks",
            json!({}),
            window,
            cx,
            move |view, result, window, cx| {
                view.submitting = false;
                match result {
                    Ok(tasks) if rows(&tasks).iter().any(|task| task["id"] == id) => {
                        view.tasks = tasks;
                        view.refresh(window, cx);
                    }
                    Ok(_) => view.error = "后台未返回新任务，请刷新任务状态。".into(),
                    Err(error) => view.error = error,
                }
            },
        );
    }

    fn retry_task(&self, id: String, window: &Window, cx: &Context<Self>) {
        self.call(
            "task.retry",
            json!({"task_id": id}),
            window,
            cx,
            |view, result, window, cx| match result {
                Ok(task) if task["tool_id"] == view.current => view.prepare_action(
                    text(&task["tool_id"]).into(),
                    text(&task["action"]).into(),
                    task["values"].clone(),
                    "请核对原任务参数。重试会重新执行原来的操作。".into(),
                    window,
                    cx,
                ),
                Ok(_) => (),
                Err(error) => view.error = error,
            },
        );
    }

    fn detect_date(&self, path: String, window: &Window, cx: &mut Context<Self>) {
        self.call(
            "ui.market.report_date",
            json!({"path": path}),
            window,
            cx,
            move |view, result, window, cx| {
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
                        if view.restore_market {
                            if view
                                .pending_draft
                                .as_ref()
                                .is_some_and(|d| d["market"]["report_date"] == date)
                            {
                                view.open_editor(window, cx);
                            } else {
                                view.restore_market = false;
                                view.error = "报告日期已变更，已保留补录草稿。".into();
                            }
                        }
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
            json!({"tool_id": self.current, "values": self.values(cx)}),
            window,
            cx,
            |view, result, _, _| match result {
                Ok(path) => view.open_path(text(&path)),
                Err(error) => view.error = error,
            },
        );
    }

    fn shutdown(&mut self, window: &Window, cx: &mut Context<Self>) {
        if self.closing || self.flush_account_before_shutdown(window, cx) {
            return;
        }
        if self.ready
            && !self.offline
            && preferences::write(
                &self.directory.join("session.json"),
                &self.snapshot(window, cx),
            )
            .is_err()
        {
            eprintln!("退出时无法保存工作状态");
        }
        self.closing = true;
        let service = self.backend.clone();
        let last_tool = (!self.offline).then(|| self.current.clone());
        cx.spawn_in(window, async move |view, cx| {
            cx.background_spawn(async move {
                if let Some(tool_id) = last_tool {
                    if let Err(error) =
                        service.request("ui.navigation.save", json!({"tool_id": tool_id}))
                    {
                        eprintln!("无法保存上次使用的工具：{error}");
                    }
                }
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
        if self.closing || self.close_prompt {
            return;
        }
        if self.system.installing {
            self.open_system(window, cx);
            return;
        }
        if self.backend.is_disconnected() && self.system.account_dirty {
            self.close_prompt = true;
            let answer = window.prompt(
                PromptLevel::Warning,
                "后台断开，账号修改无法保存",
                Some("退出将放弃尚未保存的账号修改。"),
                &["继续编辑", "放弃并退出"],
                cx,
            );
            cx.spawn_in(window, async move |view, cx| {
                let discard = answer.await == Ok(1);
                let _ = view.update_in(cx, |v, w, c| {
                    v.close_prompt = false;
                    if discard {
                        v.system.account_dirty = false;
                        v.close(w, c);
                    }
                });
            })
            .detach();
            return;
        }
        if self.wps_dirty(cx) {
            self.leave_wps_for(wps::WpsExit::Close, window, cx);
            return;
        }
        if let Some(editor) = &self.editor {
            if editor.saving || editor.confirming {
                return;
            }
            if editor.data(&self.report_date, cx) != editor.initial {
                self.close_prompt = true;
                let can_save = self.prefs["restore"] != false && !self.offline;
                let choices: &[&str] = if can_save {
                    &["继续编辑", "放弃并退出", "保留草稿并退出"]
                } else {
                    &["继续编辑", "放弃并退出"]
                };
                let answer = window.prompt(
                    PromptLevel::Warning,
                    "市场补录有未保存的修改",
                    None,
                    choices,
                    cx,
                );
                cx.spawn_in(window, async move |view, cx| {
                    let choice = answer.await;
                    let _ = view.update_in(cx, |v, w, c| {
                        v.close_prompt = false;
                        if choice == Ok(2) && !v.preserve_draft(w, c) {
                            return;
                        }
                        if matches!(choice, Ok(1 | 2)) {
                            v.editor = None;
                            v.close(w, c);
                        }
                    });
                })
                .detach();
                return;
            }
            self.editor = None;
        }
        if !rows(&self.tasks).iter().any(active) && !self.submitting {
            self.close_topology(window, cx);
            return;
        }
        self.close_prompt = true;
        let confirm = window.prompt(
            PromptLevel::Warning,
            "任务仍在运行",
            Some("取消任务后退出？"),
            &["继续运行", "退出"],
            cx,
        );
        cx.spawn_in(window, async move |view, cx| {
            let confirmed = confirm.await == Ok(1);
            let _ = view.update_in(cx, |view, window, cx| {
                view.close_prompt = false;
                if confirmed {
                    view.close_topology(window, cx);
                }
            });
        })
        .detach();
    }

    fn close_topology(&mut self, window: &Window, cx: &mut Context<Self>) {
        if !self.topology_open || self.backend.is_disconnected() {
            self.shutdown(window, cx);
            return;
        }
        self.close_prompt = true;
        self.call(
            "ui.section.status",
            json!({}),
            window,
            cx,
            |view, result, window, cx| match result {
                Ok(status) if status["dirty"] != true => {
                    view.close_prompt = false;
                    view.shutdown(window, cx);
                }
                Ok(_) => {
                    let prompt = window.prompt(
                        PromptLevel::Warning,
                        "拓扑名单有未应用的修改",
                        Some("退出将丢弃尚未应用的浏览器编辑。"),
                        &["继续编辑", "退出"],
                        cx,
                    );
                    cx.spawn_in(window, async move |view, cx| {
                        let confirmed = prompt.await == Ok(1);
                        let _ = view.update_in(cx, |view, window, cx| {
                            view.close_prompt = false;
                            if confirmed {
                                view.shutdown(window, cx);
                            }
                        });
                    })
                    .detach();
                }
                Err(error) => {
                    view.close_prompt = false;
                    view.error = error;
                }
            },
        );
    }

    fn key(&mut self, event: &KeystrokeEvent, window: &mut Window, cx: &mut Context<Self>) -> bool {
        let key = &event.keystroke;
        if key.key == "escape" && self.close_power_adjust_popups() {
            cx.notify();
            return true;
        }
        if key.key == "tab"
            && !key.modifiers.platform
            && !key.modifiers.control
            && !key.modifiers.alt
        {
            if key.modifiers.shift {
                window.focus_prev(cx);
            } else {
                window.focus_next(cx);
            }
            return true;
        }
        if key.modifiers.platform && key.key == "q" {
            self.close(window, cx);
            return true;
        }
        if self.editor.is_some() {
            return self.market_key(event, window, cx);
        }
        if key.modifiers.platform && key.key == "s" && self.current == "wps-writer" {
            self.validate_wps(window, cx);
            return true;
        }
        if key.modifiers.platform
            && key.key == "enter"
            && self.ready
            && !self.status
            && !self.commands
            && !self.notes
            && !self.wps_dirty(cx)
        {
            self.submit(window, cx);
            return true;
        }
        if !key.modifiers.platform && self.command_key(&key.key, window, cx) {
            return true;
        }
        if key.modifiers.platform && key.key == "." && self.ready {
            if self.status {
                self.status = false;
                cx.notify();
            } else {
                self.open_system(window, cx);
            }
            return true;
        }
        if key.modifiers.platform && key.key == "k" && self.ready {
            self.open_commands(window, cx);
            return true;
        }
        if !self.status && !self.commands && !self.notes && self.date_key(&key.key, window, cx) {
            return true;
        }
        if key.key == "escape" && self.wind_preview.take().is_some() {
            cx.notify();
            return true;
        }
        if key.key == "escape" && self.close_wps_panel() {
            cx.notify();
            return true;
        }
        if key.key == "escape" && self.tool_settings {
            self.tool_settings = false;
            cx.notify();
            return true;
        }
        if key.key == "escape" && self.system.record.take().is_some() {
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
    let mut args = std::env::args_os()
        .skip(1)
        .filter(|arg| !arg.as_encoded_bytes().starts_with(b"-psn_"))
        .map(PathBuf::from);
    let (command, offline) = match args.next() {
        Some(mode) if mode.as_os_str() == "--workspace" => {
            let root = args
                .next()
                .ok_or("缺少源码目录")?
                .canonicalize()
                .map_err(|e| e.to_string())?;
            let home = args.next().ok_or("缺少开发数据目录")?;
            (system::source_command(&root, &home)?, false)
        }
        Some(root) => {
            let data = args.next().ok_or("缺少离线样例数据目录")?;
            (system::offline_command(&root, &data)?, true)
        }
        None => (system::installed_command()?, false),
    };
    if args.next().is_some() {
        return Err("参数过多".into());
    }
    let directory = command
        .get_envs()
        .find(|(k, _)| *k == "TOOLBOX_DATA_ROOT")
        .and_then(|(_, v)| v)
        .map(PathBuf::from)
        .ok_or("缺少数据目录")?
        .join(".toolbox/desktop");
    let prefs = preferences::read(&directory.join("preferences.json"));
    let (tx, rx) = async_channel::unbounded();
    let launcher = Arc::new(recovery::Service {
        command: std::sync::Mutex::new(command),
        notices: tx,
    });
    let backend = launcher.launch(0)?;
    let app = gpui_kit::application().with_assets(gpui_kit::assets::Assets);
    app.on_reopen(|cx| {
        cx.activate(true);
        if let Some(w) = cx.windows().first() {
            let _ = w.update(cx, |_, w, _| w.activate_window());
        }
    });
    app.run(move |cx| {
        gpui_kit::init(cx);
        preferences::appearance(&prefs, cx);
        let session = preferences::read(&directory.join("session.json"));
        let display = cx
            .displays()
            .into_iter()
            .find(|d| {
                prefs["bounds"] != false
                    && d.uuid()
                        .is_ok_and(|id| session["display"] == id.to_string())
            })
            .or_else(|| cx.primary_display());
        let options = WindowOptions {
            display_id: display.as_ref().map(|d| d.id()),
            window_bounds: display.map(|display| {
                WindowBounds::Windowed(session::fit(
                    if prefs["bounds"] == false {
                        &Value::Null
                    } else {
                        &session["bounds"]
                    },
                    display.visible_bounds(),
                ))
            }),
            window_min_size: Some(size(px(680.), px(560.))),
            titlebar: Some(TitlebarOptions {
                title: Some(
                    if offline {
                        "电力工具箱 · GPUI 离线原型"
                    } else {
                        "电力工具箱"
                    }
                    .into(),
                ),
                appears_transparent: true,
                traffic_light_position: Some(point(px(13.), px(14.))),
            }),
            ..Default::default()
        };
        let service = backend.clone();
        let result = gpui_kit::open_window(options, cx, move |window, cx| {
            cx.new(|cx| Pilot::new(service, offline, directory, prefs, launcher, rx, window, cx))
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
