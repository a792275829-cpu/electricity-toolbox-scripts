use super::*;
use gpui_kit::component::calendar::Calendar;
use gpui_kit::component::input::Input;
use jiff::{Span, civil::Date};
use std::time::Instant;

#[derive(Clone, Copy)]
pub struct Palette {
    pub surface: u32,
    pub sidebar: u32,
    pub subtle: u32,
    pub border: u32,
    pub muted: u32,
    pub text: u32,
    pub secondary: u32,
    pub accent: u32,
    pub selection: u32,
    on_accent: u32,
    pub danger: u32,
    pub success: u32,
    shade: u32,
}

impl Palette {
    fn new(window: &Window) -> Self {
        if theme_override().unwrap_or_else(|| {
            matches!(
                window.appearance(),
                WindowAppearance::Dark | WindowAppearance::VibrantDark
            )
        }) {
            Self {
                surface: 0x1b222a,
                sidebar: 0x171d24,
                subtle: 0x202832,
                border: 0x2a3644,
                muted: 0x8498aa,
                text: 0xe6eef5,
                secondary: 0xb8c9d8,
                accent: 0x68b0e8,
                selection: 0x1f3547,
                on_accent: 0x0d2233,
                danger: 0xfda29b,
                success: 0x86efac,
                shade: 0x00000085,
            }
        } else {
            Self {
                surface: 0xffffff,
                sidebar: 0xf1f4f8,
                subtle: 0xf3f6f9,
                border: 0xe1e7ee,
                muted: 0x6c7c8c,
                text: 0x16202a,
                secondary: 0x485868,
                accent: 0x1d567e,
                selection: 0xe4eff8,
                on_accent: 0xffffff,
                danger: 0xb42318,
                success: 0x166534,
                shade: 0x0f172a33,
            }
        }
    }
}

pub fn column() -> Div {
    div().flex().flex_col()
}
pub fn line() -> Div {
    div().flex().items_center()
}

pub fn button(
    id: impl Into<ElementId>,
    label: impl Into<SharedString>,
    p: Palette,
    primary: bool,
    disabled: bool,
) -> Stateful<Div> {
    let label = label.into();
    let primary = primary && !disabled;
    let color = if primary {
        p.on_accent
    } else if disabled {
        p.muted
    } else {
        p.text
    };
    line()
        .id(id)
        .h(px(32.))
        .px(px(12.))
        .justify_center()
        .rounded(px(8.))
        .border_1()
        .bg(rgb(if primary {
            p.accent
        } else if disabled {
            p.subtle
        } else {
            p.surface
        }))
        .border_color(rgb(if primary { p.accent } else { p.border }))
        .text_color(rgb(color))
        .text_size(px(12.5))
        .aria_label(label.clone())
        .child(label)
        .when(!disabled, |button| {
            button
                .cursor_pointer()
                .focusable()
                .tab_stop(true)
                .role(Role::Button)
                .focus_visible(|style| style.border_color(rgb(p.accent)))
                .hover(|style| style.bg(rgb(if primary { p.accent } else { p.selection })))
        })
}

pub fn overlay(p: Palette) -> Stateful<Div> {
    line()
        .absolute()
        .inset_0()
        .id("modal-overlay")
        .occlude()
        .justify_center()
        .bg(rgba(p.shade))
}

pub fn theme_override() -> Option<bool> {
    match std::env::var("TOOLBOX_COMPARISON_THEME").as_deref() {
        Ok("dark") => Some(true),
        Ok("light") => Some(false),
        _ => None,
    }
}

pub fn shift_date(date: &str, days: i64) -> String {
    date.parse::<Date>()
        .ok()
        .and_then(|date| date.checked_add(Span::new().days(days)).ok())
        .map(|date| date.to_string())
        .unwrap_or_default()
}

