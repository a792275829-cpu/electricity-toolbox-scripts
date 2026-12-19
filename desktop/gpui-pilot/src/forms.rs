use super::*;
use crate::view::{Palette, button, column, line};
use gpui_kit::component::input::Input;

#[derive(Default)]
pub struct ToolForms {
    pub(crate) values: HashMap<String, Value>,
    inputs: HashMap<(String, String), Entity<InputState>>,
}

impl ToolForms {
    pub fn load(boot: &Value, window: &mut Window, cx: &mut Context<Pilot>) -> Self {
        let mut forms = Self::default();
        for tool in rows(&boot["catalog"]) {
            let id = text(&tool["id"]);
            let mut values = boot["initial"][id].clone();
            if !values.is_object() {
                values = json!({});
            }
            for field in rows(&tool["fields"]) {
                let key = text(&field["key"]);
                if values[key].is_null() {
                    values[key] = field["default"].clone();
                }
                if matches!(
                    text(&field["kind"]),
                    "date" | "number" | "text" | "directory"
                ) {
                    let value = match &values[key] {
                        Value::String(value) => value.clone(),
                        value => value.to_string(),
                    };
                    let input = cx.new(|cx| InputState::new(window, cx));
                    input.update(cx, |input, cx| input.set_value(value, window, cx));
                    if field["kind"] == "date" && matches!(id, "report" | "transaction-info") {
                        cx.observe(&input, |_, _, cx| cx.notify()).detach();
                    }
                    forms.inputs.insert((id.into(), key.into()), input);
                }
            }
            forms.values.insert(id.into(), values);
        }
        forms
    }

    fn input(&self, tool: &str, key: &str) -> Option<&Entity<InputState>> {
        self.inputs.get(&(tool.to_owned(), key.to_owned()))
    }

    pub fn value(&self, tool: &str, key: &str, cx: &App) -> Value {
        if let Some(input) = self.input(tool, key) {
            return json!(input.read(cx).value().as_ref());
        }
        self.values
            .get(tool)
            .map_or(Value::Null, |values| values[key].clone())
    }

    fn set(
        &mut self,
        tool: &str,
        key: &str,
        value: Value,
        window: &mut Window,
        cx: &mut Context<Pilot>,
    ) {
        if let Some(input) = self.input(tool, key) {
            input.update(cx, |input, cx| input.set_value(text(&value), window, cx));
        }
        if let Some(values) = self.values.get_mut(tool) {
            values[key] = value;
        }
        cx.notify();
    }
}

impl Pilot {
    pub(crate) fn tool(&self) -> &Value {
        rows(&self.boot["catalog"])
            .iter()
            .find(|item| item["id"] == self.current)
            .unwrap_or(&Value::Null)
    }

    pub(crate) fn values(&self, cx: &App) -> Value {
        if self.current == ONLINE {
            return json!({"start_date": self.dates[0].read(cx).value().as_ref(),
                "end_date": self.dates[1].read(cx).value().as_ref()});
        }
        if self.current == REPORT {
            let mut values = self.report.clone();
            if !self.manual.is_null() {
                values["manual_market"] = json!(self.manual.to_string());
            }
            return values;
        }
        if self.current == "wps-writer" {
            return self.wps_values();
        }
        Value::Object(
            rows(&self.tool()["fields"])
                .iter()
                .map(|field| {
                    let key = text(&field["key"]);
                    (key.to_owned(), self.forms.value(&self.current, key, cx))
                })
                .collect(),
        )
    }

    pub(crate) fn main_action(&self) -> &str {
        if self.current == "guangdong-price" {
            "predict"
        } else {
            "run"
        }
    }

