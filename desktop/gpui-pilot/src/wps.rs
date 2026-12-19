use super::*;
use crate::view::{Palette, button, column, line};
use gpui_kit::component::input::Input;
use std::collections::BTreeSet;

const TOOL: &str = "wps-writer";
const REGION_FIELDS: [(&str, &str); 6] = [
    ("source_sheet", "来源工作表"),
    ("source_start", "来源起始"),
    ("source_end", "来源结束"),
    ("target_sheet", "目标工作表"),
    ("target_start", "目标起始"),
    ("target_end", "目标结束"),
];
const ROW_FIELDS: [(&str, &str); 4] = [
    ("name", "配置名称"),
    ("local_file", "本地 Excel"),
    ("source_url", "来源金山文档"),
    ("kdocs_url", "目标金山文档"),
];

#[derive(Default)]
pub struct Wps {
    pub config: Value,
    selected: BTreeSet<usize>,
    pub draft: Option<Draft>,
    saving: bool,
    recovery: Value,
    observed_task: String,
    details: Value,
    sheets: String,
}

pub struct Draft {
    index: usize,
    raw: Value,
    fields: HashMap<&'static str, Entity<InputState>>,
    regions: Vec<[Entity<InputState>; 6]>,
}

fn input(value: &str, window: &mut Window, cx: &mut Context<Pilot>) -> Entity<InputState> {
    let input = cx.new(|cx| InputState::new(window, cx));
    input.update(cx, |input, cx| {
        input.set_value(value.to_owned(), window, cx)
    });
    input
}

impl Draft {
    fn make(index: usize, raw: Value, window: &mut Window, cx: &mut Context<Pilot>) -> Self {
        let fields = ROW_FIELDS
            .into_iter()
            .map(|(key, _)| (key, input(text(&raw[key]), window, cx)))
            .collect();
        let regions = rows(&raw["regions"])
            .iter()
            .map(|row| REGION_FIELDS.map(|(key, _)| input(text(&row[key]), window, cx)))
            .collect();
        Self {
            index,
            raw,
            fields,
            regions,
        }
    }

    fn value(&self, cx: &App) -> Value {
        let mut raw = self.raw.clone();
        for (key, field) in &self.fields {
            raw[*key] = json!(field.read(cx).value().as_ref().trim());
        }
        raw["regions"] = json!(
            self.regions
                .iter()
                .map(|region| Value::Object(
                    REGION_FIELDS
                        .iter()
                        .zip(region)
                        .map(|((key, _), input)| {
                            let value = input.read(cx).value();
                            let value = if key.ends_with("_sheet") {
                                value.trim().to_owned()
                            } else {
                                value.trim().to_ascii_uppercase()
                            };
                            (key.to_string(), json!(value))
                        })
                        .collect()
                ))
                .collect::<Vec<_>>()
        );
        raw
    }
}

impl Pilot {
    pub fn wps_values(&self) -> Value {
        self.wps_task_values(&self.wps.selected, json!({}))
    }

    fn wps_task_values(&self, indexes: &BTreeSet<usize>, operation: Value) -> Value {
        json!({"config": self.wps.config.to_string(), "operation": operation.to_string(),
            "selected_indexes": indexes.iter().map(|index| (index + 1).to_string()).collect::<Vec<_>>().join(",")})
    }

    pub fn wps_can_run(&mut self, action: &str, cx: &mut Context<Self>) -> bool {
        let message = if self.wps.saving || self.wps.draft.is_some() {
            "请先保存或取消配置编辑。"
        } else if action == "run" && !self.wps.recovery.is_null() {
            "请先核对上次写入结果，或从恢复记录继续。"
        } else if self.wps.selected.is_empty() {
            "请先选择要执行的配置。"
        } else {
            return true;
        };
        self.error = message.into();
        cx.notify();
        false
    }

    pub fn load_wps_recovery(&self, window: &Window, cx: &Context<Self>) {
        self.call(
            "wps.recovery",
            json!({"config":self.wps.config}),
            window,
            cx,
            |view, result, _, _| match result {
                Ok(data) => view.wps.recovery = data,
                Err(error) => view.error = error,
            },
        );
    }

