use super::*;
use std::time::Duration;

pub fn fit(saved: &Value, screen: Bounds<Pixels>) -> Bounds<Pixels> {
    let number = |i: usize, default: f32| px(saved[i].as_f64().unwrap_or(default as f64) as f32);
    let size = size(
        number(2, 1440.).max(px(680.)).min(screen.size.width),
        number(3, 820.).max(px(560.)).min(screen.size.height),
    );
    let center = Bounds::centered_at(screen.center(), size);
    let origin = point(
        number(0, center.origin.x.into()),
        number(1, center.origin.y.into()),
    );
    Bounds::new(
        origin.clamp(
            &screen.origin,
            &(screen.origin
                + point(
                    screen.size.width - size.width,
                    screen.size.height - size.height,
                )),
        ),
        size,
    )
}

fn keep_field(tool: &str, kind: &str, key: &str, same_day: bool) -> bool {
    tool != "wps-writer"
        && kind != "json"
        && key != "force"
        && (same_day || (kind != "date" && !(tool == "summary-upload" && key == "input_dir")))
}

impl Pilot {
    pub fn snapshot(&self, w: &Window, cx: &App) -> Value {
        let mut data = json!({"date":self.session_day,"collapsed":self.collapsed});
        if self.prefs["bounds"] != false {
            if let Some(id) = w.display(cx).and_then(|d| d.uuid().ok()) {
                data["display"] = json!(id.to_string());
            }
            let b = match w.window_bounds() {
                WindowBounds::Windowed(b)
                | WindowBounds::Fullscreen(b)
                | WindowBounds::Maximized(b) => b,
            };
            data["bounds"] = json!([
                f32::from(b.origin.x),
                f32::from(b.origin.y),
                f32::from(b.size.width),
                f32::from(b.size.height)
            ]);
        }
        if self.prefs["restore"] == false {
            return data;
        }
        data["tool"] = json!(self.current);
        data["logs_open"] = json!(self.logs_open);
        data["tool_settings"] = json!(self.tool_settings);
        data["forecast_predict"] = json!(self.forecast_predict);
        for item in rows(&self.boot["catalog"]) {
            let id = text(&item["id"]);
            for field in rows(&item["fields"]) {
                let key = text(&field["key"]);
                if !keep_field(id, text(&field["kind"]), key, true) {
                    continue;
                }
                data["fields"][id][key] = match id {
                    ONLINE => json!(
                        self.dates[usize::from(key == "end_date")]
                            .read(cx)
                            .value()
                            .as_ref()
                    ),
                    REPORT => self.report[key].clone(),
                    _ => self.forms.value(id, key, cx),
                };
            }
        }
        data["manual"] = self.manual.clone();
        data["draft"] = self.draft(cx);
        data
    }

    pub(crate) fn preserve_draft(&mut self, w: &Window, cx: &mut Context<Self>) -> bool {
        if preferences::write(&self.directory.join("session.json"), &self.snapshot(w, cx)).is_err()
        {
            self.error = "草稿保存失败，请继续编辑。".into();
            cx.notify();
            return false;
        }
        self.pending_draft = Some(self.draft(cx));
        true
    }

    fn draft(&self, cx: &App) -> Value {
        if let Some(editor) = &self.editor {
            let data = editor.data(&self.report_date, cx);
            if data != editor.initial {
                return json!({"market":data,"path":self.report["day_report"]});
            }
        }
        if self.wps_dirty(cx)
            && let Some(d) = &self.wps.draft
        {
            return json!({"wps":d.value(cx),"index":d.index,"original":self.wps.config["configs"][d.index]});
        }
        self.pending_draft.clone().unwrap_or_default()
    }