    pub(crate) fn tool_form(&self, p: Palette, cx: &Context<Self>) -> Div {
        let tool = &self.current;
        let disabled = self.busy() || self.backend.is_disconnected();
        let mut form = column().gap_3();
        for field in rows(&self.tool()["fields"]) {
            let key = text(&field["key"]);
            let kind = text(&field["kind"]);
            let label = text(&field["label"]);
            let value = self.forms.value(tool, key, cx);
            let owner = tool.clone();
            let name = key.to_owned();
            let mut controls = line().gap_2().flex_wrap().min_w_0();
            if matches!(kind, "boolean" | "select") {
                let choices = if kind == "boolean" {
                    vec![(json!(true), "是"), (json!(false), "否")]
                } else {
                    rows(&field["choices"])
                        .iter()
                        .map(|row| (row[0].clone(), text(&row[1])))
                        .collect()
                };
                for (index, (choice, title)) in choices.into_iter().enumerate() {
                    let selected = value == choice;
                    let (owner, name) = (owner.clone(), name.clone());
                    controls = controls.child(
                        button(
                            SharedString::from(format!("{key}-{index}")),
                            title.to_owned(),
                            p,
                            selected,
                            disabled,
                        )
                        .on_click(cx.listener(
                            move |view, _, window, cx| {
                                if !disabled && owner == view.current {
                                    view.error.clear();
                                    view.forms.set(&owner, &name, choice.clone(), window, cx);
                                }
                            },
                        )),
                    );
                }
            } else if let Some(input) = self.forms.input(tool, key) {
                controls = controls.child(
                    div()
                        .w(px(if kind == "directory" { 410. } else { 205. }))
                        .max_w_full()
                        .child(
                            Input::new(input)
                                .disabled(disabled)
                                .aria_label(label.to_owned()),
                        ),
                );
                if kind == "date" {
                    let input = input.clone();
                    controls = controls.child(
                        button(
                            SharedString::from(format!("{key}-calendar")),
                            "选择日期",
                            p,
                            false,
                            disabled,
                        )
                        .on_click(cx.listener(
                            move |view, _, window, cx| {
                                if !disabled {
                                    let value =
                                        input.read(cx).value().parse::<jiff::civil::Date>().ok();
                                    if let Some(date) = value {
                                        view.calendar.update(cx, |calendar, cx| {
                                            calendar.set_date(date, window, cx);
                                        });
                                    }
                                    view.other_calendar = Some(input.clone());
                                    cx.notify();
                                }
                            },
                        )),
                    );
                }
            }
            if matches!(kind, "file" | "files" | "save" | "directory") {
                let chosen = field.clone();
                let save = kind == "save" && self.forms.value(tool, "mode", cx) != "upload";
                controls = controls.child(
                    button(
                        SharedString::from(format!("{key}-choose")),
                        if save {
                            "另存为…"
                        } else if kind == "directory" {
                            "选择目录…"
                        } else {
                            "选择文件…"
                        },
                        p,
                        false,
                        disabled,
                    )
                    .aria_label(format!("{label} · 选择路径"))
                    .on_click(cx.listener(move |view, _, window, cx| {
                        if !disabled {
                            view.pick_field(chosen.clone(), save, window, cx);
                        }
                    })),
                );
                let paths = if kind == "files" {
                    rows(&value).to_vec()
                } else if kind == "directory" || text(&value).is_empty() {
                    Vec::new()
                } else {
                    vec![value]
                };
                let mut list = column().gap_1();
                for (index, path) in paths.into_iter().enumerate() {
                    let path = text(&path).to_owned();
                    let owner = tool.clone();
                    let chosen = field.clone();
                    let multiple = kind == "files";
                    list = list.child(
                        line()
                            .gap_2()
                            .min_w_0()
                            .child(
                                div()
                                    .min_w_0()
                                    .truncate()
                                    .text_color(rgb(p.secondary))
                                    .child(path.clone()),
                            )
                            .child(
                                button(
                                    SharedString::from(format!("{key}-open-{index}")),
                                    "打开",
                                    p,
                                    false,
                                    false,
                                )
                                .on_click(cx.listener(move |view, _, _, _| view.open_path(&path))),
                            )
                            .child(
                                button(
                                    SharedString::from(format!("{key}-remove-{index}")),
                                    "移除",
                                    p,
                                    false,
                                    disabled,
                                )
                                .on_click(cx.listener(
                                    move |view, _, window, cx| {
                                        if disabled || owner != view.current {
                                            return;
                                        }
                                        let key = text(&chosen["key"]);
                                        let mut paths = if multiple {
                                            rows(&view.forms.value(&owner, key, cx)).to_vec()
                                        } else {
                                            Vec::new()
                                        };
                                        if multiple && index < paths.len() {
                                            paths.remove(index);
                                        }
                                        view.set_field_paths(&owner, &chosen, paths, window, cx);
                                    },
                                )),
                            ),
                    );
                }
                let drop_field = field.clone();
                let owner = tool.clone();
                let slot = column()
                    .gap_1()
                    .child(label.to_owned())
                    .child(controls)
                    .child(list);
                form = form.child(slot.id(SharedString::from(format!("drop-{key}"))).when(
                    !disabled,
                    |slot| {
                        slot.can_drop(|drop, _, _| drop.is::<ExternalPaths>())
                            .on_drop(cx.listener(move |view, paths: &ExternalPaths, window, cx| {
                                let files = paths.paths();
                                if drop_field["kind"] == "files" || files.len() == 1 {
                                    view.accept_paths(
                                        owner.clone(),
                                        drop_field.clone(),
                                        files.to_vec(),
                                        window,
                                        cx,
                                    );
                                } else {
                                    view.error = "此文件槽每次只接受一个路径。".into();
                                    cx.notify();
                                }
                            }))
                    },
                ));
            } else {
                form = form.child(column().gap_1().child(label.to_owned()).child(controls));
            }
        }
        self.form_extras(form, disabled, p, cx)
    }