    pub fn observe_wps(&mut self, window: &Window, cx: &Context<Self>) {
        let event = rows(&self.tasks)
            .iter()
            .rev()
            .find(|task| task["tool_id"] == TOOL && !active(task));
        if let Some(task) = event {
            if task["id"] == self.wps.observed_task {
                return;
            }
            self.wps.observed_task = text(&task["id"]).into();
            let action = text(&task["action"]);
            match action {
                "run" => {
                    if task["state"] == "succeeded" {
                        self.wps.selected.clear();
                    }
                    self.load_wps_recovery(window, cx);
                }
                "inspect" if task["state"] == "succeeded" => {
                    self.wps.sheets = format!(
                        "{}\n{}",
                        text(&task["result"]["title"]),
                        sheet_names(&task["result"]["sheets"])
                    );
                }
                "preview" => self.wps.details = task["result"].clone(),
                _ => (),
            }
        }
    }

    fn edit_wps(&mut self, index: usize, window: &mut Window, cx: &mut Context<Self>) {
        let raw = rows(&self.wps.config["configs"]).get(index).cloned().unwrap_or_else(|| json!({
            "name": "", "local_file": "", "source_type": "excel", "source_url": "", "kdocs_url": "", "regions": [{}]
        }));
        self.wps.sheets.clear();
        self.wps.draft = Some(Draft::make(index, raw, window, cx));
        cx.notify();
    }

    fn persist_wps(&mut self, config: Value, window: &Window, cx: &mut Context<Self>) {
        self.wps.saving = true;
        self.call(
            "wps.save",
            json!({"config": config}),
            window,
            cx,
            move |view, result, window, cx| {
                view.wps.saving = false;
                match result {
                    Ok(_) => {
                        view.wps.config = config;
                        view.wps.selected.clear();
                        view.wps.draft = None;
                        view.load_wps_recovery(window, cx);
                    }
                    Err(error) => view.error = error,
                }
            },
        );
        cx.notify();
    }