    pub fn restore(&mut self, data: &Value, w: &mut Window, cx: &mut Context<Self>) {
        if self.prefs["restore"] == false || self.offline {
            return;
        }
        let same_day = data["date"] == self.session_day;
        let mut missing = false;
        for item in rows(&self.boot["catalog"]) {
            let id = text(&item["id"]);
            for field in rows(&item["fields"]) {
                let key = text(&field["key"]);
                let kind = text(&field["kind"]);
                let value = &data["fields"][id][key];
                if value.is_null() || !keep_field(id, kind, key, same_day) {
                    continue;
                }
                let invalid =
                    |v: &Value| !text(v).is_empty() && !std::path::Path::new(text(v)).exists();
                if (matches!(kind, "file" | "directory") && invalid(value))
                    || (kind == "files" && rows(value).iter().any(invalid))
                {
                    missing |= value != &field["default"];
                    continue;
                }
                match id {
                    ONLINE => self.dates[usize::from(key == "end_date")]
                        .update(cx, |i, c| i.set_value(text(value).to_owned(), w, c)),
                    REPORT => self.report[key] = value.clone(),
                    _ => self.forms.set(id, key, value.clone(), w, cx),
                }
            }
        }
        let files = self.forms.value("group-upload", "files", cx);
        if !rows(&files).is_empty() {
            self.call(
                "ui.group.inspect",
                json!({"files":files}),
                w,
                cx,
                move |v, r, w, c| {
                    if v.forms.value("group-upload", "files", c) == files {
                        v.apply_patch("group-upload", r, w, c);
                    }
                },
            );
        }
        if data["fields"][REPORT]["day_report"] == self.report["day_report"]
            && data["manual"].is_object()
        {
            self.manual = data["manual"].clone();
        }
        self.logs_open = data["logs_open"] == true;
        self.tool_settings = data["tool_settings"] == true;
        self.forecast_predict = data["forecast_predict"] != false;
        if missing {
            self.error = "部分上次使用的文件或目录已失效，请重新选择。".into();
        }
        let draft = data["draft"].clone();
        if draft.is_null() {
            return;
        }
        self.pending_draft = Some(draft.clone());
        let prompt = w.prompt(
            PromptLevel::Warning,
            "恢复上次未保存的编辑？",
            Some("只恢复到编辑区，保存和写入仍需手动确认。"),
            &["恢复", "放弃"],
            cx,
        );
        cx.spawn_in(w, async move |view, cx| {
            let answer = prompt.await;
            let _ = view.update_in(cx, |v, w, c| {
                if answer == Ok(1) {
                    v.pending_draft = None;
                    return;
                }
                if answer != Ok(0) {
                    return;
                }
                if let Some(index) = draft["index"].as_u64().map(|x| x as usize) {
                    if v.wps.config["configs"][index] != draft["original"]
                        || index > rows(&v.wps.config["configs"]).len()
                    {
                        v.error = "原 WPS 配置已变更，已保留草稿，未覆盖配置。".into();
                    } else {
                        v.navigate("wps-writer", w, c);
                        v.wps.draft = Some(wps::Draft::make(index, draft["wps"].clone(), w, c));
                        v.wps.drilled = true;
                        v.pending_draft = None;
                    }
                } else if draft["path"] == v.report["day_report"] {
                    v.navigate(REPORT, w, c);
                    v.restore_market = true;
                    v.detect_date(text(&draft["path"]).to_owned(), w, c);
                } else {
                    v.error = "收益表路径已变化，已保留补录草稿。".into();
                }
                c.notify();
            });
        })
        .detach();
    }

    pub fn autosave(&self, window: &Window, cx: &Context<Self>) {
        cx.spawn_in(window, async move |view, cx| {
            let mut last = Value::Null;
            loop {
                cx.background_executor().timer(Duration::from_secs(4)).await;
                let Ok(done) = view.update_in(cx, |v, w, c| {
                    if v.closing {
                        return true;
                    }
                    if v.ready && !v.offline {
                        let data = v.snapshot(w, c);
                        if data != last {
                            if preferences::write(&v.directory.join("session.json"), &data).is_ok()
                            {
                                last = data;
                            } else {
                                v.error = "无法保存工作状态，请检查数据目录权限。".into();
                                c.notify();
                            }
                        }
                    }
                    false
                }) else {
                    break;
                };
                if done {
                    break;
                }
            }
        })
        .detach();
    }
}

#[cfg(test)]
mod tests {
    use super::{Bounds, ONLINE, REPORT, fit, json, keep_field, point, px, size};
    #[test]
    fn restored_window_stays_on_screen() {
        let screen = Bounds::new(point(px(0.), px(30.)), size(px(1280.), px(720.)));
        assert_eq!(fit(&json!([-2000, 2000, 1600, 900]), screen), screen);
        assert_eq!(
            fit(&json!([51, 56, 700, 600]), screen).origin,
            point(px(51.), px(56.))
        );
    }
    #[test]
    fn rollover_uses_business_defaults() {
        assert!(!keep_field(ONLINE, "date", "start_date", false));
        assert!(!keep_field(
            "summary-upload",
            "directory",
            "input_dir",
            false
        ));
        assert!(!keep_field("group-upload", "boolean", "force", true));
        assert!(keep_field(REPORT, "file", "day_report", false));
    }
}