/// Samples the render callbacks following an input during the local comparison.
pub fn interaction_receipt(window: &Window, action: &'static str, start: Instant) {
    if std::env::var_os("TOOLBOX_COMPARISON_INTERACTIONS").is_none() {
        return;
    }
    window.on_next_frame(move |window, _| {
        let first_frame = Instant::now();
        window.on_next_frame(move |_, _| {
            let _ = toolbox_desktop_rpc::record_interaction(
                action,
                start.elapsed().as_secs_f64() * 1000.,
            );
            if action == "scroll" {
                let _ = toolbox_desktop_rpc::record_interaction(
                    "scroll_frame",
                    first_frame.elapsed().as_secs_f64() * 1000.,
                );
            }
        });
    });
}

impl Pilot {
    pub fn open_commands(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.commands = true;
        self.search
            .update(cx, |input, cx| input.set_value("", window, cx));
        let search = self.search.clone();
        window.on_next_frame(move |window, cx| search.read(cx).focus_handle(cx).focus(window, cx));
        cx.notify();
    }

    fn sidebar(&self, narrow: bool, p: Palette, cx: &Context<Self>) -> impl IntoElement {
        let mut navigation = column()
            .id("tool-modules")
            .overflow_y_scroll()
            .flex_1()
            .min_h_0()
            .pt(px(2.))
            .px(px(10.));
        let mut last_category = "";
        for tool in rows(&self.boot["catalog"]) {
            let category = text(&tool["category"]);
            if category != last_category {
                navigation = navigation.child(
                    div()
                        .text_size(px(11.))
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(rgb(p.muted))
                        .px_2()
                        .pt(px(if last_category.is_empty() { 2. } else { 12. }))
                        .pb_1()
                        .line_height(px(16.))
                        .child(category.to_owned()),
                );
                last_category = category;
            }
            let id = text(&tool["id"]).to_owned();
            let selected = self.current == id;
            navigation = navigation.child(
                line()
                    .id(SharedString::from(id.clone()))
                    .aria_label(text(&tool["name"]).to_owned())
                    .h(px(28.))
                    .flex_shrink_0()
                    .my(px(0.5))
                    .px_2()
                    .rounded(px(6.))
                    .relative()
                    .text_size(px(12.5))
                    .line_height(px(16.))
                    .text_color(rgb(if selected { p.accent } else { p.secondary }))
                    .when(selected, |item| {
                        item.bg(rgb(p.selection))
                            .font_weight(FontWeight::SEMIBOLD)
                            .child(
                                div()
                                    .absolute()
                                    .left_0()
                                    .top(px(5.))
                                    .bottom(px(5.))
                                    .w(px(2.5))
                                    .rounded(px(4.))
                                    .bg(rgb(p.accent)),
                            )
                    })
                    .child(div().truncate().child(text(&tool["name"]).to_owned()))
                    .when(self.available(&id), |item| {
                        item.cursor_pointer()
                            .role(Role::Button)
                            .focusable()
                            .tab_stop(true)
                            .hover(|item| item.bg(rgb(p.selection)))
                            .on_click(cx.listener(move |view, _, window, cx| {
                                if view.current == id && !view.commands {
                                    return;
                                }
                                let start = Instant::now();
                                view.navigate(&id, window, cx);
                                interaction_receipt(window, "switch", start);
                            }))
                    }),
            );
        }
        column()
            .w(px(if narrow { 196. } else { 224. }))
            .flex_shrink_0()
            .h_full()
            .bg(rgb(p.sidebar))
            .border_r_1()
            .border_color(rgb(p.border))
            .child(
                line()
                    .h(px(44.))
                    .flex_shrink_0()
                    .justify_end()
                    .pr(px(10.))
                    .child(
                        button("commands", "⌕  搜索  ⌘K", p, false, !self.ready)
                            .h(px(24.))
                            .px_2()
                            .text_size(px(11.5))
                            .on_click(cx.listener(|view, _, window, cx| {
                                if view.ready {
                                    view.open_commands(window, cx);
                                }
                            })),
                    ),
            )
            .child(navigation)
            .child(
                line()
                    .id("sample-status")
                    .h(px(48.))
                    .px(px(18.))
                    .text_size(px(11.5))
                    .gap_2()
                    .cursor_pointer()
                    .child(div().size(px(7.)).rounded_full().bg(rgb(0x22c55e)))
                    .child(if self.offline {
                        "离线样例"
                    } else {
                        "清能账号 · 运行状态"
                    })
                    .child(div().flex_1())
                    .child(
                        div()
                            .text_color(rgb(p.muted))
                            .child(format!("v{}", text(&self.boot["version"]))),
                    )
                    .on_click(cx.listener(|view, _, window, cx| {
                        if view.status {
                            view.status = false;
                            cx.notify();
                        } else {
                            view.open_system(window, cx);
                        }
                    })),
            )
    }

