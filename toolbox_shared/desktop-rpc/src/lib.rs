//! Shared JSON-lines transport for a locally owned Python service.
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, ChildStdin, Command, ExitStatus, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        mpsc, Arc, Mutex,
    },
    time::Duration,
};

pub enum Notice {
    Event(Value),
    InvalidLine,
    Disconnected,
}

pub const DISCONNECTED_MESSAGE: &str =
    "业务后台已退出。请核对输出后重新启动；写入和上传不会自动重试。";

pub fn python_command(python: &Path, root: &Path, entry: &Path, version: &str) -> Command {
    let mut command = Command::new(python);
    command
        .args(["-u", "-B"])
        .arg(entry)
        .arg("--workspace")
        .arg(root)
        .current_dir(root)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONNOUSERSITE", "1")
        .env("TOOLBOX_PYTHON", python)
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("TOOLBOX_CODE_ROOT", root)
        .env("TOOLBOX_APP_VERSION", version)
        .env_remove("PYTHONHOME")
        .env_remove("PYTHONPATH");
    command
}

pub struct Backend {
    input: Arc<Mutex<ChildStdin>>,
    child: Mutex<Child>,
    pending: Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>>,
    next_id: AtomicU64,
    disconnected: Arc<AtomicBool>,
}

impl Backend {
    pub fn spawn(
        mut command: Command,
        receive: impl FnMut(Notice) + Send + 'static,
    ) -> Result<Arc<Self>, String> {
        Self::launch(&mut command, receive)
    }

    pub fn launch(
        command: &mut Command,
        mut receive: impl FnMut(Notice) + Send + 'static,
    ) -> Result<Arc<Self>, String> {
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = command
            .spawn()
            .map_err(|e| format!("无法启动 Python：{e}"))?;
        let input = Arc::new(Mutex::new(
            child.stdin.take().ok_or("Python stdin unavailable")?,
        ));
        let output = child.stdout.take().ok_or("Python stdout unavailable")?;
        let errors = child.stderr.take().ok_or("Python stderr unavailable")?;
        let pending: Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>> =
            Arc::new(Mutex::new(HashMap::new()));
        let responses = Arc::clone(&pending);
        let disconnected = Arc::new(AtomicBool::new(false));
        let stream_closed = Arc::clone(&disconnected);
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                if let Ok(value) = serde_json::from_str::<Value>(&line) {
                    if let Some(id) = value.get("id").and_then(Value::as_u64) {
                        if let Some(sender) = responses.lock().unwrap().remove(&id) {
                            let _ = sender.send(value);
                        }
                    } else if let Some(event) = value.get("event") {
                        receive(Notice::Event(event.clone()));
                    }
                } else {
                    receive(Notice::InvalidLine);
                }
            }
            {
                let mut responses = responses.lock().unwrap();
                stream_closed.store(true, Ordering::Release);
                responses.clear();
            }
            receive(Notice::Disconnected);
        });
        std::thread::spawn(move || {
            // stderr also carries library warnings and business diagnostics.
            let _ = std::io::copy(&mut BufReader::new(errors), &mut std::io::sink());
        });
        Ok(Arc::new(Self {
            input,
            child: Mutex::new(child),
            pending,
            next_id: AtomicU64::new(1),
            disconnected,
        }))
    }

    pub fn is_disconnected(&self) -> bool {
        self.disconnected.load(Ordering::Acquire)
            || self
                .child
                .lock()
                .unwrap()
                .try_wait()
                .ok()
                .flatten()
                .is_some()
    }

    pub fn request(&self, method: &str, params: Value) -> Result<Value, String> {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = mpsc::channel();
        {
            let mut pending = self.pending.lock().unwrap();
            if self.is_disconnected() {
                return Err("Python 任务服务已退出".into());
            }
            pending.insert(id, tx);
        }
        let payload = json!({"id":id,"method":method,"params":params}).to_string() + "\n";
        if let Err(error) = self.input.lock().unwrap().write_all(payload.as_bytes()) {
            self.pending.lock().unwrap().remove(&id);
            if error.kind() == std::io::ErrorKind::BrokenPipe {
                self.disconnected.store(true, Ordering::Release);
            }
            return Err(error.to_string());
        }
        let timeout = Duration::from_secs(30);
        let response = rx.recv_timeout(timeout).map_err(|e| {
            self.pending.lock().unwrap().remove(&id);
            e.to_string()
        })?;
        if let Some(error) = response.get("error") {
            Err(error.as_str().unwrap_or("Python 操作失败").into())
        } else {
            Ok(response["result"].clone())
        }
    }

    pub fn try_wait(&self) -> std::io::Result<Option<ExitStatus>> {
        self.child.lock().unwrap().try_wait()
    }

    pub fn wait(&self) -> std::io::Result<ExitStatus> {
        self.child.lock().unwrap().wait()
    }

    pub fn kill(&self) -> std::io::Result<()> {
        self.child.lock().unwrap().kill()
    }
}