    fn validate_wps(&mut self, window: &Window, cx: &mut Context<Self>) {
        let Some(draft) = &self.wps.draft else {
            return;
        };
        let row = draft.value(cx);
        let index = draft.index;
        let error = if text(&row["name"]).is_empty() {
            "请填写配置名称。"
        } else if row["source_type"] == "kdocs" && text(&row["source_url"]).is_empty() {
            "请填写来源表格链接。"
        } else if row["source_type"] != "kdocs" && text(&row["local_file"]).is_empty() {
            "请选择本地来源文件。"
        } else if text(&row["kdocs_url"]).is_empty() {
            "请填写目标表格链接。"
        } else if rows(&row["regions"]).is_empty() {
            "请至少添加一个写入区域。"
        } else {
            ""
        };
        if !error.is_empty() {
            self.error = error.into();
            cx.notify();
            return;
        }
        self.wps.saving = true;
        self.error.clear();
        let backend = self.backend.clone();
        cx.spawn_in(window, async move |view, cx| {
            let checked = cx
                .background_spawn(async move {
                    for (i, region) in rows(&row["regions"]).iter().enumerate() {
                        let errors = backend.request("ui.wps.region.validate", region.clone())?;
                        if let Some((key, error)) =
                            errors.as_object().and_then(|errors| errors.iter().next())
                        {
                            let label = REGION_FIELDS
                                .iter()
                                .find_map(|(field, label)| (*field == key).then_some(*label))
                                .unwrap_or(key);
                            return Err(format!("区域 {} · {} · {}", i + 1, label, text(error)));
                        }
                    }
                    Ok(row)
                })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                view.wps.saving = false;
                match checked {
                    Ok(row) => {
                        let mut config = view.wps.config.clone();
                        if let Some(list) = config["configs"].as_array_mut() {
                            if index < list.len() {
                                list[index] = row;
                            } else {
                                list.push(row);
                            }
                            view.persist_wps(config, window, cx);
                        }
                    }
                    Err(error) => view.error = error,
                }
                cx.notify();
            });
        })
        .detach();
        cx.notify();
    }

    fn inspect_wps(&mut self, target: bool, window: &mut Window, cx: &mut Context<Self>) {
        let Some(draft) = &self.wps.draft else {
            return;
        };
        let raw = draft.value(cx);
        if !target && raw["source_type"] == "excel" {
            self.call(
                "ui.local.sheets",
                json!({"path":raw["local_file"]}),
                window,
                cx,
                |view, result, _, _| match result {
                    Ok(sheets) => view.wps.sheets = sheet_names(&sheets),
                    Err(error) => view.error = error,
                },
            );
        } else {
            let url = &raw[if target { "kdocs_url" } else { "source_url" }];
            let values = self.wps_task_values(&BTreeSet::new(), json!({
                "method":"read_online_document_info", "arguments": {
                    "url": url, "browser_mode": self.wps.config["browser_mode"], "cdp_url": self.wps.config["cdp_url"]
                }
            }));
            self.prepare_action(
                TOOL.into(),
                "inspect".into(),
                values,
                String::new(),
                window,
                cx,
            );
        }
    }

    fn transfer_wps(&self, export: bool, window: &Window, cx: &Context<Self>) {
        if export {
            let home = std::env::var_os("HOME")
                .map(PathBuf::from)
                .unwrap_or_default()
                .join("Downloads");
            let picked = cx.prompt_for_new_path(&home, Some("WPS写入配置.json"));
            cx.spawn_in(window, async move |view, cx| {
                if let Ok(Ok(Some(path))) = picked.await {
                    let _ = view.update_in(cx, |view, window, cx| {
                        view.call(
                            "wps.export",
                            json!({"config":view.wps.config, "path":path.with_extension("json")}),
                            window,
                            cx,
                            |view, result, _, _| {
                                if let Err(error) = result {
                                    view.error = error;
                                }
                            },
                        );
                    });
                }
            })
            .detach();
        } else {
            let picked = cx.prompt_for_paths(PathPromptOptions {
                files: true,
                directories: false,
                multiple: false,
                prompt: Some("导入 WPS 配置模板".into()),
            });
            cx.spawn_in(window, async move |view, cx| {
                if let Ok(Ok(Some(paths))) = picked.await {
                    let Some(path) = paths.first() else {
                        return;
                    };
                    let _ = view.update_in(cx, |view, window, cx| {
                        view.call(
                            "wps.import",
                            json!({"path": path}),
                            window,
                            cx,
                            |view, result, window, cx| match result {
                                Ok(imported) => {
                                    let mut config = view.wps.config.clone();
                                    if let Some(items) = config["configs"].as_array_mut() {
                                        for mut row in rows(&imported["configs"]).iter().cloned() {
                                            let name = text(&row["name"]).to_owned();
                                            let mut next = name.clone();
                                            let mut n = 2;
                                            while items.iter().any(|item| item["name"] == next) {
                                                next = format!("{name}（{n}）");
                                                n += 1;
                                            }
                                            row["name"] = json!(next);
                                            items.push(row);
                                        }
                                        view.persist_wps(config, window, cx);
                                    }
                                }
                                Err(error) => view.error = error,
                            },
                        );
                    });
                }
            })
            .detach();
        }
    }

    pub fn render_wps(&self, p: Palette, cx: &Context<Self>) -> Div {
        let disabled = self.busy() || self.wps.saving;
        if let Some(draft) = &self.wps.draft {
            return self.render_wps_draft(draft, disabled, p, cx);
        }
        let entries = rows(&self.wps.config["configs"]);
        let mut form = column().gap_3().child(
            line()
                .gap_2()
                .flex_wrap()
                .child(
                    button("wps-add", "新建配置", p, false, disabled).on_click(cx.listener(
                        move |view, _, window, cx| {
                            if !disabled {
                                view.edit_wps(rows(&view.wps.config["configs"]).len(), window, cx);
                            }
                        },
                    )),
                )
                .child(
                    button("wps-select-all", "全选 / 清空", p, false, disabled).on_click(
                        cx.listener(move |view, _, _, cx| {
                            if !disabled {
                                let count = rows(&view.wps.config["configs"]).len();
                                view.wps.selected = if view.wps.selected.len() == count {
                                    BTreeSet::new()
                                } else {
                                    (0..count).collect()
                                };
                                cx.notify();
                            }
                        }),
                    ),
                )
                .child(
                    button("wps-import", "导入模板", p, false, disabled).on_click(cx.listener(
                        move |view, _, window, cx| {
                            if !disabled {
                                view.transfer_wps(false, window, cx);
                            }
                        },
                    )),
                )
                .child(
                    button("wps-export", "导出模板", p, false, disabled).on_click(cx.listener(
                        move |view, _, window, cx| {
                            if !disabled {
                                view.transfer_wps(true, window, cx);
                            }
                        },
                    )),
                ),
        );
        for (i, entry) in entries.iter().enumerate() {
            let selected = self.wps.selected.contains(&i);
            form = form.child(
                line()
                    .gap_2()
                    .flex_wrap()
                    .child(
                        button(
                            ("wps-pick", i),
                            format!(
                                "{} {}",
                                if selected { "✓" } else { "○" },
                                text(&entry["name"])
                            ),
                            p,
                            selected,
                            disabled,
                        )
                        .on_click(cx.listener(move |view, _, _, cx| {
                            if !disabled {
                                if !view.wps.selected.remove(&i) {
                                    view.wps.selected.insert(i);
                                }
                                cx.notify();
                            }
                        })),
                    )
                    .child(
                        div()
                            .flex_1()
                            .child(format!("{} 个区域", rows(&entry["regions"]).len())),
                    )
                    .child(
                        button(("wps-edit", i), "编辑", p, false, disabled).on_click(cx.listener(
                            move |view, _, window, cx| {
                                if !disabled {
                                    view.edit_wps(i, window, cx);
                                }
                            },
                        )),
                    )
                    .child(
                        button(("wps-copy", i), "复制", p, false, disabled).on_click(cx.listener(
                            move |view, _, window, cx| {
                                if !disabled {
                                    let mut row = view.wps.config["configs"][i].clone();
                                    row["name"] = json!(format!("{} 副本", text(&row["name"])));
                                    let next = rows(&view.wps.config["configs"]).len();
                                    view.wps.draft = Some(Draft::make(next, row, window, cx));
                                    cx.notify();
                                }
                            },
                        )),
                    )
                    .child(
                        button(("wps-remove", i), "删除", p, false, disabled).on_click(
                            cx.listener(move |_, _, window, cx| {
                                if disabled {
                                    return;
                                }
                                let prompt = window.prompt(
                                    PromptLevel::Warning,
                                    "删除此配置？",
                                    None,
                                    &["删除", "取消"],
                                    cx,
                                );
                                cx.spawn_in(window, async move |view, cx| {
                                    if prompt.await == Ok(0) {
                                        let _ = view.update_in(cx, |view, window, cx| {
                                            let mut config = view.wps.config.clone();
                                            if let Some(list) = config["configs"]
                                                .as_array_mut()
                                                .filter(|list| i < list.len())
                                            {
                                                list.remove(i);
                                                view.persist_wps(config, window, cx);
                                            }
                                        });
                                    }
                                })
                                .detach();
                            }),
                        ),
                    ),
            );
        }
        if !self.wps.recovery.is_null() {
            form = form.child(self.render_recovery(disabled, p, cx));
        }
        if !self.wps.details.is_null() {
            form = form.child(text(&self.wps.details["message"]).to_owned());
            for region in rows(&self.wps.details["regions"]) {
                form = form
                    .child(format!(
                        "{} · {}!{}",
                        text(&region["target"]),
                        text(&region["sheet"]),
                        text(&region["range"])
                    ))
                    .children(rows(&region["values"]).iter().map(|row| {
                        rows(row)
                            .iter()
                            .map(|cell| {
                                cell.as_str().map(str::to_owned).unwrap_or_else(|| {
                                    if cell.is_null() {
                                        String::new()
                                    } else {
                                        cell.to_string()
                                    }
                                })
                            })
                            .collect::<Vec<_>>()
                            .join("  |  ")
                    }));
            }
        }
        form
    }

    fn render_wps_draft(
        &self,
        draft: &Draft,
        disabled: bool,
        p: Palette,
        cx: &Context<Self>,
    ) -> Div {
        let excel = draft.raw["source_type"] != "kdocs";
        let mut form = column()
            .gap_2()
            .child(line().gap_2().child("来源类型").children(
                [(true, "本地 Excel"), (false, "在线表格")].map(|(local, label)| {
                    button(label, label, p, local == excel, disabled).on_click(cx.listener(
                        move |view, _, _, cx| {
                            if let Some(draft) = view.wps.draft.as_mut().filter(|_| !disabled) {
                                draft.raw["source_type"] =
                                    json!(if local { "excel" } else { "kdocs" });
                                view.wps.sheets.clear();
                                cx.notify();
                            }
                        },
                    ))
                }),
            ));
        for (key, label) in ROW_FIELDS {
            if (key == "local_file" && !excel) || (key == "source_url" && excel) {
                continue;
            }
            let mut row = line().gap_2().child(
                div().flex_1().min_w_0().child(
                    Input::new(&draft.fields[key])
                        .disabled(disabled)
                        .aria_label(label),
                ),
            );
            if key == "local_file" {
                row = row.child(
                    button("wps-pick-local", "选择 Excel…", p, false, disabled).on_click(
                        cx.listener(move |_, _, window, cx| {
                            if disabled {
                                return;
                            }
                            let picker = cx.prompt_for_paths(PathPromptOptions {
                                files: true,
                                directories: false,
                                multiple: false,
                                prompt: Some("选择来源 Excel".into()),
                            });
                            cx.spawn_in(window, async move |view, cx| {
                                if let Ok(Ok(Some(paths))) = picker.await {
                                    let Some(path) = paths.first() else {
                                        return;
                                    };
                                    let _ = view.update_in(cx, |view, window, cx| {
                                        if let Some(draft) = &view.wps.draft {
                                            draft.fields["local_file"].update(cx, |input, cx| {
                                                input.set_value(
                                                    path.to_string_lossy().into_owned(),
                                                    window,
                                                    cx,
                                                )
                                            });
                                        }
                                    });
                                }
                            })
                            .detach();
                        }),
                    ),
                );
            }
            if key != "name" {
                row = row.child(
                    button(
                        SharedString::from(format!("wps-sheets-{key}")),
                        "读取工作表",
                        p,
                        false,
                        disabled,
                    )
                    .on_click(cx.listener(move |view, _, window, cx| {
                        if !disabled {
                            view.inspect_wps(key == "kdocs_url", window, cx);
                        }
                    })),
                );
            }
            form = form.child(column().gap_1().child(label).child(row));
        }
        form = form.when(!self.wps.sheets.is_empty(), |form| {
            form.child(self.wps.sheets.clone())
        });
        for (index, region) in draft.regions.iter().enumerate() {
            form = form.child(
                column()
                    .gap_1()
                    .p_2()
                    .border_1()
                    .border_color(rgb(p.border))
                    .rounded(px(6.))
                    .child(
                        line()
                            .justify_between()
                            .child(format!("写入区域 {}", index + 1))
                            .child(
                                button(("wps-region-remove", index), "移除", p, false, disabled)
                                    .on_click(cx.listener(move |view, _, _, cx| {
                                        if let Some(draft) =
                                            view.wps.draft.as_mut().filter(|draft| {
                                                !disabled && index < draft.regions.len()
                                            })
                                        {
                                            draft.regions.remove(index);
                                            cx.notify();
                                        }
                                    })),
                            ),
                    )
                    .children(region.chunks(3).enumerate().map(|(side, fields)| {
                        line()
                            .gap_2()
                            .children(fields.iter().enumerate().map(|(i, field)| {
                                let label = REGION_FIELDS[side * 3 + i].1;
                                column()
                                    .flex_1()
                                    .min_w_0()
                                    .gap_1()
                                    .child(label)
                                    .child(Input::new(field).disabled(disabled).aria_label(label))
                            }))
                    })),
            );
        }
        form.child(
            line()
                .gap_2()
                .child(
                    button("wps-region-add", "添加写入区域", p, false, disabled).on_click(
                        cx.listener(move |view, _, window, cx| {
                            if !disabled {
                                let values = std::array::from_fn(|_| input("", window, cx));
                                if let Some(draft) = &mut view.wps.draft {
                                    draft.regions.push(values);
                                }
                                cx.notify();
                            }
                        }),
                    ),
                )
                .child(
                    button("wps-save", "保存配置", p, true, disabled).on_click(cx.listener(
                        move |view, _, window, cx| {
                            if !disabled {
                                view.validate_wps(window, cx);
                            }
                        },
                    )),
                )
                .child(
                    button("wps-discard", "取消编辑", p, false, disabled).on_click(cx.listener(
                        move |view, _, _, cx| {
                            if !disabled {
                                view.wps.draft = None;
                                cx.notify();
                            }
                        },
                    )),
                ),
        )
    }

    fn render_recovery(&self, disabled: bool, p: Palette, cx: &Context<Self>) -> Div {
        let revision = self.wps.recovery["revision"].clone();
        let mut panel = column()
            .gap_2()
            .p_2()
            .border_1()
            .border_color(rgb(p.border))
            .child("核对上次写入结果");
        for (index, target) in rows(&self.wps.recovery["targets"]).iter().enumerate() {
            let state = text(&target["state"]);
            let indexes: BTreeSet<usize> = rows(&target["indexes"])
                .iter()
                .filter_map(|v| v.as_u64().map(|v| v as usize))
                .collect();
            let unknown = state == "unknown";
            let ranges = rows(&target["ranges"])
                .iter()
                .map(text)
                .collect::<Vec<_>>()
                .join("、");
            let can_retry =
                !disabled && !indexes.is_empty() && matches!(state, "pending" | "unknown");
            let revision = revision.clone();
            panel = panel.child(column().gap_1().child(format!("{} · {}",
                text(&target["label"]), match state { "pending" => "未写入", "verified" => "回读一致", _ => "结果不明" }))
                .child(ranges.clone())
                .when(can_retry, |row| row.child(button(("wps-recover", index), "核对后继续写入", p, false, false)
                    .on_click(cx.listener(move |view, _, window, cx| {
                        let gate = if unknown {
                            format!("该目标可能已写入部分或全部数据。请先在线核对以下区域，再确认重新覆盖。\n{ranges}")
                        } else { String::new() };
                        let values = view.wps_task_values(&indexes, json!({"revision":revision,"reviewed":unknown}));
                        view.prepare_action(TOOL.into(), "run".into(), values, gate, window, cx);
                    })))));
        }
        panel.child(
            button("wps-review-done", "结束本批次", p, false, disabled).on_click(cx.listener(
                move |_, _, window, cx| {
                    if disabled {
                        return;
                    }
                    let revision = revision.clone();
                    let prompt = window.prompt(
                        PromptLevel::Warning,
                        "结束本批次？",
                        Some("请逐份核对在线表格。结束后将移除本批次的防重复写入记录。"),
                        &["已核对，结束批次", "取消"],
                        cx,
                    );
                    cx.spawn_in(window, async move |view, cx| {
                        if prompt.await == Ok(0) {
                            let _ = view.update_in(cx, |view, window, cx| {
                                view.call(
                                    "wps.review",
                                    json!({"revision":revision,"reviewed":true}),
                                    window,
                                    cx,
                                    |view, result, window, cx| match result {
                                        Ok(_) => {
                                            view.wps.selected.clear();
                                            view.load_wps_recovery(window, cx);
                                        }
                                        Err(error) => view.error = error,
                                    },
                                );
                            });
                        }
                    })
                    .detach();
                },
            )),
        )
    }
}

fn sheet_names(sheets: &Value) -> String {
    rows(sheets)
        .iter()
        .map(|sheet| {
            sheet
                .as_str()
                .unwrap_or_else(|| sheet["name"].as_str().unwrap_or(""))
        })
        .filter(|name| !name.is_empty())
        .collect::<Vec<_>>()
        .join(" · ")
}
