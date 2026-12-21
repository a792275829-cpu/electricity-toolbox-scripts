use super::*;
use std::{
    sync::Mutex,
    time::{Duration, Instant},
};

pub struct Service {
    pub command: Mutex<Command>,
    pub notices: async_channel::Sender<(u64, Notice)>,
}
impl Service {
    pub fn launch(&self, generation: u64) -> Result<Arc<Backend>, String> {
        let tx = self.notices.clone();
        Backend::launch(&mut self.command.lock().unwrap(), move |notice| {
            let _ = tx.try_send((generation, notice));
        })
    }
}

impl Pilot {
    pub fn recover(&mut self, window: &Window, cx: &mut Context<Self>) {
        if self.closing || self.recovering || !self.backend.is_disconnected() {
            return;
        }
        self.recovering = true;
        self.generation += 1;
        self.submitting = false;
        self.refreshing = false;
        self.refresh_again = false;
        self.request.clear();
        self.topology_open = false;
        self.system.installing = false;
        let mut interrupted = false;
        if let Some(tasks) = self.tasks.as_array_mut() {
            for task in tasks.iter_mut().filter(|t| active(t)) {
                interrupted = true;
                task["state"] = json!("interrupted");
                task["error"] = json!("连接中断，请先核对实际输出和上传结果。");
                task["cancellable"] = json!(false);
            }
        }
        self.error = "业务后台已断开，正在恢复连接…".into();
        cx.notify();
        let service = self.service.clone();
        let old = self.backend.clone();
        let generation = self.generation;
        let start = self.attempts;
        cx.spawn_in(window, async move |view, cx| {
            let result = cx
                .background_spawn(async move {
                    for attempt in start..3 {
                        std::thread::sleep(Duration::from_millis(300 << attempt));
                        if !matches!(old.try_wait(), Ok(Some(_))) {
                            continue;
                        }
                        let Ok(next) = service.launch(generation) else {
                            continue;
                        };
                        let boot = next.request("ui.bootstrap", json!({}));
                        if let Ok(data) = boot
                            && next
                                .request("health.startup", json!({}))
                                .is_ok_and(|v| v["version"] == data["version"])
                            && !next.is_disconnected()
                        {
                            return Some((next, attempt + 1));
                        }
                        let _ = next.kill();
                        let _ = next.wait();
                    }
                    None
                })
                .await;
            let _ = view.update_in(cx, |view, window, cx| {
                view.recovering = false;
                if view.closing {
                    return;
                }
                if let Some((backend, attempts)) = result {
                    view.backend = backend;
                    view.attempts = attempts;
                    view.connected = Instant::now();
                    view.cursor = 0;
                    let previous = std::mem::replace(&mut view.tasks, json!([]));
                    for mut task in previous.as_array().cloned().unwrap_or_default() {
                        task["archived"] = json!(true);
                        if let Some(history) = view.history.as_array_mut() {
                            history.push(task);
                        }
                    }
                    view.error = if interrupted {
                        "后台已恢复，原任务未重试。请核对输出和上传结果。".into()
                    } else {
                        String::new()
                    };
                    if !view.ready {
                        view.initialize(window, cx);
                    } else {
                        view.load_history(window, cx);
                        view.refresh(window, cx);
                        if view.current == "wps-writer" {
                            view.load_wps_recovery(window, cx);
                        }
                    }
                    if view.backend.is_disconnected() {
                        view.recover(window, cx);
                    }
                } else {
                    view.error = DISCONNECTED_MESSAGE.into();
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub fn load_history(&self, window: &Window, cx: &Context<Self>) {
        self.call(
            "history.list",
            json!({}),
            window,
            cx,
            |view, result, _, _| {
                if let Ok(history) = result {
                    let mut archive = rows(&history).to_vec();
                    // A lost process may not have committed its final snapshot.
                    for old in rows(&view.history) {
                        if old["state"] == "interrupted"
                            && !archive.iter().any(|t| t["id"] == old["id"])
                        {
                            archive.push(old.clone());
                        }
                    }
                    archive.retain(|t| !rows(&view.tasks).iter().any(|live| live["id"] == t["id"]));
                    view.history = Value::Array(archive);
                } else {
                    view.error = "无法读取任务历史，请检查数据目录。".into();
                }
            },
        );
    }
}
