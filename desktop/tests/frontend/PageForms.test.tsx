import { describe, it, expect, vi } from "vitest";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { PageForms } from "../../src/toolbox/PageForms";
import { WpsEditor } from "../../src/toolbox/WpsEditor";
import { WPS_SPLIT_MIN_WIDTH } from "../../src/toolbox/wpsRegions";
import type { Tool } from "../../src/toolbox/types";
vi.mock("../../src/api", () => ({ call: vi.fn() }));
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/plugin-dialog", () => ({
  message: vi.fn(),
  ask: vi.fn(),
  open: vi.fn(),
  save: vi.fn(),
}));
const root = fileURLToPath(new URL("../../../", import.meta.url));
const tools: Tool[] = JSON.parse(
  execFileSync(
    join(root, ".venv/bin/python"),
    [
      "-c",
      `import sys,json;from pathlib import Path;sys.path[:0]=[str(Path.cwd()),str(Path.cwd()/'电力工具箱')];from toolbox.runtime import ToolPaths;from toolbox.service_catalog import desktop_catalog;print(json.dumps(desktop_catalog(ToolPaths(Path.cwd()))))`,
    ],
    { cwd: root, encoding: "utf8" },
  ),
);
const noop = () => {};
function render(tool: Tool) {
  const values = Object.fromEntries(
    tool.fields.map((field) => [field.key, field.default]),
  );
  return tool.id === "wps-writer"
    ? renderToStaticMarkup(
        <WpsEditor
          config={{
            configs: [],
            browser_mode: "managed_cdp",
            cdp_url: "http://127.0.0.1:9222",
          }}
          onConfig={async () => {}}
          execute={async () => ({})}
        />,
      )
    : renderToStaticMarkup(
        <PageForms
          tool={tool}
          values={values}
          setValues={noop}
          busy={false}
          run={noop}
          openOutput={noop}
          autoMatch={noop}
          manual={noop}
          editor={noop}
          reportDate={noop}
        />,
      );
}
describe("all original business routes are reachable in React", () => {
  it("uses the live 16-tool catalog", () => expect(tools).toHaveLength(16));
  it("does not show an overwrite checkbox in the WPS editor", () => {
    const tool = tools.find((tool) => tool.id === "wps-writer")!;
    expect(render(tool)).not.toContain("覆盖非空单元格");
  });
  it("matches WPS container query breakpoint with wpsRegions constant", () => {
    const css = readFileSync(
      join(root, "desktop/src/toolbox/toolbox.css"),
      "utf8",
    );
    expect(css).toContain(
      `@container wps-body (max-width: ${WPS_SPLIT_MIN_WIDTH - 1}px)`,
    );
    expect(css).not.toMatch(/@media \(max-width: 1159px\)/);
  });
  it("keeps regular actions available and requires explicit WPS selection", () => {
    for (const tool of tools) {
      const html = render(tool);
      const action = html.match(
        /<button[^>]*data-action="(?:run|predict)"[^>]*>/,
      )?.[0];
      expect(action, tool.id).toBeDefined();
      if (tool.id !== "wps-writer") {
        expect(html, tool.id).toContain('class="section-block"');
        expect(html, tool.id).not.toContain('class="tb-frame ');
      }
      if (tool.id === "wps-writer")
        expect(action).toMatch(/\bdisabled(?:=|[ >])/);
      else expect(action, tool.id).not.toMatch(/\bdisabled(?:=|[ >])/);
    }
  });
  it("hides low-frequency write protection options inside dock capsule popovers", () => {
    for (const id of [
      "market-table",
      "spot-price",
      "power-benefit",
      "transaction-info",
    ]) {
      const html = render(tools.find((tool) => tool.id === id)!);
      expect(html, id).toContain("capsule-trigger");
      expect(html, id).toContain('data-popover-panel="true"');
      expect(html, id).toContain('data-field="overwrite"');
      expect(html, id).toContain('data-field="create_backup"');
    }
  });
  it("uses interactive file slots and unified Guangdong price flow", () => {
    const market = render(tools.find((tool) => tool.id === "market-table")!);
    expect(market).toContain("file-slot");
    const gd = render(tools.find((tool) => tool.id === "guangdong-price")!);
    expect(gd).toContain("1. 补齐数据总表");
    expect(gd).toContain("2. 运行日前预测");
    expect(gd).toContain("自动训练");
    expect(gd).toContain('data-action="update"');
    expect(gd).toContain('data-action="predict"');
  });
  for (const tool of tools) {
    it(`${tool.id}: exposes business operations and the appropriate login entrance`, () => {
      const html = render(tool);
      for (const action of tool.actions) {
        // Qingneng login is offered in the shared account panel when needed.
        if (
          action.id === "login" &&
          !["wps-writer", "section-analysis"].includes(tool.id)
        ) {
          expect(html, tool.id).not.toContain('data-action="login"');
          continue;
        }
        // Online inspection is inside the WPS document editor, not its main toolbar.
        if (tool.id === "wps-writer" && action.id === "inspect") continue;
        expect(html, `${tool.id}/${action.id}`).toContain(
          `data-action="${action.id}"`,
        );
      }
    });
    if (tool.id !== "wps-writer")
      it(`${tool.id}: preserves all editable parameters`, () => {
        const html = render(tool);
        for (const field of tool.fields) {
          // Files are supplied by the native picker; market JSON by its dedicated editor.
          if (field.kind === "files" || field.key === "manual_market") continue;
          expect(html, `${tool.id}/${field.key}`).toContain(
            `data-field="${field.key}"`,
          );
        }
      });
  }
});
