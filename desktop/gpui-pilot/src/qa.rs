//! Opt-in real-window checks for the isolated source launcher.
use super::*;
use std::time::{Duration, Instant};
impl Pilot {
    pub fn check_window(&self, w: &Window, cx: &mut Context<Self>) {
        if self.offline && std::env::var_os("TOOLBOX_QA_LIFECYCLE").is_some() {
            // The offline fixture rejects uploads and replaces network requests.
            cx.spawn_in(w, async move |view, cx| {
                let _ = view.update_in(cx, |v, w, c| {
                    v.prefs["success"] = json!(false);
                    v.start_action("run", w, c);
                });
                let mut hidden = false;
                loop {
                    cx.background_executor()
                        .timer(Duration::from_millis(100))
                        .await;
                    let Ok(done) = view.update_in(cx, |v, w, c| {
                        assert!(!v.closing);
                        if !hidden && v.recent().is_some_and(active) {
                            v.close_window(w, c);
                            hidden = true;
                        }
                        if hidden && v.recent().is_some_and(|t| t["state"] == "succeeded") {
                            assert!(!w.is_window_active());
                            assert_eq!(rows(&v.recent().unwrap()["result"]["outputs"]).len(), 1);
                            println!("BACKGROUND_OK");
                            c.activate(true);
                            w.activate_window();
                            v.close_window(w, c);
                            return true;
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
            return;
        }
        if std::env::var_os("TOOLBOX_WINDOW_QA").is_none()
            || !self.directory.starts_with("/private/tmp") && !self.directory.starts_with("/tmp")
        {
            return;
        }
        if std::env::var_os("TOOLBOX_WINDOW_RESTORE").is_some() {
            assert_eq!(self.forms.value("section-analysis", "threshold", cx), "123");
            assert_eq!(w.viewport_size().width, px(680.));
            assert_eq!(self.current, ONLINE);
            println!("RESTORED");
            let view = cx.weak_entity();
            w.defer(cx, move |w, c| {
                let _ = view.update(c, |v, c| v.shutdown(w, c));
            });
            return;
        }
        let tools = rows(&self.boot["catalog"])
            .iter()
            .map(|t| text(&t["id"]).to_owned())
            .collect::<Vec<_>>();
        cx.spawn_in(w, async move |view, cx| {
            for width in [1200., 680.] {
                cx.update(|_, c| {
                    c.set_window_appearance(Some(if width > 1000. {
                        WindowAppearance::Light
                    } else {
                        WindowAppearance::Dark
                    }))
                })
                .unwrap();
                let _ = view.update_in(cx, |_, w, _| w.resize(size(px(width), px(680.))));
                cx.background_executor()
                    .timer(Duration::from_millis(200))
                    .await;
                for tool in &tools {
                    let (tx, rx) = async_channel::bounded(1);
                    let start = Instant::now();
                    let _ = view.update_in(cx, |v, w, c| {
                        v.navigate(tool, w, c);
                        assert_eq!(&v.current, tool);
                        assert_eq!(w.viewport_size().width, px(width));
                        w.on_next_frame(move |w, _| {
                            w.on_next_frame(move |_, _| {
                                let _ = tx.try_send(start.elapsed().as_millis());
                            });
                            w.refresh();
                        });
                    });
                    println!("PAGE {width} {tool} {}", rx.recv().await.unwrap());
                }
            }
            let _ = view.update_in(cx, |v, w, c| {
                v.navigate(ONLINE, w, c);
                v.forms
                    .set("section-analysis", "threshold", json!("123"), w, c);
            });
            let mut toggled = false;
            for key in [
                "cmd-k",
                "escape",
                "cmd-b",
                "cmd-b",
                "tab",
                "shift-tab",
                "cmd-,",
            ] {
                cx.update(|w, c| {
                    w.dispatch_keystroke(Keystroke::parse(key).unwrap(), c);
                })
                .unwrap();
                cx.background_executor()
                    .timer(Duration::from_millis(80))
                    .await;
                let _ = view.update_in(cx, |v, _, _| {
                    if key == "cmd-b" {
                        toggled = !toggled;
                        assert_eq!(v.collapsed, toggled);
                    }
                    if key == "cmd-k" {
                        assert!(v.commands);
                    }
                    if key == "escape" {
                        assert!(!v.commands);
                    }
                });
            }
            cx.background_executor()
                .timer(Duration::from_millis(450))
                .await;
            let _ = view.update_in(cx, |v, w, c| {
                let settings = v.settings_window.expect("settings window did not open");
                let _ = settings.update(c, |_, win, _| win.remove_window());
                assert!(!v.collapsed);
                w.activate_window();
                if std::env::var_os("TOOLBOX_QA_HIDDEN").is_some() {
                    c.hide();
                }
            });
            println!("READY");
            if let Ok(seconds) = std::env::var("TOOLBOX_QA_SOAK") {
                cx.background_executor()
                    .timer(Duration::from_secs(seconds.parse().unwrap()))
                    .await;
                let _ = view.update_in(cx, |v, w, c| {
                    assert_eq!(v.generation, 0);
                    assert!(!v.backend.is_disconnected());
                    println!("SOAK_OK");
                    v.shutdown(w, c);
                });
                return;
            }
            loop {
                cx.background_executor()
                    .timer(Duration::from_millis(100))
                    .await;
                let Ok(done) = view.update_in(cx, |v, w, c| {
                    if v.generation > 0 && !v.recovering && !v.backend.is_disconnected() {
                        println!("RECOVERED");
                        v.shutdown(w, c);
                        return true;
                    }
                    false
                }) else {
                    return;
                };
                if done {
                    break;
                }
            }
        })
        .detach();
    }
}