    fn header(&self, padding: Pixels, p: Palette, cx: &Context<Self>) -> impl IntoElement {
        let tool = rows(&self.boot["catalog"])
            .iter()
            .find(|tool| tool["id"] == self.current);
        column()
            .px(padding)
            .pt(px(16.))
            .pb(px(13.))
            .gap(px(2.))
            .border_b_1()
            .border_color(rgb(p.subtle))
            .child(
                line()
                    .gap_2()
                    .h(px(24.))
                    .text_size(px(18.))
                    .font_weight(FontWeight::SEMIBOLD)
                    .child(
                        tool.map(|tool| text(&tool["name"]))
                            .unwrap_or("正在启动电力工具箱…")
                            .to_owned(),
                    )
                    .when(tool.is_some(), |header| {
                        header.child(
                            button("help", "?", p, false, false)
                                .size(px(18.))
                                .px_0()
                                .rounded_full()
                                .text_size(px(11.))
                                .text_color(rgb(p.muted))
                                .on_click(cx.listener(|view, _, _, cx| {
                                    view.notes = true;
                                    cx.notify();
                                })),
                        )
                    }),
            )
            .when_some(tool, |header, tool| {
                header.child(
                    div()
                        .line_height(px(19.5))
                        .text_color(rgb(p.muted))
                        .child(text(&tool["description"]).to_owned()),
                )
            })
    }

    fn label_row(label: &'static str, narrow: bool, p: Palette, body: impl IntoElement) -> Div {
        let label = div()
            .w(px(84.))
            .flex_shrink_0()
            .text_size(px(12.5))
            .text_color(rgb(p.secondary))
            .child(label);
        if narrow {
            column().gap(px(10.)).child(label).child(body)
        } else {
            line().min_h(px(36.)).gap(px(10.)).child(label).child(body)
        }
    }

