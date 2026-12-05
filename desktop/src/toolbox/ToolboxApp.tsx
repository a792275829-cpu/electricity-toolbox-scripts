import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { ask, message } from "@tauri-apps/plugin-dialog";
import { call } from "../api";
import { Button, Check, Modal, choosePath, copyText } from "./controls";
import { PageForms, TextField } from "./PageForms";
import { WpsEditor } from "./WpsEditor";
import { ManualMarket } from "./ManualMarket";
import {
  terminal,
  taskLabels,
  restoreTaskLogs,
  appendLog,
  needsManualLogin,
  type EventBatch,
  type Bootstrap,
  type Task,
  type Tool,
  type Values,
} from "./types";
import "./toolbox.css";

const stamp = () => new Date().toLocaleTimeString("zh-CN", { hour12: false });
const basename = (path: string) => path.split("/").pop() ?? path;

function Credentials({
  register,
  login,
  sample,
  loginAvailable,
  loginTask,
  onStatus,
}: {
  register: (flush: (required?: boolean) => Promise<boolean>) => void;
  login: () => void;
  sample: boolean;
  loginAvailable: boolean;
  loginTask?: Task;
  onStatus: (status: string) => void;
}) {
  const [pair, setPair] = useState({ username: "", password: "" });
  const latest = useRef(pair);
  latest.current = pair;
  const [show, setShow] = useState(false);
  const [state, setState] = useState<any>({
    text: "填写账号密码后自动保存",
    kind: "neutral",
  });
  useEffect(() => onStatus(state.text), [onStatus, state.text]);
  const dirty = useRef(false);
  const box = useRef<HTMLDivElement>(null);
  const usernameInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (usernameInput.current) usernameInput.current.value = pair.username;
  }, [pair.username]);
  useEffect(() => {
    if (passwordInput.current) passwordInput.current.value = pair.password;
  }, [pair.password]);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const generation = useRef(0);
  async function verify() {
    clearTimeout(timer.current);
    if (!(await flush(true, false))) return;
    try {
      setState(await call("ui.credentials.verify"));
    } catch {
      setState({ text: "✗ 验证失败，请重试", kind: "error", retry: true });
    }
  }
  async function flush(required = false, autoVerify = true) {
    clearTimeout(timer.current);
    const current = {
      username: usernameInput.current?.value ?? latest.current.username,
      password: passwordInput.current?.value ?? latest.current.password,
    };
    if (
      current.username !== latest.current.username ||
      current.password !== latest.current.password
    ) {
      latest.current = current;
      generation.current++;
      dirty.current = true;
      setPair(current);
    }
    if (!current.username.trim() || !current.password) {
      if (required)
        setState({ text: "账号和密码需填写完整，尚未保存", kind: "error" });
      return !required;
    }
    if (!dirty.current) return true;
    try {
      const revision = generation.current;
      const result = await call("ui.credentials.save", current);
      if (generation.current === revision) {
        dirty.current = false;
        setState(result);
        if (autoVerify && !box.current?.contains(document.activeElement))
          timer.current = setTimeout(() => {
            void verify();
          }, 500);
      }
      return true;
    } catch {
      setState({ text: "保存失败，请检查本机文件写入权限", kind: "error" });
      return false;
    }
  }
  register(flush);
  useEffect(() => {
    let disposed = false;
    void call<{ username: string; password: string }>("ui.credentials.load")
      .then((saved) => {
        if (disposed) return;
        latest.current = saved;
        setPair(saved);
        if (saved.username && saved.password) {
          setState({
            text: "账号已保存，待验证",
            kind: "neutral",
            retry: true,
          });
          timer.current = setTimeout(() => {
            void verify();
          }, 300);
        }
      })
      .catch(() =>
        setState({ text: "读取失败，请检查本机账号配置文件", kind: "error" }),
      );
    return () => {
      disposed = true;
      clearTimeout(timer.current);
    };
  }, []);
  useEffect(() => {
    if (!state.running) return;
    let disposed = false;
    let timeout: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const result = await call<any>("ui.credentials.status").catch(() => ({
        text: "验证状态读取失败，请重试",
        kind: "error",
        retry: true,
        running: false,
      }));
      if (disposed) return;
      setState(result);
      if (result.running)
        timeout = setTimeout(() => {
          void poll();
        }, 350);
    };
    void poll();
    return () => {
      disposed = true;
      clearTimeout(timeout);
    };
  }, [state.running]);
  function edit(key: "username" | "password", value: string) {
    generation.current++;
    dirty.current = true;
    latest.current = { ...latest.current, [key]: value };
    setPair(latest.current);
    clearTimeout(timer.current);
    void call("ui.credentials.cancel");
    setState({ text: "账号已修改，等待自动保存", kind: "neutral" });
    timer.current = setTimeout(() => {
      void flush();
    }, 1000);
  }
  return (
    <div
      ref={box}
      className="credentials-panel"
      onBlur={() => {
        const needsVerification =
          dirty.current || state.text === "账号已保存，待验证";
        setTimeout(() => {
          if (!box.current?.contains(document.activeElement)) {
            void flush(false, false).then((ok) => {
              if (
                ok &&
                needsVerification &&
                !dirty.current &&
                latest.current.username &&
                latest.current.password
              ) {
                clearTimeout(timer.current);
                timer.current = setTimeout(() => {
                  void verify();
                }, 500);
              }
            });
          }
        }, 0);
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          void verify();
        }
      }}
    >
      <h2>清能网站账号</h2>
      <div className="account-fields">
        <label htmlFor="account-username">账号</label>
        <input
          id="account-username"
          ref={usernameInput}
          autoComplete="username"
          defaultValue={pair.username}
          onInput={(event) => edit("username", event.currentTarget.value)}
        />
        <label htmlFor="account-password">密码</label>
        <input
          id="account-password"
          ref={passwordInput}
          type={show ? "text" : "password"}
          autoComplete="current-password"
          defaultValue={pair.password}
          onInput={(event) => edit("password", event.currentTarget.value)}
        />
      </div>
      <div className="account-actions">
        <Check label="显示密码" value={show} onChange={setShow} />
        <span
          className={`account-status ${state.kind ?? "neutral"}`}
          role="status"
        >
          {state.text}
        </span>
      </div>
      {state.running && (
        <Button
          run={() => {
            void call("ui.credentials.cancel").then(setState);
          }}
        >
          停止验证
        </Button>
      )}
      {state.retry && !state.running && (
        <Button
          run={() => {
            void verify();
          }}
        >
          重试验证
        </Button>
      )}
      {!sample &&
        loginAvailable &&
        !state.running &&
        (state.kind === "manual" || needsManualLogin(loginTask)) && (
          <Button id="account-login" run={login}>
            打开登录窗口
          </Button>
        )}
    </div>
  );
}