    fn pick_field(&self, field: Value, save: bool, window: &Window, cx: &Context<Self>) {
        let owner = self.current.clone();
        let kind = text(&field["kind"]);
        let key = text(&field["key"]).to_owned();
        let multiple = kind == "files";
        let directory = kind == "directory";
        let current = self.forms.value(&owner, &key, cx);
        if save {
            self.call(
                "ui.dialog.directory",
                json!({"key": format!("{owner}.{key}"), "current": text(&current)}),
                window,
                cx,
                move |view, result, window, cx| {
                    let initial = match result {
                        Ok(value) => PathBuf::from(text(&value)),
                        Err(error) => {
                            view.error = error;
                            return;
                        }
                    };
                    let filename = std::path::Path::new(text(&current))
                        .file_name()
                        .and_then(|name| name.to_str())
                        .unwrap_or("报价容量.xlsx");
                    let picked = cx.prompt_for_new_path(&initial, Some(filename));
                    cx.spawn_in(window, async move |view, cx| {
                        if let Ok(Ok(Some(path))) = picked.await {
                            let _ = view.update_in(cx, |view, window, cx| {
                                view.accept_paths(
                                    owner,
                                    field,
                                    vec![path.with_extension("xlsx")],
                                    window,
                                    cx,
                                );
                            });
                        }
                    })
                    .detach();
                },
            );
        } else {
            let picked = cx.prompt_for_paths(PathPromptOptions {
                files: !directory,
                directories: directory,
                multiple,
                prompt: Some(text(&field["label"]).to_owned().into()),
            });
            cx.spawn_in(window, async move |view, cx| {
                if let Ok(Ok(Some(paths))) = picked.await {
                    let _ = view.update_in(cx, |view, window, cx| {
                        view.accept_paths(owner, field, paths, window, cx)
                    });
                }
            })
            .detach();
        }
    }

    fn accept_paths(
        &mut self,
        owner: String,
        field: Value,
        paths: Vec<PathBuf>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        if owner != self.current || self.busy() || paths.is_empty() {
            return;
        }
        if field["kind"] == "directory" && paths.iter().any(|path| !path.is_dir()) {
            self.error = "请选择文件夹。".into();
            cx.notify();
            return;
        }
        let extensions = rows(&field["extensions"]);
        if !extensions.is_empty()
            && paths.iter().any(|path| {
                !path
                    .extension()
                    .and_then(|ext| ext.to_str())
                    .is_some_and(|ext| {
                        extensions
                            .iter()
                            .any(|allowed| ext.eq_ignore_ascii_case(text(allowed)))
                    })
            })
        {
            self.error = format!(
                "{}：请选择 {} 文件。",
                text(&field["label"]),
                extensions.iter().map(text).collect::<Vec<_>>().join(" / ")
            );
            cx.notify();
            return;
        }
        let mut values = if field["kind"] == "files" {
            rows(&self.forms.value(&owner, text(&field["key"]), cx)).to_vec()
        } else {
            Vec::new()
        };
        for path in paths {
            let value = json!(path.to_string_lossy());
            if !values.contains(&value) {
                values.push(value);
            }
        }
        self.set_field_paths(&owner, &field, values, window, cx);
    }

