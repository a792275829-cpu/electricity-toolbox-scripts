import {
  memo,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type Ref,
} from "react";
import { invoke } from "@tauri-apps/api/core";
import { message } from "@tauri-apps/plugin-dialog";
import { call } from "../api";
import { Button, Modal, copyText } from "./controls";
import { Icon } from "./icons";
import {
  needsManualLogin,
  taskLabels,
  terminal,
  type Task,
  type Tool,
} from "./types";

const basename = (path: string) => path.split("/").pop() ?? path;

export const TaskResults = memo(function TaskResults({
  task,
}: {
  task?: Task;
}) {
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
  const [zoom, setZoom] = useState("");
  if (!outputs.length && !missing.length && !caption) return null;
  return (
    <section className="task-results" aria-label="本次结果">
      {caption && !outputs.length && (
        <span className="result-caption" role="status">
          {caption}
        </span>
      )}
      {typeof thumbnail === "string" &&
        thumbnail.startsWith("data:image/jpeg;base64,") && (
          <Button
            variant="quiet"
            className="wind-preview-button"
            aria-label="放大风力预测截图"
            run={() => setZoom(thumbnail)}
          >
            <img className="wind-thumbnail" src={thumbnail} alt="" />
          </Button>
        )}
      {zoom && (
        <Modal title="风力预测截图" wide onClose={() => setZoom("")}>
          <img className="wind-preview" src={zoom} alt="本次风力预测截图" />
        </Modal>
      )}
      {outputs.map((path) => (
        <Button
          key={path}
          title={path}
          className="result-chip"
          icon={<Icon name="file" size={14} />}
          run={() => {
            void invoke("open_path", { path }).catch((error) =>
              message(String(error), { title: "打开结果失败", kind: "error" }),
            );
          }}
        >
          <span>{basename(path)}</span>
        </Button>
      ))}
      {!!missing.length && (
        <span className="badge warning" role="status">
          缺少场站：{missing.join("、")}
        </span>
      )}
    </section>
  );
});

export function ExecutionDock({
  actionSlot,
  resultTask,
  ...props
}: ComponentProps<typeof DockConsole> & {
  actionSlot?: Ref<HTMLDivElement>;
  resultTask?: Task;
}) {
  return (
    <DockConsole
      {...props}
      actionSlot={actionSlot}
      resultTask={props.busy ? undefined : resultTask}
    />
  );
}