function Diagnostics() {
  const [report, setReport] = useState<any>(null);
  const [selected, setSelected] = useState(0);
  const [copyStatus, setCopyStatus] = useState("");
  const [fileReport, setFileReport] = useState("");
  async function refresh() {
    setSelected(0);
    try {
      setReport(await call("ui.diagnostics"));
    } catch (error) {
      setReport({
        errors: 1,
        warnings: 0,
        time: "",
        summary: String(error),
        issues: [],
      });
    }
  }
  useEffect(() => {
    void refresh();
  }, []);
  return (
    <section className="diagnostic-panel">
      <div className="rail-header">
        <h2>运行诊断</h2>
        <Button
          run={() => {
            void refresh();
          }}
        >
          重新检查
        </Button>
      </div>
      <p className="diagnostic-health">
        {!report
          ? "正在检查…"
          : report.errors
            ? `× 发现 ${report.errors} 项异常`
            : report.warnings
              ? `! 环境可用，有 ${report.warnings} 项提醒`
              : "✓ 未发现问题"}
      </p>
      <p className="muted">
        {report?.warnings || report?.errors
          ? `${report.warnings} 提醒 · ${report.errors} 异常  ·  ${report.time}`
          : `检查于 ${report?.time ?? ""}`}
      </p>
      {report?.summary && (
        <details>
          <summary>完整诊断报告</summary>
          <pre className="diagnostic-summary">{report.summary}</pre>
        </details>
      )}
      {!!report?.issues.length && (
        <>
          <select
            size={Math.min(3, report.issues.length)}
            aria-label="诊断检查项"
            value={selected}
            onChange={(event) => setSelected(Number(event.target.value))}
          >
            {report.issues.map((issue: any, index: number) => (
              <option key={index} value={index}>
                {issue.status === "error" ? "×" : "!"} {issue.name}
              </option>
            ))}
          </select>
          <p className="muted">{report.issues[selected]?.detail}</p>
        </>
      )}
      <div className="rail-two-buttons">
        <Button
          run={() => {
            void choosePath("diagnostics", "", [
              "xlsx",
              "xls",
              "pdf",
              "docx",
              "json",
              "md",
              "txt",
            ])
              .then(async (path) => {
                if (path) {
                  const result = await call<any>("ui.diagnostics", { path });
                  setFileReport(result.summary);
                }
              })
              .catch((error) => setFileReport(String(error)));
          }}
        >
          检查文件…
        </Button>
        <Button
          run={() => {
            if (report)
              void copyText(report.summary).then(
                () => setCopyStatus("诊断报告已复制"),
                () => setCopyStatus("诊断报告复制失败"),
              );
          }}
        >
          复制报告
        </Button>
      </div>
      {copyStatus && (
        <p className="muted" role="status">
          {copyStatus}
        </p>
      )}
      {fileReport && (
        <pre className="diagnostic-summary" role="status">
          {fileReport}
        </pre>
      )}
    </section>
  );
}

const TaskResults = memo(function TaskResults({ task }: { task?: Task }) {
  const outputs: string[] = [
    ...new Set<string>(
      (task?.result?.outputs ?? []).filter(
        (path: unknown) => typeof path === "string" && path,
      ),
    ),
  ];
  const missing: string[] = task?.result?.missing ?? [];
  const thumbnail = task?.result?.thumbnail;
  const caption = task?.result?.message;
  if (!outputs.length && !missing.length && !caption) return null;
  return (
    <section className="task-results" aria-label="本次结果">
      <span className="muted">本次结果</span>
      {caption && !outputs.length && <span role="status">{caption}</span>}
      {typeof thumbnail === "string" &&
        thumbnail.startsWith("data:image/jpeg;base64,") && (
          <img
            className="wind-thumbnail"
            src={thumbnail}
            alt="本次风力预测截图预览"
          />
        )}
      {outputs.map((path) => (
        <Button
          key={path}
          title={path}
          run={() => {
            void invoke("open_path", { path }).catch((error) =>
              message(String(error), { title: "打开结果失败", kind: "error" }),
            );
          }}
        >
          打开 {basename(path)}
        </Button>
      ))}
      {!!missing.length && (
        <span role="status">缺少场站：{missing.join("、")}</span>
      )}
    </section>
  );
});

