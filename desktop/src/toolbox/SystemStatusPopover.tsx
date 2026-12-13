import { useEffect, useRef, useState } from "react";
import { call } from "../api";
import { Button, Check, choosePath, copyText } from "./controls";
import { Icon } from "./icons";
import { Popover } from "./Popover";
import {
  needsManualLogin,
  taskLabels,
  terminal,
  type Task,
} from "./types";

export type SystemTab = "tasks" | "account" | "system";

function maskUsername(name: string) {
  const trimmed = name.trim();
  if (trimmed.length <= 3) return trimmed;
  return `${trimmed.slice(0, 2)}***${trimmed.slice(-2)}`;
}

export function SystemStatusPopover({
  open,
  tab,
  onOpenChange,
  onTabChange,
  version,
  sample,
  dev,
  tasks,
  selectedTaskId,
  onSelectTask,
  onCancelTask,
  onHideSucceeded,
  hasSucceeded,
  registerFlush,
  loginAvailable,
  loginTask,
  onManualLogin,
  availableUpdate,
  onOpenUpdate,
  onCheckUpdates,
  onRestartDev,
}: {
  open: boolean;
  tab: SystemTab;
  onOpenChange: (open: boolean) => void;
  onTabChange: (tab: SystemTab) => void;
  version: string;
  sample: boolean;
  dev: boolean;
  tasks: Task[];
  selectedTaskId: string;
  onSelectTask: (id: string) => void;
  onCancelTask: (id: string) => void;
  onHideSucceeded: () => void;
  hasSucceeded: boolean;
  registerFlush: (flush: (required?: boolean) => Promise<boolean>) => void;
  loginAvailable: boolean;
  loginTask?: Task;
  onManualLogin: () => void;
  availableUpdate: any;
  onOpenUpdate: () => void;
  onCheckUpdates: () => void;
  onRestartDev?: () => void;
}) {
  const [allTasks, setAllTasks] = useState(false);

  // Credentials state (persisted and verified lazily in background, collapsed when valid)
  const [pair, setPair] = useState({ username: "", password: "" });
  const latest = useRef(pair);
  latest.current = pair;
  const [editingAccount, setEditingAccount] = useState(false);
  const [showPass, setShowPass] = useState(false);
  const [credState, setCredState] = useState<any>({ text: "", kind: "neutral" });
  const dirty = useRef(false);
  const accountBox = useRef<HTMLDivElement>(null);
  const usernameInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const generation = useRef(0);

  // Diagnostics state
  const [diag, setDiag] = useState<any>(null);
  const [diagSelected, setDiagSelected] = useState(0);
  const [diagCopy, setDiagCopy] = useState("");
  const [fileReport, setFileReport] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    if (usernameInput.current) usernameInput.current.value = pair.username;
  }, [pair.username, editingAccount]);
  useEffect(() => {
    if (passwordInput.current) passwordInput.current.value = pair.password;
  }, [pair.password, editingAccount]);

  async function verify() {
    clearTimeout(timer.current);
    if (!(await flush(true, false))) return;
    try {
      setCredState(await call("ui.credentials.verify"));
    } catch {
      setCredState({ text: "✗ 验证失败，请重试", kind: "error", retry: true });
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
      if (required) {
        setEditingAccount(true);
        setCredState({ text: "账号和密码需填写完整，尚未保存", kind: "error" });
      }
      return !required;
    }
    if (!dirty.current) return true;
    try {
      const revision = generation.current;
      const result = await call("ui.credentials.save", current);
      if (generation.current === revision) {
        dirty.current = false;
        setCredState(result);
        if (autoVerify && !accountBox.current?.contains(document.activeElement)) {
          timer.current = setTimeout(() => {
            void verify();
          }, 500);
        }
      }
      return true;
    } catch {
      setCredState({ text: "保存失败，请检查本机文件写入权限", kind: "error" });
      return false;
    }
  }

  registerFlush(flush);

  useEffect(() => {
    let disposed = false;
    void call<{ username: string; password: string }>("ui.credentials.load")
      .then((saved) => {
        if (disposed) return;
        latest.current = saved;
        setPair(saved);
        if (saved.username && saved.password) {
          setEditingAccount(false);
          setCredState({ text: "账号已保存，待验证", kind: "neutral", retry: true });
          timer.current = setTimeout(() => {
            void verify();
          }, 300);
        } else {
          setEditingAccount(true);
        }
      })
      .catch(() => {
        setEditingAccount(true);
        setCredState({ text: "读取失败，请检查本机账号配置文件", kind: "error" });
      });
    return () => {
      disposed = true;
      clearTimeout(timer.current);
    };
  }, []);

  useEffect(() => {
    if (!credState.running) return;
    let disposed = false;
    let pollTimer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const result = await call<any>("ui.credentials.status").catch(() => ({
        text: "验证状态读取失败，请重试",
        kind: "error",
        retry: true,
        running: false,
      }));
      if (disposed) return;
      setCredState(result);
      if (result.kind === "valid") setEditingAccount(false);
      if (result.running) {
        pollTimer = setTimeout(() => {
          void poll();
        }, 350);
      }
    };
    void poll();
    return () => {
      disposed = true;
      clearTimeout(pollTimer);
    };
  }, [credState.running]);

  useEffect(() => {
    if (!diagCopy) return;
    const t = setTimeout(() => setDiagCopy(""), 2500);
    return () => clearTimeout(t);
  }, [diagCopy]);

  async function refreshDiag() {
    setDiagSelected(0);
    setRefreshing(true);
    try {
      setDiag(await call<any>("ui.diagnostics"));
    } catch (error) {
      setDiag({
        errors: 1,
        warnings: 0,
        time: "",
        summary: String(error),
        issues: [],
      });
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    void refreshDiag();
  }, []);

  function editAccount(key: "username" | "password", value: string) {
    generation.current++;
    dirty.current = true;
    latest.current = { ...latest.current, [key]: value };
    setPair(latest.current);
    clearTimeout(timer.current);
    void call("ui.credentials.cancel");
    setCredState({ text: "账号已修改，等待自动保存", kind: "neutral" });
    timer.current = setTimeout(() => {
      void flush();
    }, 1000);
  }

  const runningCount = tasks.filter((task) => !terminal(task)).length;
  const diagErrors = diag?.errors ?? 0;
  const diagWarnings = diag?.warnings ?? 0;
  const credAttention =
    credState.kind === "error" ||
    credState.kind === "manual" ||
    needsManualLogin(loginTask);
  const hasAttention = diagErrors > 0 || credAttention;
  const dotClass = runningCount
    ? "run"
    : diagErrors > 0 || credState.kind === "error"
      ? "err"
      : credAttention || diagWarnings > 0 || availableUpdate
        ? "warn"
        : "ok";

  const pillText = runningCount
    ? `${runningCount} 运行中`
    : diagErrors > 0
      ? `${diagErrors} 项环境异常`
      : credState.kind === "manual" || needsManualLogin(loginTask)
        ? "需人工登录"
        : credState.kind === "error"
          ? "账号待核对"
          : availableUpdate
            ? "有新版本"
            : sample
              ? "离线样例"
              : dev
                ? "开发模式"
                : "就绪";

  const showAccountForm =
    editingAccount || !pair.username || !pair.password || credState.kind === "error";

  return (
    <div className="sidebar-foot">
      <Popover
        open={open}
        onOpenChange={onOpenChange}
        placement="top-start"
        className="system-popover"
        label="系统状态与设置"
        trigger={(props) => (
          <button
            type="button"
            id="toolbox-status-trigger"
            className={`status-pill ${open ? "open" : ""} ${hasAttention ? "attention" : ""}`}
            title="打开任务、账号与环境诊断（⌘.）"
            {...props}
          >
            <span className={`status-dot ${dotClass}`} aria-hidden="true" />
            <span className="status-pill-text">{pillText}</span>
            <span className="status-pill-ver">v{version}</span>
          </button>
        )}
      >
        <div className="sys-tabs" role="tablist" aria-label="系统面板">
          {(
            [
              ["tasks", runningCount ? `任务 (${runningCount})` : "任务"],
              ["account", credAttention ? "清能账号 · !" : "清能账号"],
              ["system", diagErrors ? "诊断 · ×" : availableUpdate ? "诊断 · 新版" : "诊断"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              className={`sys-tab ${tab === id ? "selected" : ""}`}
              onClick={() => onTabChange(id)}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="sys-body" hidden={tab !== "tasks"}>
          {!tasks.length ? (
            <p className="empty-records">暂无运行记录</p>
          ) : (
            <>
              <ul className="task-list" aria-label="运行记录">
                {(allTasks ? tasks : tasks.slice(0, 10)).map((task) => (
                  <li key={task.id} className="task-item">
                    <button
                      type="button"
                      aria-pressed={selectedTaskId === task.id}
                      className={`${selectedTaskId === task.id ? "selected" : ""} ${task.state}`}
                      title={
                        task.tool_id
                          ? `查看「${task.name}」本次运行`
                          : task.name
                      }
                      onClick={() => {
                        onOpenChange(false);
                        onSelectTask(task.id);
                      }}
                    >
                      <span>
                        {taskLabels[task.state]} · {task.name}
                      </span>
                      {(task.started_at || task.created_at) && (
                        <time dateTime={task.started_at || task.created_at}>
                          {new Date(
                            (task.started_at || task.created_at)!,
                          ).toLocaleTimeString("zh-CN", { hour12: false })}
                        </time>
                      )}
                    </button>
                    {!terminal(task) && task.cancellable && (
                      <Button
                        variant="quiet"
                        className="task-inline-cancel"
                        aria-label={`取消 ${task.name}`}
                        run={() => onCancelTask(task.id)}
                      >
                        取消
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
              <div className="sys-foot-actions">
                {tasks.length > 10 && (
                  <Button variant="quiet" run={() => setAllTasks(!allTasks)}>
                    {allTasks ? "仅看最近 10 条" : `查看全部 (${tasks.length})`}
                  </Button>
                )}
                {hasSucceeded && (
                  <Button variant="quiet" run={onHideSucceeded}>
                    隐藏成功记录
                  </Button>
                )}
              </div>
            </>
          )}
        </div>

        <div
          ref={accountBox}
          className="sys-body"
          hidden={tab !== "account"}
          onBlur={() => {
            const needsVerification =
              dirty.current || credState.text === "账号已保存，待验证";
            setTimeout(() => {
              if (!accountBox.current?.contains(document.activeElement)) {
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
          {!showAccountForm ? (
            <div className="account-compact">
              <div className="account-compact-info">
                <strong>{maskUsername(pair.username)}</strong>
                <span
                  className={`account-status ${credState.kind ?? "neutral"}`}
                  role="status"
                >
                  {credState.text || "已保存"}
                </span>
              </div>
              <Button
                variant="quiet"
                run={() => setEditingAccount(true)}
              >
                修改
              </Button>
            </div>
          ) : (
            <>
              <div className="account-fields">
                <label htmlFor="account-username">账号</label>
                <input
                  id="account-username"
                  ref={usernameInput}
                  autoComplete="username"
                  defaultValue={pair.username}
                  onInput={(event) =>
                    editAccount("username", event.currentTarget.value)
                  }
                />
                <label htmlFor="account-password">密码</label>
                <input
                  id="account-password"
                  ref={passwordInput}
                  type={showPass ? "text" : "password"}
                  autoComplete="current-password"
                  defaultValue={pair.password}
                  onInput={(event) =>
                    editAccount("password", event.currentTarget.value)
                  }
                />
              </div>
              <div className="account-actions">
                <Check
                  label="显示密码"
                  value={showPass}
                  onChange={setShowPass}
                />
                {credState.text && (
                  <span
                    className={`account-status ${credState.kind ?? "neutral"}`}
                    role="status"
                  >
                    {credState.text}
                  </span>
                )}
              </div>
            </>
          )}
          <div className="sys-foot-actions">
            {credState.running && (
              <Button
                run={() => {
                  void call("ui.credentials.cancel").then(setCredState);
                }}
              >
                停止验证
              </Button>
            )}
            {credState.retry && !credState.running && (
              <Button run={() => void verify()}>重试验证</Button>
            )}
            {!sample &&
              loginAvailable &&
              !credState.running &&
              (credState.kind === "manual" || needsManualLogin(loginTask)) && (
                <Button
                  id="account-login"
                  primary
                  run={() => {
                    onOpenChange(false);
                    onManualLogin();
                  }}
                >
                  打开登录窗口
                </Button>
              )}
          </div>
        </div>

        <div className="sys-body" hidden={tab !== "system"}>
          <div className="rail-header">
            <span
              className={`diagnostic-badge ${!diag ? "" : diagErrors ? "error" : diagWarnings ? "warning" : "ok"}`}
            >
              {!diag
                ? "正在检查…"
                : diagErrors
                  ? `× 发现 ${diagErrors} 项异常`
                  : diagWarnings
                    ? `! 有 ${diagWarnings} 项提醒`
                    : "✓ 环境正常"}
            </span>
            <Button
              variant="quiet"
              disabled={refreshing}
              run={() => void refreshDiag()}
            >
              {refreshing ? "检查中…" : "重新检查"}
            </Button>
          </div>
          {!!diag?.issues?.length && (
            <>
              <select
                size={Math.min(3, diag.issues.length)}
                aria-label="诊断检查项"
                value={diagSelected}
                onChange={(event) => setDiagSelected(Number(event.target.value))}
              >
                {diag.issues.map((issue: any, index: number) => (
                  <option key={index} value={index}>
                    {issue.status === "error" ? "×" : "!"} {issue.name}
                  </option>
                ))}
              </select>
              <p className="muted">{diag.issues[diagSelected]?.detail}</p>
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
                if (diag) {
                  void copyText(diag.summary).then(
                    () => setDiagCopy("诊断报告已复制"),
                    () => setDiagCopy("复制失败"),
                  );
                }
              }}
            >
              复制报告
            </Button>
          </div>
          {diagCopy && (
            <p className="muted" role="status">
              {diagCopy}
            </p>
          )}
          {fileReport && (
            <pre className="diagnostic-summary" role="status">
              {fileReport}
            </pre>
          )}
          <div className="sys-meta-footer">
            <span className="muted">
              v{version}
              {sample ? " · 离线样例" : dev ? " · 开发调试版" : ""}
            </span>
            <div className="sys-meta-actions">
              {availableUpdate ? (
                <Button
                  primary
                  run={() => {
                    onOpenChange(false);
                    onOpenUpdate();
                  }}
                >
                  更新至 {availableUpdate.version}
                </Button>
              ) : (
                <Button
                  variant="quiet"
                  run={() => {
                    onOpenChange(false);
                    onCheckUpdates();
                  }}
                >
                  检查更新
                </Button>
              )}
              {dev && onRestartDev && (
                <Button variant="quiet" run={onRestartDev}>
                  重启源码版
                </Button>
              )}
            </div>
          </div>
        </div>
      </Popover>
    </div>
  );
}