function DockConsole({
  tool,
  text,
  status,
  busy,
  cancel,
  cancellable,
  version,
  task,
  resultTask,
  manualLogin,
  actionSlot,
}: {
  tool: Tool;
  text: string;
  status: string;
  busy: boolean;
  cancel: () => void;
  cancellable: boolean;
  version: string;
  task?: Task;
  resultTask?: Task;
  manualLogin?: () => void;
  actionSlot?: Ref<HTMLDivElement>;
}) {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const [now, setNow] = useState(Date.now);
  const logRef = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (!copyStatus) return;
    const timer = setTimeout(() => setCopyStatus(""), 2500);
    return () => clearTimeout(timer);
  }, [copyStatus]);

  useEffect(() => {
    if (drawerOpen && logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [drawerOpen, text]);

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
  const hasLog = busy || !!trimmed;
  const latestLine =
    trimmed.slice(trimmed.lastIndexOf("\n") + 1) || "暂无运行日志";
  const isFailed = !busy && task?.state === "failed";
  const isRunning = busy && !!task && !terminal(task);
  const progressPct =
    isRunning && task.progress != null
      ? Math.round(task.progress * 100)
      : null;

  const hasResults =
    !busy &&
    !!resultTask &&
    ((resultTask.result?.outputs?.length ?? 0) > 0 ||
      (resultTask.result?.missing?.length ?? 0) > 0 ||
      !!resultTask.result?.message ||
      !!resultTask.result?.thumbnail);

  function copyErrors() {
    const errors = text
      .split("\n")
      .filter((line) => /错误|失败|Error|Exception|Traceback/.test(line));
    if (!errors.length) {
      setCopyStatus("未发现错误行");
      return;
    }
    void copyText(errors.join("\n")).then(
      () => setCopyStatus(`已复制 ${errors.length} 行`),
      () => setCopyStatus("复制失败"),
    );
  }

  return (
    <div
      className={`execution-dock ${busy ? "is-busy" : isFailed ? "is-failed" : hasResults ? "is-done" : "is-idle"}`}
    >
      {busy && (
        <div className="dock-progress-track" aria-hidden="true">
          <div
            className={`dock-progress-fill ${progressPct === null ? "indeterminate" : ""}`}
            style={
              progressPct !== null ? { width: `${progressPct}%` } : undefined
            }
          />
        </div>
      )}

      {hasLog && drawerOpen && (
        <section className="log-drawer" aria-label="运行日志">
          <div className="log-drawer-head">
            <strong>运行日志</strong>
            <div className="log-drawer-search">
              <Icon name="search" size={14} />
              <input
                type="search"
                aria-label="查找日志"
                placeholder="查找日志…"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
            {query && (
              <span className="muted" role="status">
                匹配 {matches.length} 行
              </span>
            )}
            {copyStatus && (
              <span className="muted" role="status">
                {copyStatus}
              </span>
            )}
            <span className="toolbar-spacer" />
            <Button variant="quiet" run={copyErrors}>
              复制错误
            </Button>
            <Button
              variant="quiet"
              run={() => {
                void copyText(contents).then(
                  () => setCopyStatus("日志已复制"),
                  () => setCopyStatus("复制失败"),
                );
              }}
            >
              复制全部
            </Button>
            <Button
              variant="quiet"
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
              导出
            </Button>
            <Button
              variant="quiet"
              className="micro-action"
              icon={<Icon name="x" size={14} />}
              aria-label="收起日志"
              run={() => setDrawerOpen(false)}
            >
              {null}
            </Button>
          </div>
          <pre ref={logRef} className="inline-log" tabIndex={0}>
            {!query
              ? text.trim()
                ? contents
                : "暂无运行日志"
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
        </section>
      )}

      {isFailed && (
        <div className="dock-error-strip">
          <p role="alert" className="dock-error-text" title={task.error || ""}>
            {task.error || "任务执行失败"}
          </p>
          <div className="dock-error-actions">
            {manualLogin && needsManualLogin(task) && (
              <Button run={manualLogin}>打开浏览器人工登录</Button>
            )}
            {hasLog && (
              <Button variant="quiet" run={copyErrors}>
                复制错误
              </Button>
            )}
            {hasLog && (
              <Button
                variant="quiet"
                aria-expanded={drawerOpen}
                run={() => setDrawerOpen((open) => !open)}
              >
                {drawerOpen ? "收起日志" : "查看日志"}
              </Button>
            )}
          </div>
        </div>
      )}

      {!busy && (hasResults || (status && !isFailed)) && (
        <div className="dock-result-strip">
          {status && (
            <span
              id={`${tool.id}-status`}
              className={`dock-state-tag ${task?.state ?? ""}`}
              role="status"
              aria-live="polite"
            >
              {status}
            </span>
          )}
          {resultTask?.result?.message &&
            (resultTask?.result?.outputs?.length ?? 0) > 0 && (
              <span
                className="muted dock-result-message"
                title={resultTask.result.message}
              >
                {resultTask.result.message}
              </span>
            )}
          <TaskResults task={resultTask} />
          {!isFailed && hasLog && (
            <Button
              variant="quiet"
              className="dock-log-toggle"
              icon={<Icon name="terminal" size={14} />}
              aria-expanded={drawerOpen}
              run={() => setDrawerOpen((open) => !open)}
            >
              {drawerOpen ? "收起日志" : "日志"}
            </Button>
          )}
          {copyStatus && !drawerOpen && (
            <span className="muted" role="status">
              {copyStatus}
            </span>
          )}
        </div>
      )}

      {busy && (
        <div className="dock-live-bar">
          <button
            type="button"
            className="dock-live-trigger"
            aria-expanded={drawerOpen}
            title="点击展开或收起实时日志"
            onClick={() => setDrawerOpen((open) => !open)}
          >
            <span className="status-dot run" aria-hidden="true" />
            <span
              id={`${tool.id}-status`}
              className="dock-live-state"
              role="status"
              aria-live="polite"
            >
              {isRunning ? (taskLabels[task.state] ?? status) : status}
              {progressPct !== null ? ` · ${progressPct}%` : ""}
              {isRunning && started
                ? ` · ${String(Math.floor(elapsed / 60)).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`
                : ""}
            </span>
            {hasLog && <span className="dock-live-line">{latestLine}</span>}
            <Icon name="chevron" size={14} />
          </button>
          <Button
            variant="danger"
            icon={<Icon name="stop" size={14} />}
            disabled={!cancellable}
            run={cancel}
          >
            取消任务
          </Button>
        </div>
      )}

      {actionSlot && (
        <div className="dock-actions" ref={actionSlot} hidden={busy} />
      )}
    </div>
  );
}