function LogConsole({
  tool,
  text,
  status,
  busy,
  cancel,
  cancellable,
  version,
  task,
}: {
  tool: Tool;
  text: string;
  status: string;
  busy: boolean;
  cancel: () => void;
  cancellable: boolean;
  version: string;
  task?: Task;
}) {
  const [expanded, setExpanded] = useState(false);
  const [query, setQuery] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!busy || !task?.started_at) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [busy, task?.started_at]);
  const started = task?.started_at ? new Date(task.started_at) : null;
  const elapsed = started
    ? Math.max(0, Math.floor((now - started.getTime()) / 1000))
    : 0;
  const header = `模块：${tool.name}  版本：${version}${started ? `  最近任务开始时间：${started.toLocaleString("sv-SE")}` : ""}\n`;
  const contents = header + text;
  const matches = query
    ? contents.split("\n").filter((line) => line.includes(query))
    : [];
  const trimmed = text.trimEnd();
  const summary =
    trimmed.slice(trimmed.lastIndexOf("\n") + 1) || "暂无运行日志";
  return (
    <div
      className={`task-console ${tool.id === "wps-writer" ? "wps-log" : ""}`}
    >
      <div className="task-feedback" hidden={!busy && !status}>
        <span id={`${tool.id}-status`} role="status" aria-live="polite">
          {busy && task && !terminal(task)
            ? (taskLabels[task.state] ?? status)
            : status}
        </span>
        {busy && task && !terminal(task) && (
          <>
            <progress
              aria-label="任务进度"
              max={1}
              value={task.progress ?? undefined}
            />
            {started && (
              <span className="muted">
                已用 {elapsed >= 60 ? `${Math.floor(elapsed / 60)} 分 ` : ""}
                {elapsed % 60} 秒
              </span>
            )}
          </>
        )}
        {busy && (
          <Button disabled={!cancellable} run={cancel}>
            取消任务
          </Button>
        )}
      </div>
      {!busy && task?.state === "failed" && (
        <div className="error">
          <p role="alert">{task.error || "任务执行失败"}</p>
          <Button run={() => setExpanded(true)}>查看运行日志</Button>
        </div>
      )}
      <div className="log-toolbar">
        <span>运行日志</span>
        <span className="log-summary" title={summary}>
          {summary}
        </span>

        <Button
          run={() => {
            const errors = text
              .split("\n")
              .filter((line) =>
                /错误|失败|Error|Exception|Traceback/.test(line),
              );
            if (!errors.length) {
              setCopyStatus("未发现错误行");
              return;
            }
            void copyText(errors.join("\n")).then(
              () => setCopyStatus(`已复制 ${errors.length} 行`),
              () => setCopyStatus("复制失败"),
            );
          }}
        >
          复制错误
        </Button>
        <Button
          run={() => {
            setCopyStatus("");
            setExpanded(true);
          }}
        >
          展开
        </Button>
      </div>
      {!expanded && copyStatus && <p role="status">{copyStatus}</p>}
      {expanded && (
        <Modal title="运行日志" wide onClose={() => setExpanded(false)}>
          <div className="table-toolbar">
            <label>
              查找{" "}
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            {query && <span role="status">匹配 {matches.length} 行</span>}
            {copyStatus && <span role="status">{copyStatus}</span>}
            <Button
              run={() => {
                void copyText(contents).then(
                  () => setCopyStatus("运行日志已复制"),
                  () => setCopyStatus("复制失败"),
                );
              }}
            >
              复制所保留日志
            </Button>
            <Button
              run={() => {
                void call<string>("ui.logs.save", {
                  tool_id: tool.id,
                  text: contents,
                })
                  .then((path) =>
                    message(`已保存：${path}`, { title: "保存日志" }),
                  )
                  .catch((error) =>
                    message(String(error), {
                      title: "保存日志失败",
                      kind: "error",
                    }),
                  );
              }}
            >
              保存日志
            </Button>
          </div>
          <pre className="expanded-log" tabIndex={0}>
            {!query
              ? contents
              : matches.length
                ? matches.map((line, index) => {
                    const match = line.indexOf(query);
                    return (
                      <span key={index}>
                        {line.slice(0, match)}
                        <mark>{query}</mark>
                        {line.slice(match + query.length)}
                        {"\n"}
                      </span>
                    );
                  })
                : "未找到匹配内容"}
          </pre>
        </Modal>
      )}
    </div>
  );
}