    fn form(&self, narrow: bool, p: Palette, cx: &Context<Self>) -> impl IntoElement {
        let disabled = self.busy() || self.backend.is_disconnected();
        let form = column().max_w(px(720.)).gap(px(10.));
        if self.current == ONLINE {
            let mut controls = line().gap_2();
            for (index, label) in ["开始日期", "结束日期"].iter().enumerate() {
                if index > 0 {
                    controls = controls.child("至");
                }
                controls = controls.child(
                    line()
                        .w(px(126.))
                        .h(px(32.))
                        .bg(rgb(p.subtle))
                        .border_1()
                        .border_color(rgb(p.border))
                        .rounded(px(8.))
                        .child(
                            div().flex_1().min_w_0().child(
                                Input::new(&self.dates[index])
                                    .appearance(false)
                                    .aria_label(*label)
                                    .disabled(disabled),
                            ),
                        )
                        .child(
                            button(("calendar", index), "▦", p, false, disabled)
                                .size(px(22.))
                                .px_0()
                                .border_0()
                                .bg(rgb(p.subtle))
                                .text_color(rgb(p.muted))
                                .aria_label("打开双月日历")
                                .on_click(cx.listener(move |view, _, window, cx| {
                                    if disabled {
                                        return;
                                    }
                                    let date: Result<Date, _> =
                                        view.dates[index].read(cx).value().parse();
                                    if let Ok(date) = date {
                                        view.calendar.update(cx, |calendar, cx| {
                                            calendar.set_date(date, window, cx)
                                        });
                                    }
                                    view.calendar_date = Some(index);
                                    cx.notify();
                                })),
                        ),
                );
            }
            return form
                .child(Self::label_row("导出日期", narrow, p, controls))
                .child(
                    div()
                        .pl(px(if narrow { 0. } else { 94. }))
                        .text_size(px(11.5))
                        .text_color(rgb(p.muted))
                        .child("点击日期框弹出双月日历，或直接输入 YYYY-MM-DD。"),
                );
        }
        if self.current == "wps-writer" {
            return form.child(self.render_wps(p, cx));
        }
        if self.current != REPORT {
            return form.child(self.tool_form(p, cx));
        }
        let mut form = form
            .child(
                div()
                    .text_size(px(13.))
                    .text_color(rgb(p.muted))
                    .child("报告日期与来源"),
            )
            .child(Self::label_row(
                "报告日期",
                narrow,
                p,
                line()
                    .w_full()
                    .flex_1()
                    .h(px(32.))
                    .px(px(10.))
                    .rounded(px(8.))
                    .border_1()
                    .border_color(rgb(p.border))
                    .bg(rgb(p.subtle))
                    .text_color(rgb(p.secondary))
                    .child(if self.report_date.is_empty() {
                        "选择 D 日收益表后自动识别".to_owned()
                    } else {
                        self.report_date.clone()
                    }),
            ));
        for (key, label, offset) in SOURCES {
            let path = text(&self.report[key]);
            let title = PathBuf::from(path)
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_else(|| "点击选择或拖入 .xlsx".into());
            let date = shift_date(&self.report_date, offset);
            let control = line()
                .gap(px(6.))
                .w_full()
                .flex_1()
                .h(px(36.))
                .pr(px(6.))
                .group(key)
                .rounded(px(8.))
                .border_1()
                .border_color(rgb(p.border))
                .when(path.is_empty(), |slot| slot.bg(rgb(p.subtle)))
                .child(
                    line()
                        .h_full()
                        .min_w_0()
                        .flex_1()
                        .px(px(10.))
                        .gap(px(7.))
                        .id(key)
                        .text_color(rgb(if path.is_empty() { p.muted } else { p.text }))
                        .child(
                            gpui_kit::component::Icon::new(if path.is_empty() {
                                gpui_kit::component::IconName::Plus
                            } else {
                                gpui_kit::component::IconName::File
                            })
                            .size(px(14.))
                            .text_color(rgb(p.muted)),
                        )
                        .child(div().truncate().child(title))
                        .when(!disabled, |slot| {
                            slot.cursor_pointer()
                                .role(Role::Button)
                                .focusable()
                                .tab_stop(true)
                                .hover(|style| style.bg(rgb(p.selection)))
                                .can_drop(|drop, _, _| drop.is::<ExternalPaths>())
                                .on_drop(cx.listener(
                                    move |view, paths: &ExternalPaths, window, cx| {
                                        if let Some(path) = paths.paths().first() {
                                            view.set_file(key, Some(path.clone()), window, cx);
                                        }
                                    },
                                ))
                                .on_click(cx.listener(move |view, _, window, cx| {
                                    view.select_file(key, window, cx)
                                }))
                        }),
                )
                .when(!date.is_empty(), |row| {
                    row.child(
                        div()
                            .px_2()
                            .rounded(px(6.))
                            .bg(rgb(p.subtle))
                            .text_color(rgb(p.muted))
                            .text_size(px(11.5))
                            .child(date),
                    )
                })
                .child(line().w(px(128.)).flex_shrink_0().justify_end().when(
                    !path.is_empty(),
                    |actions| {
                        actions.child(
                            button(
                                SharedString::from(format!("clear-{key}")),
                                "×",
                                p,
                                false,
                                disabled,
                            )
                            .size(px(26.))
                            .px_0()
                            .opacity(0.)
                            .group_hover(key, |button| button.opacity(1.))
                            .focus_visible(|button| button.opacity(1.))
                            .on_click(cx.listener(
                                move |view, _, window, cx| view.set_file(key, None, window, cx),
                            )),
                        )
                    },
                ));
            form = form.child(Self::label_row(label, narrow, p, control));
        }
        form
    }