    fn set_field_paths(
        &mut self,
        owner: &str,
        field: &Value,
        paths: Vec<Value>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        let key = text(&field["key"]);
        let path = paths.last().map(text).unwrap_or_default();
        let preference = format!("{owner}.{key}");
        let params = if field["kind"] == "files" {
            json!({"key": preference, "paths": paths, "path": path})
        } else {
            json!({"key": preference, "path": path, "directory": field["kind"] == "directory"})
        };
        let value = if field["kind"] == "files" {
            json!(paths)
        } else {
            json!(path)
        };
        self.error.clear();
        self.forms.set(owner, key, value.clone(), window, cx);
        self.call(
            "ui.dialog.remember",
            params,
            window,
            cx,
            |view, result, _, _| {
                if let Err(error) = result {
                    view.error = error;
                }
            },
        );
        if owner == "group-upload" {
            self.forms.set(owner, "_selection", Value::Null, window, cx);
            self.call(
                "ui.group.inspect",
                json!({"files": value}),
                window,
                cx,
                move |view, result, window, cx| {
                    if view.forms.value("group-upload", "files", cx) == value {
                        view.apply_patch("group-upload", result, window, cx);
                    }
                },
            );
        } else if owner == "daily-pdf-parser" && key == "pdf_path" {
            self.forms.set(owner, "output_path", json!(""), window, cx);
            self.forms.set(owner, "_date", Value::Null, window, cx);
            if !path.is_empty() {
                self.daily_pdf(path.to_owned(), window, cx);
            }
        }
    }

    fn daily_pdf(&self, path: String, window: &Window, cx: &Context<Self>) {
        let tool = "daily-pdf-parser";
        let source = json!(path);
        let saved = source.clone();
        self.call(
            "ui.daily.date",
            json!({"path": path}),
            window,
            cx,
            move |view, result, window, cx| {
                if view.forms.value(tool, "pdf_path", cx) == saved {
                    view.apply_patch(tool, result.map(|date| json!({"_date": date})), window, cx);
                }
            },
        );
        if self.forms.value(tool, "mode", cx) != "upload" {
            self.call(
                "ui.daily.output",
                json!({"path": path}),
                window,
                cx,
                move |view, result, window, cx| {
                    if view.forms.value(tool, "pdf_path", cx) == source
                        && text(&view.forms.value(tool, "output_path", cx)).is_empty()
                    {
                        view.apply_patch(
                            tool,
                            result.map(|output| json!({"output_path": output})),
                            window,
                            cx,
                        );
                    }
                },
            );
        }
    }

    fn apply_patch(
        &mut self,
        owner: &str,
        result: Result<Value, String>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        match result {
            Ok(Value::Object(patch)) => {
                for (key, value) in patch {
                    self.forms.set(owner, &key, value, window, cx);
                }
            }
            Ok(_) => (),
            Err(error) => self.error = error,
        }
    }

    fn form_extras(&self, mut form: Div, disabled: bool, p: Palette, cx: &Context<Self>) -> Div {
        let tool = self.current.as_str();
        if matches!(tool, "report" | "trade-analysis" | "group-upload") {
            form = form.child(
                button("auto-match", "自动匹配文件", p, false, disabled).on_click(cx.listener(
                    move |view, _, window, cx| {
                        if !disabled {
                            view.auto_match(window, cx);
                        }
                    },
                )),
            );
        }
        if tool == "section-analysis" {
            form = form.child(
                button("edit-topology", "编辑拓扑名单", p, false, disabled).on_click(cx.listener(
                    move |view, _, window, cx| {
                        if !disabled {
                            let path = view.forms.value("section-analysis", "topology_path", cx);
                            view.call(
                                "ui.section.editor",
                                json!({"input_path": path}),
                                window,
                                cx,
                                |view, result, window, cx| match result {
                                    Ok(_) if !view.topology_open => {
                                        view.topology_open = true;
                                        view.watch_topology(window, cx);
                                    }
                                    Ok(_) => (),
                                    Err(error) => view.error = error,
                                },
                            );
                        }
                    },
                )),
            );
        }
        if tool == "summary-upload" {
            let preview = self
                .recent()
                .map(|task| &task["result"]["upload_preview"])
                .unwrap_or(&Value::Null);
            if preview["source"] == self.forms.value(tool, "input_dir", cx) {
                for group in rows(&preview["groups"]) {
                    form = form
                        .child(format!(
                            "{} · {}",
                            text(&group["unit"]),
                            text(&group["target"])
                        ))
                        .children(
                            rows(&group["files"])
                                .iter()
                                .map(|file| text(file).to_owned()),
                        );
                    if !rows(&group["duplicates"]).is_empty() {
                        form = form.child(format!(
                            "同类文件可能覆盖：{}",
                            rows(&group["duplicates"])
                                .iter()
                                .map(text)
                                .collect::<Vec<_>>()
                                .join("、")
                        ));
                    }
                }
            }
        }
        if tool == "transaction-info" {
            let start = self.forms.value(tool, "start_date", cx);
            let end = self.forms.value(tool, "end_date", cx);
            let actual_end = crate::view::shift_date(text(&end), -3);
            if !actual_end.is_empty() {
                let actual_start = crate::view::shift_date(text(&start), -3);
                form = form.child(format!(
                    "日前 {} 至 {} · 实际 {} 至 {}",
                    start
                        .as_str()
                        .filter(|v| !v.is_empty())
                        .unwrap_or("按表接续"),
                    text(&end),
                    if actual_start.is_empty() {
                        "按表接续"
                    } else {
                        &actual_start
                    },
                    actual_end
                ));
            }
        }
        for key in ["_date", "_summary", "_selection", "_match_info"] {
            let value = self.forms.value(tool, key, cx);
            if !text(&value).is_empty() {
                form = form.child(text(&value).to_owned());
            }
        }
        form
    }