export function ToolboxApp({
  sample = false,
  hostError = "",
}: {
  sample?: boolean;
  hostError?: string;
}) {
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [current, setCurrent] = useState(
    sample ? "online-energy" : "wps-writer",
  );
  const [forms, setForms] = useState<Record<string, Values>>({});
  const formsRef = useRef(forms);
  formsRef.current = forms;
  const [tasks, setTasks] = useState<Task[]>([]);
  const tasksRef = useRef(tasks);
  const [logs, setLogs] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [narrow, setNarrow] = useState(
    () => window.matchMedia("(max-width: 1250px)").matches,
  );
  const [railOverride, setRailOverride] = useState<boolean | null>(null);
  const rail = railOverride ?? !narrow;
  useEffect(() => {
    const breakpoint = window.matchMedia("(max-width: 1250px)");
    const resize = (event: MediaQueryListEvent) => {
      setNarrow(event.matches);
      setRailOverride(null);
    };
    breakpoint.addEventListener("change", resize);
    return () => breakpoint.removeEventListener("change", resize);
  }, []);
  const [selectedTask, setSelectedTask] = useState("");
  const [allTasks, setAllTasks] = useState(false);
  const [accountStatus, setAccountStatus] = useState("");
  const wpsSave = useRef(Promise.resolve());
  const [wps, setWps] = useState<Values | null>(null);
  const [editorEpoch, setEditorEpoch] = useState(0);
  const [manual, setManual] = useState(false);
  const manualClose = useRef<(() => Promise<boolean>) | null>(null);
  const [updatePanel, setUpdatePanel] = useState<any>(null);
  const [error, setError] = useState("");
  const [bootError, setBootError] = useState("");
  const [bootAttempt, setBootAttempt] = useState(0);
  const [editorError, setEditorError] = useState("");
  const [formError, setFormError] = useState<{
    message: string;
    field?: string;
  } | null>(null);
  const formAlert = useRef<HTMLParagraphElement>(null);
  const [availableUpdate, setAvailableUpdate] = useState<any>(null);
  const updateCheck = useRef<Promise<any> | null>(null);
  const waiters = useRef(
    new Map<
      string,
      { promise: Promise<Task>; resolve: (task: Task) => void }
    >(),
  );
  const page = useRef<HTMLDivElement>(null);
  const flush = useRef<(required?: boolean) => Promise<boolean>>(
    async () => true,
  );
  const cursor = useRef(0);
  const requests = useRef(new Map<string, { signature: string; id: string }>());
  const ended = useRef(new Set<string>());
  const changing = useRef(false);
  const refreshFlight = useRef<Promise<Task[]> | null>(null);
  const updateJob = useRef<string | null>(null);
  const append = (id: string, text: string) =>
    setLogs((previous) => ({
      ...previous,
      [id]: appendLog(previous[id] ?? "", text),
    }));
  useEffect(() => {
    void Promise.all([
      call<Bootstrap>("ui.bootstrap"),
      call<Task[]>("tasks"),
      call<Values>("wps.get"),
      call<EventBatch>("events", { after: 0 }),
    ])
      .then(([data, history, config, batch]) => {
        setBoot(data);
        setForms(
          Object.fromEntries(
            data.catalog.map((tool) => [
              tool.id,
              {
                ...Object.fromEntries(
                  tool.fields.map((field) => [field.key, field.default]),
                ),
                files: [],
                _selected_files: [],
                ...data.initial?.[tool.id],
              },
            ]),
          ),
        );
        const restoredDayReport = data.initial?.["market-report"]?.day_report;
        if (restoredDayReport)
          void call<string>("ui.market.report_date", {
            path: restoredDayReport,
          })
            .then((day) =>
              setForms((previous) => {
                const report = previous["market-report"];
                if (
                  report.day_report !== restoredDayReport ||
                  report._report_date
                )
                  return previous;
                return {
                  ...previous,
                  "market-report": { ...report, _report_date: day },
                };
              }),
            )
            .catch(() => {}); // The report action can show a file-specific error.
        setTasks(history);
        tasksRef.current = history;
        history.filter(terminal).forEach((task) => ended.current.add(task.id));
        setWps(config);
        cursor.current = batch.cursor;
        setLogs(restoreTaskLogs(history, batch));
      })
      .catch((error) => setBootError(String(error)));
  }, [bootAttempt]);
  const refresh = useCallback(async () => {
    if (refreshFlight.current) return refreshFlight.current;
    const work = (async () => {
      const [history, batch] = await Promise.all([
        call<Task[]>("tasks"),
        call<any>("events", { after: cursor.current }),
      ]);
      cursor.current = batch.cursor;
      const previousTasks = new Map(
        tasksRef.current.map((task) => [task.id, task]),
      );
      const nextTasks = history.map((task) => {
        const previous = previousTasks.get(task.id);
        return previous &&
          previous.state === task.state &&
          previous.started_at === task.started_at &&
          previous.cancellable === task.cancellable &&
          previous.progress === task.progress &&
          previous.message === task.message &&
          previous.error === task.error
          ? previous
          : task;
      });
      if (
        nextTasks.length !== tasksRef.current.length ||
        nextTasks.some((task, index) => task !== tasksRef.current[index])
      ) {
        tasksRef.current = nextTasks;
        setTasks(nextTasks);
      }
      if (batch.truncated) {
        for (const tool of new Set(
          history.map((task) => task.tool_id).filter(Boolean),
        ))
          append(tool, "后台日志缓冲区已满，部分日志无法恢复。");
      }
      setError("");
      const byId = new Map(history.map((task) => [task.id, task]));
      for (const event of batch.events) {
        const task = byId.get(event.task_id);
        if (task && event.kind === "log") append(task.tool_id, event.message);
        if (event.task_id === updateJob.current && event.kind === "progress")
          setUpdatePanel((previous: any) => ({
            ...previous,
            progress: event.progress,
          }));
      }
      for (const task of history) {
        if (!terminal(task)) continue;
        waiters.current.get(task.id)?.resolve(task);
        waiters.current.delete(task.id);
        if (!ended.current.has(task.id)) {
          ended.current.add(task.id);
          requests.current.delete(task.tool_id);
          append(
            task.tool_id,
            `${task.result?.message ?? taskLabels[task.state]}${task.error ? `：${task.error}` : ""}`,
          );
        }
      }
      return history;
    })();
    refreshFlight.current = work;
    try {
      return await work;
    } finally {
      refreshFlight.current = null;
    }
  }, []);
  const running = tasks.some((task) => !terminal(task));
  const polling =
    !!boot &&
    (running ||
      Object.values(pending).some(Boolean) ||
      !!updatePanel?.downloading ||
      !!updatePanel?.installing ||
      !!error);
  useEffect(() => {
    if (!polling) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        await refresh();
      } catch (error) {
        setError(`后台状态读取失败：${String(error)}`);
      }
      if (!disposed)
        timer = setTimeout(() => {
          void poll();
        }, 350);
    }
    void poll();
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [polling, refresh]);

  function awaitTask(id: string): Promise<Task> {
    const task = tasksRef.current.find((item) => item.id === id);
    if (task && terminal(task)) return Promise.resolve(task);
    const waiting = waiters.current.get(id);
    if (waiting) return waiting.promise;
    let resolve!: (result: Task) => void;
    const promise = new Promise<Task>((complete) => {
      resolve = complete;
    });
    waiters.current.set(id, { promise, resolve });
    return promise;
  }
  async function execute(
    toolId: string,
    action = "run",
    override: Values = {},
    wait = false,
  ): Promise<any> {
    const tool = boot!.catalog.find((tool) => tool.id === toolId)!;
    const values = { ...formsRef.current[toolId], ...override };
    if (toolId === current && page.current) {
      page.current
        .querySelectorAll<HTMLInputElement | HTMLSelectElement>("[data-field]")
        .forEach((input) => {
          const key = input.dataset.field!;
          if (input instanceof HTMLInputElement && input.type === "checkbox")
            values[key] = input.checked;
          else if (
            input instanceof HTMLInputElement &&
            input.type === "radio"
          ) {
            if (input.checked) values[key] = input.value;
          } else values[key] = input.value;
        });
    }
    const accepted = Object.fromEntries(
      tool.fields.map((field) => [
        field.key,
        values[field.key] ?? field.default,
      ]),
    );
    Object.assign(accepted, override);
    if (
      (await call<boolean>("ui.requires_credentials", {
        tool_id: toolId,
        action,
        values: accepted,
      })) &&
      !(await flush.current(true))
    ) {
      setRailOverride(true);
      throw new Error("账号尚未保存，请在辅助面板填写账号和密码。");
    }
    setPending((previous) => ({ ...previous, [toolId]: true }));
    try {
      const prepared = await call<any>("prepare_task", {
        tool_id: toolId,
        action,
        values: accepted,
        field_feedback: toolId !== "wps-writer",
      });
      if (prepared.field_error) {
        if (page.current?.dataset.tool === toolId)
          setFormError(prepared.field_error);
        return null;
      }
      if (
        prepared.confirmation &&
        !(await ask(prepared.confirmation, {
          title: toolId === "wps-writer" ? "确认写入" : "确认操作",
          kind: "warning",
          ...(toolId === "wps-writer"
            ? { okLabel: "确认覆盖并写入", cancelLabel: "取消" }
            : {}),
        }))
      )
        return null;
      const signature = JSON.stringify([action, prepared.values]);
      if (requests.current.get(toolId)?.signature !== signature)
        requests.current.set(toolId, { signature, id: crypto.randomUUID() });
      const taskId = await call<string>("start", {
        tool_id: toolId,
        action,
        values: prepared.values,
        request_id: requests.current.get(toolId)!.id,
        confirmed: true,
      });
      setForms((previous) => ({
        ...previous,
        [toolId]: { ...previous[toolId], ...prepared.values },
      }));
      append(
        toolId,
        `[${stamp()}] ${tool.actions.find((item) => item.id === action)?.label ?? action}`,
      );
      await refresh().catch((error) =>
        setError(`后台状态读取失败：${String(error)}`),
      );
      if (wait) {
        const task = await awaitTask(taskId);
        if (task.state !== "succeeded")
          throw new Error(task.error ?? "任务已取消");
        return task.result;
      }
      return taskId;
    } finally {
      setPending((previous) => ({ ...previous, [toolId]: false }));
    }
  }
  useEffect(() => {
    if (!formError) return;
    const candidates = Array.from(
      page.current?.querySelectorAll<HTMLElement>("[data-field]") ?? [],
    );
    const field = candidates.find(
      (input) =>
        input.dataset.field === formError.field && !input.matches(":disabled"),
    );
    if (!field) {
      formAlert.current?.focus();
      return;
    }
    const details = field.closest("details");
    if (details) details.open = true;
    const invalid = field.getAttribute("aria-invalid");
    const description = field.getAttribute("aria-describedby");
    field.setAttribute("aria-invalid", "true");
    field.setAttribute(
      "aria-describedby",
      [description, "tool-form-error"].filter(Boolean).join(" "),
    );
    field.focus();
    return () => {
      if (field.getAttribute("aria-invalid") === "true") {
        if (invalid) field.setAttribute("aria-invalid", invalid);
        else field.removeAttribute("aria-invalid");
      }
      if (field.getAttribute("aria-describedby")?.includes("tool-form-error")) {
        if (description) field.setAttribute("aria-describedby", description);
        else field.removeAttribute("aria-describedby");
      }
    };
  }, [formError]);
  async function run(action = "run") {
    setFormError(null);
    try {
      await execute(current, action);
    } catch (error) {
      if (page.current?.dataset.tool === current)
        setFormError({ message: String(error) });
    }
  }
  async function cancel(id: string) {
    try {
      await call("cancel", { task_id: id });
      await refresh();
    } catch (error) {
      await message(String(error), { title: "取消任务失败", kind: "error" });
    }
  }
  function navigate(id: string) {
    const patch: Values = {};
    page.current
      ?.querySelectorAll<HTMLInputElement | HTMLSelectElement>("[data-field]")
      .forEach((input) => {
        const key = input.dataset.field!;
        if (input instanceof HTMLInputElement && input.type === "checkbox")
          patch[key] = input.checked;
        else if (input instanceof HTMLInputElement && input.type === "radio") {
          if (input.checked) patch[key] = input.value;
        } else patch[key] = input.value;
      });
    setForms((previous) => ({
      ...previous,
      [current]: { ...previous[current], ...patch },
    }));
    setFormError(null);
    setCurrent(id);
  }
  async function close(restart = false) {
    if (changing.current) return;
    changing.current = true;
    try {
      if (manualClose.current && !(await manualClose.current())) return;
      if (!(await flush.current())) return;
      await wpsSave.current;
      const history = await call<Task[]>("tasks");
      const active = history.filter((task) => !terminal(task));
      if (active.some((task) => !task.cancellable)) {
        await message("仍有不可安全中断的写入任务，请等待完成。", {
          title: "任务尚未结束",
          kind: "warning",
        });
        return;
      }
      if (
        active.length &&
        !(await ask(`仍有 ${active.length} 个任务运行，是否取消任务并退出？`, {
          title: "确认退出",
          kind: "warning",
        }))
      )
        return;
      const editor = await call<any>("ui.section.status");
      if (
        editor.dirty &&
        !(await ask("浏览器编辑仍有未应用的修改，确认退出？", {
          title: "确认退出",
        }))
      )
        return;
      await invoke("webview_close", { cancel: !!active.length, restart });
    } catch (error) {
      await message(String(error), { title: "无法退出", kind: "error" });
    } finally {
      changing.current = false;
    }
  }
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const unlisten = listen("toolbox-close-requested", () => {
      void closeRef.current();
    });
    return () => {
      void unlisten.then((dispose) => dispose());
    };
  }, []);
  useEffect(() => {
    if (current !== "section-analysis") return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const state = await call<any>("ui.section.status").catch((error) => {
        if (!stopped)
          setEditorError(`接线图编辑状态读取失败：${String(error)}`);
        return null;
      });
      if (stopped || !state) return;
      setEditorError("");
      if (state.applied) {
        setForms((previous) => ({
          ...previous,
          "section-analysis": {
            ...previous["section-analysis"],
            topology_path: state.applied,
          },
        }));
        append(
          "section-analysis",
          "浏览器编辑的拓扑已应用，后续分析使用该快照。",
        );
      }
      if (!stopped && !state.closed)
        timer = setTimeout(() => {
          void poll();
        }, 250);
    }
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [current, editorEpoch]);
  const fetchUpdate = useCallback(() => {
    if (updateCheck.current) return updateCheck.current;
    const request = (async () => {
      try {
        await call("updates.check");
        while (true) {
          const status = await call<any>("updates.status");
          if (!status.checking) {
            if (!status.error) setAvailableUpdate(status.release);
            return status.error ? { error: status.error } : status;
          }
          await new Promise((resolve) => setTimeout(resolve, 500));
        }
      } catch (error) {
        return { error: String(error) };
      }
    })();
    updateCheck.current = request;
    void request.finally(() => {
      updateCheck.current = null;
    });
    return request;
  }, []);
  useEffect(() => {
    if (boot && !sample) void fetchUpdate();
  }, [boot, sample, fetchUpdate]);
  async function checkUpdates() {
    setUpdatePanel({ checking: true });
    const status = await fetchUpdate();
    setUpdatePanel((previous: any) => (previous?.checking ? status : previous));
  }
  async function waitUpdateTask(id: string) {
    updateJob.current = id;
    const task = await awaitTask(id);
    if (task.state !== "succeeded")
      throw new Error(
        task.state === "cancelled" ? "已取消下载" : (task.error ?? "更新失败"),
      );
    return task.result;
  }
  async function performUpdate() {
    const release = updatePanel?.release;
    if (!release || !release.asset || !(await flush.current())) return;
    try {
      await wpsSave.current;
      await call("ui.credentials.cancel");
      await call("updates.reserve");
      setUpdatePanel({
        release,
        downloading: true,
        progress: 0,
        status: "正在连接 GitHub…",
      });
      const download = await call<string>("updates.download", {
        version: release.version,
      });
      const result = await waitUpdateTask(download);
      setUpdatePanel({
        release,
        installing: true,
        progress: 1,
        status: "正在校验镜像和应用，准备自动安装…",
      });
      const install = await call<string>("updates.prepare_install", {
        version: release.version,
        path: result.outputs[0],
      });
      await waitUpdateTask(install);
      await call("updates.commit_install");
      await invoke("webview_close", { cancel: false });
    } catch (error) {
      try {
        await call("updates.abort");
      } catch {}
      setUpdatePanel({ release, error: String(error), status: String(error) });
    } finally {
      updateJob.current = null;
    }
  }
  function dismissUpdate() {
    if (updatePanel?.installing) return;
    if (updatePanel?.downloading && updateJob.current) {
      void call("cancel", { task_id: updateJob.current });
      setUpdatePanel((previous: any) => ({
        ...previous,
        status: "正在取消下载…",
      }));
    } else setUpdatePanel(null);
  }
  const orderedTasks = useMemo(
    () =>
      [...tasks].sort(
        (a, b) =>
          (a.created_at ? Date.parse(a.created_at) : 0) -
          (b.created_at ? Date.parse(b.created_at) : 0),
      ),
    [tasks],
  );
  useEffect(() => {
    if (boot)
      document
        .getElementById(`nav-${current}`)
        ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [boot, current]);
  if (!boot)
    return (
      <main className="tb-loading">
        {bootError ? (
          <>
            <p role="alert">{bootError}</p>
            <Button
              run={() => {
                setBootError("");
                setBootAttempt((n) => n + 1);
              }}
            >
              重试加载
            </Button>
            <Button
              run={() => {
                void invoke("webview_close", { cancel: false }).catch(
                  (reason) => setBootError(String(reason)),
                );
              }}
            >
              退出
            </Button>
          </>
        ) : (
          <p role="status">正在加载电力工具箱…</p>
        )}
      </main>
    );
  const tool = boot.catalog.find((tool) => tool.id === current)!;
  const values = forms[current] ?? {};
  const active = tasks.find(
    (task) => task.tool_id === current && !terminal(task),
  );

  const recentTask = orderedTasks
    .filter((task) => task.tool_id === current && terminal(task))
    .at(-1);
  const selectedRecord = tasks.find((task) => task.id === selectedTask);
  const busy =
    !!active ||
    !!pending[current] ||
    !!updatePanel?.downloading ||
    !!updatePanel?.installing;
  const update = (patch: Values) =>
    setForms((previous) => ({
      ...previous,
      [current]: { ...previous[current], ...patch },
    }));
  async function openOutput() {
    const selected = { ...values };
    page.current
      ?.querySelectorAll<HTMLInputElement>("input[data-field]")
      .forEach((input) => {
        const key = input.dataset.field!;
        if (input.type === "checkbox") selected[key] = input.checked;
        else if (input.type !== "radio" || input.checked)
          selected[key] = input.value;
      });
    try {
      const path = await call<string>("ui.output.directory", {
        tool_id: current,
        values: selected,
      });
      await invoke("open_path", { path });
    } catch (error) {
      await message(String(error), { title: "打开目录失败", kind: "error" });
    }
  }
  async function autoMatch() {
    try {
      if (current === "trade-analysis") {
        update(await call("ui.trade.match"));
        return;
      }
      const day =
        document.querySelector<HTMLInputElement>('[data-field="report_date"]')
          ?.value ?? values.report_date;
      const result = await call<{
        day: string;
        matched: Values;
        existing: Values;
      }>("ui.report.match", {
        report_date: day,
        paths: {
          online_workbook: values.online_workbook,
          day_ahead_workbook: values.day_ahead_workbook,
          daily_workbook: values.daily_workbook,
        },
      });
      setForms((previous) => {
        const form = previous[current];
        if (form.report_date !== day && form.report_date !== result.day)
          return previous;
        return {
          ...previous,
          [current]: {
            ...form,
            ...result.matched,
            _report_match: result.matched,
            _report_existing_dates: result.existing,
            _match_date: result.day,
          },
        };
      });
    } catch (error) {
      await message(String(error), { title: "自动匹配失败", kind: "error" });
    }
  }
  const uploadPreview =
    current === "summary-upload" && recentTask?.result?.upload_preview;
  return (
    <div className={`toolbox-app ${rail ? "with-rail" : ""}`}>
      <aside className="toolbox-sidebar">
        <h2 className="sidebar-title">电力工作台</h2>
        <div className="update-space">
          {availableUpdate && (
            <Button
              className="new-update"
              run={() => setUpdatePanel({ release: availableUpdate })}
            >
              有新版本
            </Button>
          )}
        </div>
        <nav aria-label="工具模块">
          {[...new Set(boot.catalog.map((tool) => tool.category))].map(
            (category) => (
              <section key={category}>
                <h2>{category}</h2>
                {boot.catalog
                  .filter((tool) => tool.category === category)
                  .map((tool) => (
                    <button
                      key={tool.id}
                      id={`nav-${tool.id}`}
                      className={current === tool.id ? "selected" : ""}
                      aria-current={current === tool.id ? "page" : undefined}
                      onClick={() => navigate(tool.id)}
                    >
                      {tool.name}
                    </button>
                  ))}
              </section>
            ),
          )}
        </nav>
      </aside>
      <main
        ref={page}
        className={`tool-page ${current === "wps-writer" ? "wps-page" : ""}`}
        data-tool={current}
        id="tool-page"
        onInput={() => {
          if (formError) setFormError(null);
        }}
      >
        {(hostError ||
          error ||
          (current === "section-analysis" && editorError)) && (
          <div className="error">
            <p role="alert">{hostError || error || editorError}</p>
            {error && (
              <Button
                run={() => {
                  void refresh().catch(() => {});
                }}
              >
                重试读取任务状态
              </Button>
            )}
            {current === "section-analysis" && editorError && (
              <Button run={() => setEditorEpoch((epoch) => epoch + 1)}>
                重试读取编辑状态
              </Button>
            )}
          </div>
        )}
        <h1 id={`tool-heading-${current}`}>
          {current === "wps-writer" ? "WPS 写入工具" : tool.name}
        </h1>
        {formError && (
          <p
            id="tool-form-error"
            ref={formAlert}
            className="error"
            role="alert"
            tabIndex={-1}
          >
            {formError.message}
          </p>
        )}
        {current === "wps-writer" ? (
          wps && (
            <WpsEditor
              config={wps}
              busy={busy}
              onConfig={async (config) => {
                setWps(config);
                const pending = wpsSave.current
                  .catch(() => {})
                  .then(() => call<void>("wps.save", { config }));
                wpsSave.current = pending;
                await pending;
              }}
              execute={(action, values) =>
                execute("wps-writer", action, values, true)
              }
            />
          )
        ) : (
          <PageForms
            tool={tool}
            values={values}
            setValues={update}
            busy={busy}
            run={(action) => {
              void run(action);
            }}
            openOutput={() => {
              void openOutput();
            }}
            autoMatch={() => {
              void autoMatch();
            }}
            editor={() => {
              void call("ui.section.editor", {
                input_path: values.files?.length === 1 ? values.files[0] : null,
              })
                .then(() => setEditorEpoch((epoch) => epoch + 1))
                .catch((error) =>
                  message(String(error), {
                    title: "浏览器编辑",
                    kind: "error",
                  }),
                );
            }}
            manual={() => {
              const path =
                page.current?.querySelector<HTMLInputElement>(
                  '[data-field="day_report"]',
                )?.value ?? values.day_report;
              void call<string>("ui.market.report_date", { path })
                .then((day) => {
                  update({
                    day_report: path,
                    _report_date: day,
                    ...(day !== values._manual_report_date
                      ? { manual_market: "" }
                      : {}),
                  });
                  setManual(true);
                })
                .catch((error) =>
                  message(String(error), {
                    title: "报告日期识别失败",
                    kind: "error",
                  }),
                );
            }}
            resultPaths={
              !busy && recentTask?.state === "succeeded"
                ? recentTask.result?.outputs
                : undefined
            }
            uploadPreview={uploadPreview || undefined}
            reportDate={(path, reportError = true) => {
              if (!path.trim()) return;
              void call<string>("ui.market.report_date", { path })
                .then((day) => {
                  setForms((previous) => {
                    const report = previous["market-report"];
                    if (report.day_report !== path) return previous;
                    return {
                      ...previous,
                      "market-report": {
                        ...report,
                        _report_date: day,
                        ...(day !== report._manual_report_date
                          ? { manual_market: "" }
                          : {}),
                      },
                    };
                  });
                })
                .catch((error) => {
                  if (reportError)
                    void message(String(error), {
                      title: "报告日期识别失败",
                      kind: "error",
                    });
                });
            }}
          />
        )}
        <TaskResults task={recentTask} />
        <LogConsole
          key={current}
          tool={tool}
          version={boot.version}
          text={logs[current] ?? ""}
          status={
            pending[current] && !active
              ? "正在准备…"
              : recentTask?.state === "succeeded"
                ? "已完成"
                : recentTask?.state === "cancelled"
                  ? "已取消"
                  : recentTask?.state === "failed"
                    ? "执行失败"
                    : ""
          }
          task={active ?? recentTask}
          busy={busy}
          cancellable={!!active?.cancellable && active.state !== "cancelling"}
          cancel={() => {
            if (active) void cancel(active.id);
          }}
        />
      </main>
      <aside id="toolbox-rail" className="toolbox-rail" hidden={!rail}>
        <section className="task-center">
          <h2>任务中心</h2>
          {!tasks.length ? (
            <p className="empty-records">暂无运行记录</p>
          ) : (
            <>
              <p className="muted">共 {tasks.length} 条记录</p>
              <ul className="task-list" aria-label="运行记录">
                {(allTasks ? orderedTasks : orderedTasks.slice(-12)).map(
                  (task) => (
                    <li key={task.id}>
                      <button
                        aria-pressed={selectedTask === task.id}
                        className={`${selectedTask === task.id ? "selected" : ""} ${task.state}`}
                        onClick={() => setSelectedTask(task.id)}
                      >
                        {taskLabels[task.state]} · {task.name}
                      </button>
                    </li>
                  ),
                )}
              </ul>
              {tasks.length > 12 && (
                <Button run={() => setAllTasks(!allTasks)}>
                  {allTasks ? "仅看最近 12 条" : "查看全部"}
                </Button>
              )}
            </>
          )}
          <Button
            className="quiet"
            disabled={
              !tasks.find(
                (task) =>
                  task.id === selectedTask &&
                  !terminal(task) &&
                  task.cancellable,
              )
            }
            run={() => {
              void cancel(selectedTask);
            }}
          >
            {selectedRecord ? `取消：${selectedRecord.name}` : "取消选中任务"}
          </Button>
        </section>
        <Credentials
          sample={sample}
          loginAvailable={
            current !== "wps-writer" &&
            current !== "section-analysis" &&
            tool.actions.some((item) => item.id === "login")
          }
          loginTask={orderedTasks
            .filter((task) => task.tool_id === current)
            .at(-1)}
          onStatus={setAccountStatus}
          register={(handler) => {
            flush.current = handler;
          }}
          login={() => {
            void run("login");
          }}
        />
        <Diagnostics />
      </aside>
      <footer className="toolbox-status">
        {!rail && accountStatus && (
          <span className="account-summary" role="status">
            {accountStatus}
          </span>
        )}
        <span className="toolbar-spacer" />
        <span className={`sample-indicator ${sample ? "sample" : ""}`}>
          {sample ? "离线样例" : "真实业务模式"}
        </span>
        <Button
          className="quiet"
          aria-controls="toolbox-rail"
          aria-expanded={rail}
          run={() => setRailOverride(!rail)}
        >
          {rail ? "收起辅助面板" : "展开辅助面板"}
        </Button>
        <Button
          className="version"
          aria-label={`版本 v${boot.version}，检查更新`}
          run={() => {
            if (sample) setUpdatePanel({ error: "离线样例不连接更新服务。" });
            else void checkUpdates();
          }}
        >
          版本 v{boot.version}
        </Button>
        <Button
          className="quiet"
          run={() => {
            void close(true);
          }}
        >
          重启源码版
        </Button>
      </footer>
      {manual && current === "market-report" && (
        <ManualMarket
          reportDate={values._report_date}
          initial={values.manual_market ? JSON.parse(values.manual_market) : {}}
          onClose={() => setManual(false)}
          closeGuard={manualClose}
          onSave={(data) => {
            update({
              _manual_report_date: values._report_date,
              manual_market: Object.keys(data).length
                ? JSON.stringify(data)
                : "",
            });
            setManual(false);
          }}
        />
      )}
      {updatePanel && (
        <Modal
          title={updatePanel.release ? "软件更新" : "检查更新"}
          onClose={dismissUpdate}
        >
          {updatePanel.checking ? (
            <p>正在检查更新…</p>
          ) : updatePanel.error && !updatePanel.release ? (
            <p role="alert">{updatePanel.error}</p>
          ) : updatePanel.release ? (
            <>
              <h3>发现新版本 {updatePanel.release.version}</h3>
              <p>
                当前 v{boot.version} → {updatePanel.release.version} · Apple
                芯片
              </p>
              <pre className="release-notes">
                {updatePanel.release.notes ?? updatePanel.release.body ?? ""}
              </pre>
              <progress
                aria-label="更新进度"
                max={1}
                value={updatePanel.progress ?? 0}
              />
              <p role="status">
                {updatePanel.status ??
                  "开始更新后将自动下载、校验、退出并安装，再重新启动工具箱；配置和数据保留。日常优先使用增量补丁。"}
              </p>
              <footer className="update-actions">
                <Button
                  run={() => {
                    void call("ui.updates.page", {
                      url: updatePanel.release.page,
                    });
                  }}
                >
                  发布页面
                </Button>
                <span className="toolbar-spacer" />
                <Button disabled={!!updatePanel.installing} run={dismissUpdate}>
                  {updatePanel.downloading ? "取消下载" : "稍后"}
                </Button>
                <Button
                  primary
                  disabled={
                    !!updatePanel.downloading ||
                    !!updatePanel.installing ||
                    !updatePanel.release.asset
                  }
                  run={() => {
                    void performUpdate();
                  }}
                >
                  {updatePanel.installing
                    ? "安装准备中…"
                    : updatePanel.downloading
                      ? "下载中…"
                      : updatePanel.error
                        ? "重试下载"
                        : "开始更新"}
                </Button>
              </footer>
            </>
          ) : (
            <p>当前已是最新版本。</p>
          )}
        </Modal>
      )}
    </div>
  );
}