    fn dock(&self, padding: Pixels, p: Palette, cx: &Context<Self>) -> impl IntoElement {
        let task = self.recent();
        let disabled = self.busy() || self.backend.is_disconnected();
        let mut dock = column()
            .border_t_1()
            .border_color(rgb(p.border))
            .flex_shrink_0();
        if let Some(task) = task {
            let id = text(&task["id"]).to_owned();
            let state = task_label(text(&task["state"]));
            let output = self.logs.get(&id);
            let tail = if active(task) {
                output
                    .and_then(|lines| lines.last())
                    .cloned()
                    .unwrap_or_default()
            } else {
                text(&task["result"]["message"]).to_owned()
            };
            if self.logs_open {
                let query = self.log_search.read(cx).value().to_lowercase();
                let all_log = output.map(|lines| lines.join("\n")).unwrap_or_default();
                let copy_log = all_log.clone();
                let problem = text(&task["error"]).to_owned();
                dock = dock.child(
                    column()
                        .px(padding)
                        .pt_2()
                        .pb(px(10.))
                        .gap(px(6.))
                        .border_b_1()
                        .border_color(rgb(p.border))
                        .bg(rgb(p.subtle))
                        .child(
                            line()
                                .gap_2()
                                .child(div().font_weight(FontWeight::SEMIBOLD).child("运行日志"))
                                .child(
                                    line()
                                        .h(px(24.))
                                        .w(px(164.))
                                        .rounded(px(6.))
                                        .bg(rgb(p.surface))
                                        .border_1()
                                        .border_color(rgb(p.border))
                                        .child(
                                            Input::new(&self.log_search)
                                                .appearance(false)
                                                .aria_label("查找日志"),
                                        ),
                                )
                                .child(div().flex_1())
                                .child(
                                    button("copy-log", "复制全部", p, false, false)
                                        .h(px(24.))
                                        .border_0()
                                        .bg(rgb(p.subtle))
                                        .on_click(move |_, _, cx| {
                                            cx.write_to_clipboard(ClipboardItem::new_string(
                                                copy_log.clone(),
                                            ))
                                        }),
                                )
                                .when(!problem.is_empty(), |row| {
                                    row.child(
                                        button("copy-error", "复制错误", p, false, false)
                                            .h(px(24.))
                                            .on_click(move |_, _, cx| {
                                                cx.write_to_clipboard(ClipboardItem::new_string(
                                                    problem.clone(),
                                                ))
                                            }),
                                    )
                                })
                                .child(
                                    button("save-log", "导出日志", p, false, false)
                                        .h(px(24.))
                                        .on_click(cx.listener(move |view, _, window, cx| {
                                            view.call(
                                                "ui.logs.save",
                                                json!({"tool_id": view.current, "text": all_log}),
                                                window,
                                                cx,
                                                |view, result, _, _| match result {
                                                    Ok(path) => view.open_path(text(&path)),
                                                    Err(error) => view.error = error,
                                                },
                                            );
                                        })),
                                )
                                .child(
                                    button("close-log", "×", p, false, false)
                                        .h(px(24.))
                                        .border_0()
                                        .bg(rgb(p.subtle))
                                        .on_click(cx.listener(|view, _, _, cx| {
                                            view.logs_open = false;
                                            cx.notify();
                                        })),
                                ),
                        )
                        .child(
                            column()
                                .id("execution-log")
                                .track_scroll(&self.log_scroll)
                                .h(px(210.))
                                .px(px(10.))
                                .py_2()
                                .overflow_y_scroll()
                                .text_size(px(11.5))
                                .font_family("Menlo")
                                .rounded(px(6.))
                                .border_1()
                                .border_color(rgb(p.border))
                                .bg(rgb(p.surface))
                                .on_scroll(|_, window, _| {
                                    interaction_receipt(window, "scroll", Instant::now())
                                })
                                .children(
                                    output
                                        .into_iter()
                                        .flatten()
                                        .filter(|line| {
                                            query.is_empty() || line.to_lowercase().contains(&query)
                                        })
                                        .map(|line| div().flex_shrink_0().child(line.clone())),
                                ),
                        ),
                );
            }
            let succeeded = task["state"] == "succeeded";
            let failed = task["state"] == "failed";
            let message = if failed {
                text(&task["error"]).to_owned()
            } else {
                tail
            };
            if active(task)
                && let Some(progress) = task["progress"].as_f64()
            {
                dock = dock.child(
                    div().h(px(3.)).bg(rgb(p.subtle)).child(
                        div()
                            .h_full()
                            .w(relative(progress.clamp(0., 1.) as f32))
                            .bg(rgb(p.accent)),
                    ),
                );
            }
            let mut strip = line()
                .px(padding)
                .gap_2()
                .min_h(px(40.))
                .bg(rgb(p.subtle))
                .border_b_1()
                .border_color(rgb(p.border))
                .text_size(px(11.5))
                .child(
                    div()
                        .font_weight(FontWeight::SEMIBOLD)
                        .text_color(rgb(if succeeded {
                            p.success
                        } else if failed {
                            p.danger
                        } else {
                            p.text
                        }))
                        .child(state),
                )
                .child(
                    div()
                        .max_w(px(340.))
                        .truncate()
                        .text_color(rgb(if failed { p.danger } else { p.muted }))
                        .child(message),
                );
            for (index, output) in rows(&task["result"]["outputs"]).iter().enumerate() {
                let path = text(output).to_owned();
                let name = PathBuf::from(&path)
                    .file_name()
                    .map(|name| name.to_string_lossy().into_owned())
                    .unwrap_or_default();
                strip = strip.child(
                    button(("output", index), format!("▱  {name}"), p, false, false)
                        .h(px(26.))
                        .rounded(px(6.))
                        .text_size(px(11.5))
                        .text_color(rgb(p.success))
                        .bg(rgb(if p.surface == 0xffffff {
                            0xecfdf3
                        } else {
                            0x153123
                        }))
                        .border_color(rgb(if p.surface == 0xffffff {
                            0xbfead0
                        } else {
                            0x2c6344
                        }))
                        .on_click(cx.listener(move |view, _, _, cx| {
                            view.open_path(&path);
                            cx.notify();
                        })),
                );
            }
            dock = dock.child(
                strip
                    .child(div().flex_1())
                    .child(
                        button(
                            "toggle-log",
                            if self.logs_open {
                                "›_  收起日志"
                            } else {
                                "›_  日志"
                            },
                            p,
                            false,
                            false,
                        )
                        .h(px(26.))
                        .border_0()
                        .bg(rgb(p.subtle))
                        .text_size(px(11.5))
                        .on_click(cx.listener(|view, _, window, cx| {
                            view.logs_open = !view.logs_open;
                            if view.logs_open {
                                let scroll = view.log_scroll.clone();
                                window.on_next_frame(move |window, _| {
                                    window.on_next_frame(move |window, _| {
                                        scroll.scroll_to_bottom();
                                        window.refresh();
                                    });
                                });
                            }
                            cx.notify();
                        })),
                    )
                    .when(
                        failed && !(self.current == "wps-writer" && task["action"] == "run"),
                        |bar| {
                            let id = text(&task["id"]).to_owned();
                            bar.child(button("retry-task", "重试", p, false, disabled).on_click(
                                cx.listener(move |view, _, window, cx| {
                                    if !disabled {
                                        view.retry_task(id.clone(), window, cx);
                                    }
                                }),
                            ))
                        },
                    )
                    .when(active(task) && task["cancellable"] == true, |bar| {
                        bar.child(
                            button("cancel-task", "取消", p, false, false)
                                .h(px(26.))
                                .on_click(cx.listener(move |view, _, window, cx| {
                                    view.call(
                                        "cancel",
                                        json!({"task_id":id}),
                                        window,
                                        cx,
                                        |view, result, _, _| {
                                            if let Err(error) = result {
                                                view.error = error;
                                            }
                                        },
                                    );
                                })),
                        )
                    }),
            );
        }
        let mut actions = line().min_h(px(52.)).flex_wrap().px(padding).gap_2();
        if self.current == REPORT {
            actions = actions.child(
                button(
                    "edit-market",
                    if self.manual.is_null() {
                        "手动填写数据"
                    } else {
                        "查看已补录数据"
                    },
                    p,
                    false,
                    disabled,
                )
                .on_click(cx.listener(move |view, _, window, cx| {
                    if !disabled {
                        view.open_editor(window, cx);
                    }
                })),
            );
        }
        if !matches!(
            self.current.as_str(),
            "wps-writer" | "group-upload" | "private-batch-upload"
        ) {
            actions = actions.child(
                button("open-output", "↗  打开输出目录", p, false, false)
                    .on_click(cx.listener(|view, _, window, cx| view.output_dir(window, cx))),
            );
        }
        let primary = self.main_action();
        for action in rows(&self.tool()["actions"])
            .iter()
            .filter(|action| action["id"] != primary)
        {
            let id = text(&action["id"]).to_owned();
            if (self.offline && id == "login") || id == "inspect" {
                continue;
            }
            actions = actions.child(
                button(
                    SharedString::from(id.clone()),
                    text(&action["label"]).to_owned(),
                    p,
                    false,
                    disabled,
                )
                .on_click(cx.listener(move |view, _, window, cx| {
                    if !disabled {
                        view.start_action(&id, window, cx);
                    }
                })),
            );
        }
        if let Some(action) = rows(&self.tool()["actions"])
            .iter()
            .find(|action| action["id"] == primary)
        {
            actions = actions.child(
                button(
                    "start-task",
                    format!("▷  {}  ⌘↩", text(&action["label"])),
                    p,
                    true,
                    disabled,
                )
                .on_click(cx.listener(|view, _, window, cx| view.submit(window, cx))),
            );
        }
        dock.child(actions)
    }

