import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ExecutionDock, TaskResults } from "../../src/toolbox/ExecutionDock";
import type { Task, Tool } from "../../src/toolbox/types";

const tool: Tool = {
  id: "online-energy",
  name: "导出上网电量",
  category: "数据采集",
  fields: [],
  actions: [],
};
const oldRun: Task = {
  id: "old",
  tool_id: tool.id,
  name: tool.name,
  state: "succeeded",
  cancellable: false,
  message: "",
  error: null,
  result: { outputs: ["/tmp/上次.xlsx"] },
};

function dock(busy: boolean, task?: Task, resultTask = oldRun) {
  return renderToStaticMarkup(
    <ExecutionDock
      tool={tool}
      version="test"
      text=""
      status={busy ? "正在准备…" : "已完成"}
      busy={busy}
      cancel={() => {}}
      cancellable={false}
      task={task}
      resultTask={resultTask}
    />,
  );
}

describe("current run artifacts", () => {
  it("does not show previous artifacts while preparing or running", () => {
    expect(dock(true)).not.toContain("上次.xlsx");
    const running = dock(true, {
      ...oldRun,
      id: "new",
      state: "running",
      progress: 0.25,
    });
    expect(running).toContain("25%");
    expect(running).not.toContain("上次.xlsx");
  });

  it("shows the new artifact after completion and preserves previous artifacts in history", () => {
    const next = dock(false, undefined, {
      ...oldRun,
      id: "new",
      result: { outputs: ["/tmp/新结果.xlsx"], message: "已生成 1 个文件" },
    });
    expect(next).toContain("新结果.xlsx");
    expect(next).toContain("已生成 1 个文件");
    expect(next).not.toContain("上次.xlsx");
    expect(renderToStaticMarkup(<TaskResults task={oldRun} />)).toContain(
      "上次.xlsx",
    );
  });

  it("morphs cleanly across idle, running, and failed states without showing log drawer by default", () => {
    const idle = renderToStaticMarkup(
      <ExecutionDock
        tool={tool}
        version="test"
        text=""
        status=""
        busy={false}
        cancel={() => {}}
        cancellable={false}
      />,
    );
    expect(idle).toContain("is-idle");
    expect(idle).not.toContain("log-drawer");

    const failed = renderToStaticMarkup(
      <ExecutionDock
        tool={tool}
        version="test"
        text="Error: login expired"
        status="执行失败"
        busy={false}
        cancel={() => {}}
        cancellable={false}
        task={{
          ...oldRun,
          state: "failed",
          error: "登录态已过期",
          error_detail: { login_kind: "verification" },
        }}
        manualLogin={() => {}}
      />,
    );
    expect(failed).toContain("is-failed");
    expect(failed).toContain("登录态已过期");
    expect(failed).toContain("打开浏览器人工登录");
    expect(failed).not.toContain("log-drawer");
  });
});