    fn auto_match(&self, window: &Window, cx: &Context<Self>) {
        match self.current.as_str() {
            "report" => {
                let values = self.values(cx);
                self.call(
                    "ui.report.match",
                    json!({"report_date": values["report_date"], "paths": values}),
                    window,
                    cx,
                    move |view, result, window, cx| {
                        if view.forms.value("report", "report_date", cx) != values["report_date"] {
                            return;
                        }
                        let result = result.map(|patch| {
                            let mut matched = patch["matched"].clone();
                            let count = matched.as_object().map_or(0, |items| items.len());
                            let mut info = vec![format!("已匹配 {count}/3 个工作簿。")];
                            for (key, label, offset) in [
                                ("online_workbook", "前一日 Excel", -1),
                                ("day_ahead_workbook", "报告日 Excel", 0),
                                ("daily_workbook", "前两日 Excel", -2),
                            ] {
                                let existing = text(&patch["existing"][key]["date"]);
                                let expected = crate::view::shift_date(text(&patch["day"]), offset);
                                if matched[key].is_null()
                                    && !existing.is_empty()
                                    && existing != expected
                                {
                                    info.push(format!(
                                        "{label}：已选日期 {existing}，应为 {expected}"
                                    ));
                                }
                            }
                            matched["_match_info"] = json!(info.join("\n"));
                            matched
                        });
                        view.apply_patch("report", result, window, cx);
                    },
                );
            }
            "trade-analysis" => self.call(
                "ui.trade.match",
                json!({}),
                window,
                cx,
                |view, result, window, cx| {
                    let result = result.map(|mut patch| {
                        patch["_match_info"] = json!(
                            rows(&patch["_match_rows"])
                                .iter()
                                .map(|row| {
                                    let path = text(&row["path"]);
                                    format!(
                                        "{}  {}",
                                        text(&row["date"]),
                                        if path.is_empty() { "未找到" } else { path }
                                    )
                                })
                                .collect::<Vec<_>>()
                                .join("\n")
                        );
                        patch
                    });
                    view.apply_patch("trade-analysis", result, window, cx);
                },
            ),
            "group-upload" => self.call(
                "auto_match",
                json!({"tool_id":"group-upload"}),
                window,
                cx,
                |view, result, window, cx| match result {
                    Ok(files) if view.current == "group-upload" && !view.busy() => view
                        .set_field_paths(
                            "group-upload",
                            &json!({"key":"files","kind":"files"}),
                            rows(&files["files"]).to_vec(),
                            window,
                            cx,
                        ),
                    Err(error) => view.error = error,
                    _ => (),
                },
            ),
            _ => (),
        }
    }

    fn watch_topology(&self, window: &Window, cx: &Context<Self>) {
        let backend = self.backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            loop {
                cx.background_executor()
                    .timer(std::time::Duration::from_secs(1))
                    .await;
                let backend = backend.clone();
                let result = cx
                    .background_spawn(
                        async move { backend.request("ui.section.status", json!({})) },
                    )
                    .await;
                let finished = match &result {
                    Ok(status) => status["closed"] == true,
                    Err(_) => true,
                };
                if view
                    .update_in(cx, |view, window, cx| {
                        if finished {
                            view.topology_open = false;
                        }
                        match result {
                            Ok(status) if status["applied"].is_string() => view.forms.set(
                                "section-analysis",
                                "topology_path",
                                status["applied"].clone(),
                                window,
                                cx,
                            ),
                            Err(error) => {
                                view.error = error;
                                cx.notify();
                            }
                            _ => (),
                        }
                    })
                    .is_err()
                    || finished
                {
                    break;
                }
            }
        })
        .detach();
    }
}