    fn dialog(&self, p: Palette, cx: &Context<Self>) -> impl IntoElement {
        let (title, message) = if self.notes {
            let tool = rows(&self.boot["catalog"])
                .iter()
                .find(|tool| tool["id"] == self.current);
            (
                "口径说明",
                tool.map(|tool| text(&tool["notes"]))
                    .unwrap_or("")
                    .to_owned(),
            )
        } else if self.commands {
            ("查找工具或操作", String::new())
        } else {
            (
                "离线样例",
                format!(
                    "v{} · {} 个后台任务",
                    text(&self.boot["version"]),
                    rows(&self.tasks).iter().filter(|task| active(task)).count()
                ),
            )
        };
        let query = self.search.read(cx).value();
        overlay(p).child(
            column()
                .w(px(540.))
                .p_5()
                .gap_3()
                .rounded(px(11.))
                .shadow_lg()
                .bg(rgb(p.surface))
                .child(
                    line()
                        .justify_between()
                        .child(div().font_weight(FontWeight::SEMIBOLD).child(title))
                        .child(
                            button("dismiss", "关闭", p, false, false).on_click(cx.listener(
                                |view, _, _, cx| {
                                    view.commands = false;
                                    view.notes = false;
                                    view.status = false;
                                    cx.notify();
                                },
                            )),
                        ),
                )
                .when(!message.is_empty(), |panel| panel.child(message))
                .when(self.commands, |panel| {
                    panel
                        .child(Input::new(&self.search).aria_label("查找工具或操作"))
                        .child(
                            column()
                                .id("quick-tools")
                                .max_h(px(420.))
                                .overflow_y_scroll()
                                .gap_1()
                                .children(
                                    rows(&self.boot["catalog"])
                                        .iter()
                                        .filter(|tool| {
                                            self.available(text(&tool["id"]))
                                                && text(&tool["name"]).contains(query.as_ref())
                                        })
                                        .map(|tool| {
                                            let id = text(&tool["id"]).to_owned();
                                            button(
                                                SharedString::from(id.clone()),
                                                text(&tool["name"]).to_owned(),
                                                p,
                                                false,
                                                false,
                                            )
                                            .on_click(
                                                cx.listener(move |view, _, window, cx| {
                                                    view.navigate(&id, window, cx)
                                                }),
                                            )
                                        }),
                                ),
                        )
                }),
        )
    }
}

