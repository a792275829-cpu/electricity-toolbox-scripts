import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { ask, message } from "@tauri-apps/plugin-dialog";
import { call } from "../api";
import { Button, Modal } from "./controls";
import { ExecutionDock, TaskResults } from "./ExecutionDock";
import { Icon } from "./icons";
import { PageForms } from "./PageForms";
import { WpsEditor } from "./WpsEditor";
import { ManualMarket } from "./ManualMarket";
import { Commands } from "./Commands";
import { SystemStatusPopover, type SystemTab } from "./SystemStatusPopover";
import {
  terminal,
  taskLabels,
  restoreTaskLogs,
  appendLog,
  needsManualLogin,
  type EventBatch,
  type Bootstrap,
  type Task,
  type Values,
} from "./types";
import "./toolbox.css";

const stamp = () => new Date().toLocaleTimeString("zh-CN", { hour12: false });

function parseManualMarket(value: unknown): Values {
  if (typeof value !== "string" || !value) return {};
  try {
    const parsed = JSON.parse(value);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? parsed
      : {};
  } catch {
    return {};
  }
}

export function ToolboxApp({
  sample = false,
  comparison = false,
  dev = false,
  backendDisconnected = false,
  hostError = "",
  dismissHostError,
}: {
  sample?: boolean;
  comparison?: boolean;
  dev?: boolean;
  backendDisconnected?: boolean;
  hostError?: string;
  dismissHostError?: () => void;
}) {
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [current, setCurrent] = useState(() => {
    if (sample) return "online-energy";
    try {
      return localStorage.getItem("toolbox.lastTool") || "online-energy";
    } catch {
      return "online-energy";
    }
  });
  const [matching, setMatching] = useState(false);
  const [forms, setForms] = useState<Record<string, Values>>({});
  const formsRef = useRef(forms);
  formsRef.current = forms;
  const [tasks, setTasks] = useState<Task[]>([]);
  const tasksRef = useRef(tasks);
  const [logs, setLogs] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [statusOpen, setStatusOpen] = useState(false);
  const [statusTab, setStatusTab] = useState<SystemTab>("tasks");
  const [hiddenTasks, setHiddenTasks] = useState<Set<string>>(() => new Set());
  const [taskDetails, setTaskDetails] = useState("");
  const [taskLogs, setTaskLogs] = useState<Record<string, string>>({});
  const [commandsOpen, setCommandsOpen] = useState(false);
  const [actionSlot, setActionSlot] = useState<HTMLDivElement | null>(null);
  const [headerSlot, setHeaderSlot] = useState<HTMLDivElement | null>(null);
  const [notesOpen, setNotesOpen] = useState(false);
  const wpsSave = useRef(Promise.resolve());
  const [wps, setWps] = useState<Values | null>(null);
  const [editorEpoch, setEditorEpoch] = useState(0);
  const [manual, setManual] = useState(false);
  const wpsClose = useRef<(() => Promise<boolean>) | null>(null);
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
      {
        promise: Promise<Task>;
        resolve: (task: Task) => void;
        reject: (error: Error) => void;
      }
    >(),
  );
  const disconnectedRef = useRef(backendDisconnected);
  disconnectedRef.current = backendDisconnected;
  useEffect(() => {
    if (!backendDisconnected) return;
    for (const waiting of waiters.current.values()) {
      waiting.reject(new Error("业务后台已退出，任务结果待核对。"));
    }
    waiters.current.clear();
  }, [backendDisconnected]);

  const page = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (canvas.current) canvas.current.scrollTop = 0;
  }, [current]);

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
  const appendTaskLogs = (batch: EventBatch) => {
    if (!batch.events.some((event) => event.kind === "log")) return;
    setTaskLogs((previous) => {
      const next = { ...previous };
      for (const event of batch.events) {
        if (event.kind === "log") {
          next[event.task_id] = appendLog(
            next[event.task_id] ?? "",
            event.message,
          );
        }
      }
      return next;
    });
  };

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
        if (restoredDayReport) {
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
            .catch(() => {});
        }
        setTasks(history);
        tasksRef.current = history;
        history.filter(terminal).forEach((task) => ended.current.add(task.id));
        setWps(config);
        cursor.current = batch.cursor;
        setLogs(restoreTaskLogs(history, batch));
        appendTaskLogs(batch);
      })
      .catch((error) => setBootError(String(error)));
  }, [bootAttempt]);

  useEffect(() => {
    if (!comparison || !boot || current !== "online-energy") return;
    let paint = 0;
    const frame = requestAnimationFrame(() => {
      paint = requestAnimationFrame(() => void invoke("comparison_ready"));
    });
    return () => {
      cancelAnimationFrame(frame);
      cancelAnimationFrame(paint);
    };
  }, [boot, comparison, current]);

  const refresh = useCallback(async () => {
    if (refreshFlight.current) return refreshFlight.current;
    const work = (async () => {
      const [history, batch] = await Promise.all([
        call<Task[]>("tasks"),
        call<EventBatch>("events", { after: cursor.current }),
      ]);
      cursor.current = batch.cursor;
      appendTaskLogs(batch);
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
        if (event.task_id === updateJob.current && event.kind === "progress") {
          setUpdatePanel((previous: any) => ({
            ...previous,
            progress: event.progress,
          }));
        }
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

  useEffect(() => {
    if (!boot || backendDisconnected) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      try {
        if (refreshFlight.current) await refreshFlight.current.catch(() => {});
        if (!disposed) await refresh();
      } catch (cause) {
        if (!disposed) setError(`后台状态读取失败：${String(cause)}`);
      }
    };
    const subscribe = listen<{ kind: string }>(
      "backend-event",
      ({ payload }) => {
        if (disposed || payload.kind !== "tasks-changed" || timer) return;
        timer = setTimeout(() => {
          timer = undefined;
          void read();
        }, 100);
      },
    );
    void subscribe.then(read).catch((cause) => {
      if (!disposed) setError(`无法订阅后台任务：${String(cause)}`);
    });
    const onFocus = () => void read();
    window.addEventListener("focus", onFocus);
    return () => {
      disposed = true;
      clearTimeout(timer);
      window.removeEventListener("focus", onFocus);
      void subscribe.then((dispose) => dispose()).catch(() => {});
    };
  }, [boot, backendDisconnected, refresh]);

  function awaitTask(id: string): Promise<Task> {
    const task = tasksRef.current.find((item) => item.id === id);
    if (task && terminal(task)) return Promise.resolve(task);
    if (disconnectedRef.current)
      return Promise.reject(new Error("业务后台已退出，任务结果待核对。"));
    const waiting = waiters.current.get(id);
    if (waiting) return waiting.promise;
    let resolve!: (result: Task) => void;
    let reject!: (error: Error) => void;
    const promise = new Promise<Task>((complete, fail) => {
      resolve = complete;
      reject = fail;
    });
    waiters.current.set(id, { promise, resolve, reject });
    return promise;
  }

  async function execute(
    toolId: string,
    action = "run",
    override: Values = {},
    wait = false,
    replay?: { gate: string },
  ): Promise<any> {
    const tool = boot!.catalog.find((tool) => tool.id === toolId)!;
    const values = { ...formsRef.current[toolId], ...override };
    if (!replay && toolId === current && page.current) {
      page.current
        .querySelectorAll<
          HTMLInputElement | HTMLSelectElement
        >("input[data-field], select[data-field]")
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
      !replay &&
      toolId === "group-upload" &&
      action === "run" &&
      !values._selection
    ) {
      if (page.current?.dataset.tool === toolId)
        setFormError({ field: "files", message: "请添加可识别的能销文件。" });
      return null;
    }
    if (
      toolId === "daily-pdf-parser" &&
      action === "run" &&
      values.mode === "upload" &&
      values.pdf_path &&
      !values.output_path
    ) {
      if (page.current?.dataset.tool === toolId)
        setFormError({
          field: "output_path",
          message: "请选择已有报价容量 Excel。",
        });
      return null;
    }
    setPending((previous) => ({ ...previous, [toolId]: true }));
    try {
      const prepared = await call<any>("prepare_task", {
        tool_id: toolId,
        action,
        values: accepted,
        field_feedback: !replay && toolId !== "wps-writer",
      });
      if (prepared.field_error) {
        if (page.current?.dataset.tool === toolId)
          setFormError(prepared.field_error);
        return null;
      }
      if (
        (await call<boolean>("ui.requires_credentials", {
          tool_id: toolId,
          action,
          values: accepted,
        })) &&
        !(await flush.current(true))
      ) {
        setStatusTab("account");
        setStatusOpen(true);
        throw new Error("账号尚未保存，请在左下角「清能账号」中填写并保存。");
      }
      const confirmation = [replay?.gate, prepared.confirmation]
        .filter(Boolean)
        .join("\n\n");
      if (
        confirmation &&
        !(await ask(confirmation, {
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
      if (!replay)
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
    const hiddenInput =
      field instanceof HTMLInputElement && field.type === "hidden";
    const target = hiddenInput
      ? (field
          .closest(".file-slot")
          ?.querySelector<HTMLElement>(".file-slot-hit") ?? formAlert.current)
      : field.closest("[data-popover-panel][hidden]")
        ? formAlert.current
        : field;
    if (!target) return;
    const invalid = target.getAttribute("aria-invalid");
    const description = target.getAttribute("aria-describedby");
    target.setAttribute("aria-invalid", "true");
    target.setAttribute(
      "aria-describedby",
      [description, "tool-form-error"].filter(Boolean).join(" "),
    );
    target.focus();
    return () => {
      if (target.getAttribute("aria-invalid") === "true") {
        if (invalid) target.setAttribute("aria-invalid", invalid);
        else target.removeAttribute("aria-invalid");
      }
      if (
        target.getAttribute("aria-describedby")?.includes("tool-form-error")
      ) {
        if (description) target.setAttribute("aria-describedby", description);
        else target.removeAttribute("aria-describedby");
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

  async function navigate(id: string) {
    if (id === current) return true;
    if (wpsClose.current && !(await wpsClose.current())) return false;
    const patch: Values = {};
    page.current
      ?.querySelectorAll<
        HTMLInputElement | HTMLSelectElement
      >("input[data-field], select[data-field]")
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
    if (!sample) {
      try {
        localStorage.setItem("toolbox.lastTool", id);
      } catch {}
    }
    return true;
  }

  async function close(restart = false) {
    if (changing.current) return;
    changing.current = true;
    try {
      if (!(await invoke<boolean>("backend_connected"))) {
        await invoke("webview_close", { cancel: false, restart });
        return;
      }
      if (wpsClose.current && !(await wpsClose.current())) return;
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
      try {
        if (!(await invoke<boolean>("backend_connected"))) {
          await invoke("webview_close", { cancel: false, restart });
          return;
        }
      } catch (closeError) {
        error = closeError;
      }
      await message(String(error), { title: "无法退出", kind: "error" });
    } finally {
      changing.current = false;
    }
  }
  const closeRef = useRef(close);
  closeRef.current = close;

  useEffect(() => {
    const unlistenClose = listen("toolbox-close-requested", () => {
      void closeRef.current();
    });
    const unlistenUpdate = listen("toolbox-check-updates", () => {
      void checkUpdatesRef.current();
    });
    return () => {
      void unlistenClose.then((dispose) => dispose());
      void unlistenUpdate.then((dispose) => dispose());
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
      let dispose: (() => void) | undefined;
      let timer: ReturnType<typeof setTimeout> | undefined;
      try {
        let finish!: () => void;
        const done = new Promise<void>((resolve) => {
          finish = resolve;
        });
        dispose = await listen<{ kind: string }>(
          "backend-event",
          ({ payload }) => {
            if (
              payload.kind === "update-available" ||
              payload.kind === "update-error"
            )
              finish();
          },
        );
        await call("updates.check");
        let status = await call<any>("updates.status");
        if (status.checking) {
          timer = setTimeout(finish, 30_000);
          await done;
          status = await call<any>("updates.status");
        }
        if (status.checking) return { error: "更新检查超时，请稍后重试。" };
        if (!status.error) setAvailableUpdate(status.release);
        return status.error ? { error: status.error } : status;
      } catch (error) {
        return { error: String(error) };
      } finally {
        clearTimeout(timer);
        dispose?.();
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
    if (sample) {
      setUpdatePanel({ error: "离线样例不连接更新服务。" });
      return;
    }
    setUpdatePanel({ checking: true });
    const status = await fetchUpdate();
    setUpdatePanel((previous: any) => (previous?.checking ? status : previous));
  }
  const checkUpdatesRef = useRef(checkUpdates);
  checkUpdatesRef.current = checkUpdates;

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
      setUpdatePanel({ release, error: String(error) });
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

  const hotkeys = useRef<(event: KeyboardEvent) => void>(() => {});
  hotkeys.current = (event) => {
    if (
      !boot ||
      !event.metaKey ||
      event.ctrlKey ||
      event.altKey ||
      event.shiftKey ||
      event.repeat ||
      event.isComposing ||
      event.defaultPrevented
    )
      return;
    if (document.querySelector("dialog[open]")) return;
    if (["k", "Enter", "."].includes(event.key)) event.preventDefault();
    if (event.key === "k") setCommandsOpen(true);
    if (event.key === ".") setStatusOpen((visible) => !visible);
    if (event.key === "Enter") {
      const selector = "button[data-action].primary:not(:disabled)";
      const focused = document.activeElement;
      const primaryActions =
        page.current?.querySelectorAll<HTMLButtonElement>(selector);
      if (
        focused instanceof HTMLButtonElement &&
        focused.matches(selector) &&
        page.current?.contains(focused)
      ) {
        focused.click();
      } else if (primaryActions?.length === 1) {
        primaryActions[0].click();
      } else if (focused && page.current?.contains(focused)) {
        focused
          .closest(".tb-frame, .section-block")
          ?.querySelector<HTMLButtonElement>(selector)
          ?.click();
      }
    }
  };

  useEffect(() => {
    const handler = (event: KeyboardEvent) => hotkeys.current(event);
    window.addEventListener("keydown", handler);
    const menu = listen("toolbox-commands", () => {
      if (!document.querySelector("dialog[open]")) setCommandsOpen(true);
    });
    return () => {
      window.removeEventListener("keydown", handler);
      void menu.then((dispose) => dispose()).catch(() => {});
    };
  }, []);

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

  const tool =
    boot.catalog.find((item) => item.id === current) ?? boot.catalog[0];
  const toolStates = new Map<string, string>();
  for (const item of orderedTasks) {
    if (!item.tool_id) continue;
    if (!terminal(item)) toolStates.set(item.tool_id, "running");
    else if (toolStates.get(item.tool_id) !== "running")
      toolStates.set(item.tool_id, item.state);
  }
  const values = forms[current] ?? {};
  const active = tasks.find(
    (task) => task.tool_id === current && !terminal(task),
  );
  const recentTask = orderedTasks
    .filter((task) => task.tool_id === current && terminal(task))
    .at(-1);
  const visibleTasks = orderedTasks
    .filter((task) => !hiddenTasks.has(task.id))
    .reverse();
  const selectedRecord = tasks.find((task) => task.id === taskDetails);
  const toolForRecord = boot.catalog.find(
    (item) => item.id === selectedRecord?.tool_id,
  );

  async function retry(task: Task) {
    if (task.tool_id === "wps-writer" && task.action === "run") {
      if (await navigate("wps-writer")) setTaskDetails("");
      return;
    }
    try {
      const original = await call<{
        tool_id: string;
        action: string;
        values: Values;
      }>("task.retry", { task_id: task.id });
      const targets = Object.entries(original.values).flatMap(([key, value]) =>
        (Array.isArray(value) ? value : [value]).filter(
          (item) =>
            typeof item === "string" &&
            item.startsWith("/") &&
            (!key.endsWith("_workbook") ||
              original.values[key.replace("_workbook", "_selected")]),
        ),
      );
      const id = await execute(
        original.tool_id,
        original.action,
        original.values,
        false,
        {
          gate: [
            `重新运行「${task.name}」？将使用该次任务的原始参数。`,
            ...targets,
          ].join("\n"),
        },
      );
      if (id) setTaskDetails(id);
    } catch (cause) {
      await message(String(cause), { title: "重试任务失败", kind: "error" });
    }
  }

  async function manualLogin(toolId: string) {
    setTaskDetails("");
    if (toolId !== current && !(await navigate(toolId))) return;
    try {
      await execute(toolId, "login");
    } catch (cause) {
      await message(String(cause), {
        title: "打开人工登录失败",
        kind: "error",
      });
    }
  }

  const busy =
    !!active ||
    !!pending[current] ||
    !!updatePanel?.downloading ||
    !!updatePanel?.installing;

  const update = (patch: Values) => {
    if (formError) setFormError(null);
    setForms((previous) => ({
      ...previous,
      [current]: { ...previous[current], ...patch },
    }));
  };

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
    if (matching) return;
    setMatching(true);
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
    } finally {
      setMatching(false);
    }
  }

  const completedRun = busy ? undefined : recentTask;
  const uploadPreview =
    current === "summary-upload" && completedRun?.result?.upload_preview;

  return (
    <div className="toolbox-app">
      <aside className="toolbox-sidebar">
        <div className="sidebar-drag-header" data-tauri-drag-region>
          <span className="sidebar-traffic-spacer" data-tauri-drag-region />
          <button
            type="button"
            className="cmd-trigger"
            aria-label="查找工具或操作"
            title="查找工具或操作（⌘K）"
            onClick={() => setCommandsOpen(true)}
          >
            <Icon name="search" size={14} />
            <span>搜索</span>
            <kbd>⌘K</kbd>
          </button>
        </div>

        <nav aria-label="工具模块">
          {[...new Set(boot.catalog.map((item) => item.category))].map(
            (category) => (
              <section key={category}>
                <h2>{category}</h2>
                {boot.catalog
                  .filter((item) => item.category === category)
                  .map((item) => {
                    const state = toolStates.get(item.id);
                    return (
                      <button
                        key={item.id}
                        id={`nav-${item.id}`}
                        className={current === item.id ? "selected" : ""}
                        aria-current={current === item.id ? "page" : undefined}
                        onClick={() => navigate(item.id)}
                      >
                        <span className="nav-label">{item.name}</span>
                        {state && (
                          <span
                            className={`nav-dot ${state}`}
                            aria-label={taskLabels[state] ?? state}
                            title={taskLabels[state] ?? state}
                          />
                        )}
                      </button>
                    );
                  })}
              </section>
            ),
          )}
        </nav>

        <SystemStatusPopover
          open={statusOpen}
          tab={statusTab}
          onOpenChange={setStatusOpen}
          onTabChange={setStatusTab}
          version={boot.version}
          sample={sample}
          dev={dev}
          tasks={visibleTasks}
          selectedTaskId={taskDetails}
          onSelectTask={setTaskDetails}
          onCancelTask={(id) => void cancel(id)}
          hasSucceeded={visibleTasks.some((task) => task.state === "succeeded")}
          onHideSucceeded={() => {
            setHiddenTasks(
              (previous) =>
                new Set([
                  ...previous,
                  ...visibleTasks
                    .filter((task) => task.state === "succeeded")
                    .map((task) => task.id),
                ]),
            );
          }}
          registerFlush={(handler) => {
            flush.current = handler;
          }}
          loginAvailable={
            current !== "wps-writer" &&
            current !== "section-analysis" &&
            tool.actions.some((item) => item.id === "login")
          }
          loginTask={orderedTasks
            .filter((task) => task.tool_id === current)
            .at(-1)}
          onManualLogin={() => void run("login")}
          availableUpdate={availableUpdate}
          onOpenUpdate={() => setUpdatePanel({ release: availableUpdate })}
          onCheckUpdates={() => void checkUpdates()}
          onRestartDev={dev ? () => void close(true) : undefined}
        />
      </aside>

      <main
        ref={page}
        className={`tool-page ${current === "wps-writer" ? "wps-page" : ""}`}
        data-tool={current}
        id="tool-page"
      >
        <header className="tool-page-header" data-tauri-drag-region>
          <div className="tool-page-title" data-tauri-drag-region>
            <div className="tool-title-line">
              <h1 id={`tool-heading-${current}`}>
                {current === "wps-writer" ? "WPS 写入工具" : tool.name}
              </h1>
              {(tool.description || tool.notes) && (
                <button
                  type="button"
                  className="help-trigger"
                  aria-label="查看口径说明"
                  title="查看口径说明"
                  onClick={() => setNotesOpen(true)}
                >
                  ?
                </button>
              )}
            </div>
            {tool.description && current !== "wps-writer" && (
              <p className="muted" title={tool.description}>
                {tool.description}
              </p>
            )}
          </div>
          <div className="tool-header-slot" ref={setHeaderSlot} />
        </header>

        {hostError && (
          <div className="error">
            <p role="alert">{hostError}</p>
            <Button run={dismissHostError}>关闭后台错误提示</Button>
          </div>
        )}
        {((!backendDisconnected && error) ||
          (current === "section-analysis" && editorError)) && (
          <div className="error">
            <p role="alert">
              {(!backendDisconnected && error) || editorError}
            </p>
            {!backendDisconnected && error && (
              <Button run={() => void refresh().catch(() => {})}>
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

        <div className="form-canvas" ref={canvas}>
          {current === "wps-writer" ? (
            wps && (
              <WpsEditor
                config={wps}
                headerSlot={headerSlot}
                actionSlot={actionSlot}
                closeGuard={wpsClose}
                busy={busy}
                onConfig={async (config) => {
                  const pending = wpsSave.current
                    .catch(() => {})
                    .then(() => call<void>("wps.save", { config }));
                  wpsSave.current = pending;
                  await pending;
                  setWps(config);
                }}
                execute={(action, values) =>
                  execute("wps-writer", action, values, true)
                }
              />
            )
          ) : (
            <PageForms
              headerSlot={headerSlot}
              actionSlot={actionSlot}
              tool={tool}
              values={values}
              setValues={update}
              busy={busy}
              matching={matching}
              run={(action) => void run(action)}
              openOutput={() => void openOutput()}
              autoMatch={() => void autoMatch()}
              editor={() => {
                void call("ui.section.editor", {
                  input_path:
                    values.files?.length === 1 ? values.files[0] : null,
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
                completedRun?.state === "succeeded"
                  ? completedRun.result?.outputs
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
        </div>

        <ExecutionDock
          actionSlot={setActionSlot}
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
          resultTask={recentTask}
          busy={!!active || !!pending[current]}
          cancellable={!!active?.cancellable && active.state !== "cancelling"}
          manualLogin={
            tool.actions.some((action) => action.id === "login")
              ? () => void manualLogin(current)
              : undefined
          }
          cancel={() => {
            if (active) void cancel(active.id);
          }}
        />
      </main>

      {commandsOpen && (
        <Commands
          onClose={() => setCommandsOpen(false)}
          entries={[
            {
              id: "update",
              label: "检查更新",
              keywords: "版本",
              run: () => void checkUpdates(),
            },
            {
              id: "tasks",
              label: "任务与状态",
              keywords: "历史 日志 账号 诊断",
              run: () => {
                setStatusTab("tasks");
                setStatusOpen(true);
              },
            },
            {
              id: "account",
              label: "清能网站账号",
              keywords: "登录 密码 凭据",
              run: () => {
                setStatusTab("account");
                setStatusOpen(true);
              },
            },
            ...(tool.description || tool.notes
              ? [
                  {
                    id: "notes",
                    label: `查看「${tool.name}」说明`,
                    keywords: "口径 规则 帮助",
                    run: () => setNotesOpen(true),
                  },
                ]
              : []),
            ...boot.catalog.map((item) => ({
              id: item.id,
              label: item.name,
              keywords: item.id,
              run: () => navigate(item.id),
            })),
          ]}
        />
      )}

      {notesOpen && (
        <Modal
          title={`${tool.name} · 口径说明`}
          onClose={() => setNotesOpen(false)}
        >
          {tool.description && <p>{tool.description}</p>}
          {tool.notes && <p>{tool.notes}</p>}
        </Modal>
      )}

      {selectedRecord && (
        <Modal
          title={`${selectedRecord.name} · 本次运行`}
          onClose={() => setTaskDetails("")}
          wide
        >
          <p>
            {
              toolForRecord?.actions.find(
                (item) => item.id === selectedRecord.action,
              )?.label
            }{" "}
            {taskLabels[selectedRecord.state]}{" "}
            {selectedRecord.started_at &&
              new Date(selectedRecord.started_at).toLocaleString("zh-CN")}
          </p>
          {selectedRecord.error && (
            <p className="error" role="alert">
              {selectedRecord.error}
            </p>
          )}
          <TaskResults task={selectedRecord} />
          {taskLogs[selectedRecord.id] && (
            <pre className="record-log">{taskLogs[selectedRecord.id]}</pre>
          )}
          <div className="update-actions">
            {needsManualLogin(selectedRecord) &&
              boot.catalog
                .find((item) => item.id === selectedRecord.tool_id)
                ?.actions.some((action) => action.id === "login") && (
                <Button run={() => void manualLogin(selectedRecord.tool_id)}>
                  打开浏览器人工登录
                </Button>
              )}
            {selectedRecord.state === "failed" && selectedRecord.tool_id && (
              <Button
                disabled={
                  !!pending[selectedRecord.tool_id] ||
                  tasks.some(
                    (task) =>
                      task.tool_id === selectedRecord.tool_id &&
                      !terminal(task),
                  )
                }
                run={() => void retry(selectedRecord)}
              >
                {selectedRecord.tool_id === "wps-writer" &&
                selectedRecord.action === "run"
                  ? "前往 WPS 核对结果"
                  : "重试任务"}
              </Button>
            )}
            {!terminal(selectedRecord) && selectedRecord.cancellable && (
              <Button
                disabled={selectedRecord.state === "cancelling"}
                run={() => void cancel(selectedRecord.id)}
              >
                取消任务
              </Button>
            )}
          </div>
        </Modal>
      )}

      {manual && current === "market-report" && (
        <ManualMarket
          reportDate={values._report_date}
          initial={parseManualMarket(values.manual_market)}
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
              {(updatePanel.downloading || updatePanel.installing) && (
                <>
                  <progress
                    aria-label="更新进度"
                    max={1}
                    value={updatePanel.progress ?? 0}
                  />
                  <p role="status">{updatePanel.status}</p>
                </>
              )}
              {updatePanel.error && <p role="alert">{updatePanel.error}</p>}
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
                  run={() => void performUpdate()}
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