pub(crate) fn task_label(state: &str) -> &'static str {
    match state {
        "queued" => "等待中",
        "running" => "运行中",
        "cancelling" => "正在取消",
        "succeeded" => "已完成",
        "failed" => "失败",
        "cancelled" => "已取消",
        _ => "",
    }
}

impl Render for Pilot {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let p = Palette::new(window);
        let narrow = window.viewport_size().width <= px(960.);
        let padding = px(if narrow { 16. } else { 28. });
        line()
            .relative()
            .size_full()
            .items_start()
            .bg(rgb(p.surface))
            .text_color(rgb(p.text))
            .font_family("SF Pro Text")
            .text_size(px(13.))
            .line_height(px(18.))
            .child(self.sidebar(narrow, p, cx))
            .child(
                column()
                    .flex_1()
                    .h_full()
                    .min_w_0()
                    .overflow_hidden()
                    .child(self.header(padding, p, cx))
                    .when(!self.error.is_empty(), |page| {
                        page.child(
                            div()
                                .mx(padding)
                                .my_2()
                                .p_2()
                                .rounded(px(6.))
                                .text_color(rgb(p.danger))
                                .bg(rgb(p.subtle))
                                .child(self.error.clone()),
                        )
                    })
                    .child(
                        column()
                            .id("form")
                            .flex_1()
                            .min_h_0()
                            .overflow_y_scroll()
                            .px(padding)
                            .py(px(20.))
                            .when(self.ready, |canvas| canvas.child(self.form(narrow, p, cx))),
                    )
                    .when(self.ready, |page| page.child(self.dock(padding, p, cx))),
            )
            .when(self.commands || self.notes, |root| {
                root.child(self.dialog(p, cx))
            })
            .when(self.status, |root| root.child(self.system_panel(p, cx)))
            .when(self.editor.is_some(), |root| {
                root.child(self.render_editor(p, window, cx))
            })
            .when(
                self.calendar_date.is_some() || self.other_calendar.is_some(),
                |root| {
                    root.child(
                        overlay(p).child(
                            column()
                                .p_4()
                                .gap_2()
                                .rounded(px(11.))
                                .shadow_lg()
                                .bg(rgb(p.surface))
                                .child(line().justify_between().child("选择日期").child(
                                    button("close-calendar", "关闭", p, false, false).on_click(
                                        cx.listener(|view, _, _, cx| {
                                            view.calendar_date = None;
                                            view.other_calendar = None;
                                            cx.notify();
                                        }),
                                    ),
                                ))
                                .child(Calendar::new(&self.calendar).number_of_months(2)),
                        ),
                    )
                },
            )
    }
}
